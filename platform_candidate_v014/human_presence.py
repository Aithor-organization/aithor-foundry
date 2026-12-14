"""Optional operating-system check that a person is at the device before a high-risk step (approve, installed-SDK run).

Windows: Windows Hello (WinRT UserConsentVerifier) through Windows PowerShell 5.1. macOS: LocalAuthentication
(LAContext.evaluatePolicy, deviceOwnerAuthentication: Touch ID or the login password) through the Swift interpreter
of the Command Line Tools. Linux: no standard desktop facility, so NOT_PROVIDED.

The result says only that the OS confirmed a person who can unlock this device; it does not identify which person and
does not replace the exact `APPROVE <plan hash>` confirmation. Statuses: VERIFIED, DECLINED (the person cancelled or
failed), UNAVAILABLE (no enrolled Hello / no biometrics or passcode / helper missing or broken), NOT_PROVIDED (no
mechanism on this OS). The engine refuses on DECLINED and records every other status; whether UNAVAILABLE should also
refuse is the deployment's choice (FOUNDRY_HUMAN_PRESENCE=require).
The reason text reaches the helper through an environment variable, never through the command line or the script.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SCHEMA = 'foundry-human-presence/1'
TIMEOUT = 180  # the person has to notice and answer the OS prompt
REASON_VAR = 'FOUNDRY_PRESENCE_REASON'

WINDOWS = r'''
$ErrorActionPreference = 'Stop'
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
  function Await($operation, $type) { $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation)); [void]$task.Wait(-1); $task.Result }
  $verifier = [Windows.Security.Credentials.UI.UserConsentVerifier, Windows.Security.Credentials.UI, ContentType = WindowsRuntime]
  $available = Await ($verifier::CheckAvailabilityAsync()) ([Windows.Security.Credentials.UI.UserConsentVerifierAvailability])
  if ("$available" -ne 'Available') { Write-Output "AVAILABILITY:$available"; exit 0 }
  $result = Await ($verifier::RequestVerificationAsync($env:FOUNDRY_PRESENCE_REASON)) ([Windows.Security.Credentials.UI.UserConsentVerificationResult])
  Write-Output "RESULT:$result"
} catch { Write-Output ("HELPER_ERROR:" + $_.Exception.GetType().Name); exit 0 }
'''

MACOS = r'''
import Foundation
import LocalAuthentication
let context = LAContext(); var problem: NSError?
guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &problem) else { print("AVAILABILITY:\(problem?.code ?? 0)"); exit(0) }
let done = DispatchSemaphore(value: 0); var verified = false; var code = 0
context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: ProcessInfo.processInfo.environment["FOUNDRY_PRESENCE_REASON"] ?? "Foundry") { ok, error in
    verified = ok; code = (error as NSError?)?.code ?? 0; done.signal() }
done.wait(); print(verified ? "RESULT:Verified" : "RESULT:Declined:\(code)")
'''


def result(mechanism, status, detail):
    return {'schema': SCHEMA, 'mechanism': mechanism, 'status': status, 'detail': detail,
            'scope': 'the OS confirmed a person able to unlock this device; not who, and not an approval'}


def not_requested():
    return result(None, 'NOT_REQUESTED', 'this engine was not configured to ask the OS for human presence')


def interpret(mechanism, line):
    """Map the helper's single output line to a result. Windows result names: UserConsentVerificationResult;
    macOS error codes: LAError (-2 userCancel, -4 systemCancel, -1 authenticationFailed, -9 appCancel)."""
    kind, _, value = line.strip().partition(':')
    if kind == 'RESULT' and value in ('Verified',): return result(mechanism, 'VERIFIED', value)
    if kind == 'RESULT': return result(mechanism, 'DECLINED', value or 'no result')
    if kind == 'AVAILABILITY': return result(mechanism, 'UNAVAILABLE', 'not available on this device: ' + value)
    if kind == 'HELPER_ERROR': return result(mechanism, 'UNAVAILABLE', 'helper error: ' + value)
    return result(mechanism, 'UNAVAILABLE', 'unexpected helper output')


def command(platform=sys.platform):
    """(mechanism, argv without the script path, script text) for this OS, or (mechanism, None, reason) when nothing can run."""
    if platform == 'win32':
        shell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        if not shell.is_file(): return 'windows_hello', None, 'Windows PowerShell not found'
        return 'windows_hello', [str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-File'], WINDOWS
    if platform == 'darwin':
        # /usr/bin/swift is a shim that offers to install the Command Line Tools when they are absent; ask xcode-select first.
        tools = subprocess.run(['/usr/bin/xcode-select', '-p'], capture_output=True, text=True, timeout=10) if Path('/usr/bin/xcode-select').is_file() else None
        swift = '/usr/bin/swift' if Path('/usr/bin/swift').is_file() else None
        if tools is None or tools.returncode or not swift: return 'macos_local_authentication', None, 'Command Line Tools (swift) not installed'
        return 'macos_local_authentication', [swift], MACOS
    return None, None, 'no standard human-presence facility on this OS'


def verify(reason, platform=sys.platform, run=subprocess.run):
    mechanism, argv, script = command(platform)
    if argv is None:
        return result(mechanism, 'UNAVAILABLE', script) if mechanism else result(None, 'NOT_PROVIDED', script)
    env = {k: os.environ[k] for k in ('HOME', 'TMPDIR', 'TEMP', 'TMP', 'SystemRoot', 'USERPROFILE', 'LOCALAPPDATA') if k in os.environ}
    env[REASON_VAR] = str(reason)[:200]
    # The fixed helper script runs from a private temporary file (-File / swift <file>): no encoded or inline command.
    with tempfile.TemporaryDirectory(prefix='foundry-presence-') as folder:
        path = Path(folder) / ('presence.ps1' if mechanism == 'windows_hello' else 'presence.swift')
        path.write_text(script, encoding='utf-8-sig' if mechanism == 'windows_hello' else 'utf-8')
        try: proc = run(argv + [str(path)], capture_output=True, text=True, timeout=TIMEOUT, env=env)
        except subprocess.TimeoutExpired: return result(mechanism, 'DECLINED', 'no answer within %d s' % TIMEOUT)
        except OSError as exc: return result(mechanism, 'UNAVAILABLE', 'helper did not start: ' + type(exc).__name__)
    if proc.returncode: return result(mechanism, 'UNAVAILABLE', 'OS helper failed')
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    return interpret(mechanism, lines[-1] if lines else '')


SETTING = 'FOUNDRY_HUMAN_PRESENCE'  # unset/off: not asked · ask: ask, refuse only on DECLINED · require: refuse unless VERIFIED


def engine_options(environ=None):
    """Engine keyword arguments from the FOUNDRY_HUMAN_PRESENCE setting; an unknown value refuses to start."""
    value = (os.environ if environ is None else environ).get(SETTING, 'off').strip().lower()
    if value in ('', 'off'): return {}
    if value == 'ask': return {'presence': verify}
    if value == 'require': return {'presence': verify, 'require_presence': True}
    raise ValueError('%s must be off, ask or require (got %r)' % (SETTING, value))
