"""Additive source-review API; no received source, SDK or engine is imported.

External pins and trusted validation/Studio callbacks belong to the host.
This API checks byte agreement, not reviewer identity or execution permission.
"""
from . import crewai_adapter, package_consumer, return_adapter, review_delivery
from .studio_source_review import DELIVERY_PROFILE, inspect_reviewed_delivery


def generate_review_delivery(studio_b6, original_b7, oracle, *,
                             reviewed_manifest_sha256, validate_closed):
    """Existing B6/B7 -> review-only CrewAI source -> exact18 delivery bytes.

validate_closed is the trusted host's existing closed-profile validator, never
code from the received package. The manifest digest must come from independent
review. It is not calculated from this function's output as a source of trust.
No generated code, preflight, metadata, kernel or SDK is executed here.
    """
    generated, _ = crewai_adapter.build(
        studio_b6, original_b7, 1024, admit_original=return_adapter.propose,
        validate_closed=validate_closed)
    raw = review_delivery.build_delivery(
        generated, original_b7, oracle,
        trusted_manifest_sha256=reviewed_manifest_sha256,
        admit_captured=package_consumer.admit_captured)
    return raw


def consume_review_delivery(raw, *, reviewed_delivery_sha256,
                             reviewed_manifest_sha256):
    """Re-admit exact byte maps using the included existing source consumer."""
    return review_delivery.consume_delivery(
        raw, trusted_delivery_sha256=reviewed_delivery_sha256,
        trusted_manifest_sha256=reviewed_manifest_sha256,
        admit_captured=package_consumer.admit_captured)


def inspect_delivery_for_studio(raw, studio_b6, *, profile,
                                reviewed_delivery_sha256,
                                reviewed_manifest_sha256,
                                reviewed_studio_manifest_sha256,
                                inspect_studio_package):
    """Explicit B6 source reuse; a real Studio host supplies its own inspector.

No destination lookup, project creation, draft storage or guard execution.
The generated CrewAI package is never represented as a Studio B6 package.
    """
    return inspect_reviewed_delivery(
        raw, studio_b6, profile=profile,
        reviewed_delivery_sha256=reviewed_delivery_sha256,
        reviewed_source_manifest_sha256=reviewed_manifest_sha256,
        reviewed_studio_manifest_sha256=reviewed_studio_manifest_sha256,
        consume_review_delivery=review_delivery.consume_delivery,
        admit_source_package=package_consumer.admit_captured,
        inspect_studio_package=inspect_studio_package)
