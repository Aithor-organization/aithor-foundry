"""Installed-SDK check targets: which admitted source profile runs on which reviewed lock, CPython series and child adapter.

Each lock pins every wheel of one SDK's resolved dependency set by the sha256 PyPI publishes (wheels only, Linux x86_64).
`env` holds the SDK's own documented switches the check sets in the child so that the SDK does not start telemetry,
tracing or update checks; they are recorded in every receipt. `scratch_writes` names the one target whose SDK writes
files during import and run (CrewAI: credential key, storage and lock files): only writes by SDK code inside the
check's own private HOME/TMPDIR are tolerated and reported, never writes elsewhere or by package code. `loop_wakeup` marks
the SDKs that run the tool from an asyncio event loop woken by a worker thread over a local socket pair (PydanticAI's
run_sync, CrewAI's kickoff); where the host refuses data on such a pair (agent/OS sandboxes) asyncio drops the wakeup and
the run would hang, so the check refuses before it starts. A profile that is not listed here (raw Python, facilities,
closed-JSON B) has no installed-SDK check.
"""
from pathlib import Path
from . import profile, tool_profile, openai_tool_profile, crewai_flow_profile
from .dependencies import Blocked

HERE = Path(__file__).absolute().parent
TARGETS = {
    'langgraph': {'profile': profile.PROFILE, 'lock': 'sdk_linux_cp314.lock', 'python': '3.14', 'pin': ('langgraph', profile.VERSION),
                  'files': ('graph.py',), 'env': {}, 'scratch_writes': False, 'loop_wakeup': False},
    'openai-agents': {'profile': openai_tool_profile.PROFILE, 'lock': 'sdk_openai_agents_cp314.lock', 'python': '3.14',
                      'pin': ('openai-agents', openai_tool_profile.VERSION), 'files': ('tool.py',),
                      'env': {'OPENAI_AGENTS_DISABLE_TRACING': '1'}, 'scratch_writes': False, 'loop_wakeup': False},
    'pydantic-ai': {'profile': tool_profile.TARGETS['pydantic-ai']['profile'], 'lock': 'sdk_pydantic_ai_cp314.lock', 'python': '3.14',
                    'pin': ('pydantic-ai-slim', tool_profile.TARGETS['pydantic-ai']['version']), 'files': ('tool.py',), 'env': {}, 'scratch_writes': False, 'loop_wakeup': True},
    'google-adk': {'profile': tool_profile.TARGETS['google-adk']['profile'], 'lock': 'sdk_google_adk_cp314.lock', 'python': '3.14',
                   'pin': ('google-adk', tool_profile.TARGETS['google-adk']['version']), 'files': ('tool.py',), 'env': {}, 'scratch_writes': False, 'loop_wakeup': False},
    'crewai': {'profile': crewai_flow_profile.PROFILE, 'lock': 'sdk_crewai_cp313.lock', 'python': '3.13', 'pin': ('crewai', crewai_flow_profile.VERSION),
               'files': ('flow.py', 'sdk_admission.py'),
               'env': {'CREWAI_DISABLE_TELEMETRY': 'true', 'CREWAI_DISABLE_TRACKING': 'true', 'OTEL_SDK_DISABLED': 'true',
                       'CREWAI_DISABLE_VERSION_CHECK': 'true', 'CREWAI_TRACING_ENABLED': 'false'}, 'scratch_writes': True, 'loop_wakeup': True},
}


def get(target):
    if target not in TARGETS: raise Blocked('SDK_TARGET_UNKNOWN: ' + str(target) + ' (known: ' + ', '.join(TARGETS) + ')')
    return TARGETS[target]


def for_profile(name):
    """The target that checks this admitted profile, or None when the profile has no installed-SDK check."""
    return next((target for target, spec in TARGETS.items() if spec['profile'] == name), None)


def lock_path(target):
    return HERE / get(target)['lock']
