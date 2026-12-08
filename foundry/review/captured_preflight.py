"""Source-validation-only bridge: admitted memory bytes -> same-byte preflight.

Not an installed loader, arbitrary-package runner, file atomic import or SDK
admission. Trusted host provides the existing admission callable, separately
reviewed raw manifest/source pins and a validation metadata lookup callback.
Pin authenticity and callback behavior are not authenticated by this helper.
"""
import hashlib
import importlib
import importlib.abc
import importlib.util
import json
import sys
from types import MappingProxyType

ROOT = '_foundry_captured_preflight_validation'
MODULES = {
    ROOT: ('foundry_crew/__init__.py', True),
    ROOT+'.kernel': ('foundry_crew/kernel.py', False),
    ROOT+'.sdk_admission': ('foundry_crew/sdk_admission.py', False),
    ROOT+'.vendor': ('foundry_crew/vendor/__init__.py', True),
    ROOT+'.vendor.declarative_workflow': ('foundry_crew/vendor/declarative_workflow.py', False),
}
FILES = frozenset(('manifest.json','provenance.json','pyproject.toml',
    'foundry_crew/__init__.py','foundry_crew/flow.py','foundry_crew/kernel.py',
    'foundry_crew/sdk_admission.py','foundry_crew/vendor/__init__.py',
    'foundry_crew/vendor/declarative_workflow.py','foundry_crew/vendor/declarative_expressions.py'))

def need(ok, code):
    if not ok: raise ValueError(code)

