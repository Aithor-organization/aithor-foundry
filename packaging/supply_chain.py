"""Build-side supply-chain records for build_program: a CycloneDX SBOM and optional Windows Authenticode signing.

The SBOM is a sidecar file next to BUILD_RECEIPT.json (`bom.cdx.json`), never inside a delivery package: the A/B
package file sets are exact (consumer.py PACKAGE_FILES_UNSUPPORTED), and the SBOM describes the program build, not a
delivered agent. It lists what the executable carries (first-party sources, CPython, Tcl/Tk, the PyInstaller
bootloader) as required components and every other distribution of the building interpreter as `excluded`
(present at build time only). Licences are named only where the build copies the licence text into the program.

Signing uses signtool with a certificate already in the Windows certificate store, chosen by SHA-1 thumbprint; no key,
PFX or password is read here. The signature is timestamped (RFC 3161) and then checked with `signtool verify /pa`.
"""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

SBOM_FILE = 'bom.cdx.json'
THUMBPRINT = re.compile(r'^[0-9A-Fa-f]{40}$')


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def purl(name, version):
    return 'pkg:pypi/%s@%s' % (re.sub(r'[-_.]+', '-', name).lower(), version)


def build_environment():
    """{normalized name: version} for every distribution importable by the building interpreter."""
    found = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata['Name']
        if name: found.setdefault(re.sub(r'[-_.]+', '-', name).lower(), dist.version)
    return dict(sorted(found.items()))


def runtime_versions():
    import tkinter  # Tcl interpreter only; no window
    return {'cpython': sys.version.split()[0], 'tcl_tk': tkinter.Tcl().eval('info patchlevel')}


def sbom(executable, source_hashes, pyinstaller_version, runtime, environment, timestamp):
    """CycloneDX 1.5 JSON document (dict). Pure: every input is passed in, so the same build gives the same SBOM."""
    exe_hash = sha256(executable)
    required = [
        {'type': 'framework', 'bom-ref': 'cpython', 'name': 'CPython', 'version': runtime['cpython'],
         'purl': 'pkg:generic/cpython@%s' % runtime['cpython'], 'licenses': [{'license': {'id': 'PSF-2.0'}}], 'scope': 'required'},
        {'type': 'library', 'bom-ref': 'tcl-tk', 'name': 'Tcl/Tk', 'version': runtime['tcl_tk'],
         'licenses': [{'license': {'id': 'TCL'}}], 'scope': 'required'},
        {'type': 'library', 'bom-ref': 'pyinstaller-bootloader', 'name': 'pyinstaller', 'version': pyinstaller_version,
         'purl': purl('pyinstaller', pyinstaller_version), 'scope': 'required',
         'description': 'bootloader and runtime hooks inside the executable; the rest of PyInstaller runs at build time only'},
    ]
    files = [{'type': 'file', 'bom-ref': 'file:' + name, 'name': name, 'scope': 'required',
              'hashes': [{'alg': 'SHA-256', 'content': value}]} for name, value in sorted(source_hashes.items())]
    excluded = [{'type': 'library', 'bom-ref': 'build:' + name, 'name': name, 'version': version, 'purl': purl(name, version),
                 'scope': 'excluded', 'description': 'build interpreter inventory; runtime inclusion not established'}
                for name, version in environment.items() if name != 'pyinstaller']
    return {'bomFormat': 'CycloneDX', 'specVersion': '1.5', 'version': 1,
            'serialNumber': 'urn:uuid:%s' % uuid.uuid5(uuid.NAMESPACE_URL, 'foundry-program-build:' + exe_hash),
            'metadata': {'timestamp': timestamp,
                         'tools': {'components': [{'type': 'application', 'name': 'build_program', 'version': 'foundry-independent-program-build/1'}]},
                         'component': {'type': 'application', 'bom-ref': 'foundry-delivery-candidate', 'name': 'FoundryDeliveryCandidate',
                                       'hashes': [{'alg': 'SHA-256', 'content': exe_hash}]}},
            'components': required + files + excluded,
            'dependencies': [{'ref': 'foundry-delivery-candidate', 'dependsOn': [c['bom-ref'] for c in required + files]}]}


