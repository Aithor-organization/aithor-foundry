"""Standalone package contract; uploaded evidence/code never grants approval."""
from .safety import canonical, blob_manifest, json_bytes, tree_digest, Blocked
from .runtime import validate

SCHEMA='foundry-native-package/2'
def inspect(blobs):
    if 'package.json' not in blobs:raise Blocked('package manifest missing')
    manifest=json_bytes(blobs['package.json'])
    if not isinstance(manifest,dict) or manifest.get('schema')!=SCHEMA:
        raise Blocked('unsupported/legacy package; v2 source projection and golden required')
    actual={k:v for k,v in blobs.items() if k!='package.json'}
    if manifest.get('files')!=blob_manifest(actual):raise Blocked('package file inventory/hash mismatch')
    allowed={'agent.json','README.md','golden.json','bindings.example.json','studio-exchange.json',
             'foundry/__init__.py','foundry/safety.py','foundry/runtime.py',
             'evidence/verification.json','evidence/proposal.json',
             'source/agent.json','source/golden.json','source/README.md'}
    if set(actual)-allowed:raise Blocked('unknown package files')
    if not {'source/agent.json','source/golden.json','agent.json','golden.json'}<=set(actual):raise Blocked('source projection/golden missing')
    source={name.removeprefix('source/'):data for name,data in actual.items() if name.startswith('source/')}
    if source['agent.json']!=actual['agent.json'] or source['golden.json']!=actual['golden.json']:
        raise Blocked('runtime/source projection mismatch')
    validate(json_bytes(source['agent.json']))
    golden=json_bytes(source['golden.json'])
    if not isinstance(golden,list) or not 1<=len(golden)<=50:raise Blocked('invalid package golden')
    if manifest.get('candidate_hash')!=tree_digest(source):raise Blocked('source projection revision mismatch')
    return {'schema':SCHEMA,'source':source,'package_hash':tree_digest(blobs),
            'uploaded_code_executed':False,'uploaded_evidence_trusted':False,
            'approval_inherited':False,'authenticity':'not_verified_checksums_only',
            'studio_import':'contract_only_not_connected'}
