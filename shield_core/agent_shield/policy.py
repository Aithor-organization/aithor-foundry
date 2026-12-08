from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .models import CompilerPolicy, FindingCategory, Severity


def _read_json_or_simple_yaml(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        import yaml  # type: ignore
        loaded = yaml.safe_load(text)
        return loaded or {}
    except Exception:
        return _read_minimal_yaml(text)


def _read_minimal_yaml(text: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    current_key: str | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith(" ") and ":" in line:
            key, value = line.split(":", 1)
            current_key = key.strip()
            value = value.strip()
            data[current_key] = _coerce_scalar(value) if value else []
        elif current_key and line.strip().startswith("-"):
            if not isinstance(data.get(current_key), list):
                data[current_key] = []
            data[current_key].append(_coerce_scalar(line.strip()[1:].strip()))
    return data


def _coerce_scalar(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    value = value.strip().strip('"\'')
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in {"null", "none", "~"}:
        return None
    return value


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def load_policy(path: str | None = None) -> CompilerPolicy:
    if not path:
        return CompilerPolicy()
    raw = _read_json_or_simple_yaml(Path(path))
    policy = CompilerPolicy()
    if "name" in raw:
        policy.name = str(raw["name"])
    if "max_allowed_severity" in raw:
        policy.max_allowed_severity = Severity(str(raw["max_allowed_severity"]).upper())
    if "fail_on_categories" in raw:
        policy.fail_on_categories = [FindingCategory(str(v)) for v in _as_list(raw["fail_on_categories"])]
    if "sensitive_paths" in raw:
        policy.sensitive_paths = _as_list(raw["sensitive_paths"])
    if "allowed_tool_permissions" in raw:
        policy.allowed_tool_permissions = _as_list(raw["allowed_tool_permissions"])
    if "approval_required_permissions" in raw:
        policy.approval_required_permissions = _as_list(raw["approval_required_permissions"])
    if "allowed_domains" in raw:
        policy.allowed_domains = _as_list(raw["allowed_domains"])
    if isinstance(raw.get("tool_arg_policies"), dict):
        policy.tool_arg_policies = raw["tool_arg_policies"]
    if "trusted_spiffe_domains" in raw:
        policy.trusted_spiffe_domains = _as_list(raw["trusted_spiffe_domains"])
    if "min_agent_trust_score" in raw:
        policy.min_agent_trust_score = float(raw["min_agent_trust_score"])
    if "multimodal_halt_threshold" in raw:
        policy.multimodal_halt_threshold = float(raw["multimodal_halt_threshold"])
    if "semantic_block_threshold" in raw:
        policy.semantic_block_threshold = float(raw["semantic_block_threshold"])
    if "rate_limit_max_calls" in raw:
        policy.rate_limit_max_calls = int(raw["rate_limit_max_calls"])
    if "rate_limit_window_seconds" in raw:
        policy.rate_limit_window_seconds = float(raw["rate_limit_window_seconds"])
    if "require_signed_approval" in raw:
        policy.require_signed_approval = _as_bool(raw["require_signed_approval"])
    if "require_memory_provenance" in raw:
        policy.require_memory_provenance = _as_bool(raw["require_memory_provenance"])
    if "trusted_memory_trust_levels" in raw:
        policy.trusted_memory_trust_levels = _as_list(raw["trusted_memory_trust_levels"])
    if "block_tainted_args" in raw:
        policy.block_tainted_args = _as_bool(raw["block_tainted_args"])
    if "block_sensitive_disclosure" in raw:
        policy.block_sensitive_disclosure = _as_bool(raw["block_sensitive_disclosure"])
    if "require_audit_log" in raw:
        policy.require_audit_log = _as_bool(raw["require_audit_log"])
    if "require_runtime_guard" in raw:
        policy.require_runtime_guard = _as_bool(raw["require_runtime_guard"])
    if "active_code_only" in raw:
        policy.active_code_only = _as_bool(raw["active_code_only"])
    if "test_paths" in raw:
        policy.test_paths = _as_list(raw["test_paths"])
    if "exclude_paths" in raw:
        policy.exclude_paths = _as_list(raw["exclude_paths"])
    if "allow_finding_ids" in raw:
        policy.allow_finding_ids = _as_list(raw["allow_finding_ids"])
    if "allow_path_patterns" in raw:
        policy.allow_path_patterns = _as_list(raw["allow_path_patterns"])
    # ── v0.3.0 PDF gap-closure knobs ─────────────────────────────────────
    if "tool_result_max_chars" in raw:
        policy.tool_result_max_chars = int(raw["tool_result_max_chars"])
    if "tainted_blocked_permissions" in raw:
        policy.tainted_blocked_permissions = _as_list(raw["tainted_blocked_permissions"])
    if "conservative_tool_hints" in raw:
        policy.conservative_tool_hints = _as_bool(raw["conservative_tool_hints"])
    if "require_declared_tool_hints" in raw:
        policy.require_declared_tool_hints = _as_bool(raw["require_declared_tool_hints"])
    if "require_idempotency_key" in raw:
        policy.require_idempotency_key = _as_bool(raw["require_idempotency_key"])
    if "approval_single_use" in raw:
        policy.approval_single_use = _as_bool(raw["approval_single_use"])
    if "require_signed_manifest" in raw:
        policy.require_signed_manifest = _as_bool(raw["require_signed_manifest"])
    # Observe-only has to be reachable from the config file: a shadow rollout is
    # an operator turning enforcement off for a window, and requiring a code
    # change to do it is what makes teams skip the shadow phase entirely.
    if "runtime_observe_only" in raw:
        policy.runtime_observe_only = _as_bool(raw["runtime_observe_only"])
    # Same reasoning for the dispatch re-check: switching it off is an incident
    # action, and an incident is the worst time to require a redeploy.
    if "runtime_reverify_before_dispatch" in raw:
        policy.runtime_reverify_before_dispatch = _as_bool(raw["runtime_reverify_before_dispatch"])
    # manifest_secret is deliberately NOT loadable from the policy file — a
    # verification key in a committed YAML defeats the point. Set it in code
    # from the environment/secret manager.
    return policy


def _apply_env_secrets(policy) -> None:
    """Load verification secrets from the environment, not the policy file.

    Without this the keyed-manifest feature was unreachable from the official
    ``scan`` path: the loader intentionally refuses to read a secret out of a
    committed YAML, and nothing else supplied one.
    """
    secret = os.environ.get("AGENTSHIELD_MANIFEST_SECRET")
    if secret:
        policy.manifest_secret = secret
    approval = os.environ.get("AGENTSHIELD_APPROVAL_SECRET")
    if approval:
        policy.approval_secret = approval