def write_sbom(out, document):
    path = Path(out) / SBOM_FILE
    with path.open('x', encoding='utf-8') as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
    return {'sbom': SBOM_FILE, 'sbom_format': 'CycloneDX 1.5 JSON', 'sbom_sha256': sha256(path)}


def find_signtool(explicit=None):
    """signtool.exe: the explicit path, else PATH, else the newest x64 Windows 10/11 SDK copy."""
    if explicit is not None:
        if not Path(explicit).is_file(): raise RuntimeError('signtool not found at ' + explicit)
        return str(Path(explicit))
    on_path = shutil.which('signtool.exe')
    if on_path: return on_path
    kits = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Windows Kits/10/bin'
    found = sorted(kits.glob('10.*/x64/signtool.exe'), key=lambda p: tuple(int(x) for x in p.parent.parent.name.split('.')))
    if not found: raise RuntimeError('signtool.exe not found; install the Windows SDK signing tools or pass --signtool')
    return str(found[-1])


def check_signing_args(thumbprint, timestamp_url, platform=sys.platform):
    """Return the parser error text, or None. Signing is optional; when asked for, every part is required."""
    if thumbprint is None:
        return '--timestamp-url requires --authenticode-sha1' if timestamp_url is not None else None
    if platform != 'win32': return '--authenticode-sha1 is Windows only'
    if not THUMBPRINT.fullmatch(thumbprint): return '--authenticode-sha1 must be the 40-hex-digit SHA-1 thumbprint of a certificate in the Windows store'
    if not timestamp_url or not timestamp_url.startswith(('http://', 'https://')):
        return '--authenticode-sha1 requires --timestamp-url (an RFC 3161 server); an untimestamped signature stops validating when the certificate expires'
    return None


def authenticode(executable, thumbprint, timestamp_url, signtool, run_tool):
    """Sign with signtool, then require `signtool verify /pa` to accept it. `run_tool(command, timeout, what)` raises on failure."""
    run_tool([signtool, 'sign', '/sha1', thumbprint, '/fd', 'SHA256', '/tr', timestamp_url, '/td', 'SHA256', str(executable)], 300, 'signtool sign')
    # /tw makes missing timestamps a warning. run_tool rejects warnings (exit 2)
    # and errors, independently of the Windows display language.
    run_tool([signtool, 'verify', '/pa', '/tw', '/v', str(executable)], 120, 'signtool verify')
    return {'codesign': 'authenticode sha1:%s' % thumbprint.upper(), 'authenticode': {'signed': True, 'thumbprint_sha1': thumbprint.upper(),
            'digest': 'SHA256', 'timestamp_url': timestamp_url, 'timestamped': True, 'verify': 'signtool verify /pa /tw'}}


def verify_build(directory, executable):
    """Check artifact consistency. Trust in the builder must be established separately."""
    folder = Path(directory)
    receipt = json.loads((folder / 'BUILD_RECEIPT.json').read_bytes())
    raw = (folder / SBOM_FILE).read_bytes()
    document = json.loads(raw)
    binary = sha256(executable)
    if (receipt.get('schema') != 'foundry-independent-program-build/1'
            or receipt.get('sbom') != SBOM_FILE or hashlib.sha256(raw).hexdigest() != receipt.get('sbom_sha256')
            or document.get('bomFormat') != 'CycloneDX' or document.get('specVersion') != '1.5'
            or binary != receipt.get('exe_sha256')
            or document['metadata']['component']['hashes'] != [{'alg': 'SHA-256', 'content': binary}]):
        raise ValueError('BUILD_ARTIFACT_MISMATCH')
    components = document['components']
    refs = {item['bom-ref'] for item in components}
    files = {item['name']: item['hashes'] for item in components if item['type'] == 'file'}
    expected = {name: [{'alg': 'SHA-256', 'content': value}] for name, value in receipt['source_hashes'].items()}
    if not expected or len(refs) != len(components) or files != expected:
        raise ValueError('BUILD_SOURCE_MISMATCH')
    return {'status': 'CONSISTENT', 'files': len(files), 'exe_sha256': binary}


if __name__ == '__main__':
    print(json.dumps(verify_build(*sys.argv[1:])))
