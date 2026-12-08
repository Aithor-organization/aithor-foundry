import json
import shutil
import subprocess
import sys
from pathlib import Path
from .safety import Blocked, canonical, digest, json_bytes, no_link, read_file
from .workers import command as worker_command

ROOT = Path(__file__).resolve().parent.parent

def unavailable(component, error):
    return {'status': 'unavailable', 'component': component,
            'error_code': 'DEPENDENCY_UNAVAILABLE', 'reason': str(error),
            'guidance': 'See docs/LOCAL_SETUP.md. Missing installation files or changed pins require explicit review; no automatic install or bypass.',
            'approval_granted': False, 'production_apply': False}

class DependencyUnavailable(Blocked):
    """A dependency helper must stop callers, never supply fake admission bytes."""
    def __init__(self, component, error):
        self.result = unavailable(component, error)
        super().__init__(self.result['reason'] + ' ' + self.result['guidance'])

def pack_path(pack):
    base=Path(pack['path'])
    return base if base.is_absolute() else ROOT/base

def check_pack(pack):
    base = pack_path(pack)
    actual = sorted(p.relative_to(base).as_posix() for p in base.rglob('*')
                    if p.is_file() and p.suffix in pack['extensions'])
    if actual != sorted(pack['files']):
        raise Blocked('core file inventory changed; explicit adoption required')
    for name, expected in pack['files'].items():
        if digest(read_file(base / name)) != expected:
            raise Blocked('pinned core changed; explicit adoption required')

def process(args, payload, deadline=15):
    if not 0 < deadline <= 15: raise Blocked('invalid worker deadline')
    result = subprocess.run(args, input=json.dumps(payload), capture_output=True,
                            text=True, timeout=deadline, shell=False)
    if result.returncode or len(result.stdout) > 4 * 1024 * 1024:
        raise Blocked('trusted engine worker failed: ' + result.stderr[-600:])
    return json.loads(result.stdout)

class NotInstalled(Blocked): pass

def present(path): return path.is_symlink() or path.exists()

def shield_pack():
    """The pinned Shield: an operator's cores.lock.json `shield` entry when there is one
    (source runs only), else the copy in shield_core/."""
    own, bundled = ROOT / 'cores.lock.json', ROOT / 'shield_core/lock.json'
    if present(own) and not getattr(sys, 'frozen', False):  # the packaged app runs only its own verified modules
        lock = json_bytes(read_file(own))
        if type(lock) is not dict or 'shield' in lock: return lock['shield']
    if not present(bundled): raise NotInstalled('AgentShield is not installed')
    return json_bytes(read_file(bundled))

def shield(snapshot):
    """No pinned Shield is `not installed`. Every other failure is an installed core that did not finish (changed
    pack, crash, timeout, unreadable lock): `installed` says so, because the input under review can cause it and
    must not be reported as merely not reviewed. `raw` is Shield's own report; `source_check` is Foundry's check of the
    same files (foundry/source_check.py), kept apart from it."""
    try:
        pack = shield_pack()
        check_pack(pack)
        result = process(worker_command('shield'),
                         {'snapshot': str(Path(snapshot).resolve()), 'core_path': str(pack_path(pack).resolve())})
        check_pack(pack)
        return {'status': 'observed', 'version': pack['version'], 'core_digest': digest(canonical(pack)),
                'kind': 'real_local_static_core', 'raw': result['report'], 'source_check': result['source_check'],
                **({'data_flow': result['data_flow']} if 'data_flow' in result else {})}
    except Exception as exc:  # whatever went wrong, nothing was reviewed
        return dict(unavailable('Shield', exc), **({} if isinstance(exc, NotInstalled) else {'installed': True}))

def loop(quality, safety):
    try:
        lock = json_bytes(read_file(ROOT / 'cores.lock.json'))
        if type(lock) is not dict or 'loop' not in lock: raise Blocked('cores.lock.json has no loop entry')
        pack = lock['loop']
        check_pack(pack)
        node = shutil.which('node')
        if not node: raise Blocked('Node unavailable')
        policy = {'name': 'foundry-fixture', 'version': '0.1.0',
                  'slos': {'quality': 1, 'safety': 1},
                  'rollout': {'strategy': 'shadow', 'stages': [100], 'autoRollback': False},
                  'components': [{'id': 'agent:fixture', 'type': 'agent', 'version': '0.1.0',
                                  'dependsOn': [], 'baseline': {'quality': 1, 'safety': 1}}]}
        if quality not in (0, 1) or safety not in (0, 1):
            raise Blocked('measured fixture observations required')
        observations = {'components': {'agent:fixture': {'quality': quality, 'safety': safety}}}
        raw = process([node, str(ROOT / 'foundry/loop_worker.mjs')],
                      {'core': str(pack_path(pack) / 'index.js'), 'policy': policy,
                       'observations': observations})
        check_pack(pack)
        return {'status': 'observed', 'version': pack['version'], 'kind': 'real_local_analysis_core',
                'observation_scope': 'declarative_fixture_only', 'observations': observations,
                'core_digest': digest(canonical(pack)), 'raw': raw}
    except (OSError, Blocked, subprocess.TimeoutExpired, ValueError) as exc:
        return unavailable('Loop', exc)

def compiler():
    return {'status': 'unavailable', 'version': '0.1.0',
            'reason': 'distribution license unresolved; LangGraph frontend is a stub; dependencies not installed',
            'execution_performed': False}
