"""Bind fixture execution/evidence to the reviewed product and engine lock bytes."""
from pathlib import Path
from .safety import read_file, digest, canonical, Blocked

ROOT=Path(__file__).resolve().parent.parent
FILES=('foundry/__init__.py','foundry/runtime.py','foundry/safety.py','foundry/product.py',
       'foundry/cores.py','foundry/workers.py','foundry/identity.py','foundry/revisions.py','foundry/exchange.py',
       'foundry/shield_worker.py','foundry/python_worker.py','foundry/python_profile.py',
       'foundry/loop_worker.mjs','cores.lock.json')
def current():
    files={name:digest(read_file(ROOT/name)) for name in FILES}
    return {'schema':'foundry-execution-binding/1','files':files,'sha256':digest(canonical(files)),
            'authority':'trusted_local_product_bytes_not_a_signature'}
# Captured once per coordinator process. Hot source changes cannot silently pass.
BOOT=None
def admit():
    global BOOT
    observed=current()
    if BOOT is None:BOOT=observed
    if observed!=BOOT:raise Blocked('product bytes changed during this process; restart and review again')
    return observed
