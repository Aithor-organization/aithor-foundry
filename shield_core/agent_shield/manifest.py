from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import ASI, FindingCategory, SecurityFinding, Severity, SourceLocation
from .policy import _read_json_or_simple_yaml

_HMAC_PREFIX = "hmac-sha256:"

MANIFEST_NAMES = {
    "mcp-manifest.json",
    "mcp-manifest.yaml",
    "mcp-manifest.yml",
    "agentshield-mcp-manifest.json",
    "agentshield-mcp-manifest.yaml",
    "agentshield-mcp-manifest.yml",
}


@dataclass(frozen=True)
class ManifestCheck:
    path: str
    ok: bool
    signature_ok: bool = False
    checked_files: int = 0
    errors: list[str] = field(default_factory=list)


def find_mcp_manifests(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file() and path.name in MANIFEST_NAMES)


def verify_mcp_manifests(
    root: Path,
    *,
    secret: str | None = None,
    require_signed: bool = False,
) -> tuple[list[ManifestCheck], list[SecurityFinding]]:
    checks: list[ManifestCheck] = []
    findings: list[SecurityFinding] = []
    for manifest_path in find_mcp_manifests(root):
        rel = manifest_path.relative_to(root).as_posix()
        check, manifest_findings = verify_mcp_manifest(root, manifest_path, rel, secret=secret, require_signed=require_signed)
        checks.append(check)
        findings.extend(manifest_findings)
    return checks, findings


def _manifest_binding(manifest: dict[str, Any], entries: list[tuple[str, str]]) -> str:
    """Canonical bytes the signature covers: pinned files **and** the rest of
    the manifest (command, endpoint, tool scopes) minus the signature itself.

    Signing only ``files[]`` left every other execution-relevant field
    unauthenticated — an attacker could repoint the server command without
    touching a single pinned hash and the signature would still verify.
    """
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return manifest_signature_digest(entries) + "|" + json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)


