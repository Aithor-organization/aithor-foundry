"""Run validate_captured_preflight with in-process effect denial.

captured_preflight.py is byte-pinned in docs/review-delivery/SOURCE_PROVENANCE.json,
so the guard wraps it here instead of editing it. The whole call is guarded: the
captured package's import and preflight(), and the trusted-host callbacks
(admission, metadata lookup), which must likewise not write, spawn or connect.
This module is a review candidate and is not itself in SOURCE_PROVENANCE.json.
"""
from .. import runtime_guard
from .captured_preflight import validate_captured_preflight


def validate_captured_preflight_guarded(*args, **kwargs):
    with runtime_guard.deny_effects():
        result = validate_captured_preflight(*args, **kwargs)
    return dict(result, runtime_effect_guard=runtime_guard.scope_summary(),
                runtime_effect_attempts=0)