def pin(raw):
    return {'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}

def refs(blobs):
    return {n:pin(b) for n,b in sorted(blobs.items())}

def tree_hash(blobs):
    return hashlib.sha256(json.dumps(refs(blobs),sort_keys=True,separators=(',',':')).encode()).hexdigest()

def validate_captured_preflight(package, original_b, oracle, payload, *,
        trusted_manifest_sha256, reviewed_preflight_source_pins,
        admit_captured, validation_metadata_lookup):
    """One fresh-process memory validation; no file paths or reopening callbacks.

    The same private snapshot is held across admission and source compilation.
    Source pins are explicit reviewed host inputs, not taken from the package.
    A failed/used namespace is preserved; it cannot be silently reset/retried.
    """
    need(type(package) is dict and set(package)==FILES and
         all(type(b) is bytes for b in package.values()), 'EXACT_CAPTURED_PACKAGE_REQUIRED')
    need(sum(map(len,package.values()))<=2*1024*1024,'CAPTURE_BUDGET')
    captured = MappingProxyType(dict(package))
    steps=['PRIVATE_BYTES_SNAPSHOT_CAPTURED']
    need(type(original_b) is dict and all(type(b) is bytes for b in original_b.values()),'ORIGINAL_BYTES_REQUIRED')
    original = dict(original_b)
    need(type(oracle) is bytes, 'ORACLE_BYTES_REQUIRED')
    needed = {path for path,_ in MODULES.values()}
    need(type(reviewed_preflight_source_pins) is dict and set(reviewed_preflight_source_pins)==needed,
         'EXTERNAL_PREFLIGHT_SOURCE_PINS_REQUIRED')
    expected_pins = {path:dict(value) for path,value in reviewed_preflight_source_pins.items()}
    need(all(pin(captured[path])==expected_pins[path] for path in needed), 'PREFLIGHT_SOURCE_BYTES_MISMATCH')
    need(callable(validation_metadata_lookup),'EXPLICIT_VALIDATION_METADATA_LOOKUP_REQUIRED')
    admission = admit_captured(dict(captured), original, oracle,
        trusted_manifest_sha256=trusted_manifest_sha256,input_limit=1024)
    need(type(admission) is dict and admission.get('status')=='CAPTURED_PACKAGE_REVIEW_ADMITTED'
         and admission.get('manifest_sha256')==trusted_manifest_sha256
         and pin(captured['manifest.json'])['sha256']==trusted_manifest_sha256
         and admission.get('captured_package_tree_sha256')==tree_hash(captured),
         'ADMISSION_SNAPSHOT_RESULT_MISMATCH')
    need(all(admission.get(k) is False for k in ('approval_granted','export_authorized',
         'promotion_allowed','native_runtime_equivalence')) and admission.get('SDK')=='NOT_RUN',
         'ADMISSION_AUTHORITY_UPGRADE')
    steps.append('ADMISSION_RESULT_BOUND_TO_PRIVATE_SNAPSHOT')
    need(not any(n==ROOT or n.startswith(ROOT+'.') for n in sys.modules), 'FRESH_VALIDATION_PROCESS_REQUIRED')
    trace=[];requests=[]
    class CapturedSource(importlib.abc.MetaPathFinder,importlib.abc.Loader):
        def find_spec(self,name,path=None,target=None):
            if name=='crewai' or name.startswith('crewai.'):
                requests.append(name);raise ImportError('SDK_IMPORT_FORBIDDEN')
            if name in MODULES:
                return importlib.util.spec_from_loader(name,self,is_package=MODULES[name][1])
            if name.startswith(ROOT+'.'):
                requests.append(name);raise ImportError('UNREVIEWED_PREFLIGHT_MODULE')
            return None
        def create_module(self,spec):return None
        def exec_module(self,module):
            path,is_package=MODULES[module.__name__]
            raw=captured[path]
            need(pin(raw)==expected_pins[path],'CAPTURE_CHANGED_BEFORE_COMPILE')
            module.__file__='<captured-preflight>/'+path
            module.__cached__=None
            if is_package:module.__path__=[]
            code=compile(raw,module.__file__,'exec',dont_inherit=True,optimize=0)
            item={'module':module.__name__,'captured_file':path,'compiled_bytes':pin(raw),'status':'COMPILED'}
            trace.append(item)
            steps.append('COMPILE_CAPTURED:'+path)
            exec(code,module.__dict__)
            if path=='foundry_crew/sdk_admission.py':
                # Install the metadata I/O seam when the original preflight
                # imports this helper, preserving kernel-input-before-helper order.
                module.distribution=validation_metadata_lookup
                item['validation_metadata_lookup_supplied']=True
            item['status']='EXECUTED_CAPTURED_REVIEWED_SOURCE'
    finder=CapturedSource()
    sys.meta_path.insert(0,finder)
    try:
        root=importlib.import_module(ROOT)
        report=root.preflight(payload)
        steps.append('PREFLIGHT_RETURNED')
        need(report.get('status')=='INPUT_AND_LIMITED_METADATA_CHECKED_NOT_RUNTIME_ADMITTED'
             and all(report.get(k) is False for k in ('runtime_allowed','approval_granted',
                 'export_authorized','promotion_allowed')), 'PREFLIGHT_RESULT_BOUNDARY')
        need(len(trace)==len(MODULES) and {v['captured_file'] for v in trace}==needed,
             'PREFLIGHT_SOURCE_CLOSURE_CHANGED')
        need(not requests,'FORBIDDEN_IMPORT_REQUEST')
        return {'status':'CAPTURED_ADMISSION_TO_SAME_BYTES_PREFLIGHT_VALIDATION_ONLY',
            'admission':admission,'preflight':report,'compiled_sources':trace,
            'handoff_steps':steps,
            'captured_package_tree_sha256':tree_hash(captured),
            'source_binding':'Private immutable-byte snapshot; no package filesystem reopening',
            'file_loading_and_atomic_import':'NOT_IMPLEMENTED',
            'metadata_source':'Explicit trusted-host validation lookup; authenticity not certified',
            'runtime_allowed':False,'SDK':'NOT_RUN','stdlib_extension_identity':'NOT_ATTESTED'}
    finally:
        sys.meta_path.remove(finder)
        # Do not replace/delete project modules or clear failed context. A new
        # normal host action is not authorized by this validation helper.
