"""Linux/macOS source-checkout entrypoint. No installer, SDK auto-run or service registration."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parent

def preflight(workspace):
    if not (sys.platform.startswith('linux') or sys.platform=='darwin'):raise ValueError('This source entrypoint is supported on Linux and macOS only')
    if sys.version_info<(3,12):raise ValueError('Existing Python 3.12+ is required (3.11 cannot deny thread starts); no installation is performed')
    import tkinter  # import only; do not load Tk into a display or create a window
    from foundry.safety import no_link
    workspace=Path(workspace).expanduser().absolute()
    workspace=no_link(workspace.parent)/workspace.name
    if workspace.exists():
        workspace=no_link(workspace)
        if not workspace.is_dir():raise ValueError('Workspace must be a directory')
    if workspace==ROOT or ROOT in workspace.parents or workspace in ROOT.parents:
        raise ValueError('Choose a workspace outside the application source tree')
    files={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ('platform_candidate_v014/desktop.py','platform_candidate_v014/engine.py','platform_candidate_v014/workspace_lease.py')}
    return {'status':'SOURCE_PREFLIGHT_OK','source_root':str(ROOT),'source_sha256':files,
            'python':sys.version.split()[0],'tk_import':'PASS','display_connection':'NOT_RUN',
            'workspace':str(workspace),'workspace_exists':workspace.exists(),
            'workspace_ownership_and_ledger':'NOT_CHECKED; normal Engine checks apply only on launch',
            'sdk_execution':'NOT_RUN; only the explicit installed-SDK action can request it',
            'scope':'source entrypoint only; no window, write probe, installation, package/runtime certification or lease acquisition by --check'}

def main(argv=None):
    parser=argparse.ArgumentParser(description='Start the existing Foundry source GUI on Linux or macOS; no installation or automatic SDK execution')
    parser.add_argument('--workspace',required=True,help='explicit delivery workspace outside this source tree; parent must exist')
    parser.add_argument('--check',action='store_true',help='read-only source/runtime import/path checks; no window or workspace writes')
    args=parser.parse_args(argv)
    # Also works with python -I and from another cwd; only this known checkout is added.
    sys.path.insert(0,str(ROOT))
    phase='preflight'
    try:
        report=preflight(args.workspace)
        if args.check:
            print(json.dumps(report,ensure_ascii=False,indent=2));return 0
        phase='desktop_start'
        from platform_candidate_v014 import desktop
        previous=sys.argv
        try:
            sys.argv=[str(ROOT/'platform_candidate_v014/desktop.py'),'--workspace',report['workspace']]
            return desktop.main()
        finally:sys.argv=previous
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED' if phase=='preflight' else 'LAUNCH_FAILED','phase':phase,'reason':str(exc),'automatic_install_or_retry':False,'workspace_effects':'not inspected; preserve existing state' if phase=='desktop_start' else 'none by this preflight'},ensure_ascii=False));return 2

if __name__=='__main__':raise SystemExit(main())
