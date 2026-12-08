"""Reuse existing admitted product safety/identity and pure interpreter unchanged."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).absolute().parent.parent
PRODUCT = ROOT / 'exe_completion_v0112/build-candidate/resources'
if not (PRODUCT/'foundry/safety.py').is_file():
    PRODUCT = ROOT  # tracked first-party product tree; missing cores stay unavailable
sys.path.insert(0, str(PRODUCT))
from foundry.safety import Blocked, canonical, digest, inventory, tree_digest, write_blobs, read_file, no_link, json_bytes, relative
from foundry.identity import process_identity,process_alive
from foundry import cores

spec = importlib.util.spec_from_file_location('foundry_v014_pure', ROOT / 'pure_profile_candidate_v012/profile.py')
pure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pure)

spec = importlib.util.spec_from_file_location('foundry_v014_projection', ROOT / 'projection_adapter_candidate_v013/adapter.py')
projection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(projection)
