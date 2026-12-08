"""Trusted static worker: the pinned Shield, then Foundry's own source check. Never imports target source."""
import json
import sys
from pathlib import Path
request = json.loads(sys.stdin.read(4096))
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from foundry.cores import check_pack, pack_path, shield_pack
from foundry.safety import Blocked
from foundry.source_check import check_folder, data_flow
pack=shield_pack()
if Path(request['core_path']).resolve()!=pack_path(pack).resolve():
    raise Blocked('worker core path does not match pinned pack')
check_pack(pack)
# Coordinator passes the exact byte-checked pack, not a separately inferred path.
sys.path.insert(0, request['core_path'])
from agent_shield.compiler import AgentShieldCompiler
from agent_shield.models import CompilerPolicy
if not getattr(sys, 'frozen', False) and not Path(sys.modules['agent_shield'].__file__).resolve().is_relative_to(Path(request['core_path']).resolve()):
    raise Blocked('agent_shield was not loaded from the pinned pack')

# The input is untrusted: nothing inside it (nosec markers, tests/ or venv/ names) may exempt it from the check.
report = AgentShieldCompiler(CompilerPolicy(honor_source_exemptions=False)).compile(request['snapshot']).to_dict()
check_pack(pack)
payload = json.dumps({'report': report, 'source_check': check_folder(request['snapshot']), 'data_flow': data_flow(request['snapshot'])}, ensure_ascii=True)
if len(payload) > 4 * 1024 * 1024:
    raise ValueError('report budget exceeded')
print(payload)
