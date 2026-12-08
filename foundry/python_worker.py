"""Bounded own static parser process; does not import any target Python."""
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from foundry.python_profile import inspect
from foundry.safety import inventory
request=json.loads(sys.stdin.read(4096))
print(json.dumps(inspect(inventory(request['snapshot'])),ensure_ascii=True))
