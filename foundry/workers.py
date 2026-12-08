"""Only fixed trusted worker roles; prepared for a future frozen desktop build."""
import sys
from pathlib import Path
from .safety import Blocked

ROLES={'shield':'foundry.shield_worker','python':'foundry.python_worker'}

def command(role):
    if role not in ROLES:raise Blocked('unsupported worker role')
    if getattr(sys,'frozen',False):return [sys.executable,'--foundry-worker',role]
    return [sys.executable,'-I','-B',str(Path(__file__).parent/(role+'_worker.py'))]
