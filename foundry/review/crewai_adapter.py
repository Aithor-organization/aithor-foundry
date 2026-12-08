"""Source-only exact authored B profile -> official CrewAI Flow authoring API.

No CrewAI import or install. No LLM prompt substitution for deterministic DSL.
The output is a review candidate, not a Foundry Engine export or runtime grant.
"""
import ast
import hashlib
import json

VERSION = '1.15.30'
COMMIT = '38db11e3324fa0e23beb5eecd0d87e8e31ca2bb0'
TARGET = 'crewai-single-deterministic-flow/1.15.30-candidate'

FLOW = '"""Review-only CrewAI Flow candidate; SDK/effects admission NOT_RUN."""\nfrom .sdk_admission import require_runtime_metadata\n\nrequire_runtime_metadata()\nfrom crewai.flow.flow import Flow, start\nfrom .kernel import compute, validate_payload\n\n\nclass FacilitiesReviewFlow(Flow):\n    @start()\n    def render_review(self):\n        return compute(self.state["payload"])["output"]\n\n\ndef run(payload):\n    # Validate the public payload before constructing a Flow. Never put user\'s\n    # fields at state top level, where reserved id/resume fields can collide.\n    validate_payload(payload)\n    return FacilitiesReviewFlow().kickoff(inputs={"payload": payload})\n'