def sign_manifest(entries: list[tuple[str, str]], secret: str, *, manifest: dict[str, Any] | None = None) -> str:
    """Produce a keyed manifest signature (ASI04 "서명").

    ``manifest_signature_digest`` is a plain SHA-256 over the pinned entries, so
    anyone who can edit the files can also regenerate it — it is a *checksum*,
    not a signature, and the previous verifier accepted it as proof of
    integrity. This HMAC variant requires the secret, so a tampering attacker
    cannot produce a matching value.
    """
    binding = _manifest_binding(manifest or {}, entries)
    digest = hmac.new(secret.encode("utf-8"), binding.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{_HMAC_PREFIX}{digest}"


def verify_mcp_manifest(
    root: Path,
    manifest_path: Path,
    rel: str | None = None,
    *,
    secret: str | None = None,
    require_signed: bool = False,
) -> tuple[ManifestCheck, list[SecurityFinding]]:
    rel = rel or manifest_path.relative_to(root).as_posix()
    findings: list[SecurityFinding] = []
    errors: list[str] = []
    try:
        manifest = _read_json_or_simple_yaml(manifest_path)
    except Exception as exc:
        evidence = f"manifest_parse_error:{type(exc).__name__}"
        return ManifestCheck(rel, False, errors=[evidence]), [_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest parse error", "MCP manifest could not be parsed, so server/tool integrity cannot be verified.", rel, 1, evidence, "Fix manifest syntax and re-run verification.")]

    files = _manifest_files(manifest)
    if not files:
        findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.MEDIUM, "MCP manifest has no file hashes", "MCP manifests should pin server/tool files with sha256 hashes.", rel, 1, "missing files[]", "Add files entries with path and sha256."))
        errors.append("missing_files")

    canonical_entries: list[tuple[str, str]] = []
    for entry in files:
        path_value = str(entry.get("path") or "")
        expected = str(entry.get("sha256") or "").lower()
        if not path_value or not expected:
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.MEDIUM, "MCP manifest file entry missing hash", "Each manifest file entry needs path and sha256.", rel, 1, json.dumps(entry, ensure_ascii=False), "Add path and sha256 for every file entry."))
            errors.append("entry_missing_hash")
            continue
        file_path = (root / path_value).resolve()
        if not _inside_root(root.resolve(), file_path):
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest path escapes project", "Manifest file entry points outside the project root.", rel, 1, path_value, "Restrict manifest paths to repository-relative files."))
            errors.append("path_escape")
            continue
        if not file_path.exists() or not file_path.is_file():
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest file missing", "Manifest pins a file that does not exist.", rel, 1, path_value, "Update or remove stale manifest file entry."))
            errors.append("file_missing")
            continue
        actual = _sha256_file(file_path)
        canonical_entries.append((path_value.replace("\\", "/"), actual))
        if actual != expected:
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest hash mismatch", "Pinned MCP server/tool file hash does not match current content.", rel, 1, f"{path_value} expected={expected} actual={actual}", "Review the file diff and update manifest only after trusted approval."))
            errors.append("hash_mismatch")

    signature = str(manifest.get("signature") or "")
    signature_ok = False
    if not signature:
        findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.MEDIUM, "MCP manifest missing signature", "A file-hash manifest without an aggregate signature can be modified together with the files.", rel, 1, "missing signature", "Add signature: hmac-sha256:<digest> (keyed) — see sign_manifest()."))
        errors.append("missing_signature")
    elif signature.lower().startswith(_HMAC_PREFIX):
        # Keyed signature: an attacker who edits the files cannot regenerate it
        # without the secret. This is the only variant that actually delivers
        # ASI04 "서명".
        if not secret:
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.MEDIUM, "MCP manifest signature not verifiable", "Manifest carries a keyed signature but no verification secret was supplied, so integrity is unverified.", rel, 1, "hmac signature without secret", "Pass policy.manifest_secret (or verify_mcp_manifest(secret=...)) in CI."))
            errors.append("signature_unverifiable")
        else:
            expected_sig = sign_manifest(canonical_entries, secret, manifest=manifest)
            signature_ok = hmac.compare_digest(signature.lower(), expected_sig)
            if not signature_ok:
                findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest signature mismatch", "Keyed manifest signature does not match pinned file entries.", rel, 1, f"expected={expected_sig[:24]}… actual={signature[:24]}…", "Regenerate the signature after reviewing all pinned file changes."))
                errors.append("signature_mismatch")
    else:
        expected_sig = "sha256:" + manifest_signature_digest(canonical_entries)
        matches = signature.lower() == expected_sig
        # signature_ok stays False for a keyless digest even when it matches:
        # the field is consumed as a security gate, and a value anyone can
        # recompute is not evidence of authorship.
        signature_ok = False
        if not matches:
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "MCP manifest signature mismatch", "Aggregate manifest signature does not match pinned file entries.", rel, 1, f"expected={expected_sig} actual={signature}", "Regenerate the signature after reviewing all pinned file changes."))
            errors.append("signature_mismatch")
        else:
            # A keyless digest is reproducible by anyone who can edit the files,
            # so a matching "signature" proves nothing about authorship. The
            # previous implementation reported this as verified integrity —
            # that claim did not hold.
            findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.MEDIUM, "MCP manifest signature is keyless", "sha256: aggregate digests are recomputable by anyone who edits the pinned files, so they provide no tamper resistance — only a keyed (HMAC) or asymmetric signature does.", rel, 1, "sha256: keyless digest", "Migrate to hmac-sha256: via sign_manifest(entries, secret) and set policy.manifest_secret."))
            if require_signed:
                errors.append("signature_keyless")
                signature_ok = False

    return ManifestCheck(rel, not errors, signature_ok=signature_ok, checked_files=len(canonical_entries), errors=errors), findings


def manifest_signature_digest(entries: list[tuple[str, str]]) -> str:
    canonical = "\n".join(f"{path}:{digest}" for path, digest in sorted(entries))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _manifest_files(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    raw = manifest.get("files") or manifest.get("server_files") or manifest.get("tool_files") or []
    return raw if isinstance(raw, list) else []


def _inside_root(root: Path, path: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finding(category: FindingCategory, severity: Severity, title: str, description: str, rel: str, line: int, evidence: str, remediation: str) -> SecurityFinding:
    digest = hashlib.sha256(f"{category.value}:{rel}:{line}:{evidence}".encode()).hexdigest()[:10]
    return SecurityFinding(
        id=f"AS-{digest.upper()}",
        category=category,
        severity=severity,
        title=title,
        description=description,
        location=SourceLocation(path=rel, line=line),
        evidence=evidence[:240],
        owasp_asi=ASI.SUPPLY_CHAIN.value,
        cwe="CWE-494",
        remediation=remediation,
        confidence=0.86,
        context="active",
    )