KERNEL = '''"""Exact closed DSL and original public input boundary, no LLM conversion."""
from .vendor.declarative_workflow import execute_definition

DEFINITION = __DEFINITION_LITERAL__


def validate_payload(payload):
    if (type(payload) is not dict or set(payload) != {"input"}
            or type(payload["input"]) is not str or len(payload["input"]) > 1024):
        raise ValueError("foundry_bounded_string_input_required")
    return payload


def compute(payload):
    validate_payload(payload)
    report = execute_definition(DEFINITION, payload)
    return {"output": report["final_report"]["output"],
            "trace": report["final_report"]["trace"],
            "definition_hash": report["final_report"]["definition_hash"],
            "model_calls": report["model_calls"],
            "approval_granted": False, "promotion_allowed": False}
'''


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def refs(blobs):
    return {n: {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for n, raw in sorted(blobs.items())}


def build(package, original_b, input_limit, *, admit_original, validate_closed,
          target=TARGET, allow_semantic_loss=False):
    if target != TARGET or allow_semantic_loss is not False:
        raise ValueError('UNSUPPORTED_TARGET_OR_SEMANTIC_LOSS')
    # Existing exact-source gate: external manifest pin, original7/vendor pins,
    # literal definition, explicit1024. No generated source is imported here.
    recovered, definition, prior = admit_original(
        package, original_b, input_limit=input_limit, validate_closed=validate_closed)
    if recovered != original_b or prior['change_kind'] != 'NO_CHANGE_NEEDED':
        raise ValueError('UNCHANGED_EXACT_ADMITTED_SOURCE_REQUIRED')
    validate_closed(definition)
    kernel = KERNEL.replace('__DEFINITION_LITERAL__', repr(definition)).encode('utf-8')
    # Syntax validation only; never execute import/decorators/Flow constructor.
    ast.parse(FLOW)
    ast.parse(kernel)
    provenance = {
        'schema': 'foundry-crewai-flow-source-candidate/v1', 'target': TARGET,
        'official_repository': 'https://github.com/crewAIInc/crewAI',
        'crewai_version': VERSION, 'official_commit': COMMIT,
        'source_package_sha256': prior['source_package_sha256'],
        'original_B_files': prior['original_B_files'],
        'oracle_sha256': prior['oracle_sha256'],
        'prior_evidence_sha256': prior['prior_evidence_sha256'],
        'mapping': {
            'source_compute': 'DEFINITION -> kernel.DEFINITION, unchanged literal object',
            'source_wrapper': 'exact dict/string/extra-key/1024 check -> validate_payload',
            'input': 'run(payload) -> kickoff(inputs={payload: payload}) -> self.state[payload]',
            'output': 'single @start return == final_report.output; NOT TaskOutput/CrewOutput',
            'trace': 'kernel.compute trace retained; Flow final return is output only',
            'vendor': 'original two vendor modules and empty __init__ preserved byte-for-byte',
        },
        'semantic_scope': 'single synchronous deterministic closed literal/path/concat computation',
        'not_represented_as_equivalent': [
            'LangGraph runtime/checkpointer/concurrency and execution trace identity',
            'Crew agents/tasks/delegation/hierarchical process/LLM prompting',
            'Studio five-node guard/audit enforcement and user permissions',
            'native approval/plan/store/export authority',
        ],
        'information_loss': {
            'computation_definition_and_vendor': 'NONE_BY_LITERAL_AND_BYTES',
            'public_input_and_output_values': 'kernel contract checked; SDK NOT_RUN',
            'native_runtime_trace': 'DIFFERENT_FRAMEWORK_NOT_CLAIMED_EQUIVALENT',
            'guard_and_approval_enforcement': 'NOT_TRANSLATED; preserve as unavailable/NOT_VERIFIED, never success',
        },
        'input_limit': 1024, 'source_plan_sha256': None,
        'approval_granted': False, 'approval_transferred': False, 'export_authorized': False,
        'security': 'unavailable', 'graph_guards': 'NOT_VERIFIED', 'promotion_allowed': False,
        'source_status': 'REVIEW_CANDIDATE_ONLY', 'CrewAI_SDK': 'NOT_RUN',
        'dependency_resolution': 'NOT_RUN; exact direct CrewAI pin is not a full lock',
        'original_Foundry_PID_UNKNOWN': 'UNCHANGED_NOT_ACCESSED',
        'pre_execution_diagnostics': {
            'entry': 'from foundry_crew import preflight; preflight(payload)',
            'order': 'existing validate_payload, then limited metadata; no Flow/SDK call',
            'package_root_import': 'function definition only; no metadata query',
            'not_authority': 'No source identity authentication, full dependency resolution or runtime permission',
            'direct_flow_run': 'unchanged advanced SDK path; imports SDK before run payload validation',
        },
        'sdk_metadata_gate': {'order': 'module-level metadata gate before first CrewAI import', 'exact_distributions': {'crewai': '1.15.30', 'crewai-core': '1.15.30', 'crewai-cli': '1.15.30'}, 'pydantic': 'stable x.y.z >=2.11.9,<2.13', 'python': '>=3.10,<3.14', 'scope': 'limited distribution metadata only; other requirements and import source integrity not admitted', 'actual_installed_metadata_read': 'NOT_RUN_IN_THIS_SOURCE_CANDIDATE', 'SDK_import_or_runtime': 'NOT_RUN', 'sandbox_or_effect_free_import': 'NOT_VERIFIED'},
    }
    artifacts = {
        'foundry_crew/__init__.py': ROOT_PREFLIGHT.encode('utf-8'),
        'foundry_crew/flow.py': FLOW.encode('utf-8'),
        'foundry_crew/sdk_admission.py': SDK_ADMISSION.encode('utf-8'),
        'foundry_crew/kernel.py': kernel,
        'foundry_crew/vendor/__init__.py': original_b['vendor/__init__.py'],
        'foundry_crew/vendor/declarative_workflow.py': original_b['vendor/declarative_workflow.py'],
        'foundry_crew/vendor/declarative_expressions.py': original_b['vendor/declarative_expressions.py'],
        'pyproject.toml': ('[project]\nname = "foundry-crewai-review-candidate"\n'
                          'version = "0.0.0"\nrequires-python = ">=3.10,<3.14"\n'
                          'dependencies = ["crewai==1.15.30"]\n').encode(),
        'provenance.json': canonical(provenance),
    }
    manifest = {'schema': 'foundry-crewai-source-inventory/v1', 'files': refs(artifacts),
                'target': TARGET, 'runtime_admission': 'NOT_RUN', 'export_authorized': False}
    artifacts['manifest.json'] = canonical(manifest)
    return artifacts, provenance

SDK_ADMISSION = '"""Narrow installed-distribution metadata gate BEFORE a CrewAI import.\n\nMetadata is a claim, not authenticated source, full dependency resolution,\nimport-origin admission, OS sandbox, or proof of effect-free SDK initialization.\n"""\nfrom importlib.metadata import PackageNotFoundError, distribution\nimport re\nimport sys\n\nEXACT = {\'crewai\': \'1.15.30\', \'crewai-core\': \'1.15.30\', \'crewai-cli\': \'1.15.30\'}\nCHECKED = (*EXACT, \'pydantic\')\n\n\ndef normalized(name):\n    if type(name) is not str:\n        raise ValueError(\'SDK_METADATA_NAME_INVALID\')\n    return re.sub(r\'[-_.]+\', \'-\', name).lower()\n\n\ndef verify_records(records, python_version):\n    """Pure checks separated from stdlib metadata reads for narrow regression."""\n    if not ((3, 10) <= tuple(python_version[:2]) < (3, 14)):\n        raise ValueError(\'SDK_PYTHON_RANGE_UNSUPPORTED\')\n    if type(records) is not dict or set(records) != set(CHECKED):\n        raise ValueError(\'SDK_METADATA_INVENTORY_REQUIRED\')\n    for name in CHECKED:\n        row = records[name]\n        if type(row) is not dict or set(row) != {\'name\', \'version\', \'requires_python\'}:\n            raise ValueError(\'SDK_METADATA_RECORD_INVALID:\' + name)\n        if normalized(row[\'name\']) != name:\n            raise ValueError(\'SDK_METADATA_NAME_MISMATCH:\' + name)\n        if type(row[\'version\']) is not str:\n            raise ValueError(\'SDK_METADATA_VERSION_INVALID:\' + name)\n        if name in EXACT and row[\'version\'] != EXACT[name]:\n            raise ValueError(\'SDK_EXACT_VERSION_REQUIRED:\' + name)\n    # Official 1.15.30 project Python declaration, normalized for clause order.\n    declared = records[\'crewai\'][\'requires_python\']\n    if type(declared) is not str or set(declared.replace(\' \', \'\').split(\',\')) != {\'>=3.10\', \'<3.14\'}:\n        raise ValueError(\'SDK_PYTHON_METADATA_MISMATCH:crewai\')\n    # Stable x.y.z only in this narrow profile. Prerelease/local spellings are\n    # rejected, not silently interpreted as equivalent PEP440 releases.\n    value = records[\'pydantic\'][\'version\']\n    if not re.fullmatch(r\'(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\', value):\n        raise ValueError(\'SDK_STABLE_DEPENDENCY_VERSION_REQUIRED:pydantic\')\n    release = tuple(map(int, value.split(\'.\')))\n    if not ((2, 11, 9) <= release < (2, 13, 0)):\n        raise ValueError(\'SDK_DEPENDENCY_RANGE_REQUIRED:pydantic\')\n    return {\'status\': \'LIMITED_METADATA_CHECK_PASSED\',\n            \'checked_versions\': {name: records[name][\'version\'] for name in CHECKED},\n            \'SDK_import\': \'NOT_PERFORMED_BY_METADATA_GATE\',\n            \'full_dependency_closure\': \'NOT_CHECKED\',\n            \'source_origin_integrity\': \'NOT_VERIFIED\',\n            \'effect_free_import_or_sandbox\': \'NOT_VERIFIED\'}\n\n\ndef require_runtime_metadata():\n    records = {}\n    for name in CHECKED:\n        try:\n            dist = distribution(name)\n            metadata = dist.metadata\n            records[name] = {\'name\': metadata.get(\'Name\'), \'version\': dist.version,\n                             \'requires_python\': metadata.get(\'Requires-Python\')}\n        except PackageNotFoundError as exc:\n            raise ValueError(\'SDK_METADATA_MISSING:\' + name) from exc\n        except (OSError, TypeError, AttributeError) as exc:\n            raise ValueError(\'SDK_METADATA_UNAVAILABLE:\' + name) from exc\n    return verify_records(records, sys.version_info)\n'

ROOT_PREFLIGHT = '"""SDK-free pre-execution checks; never an execution permission or sandbox."""\n\n\ndef preflight(payload):\n    """Check public input before limited installed-distribution metadata reads.\n\n    Importing the package root only defines this function. Calling it imports\n    the existing kernel/vendor validators and the metadata helper, never Flow.\n    ValueError codes from those existing checks are preserved without masking.\n    Original/review pins require the separate captured-package admission API.\n    """\n    from .kernel import validate_payload\n    validate_payload(payload)\n    from .sdk_admission import require_runtime_metadata\n    metadata = require_runtime_metadata()\n    return {\n        \'status\': \'INPUT_AND_LIMITED_METADATA_CHECKED_NOT_RUNTIME_ADMITTED\',\n        \'input_contract\': \'exact dict with one input string, max1024; no coercion\',\n        \'input_checked\': True, \'metadata\': metadata,\n        \'SDK_import\': \'NOT_PERFORMED_BY_PREFLIGHT\',\n        \'source_review_identity\': \'NOT_CHECKED; use separate captured-package admission with external pin\',\n        \'full_dependency_closure\': \'NOT_CHECKED\',\n        \'runtime_allowed\': False, \'approval_granted\': False,\n        \'export_authorized\': False, \'promotion_allowed\': False,\n        \'SDK_runtime\': \'NOT_RUN\', \'sandbox\': \'NOT_VERIFIED\',\n    }\n'
