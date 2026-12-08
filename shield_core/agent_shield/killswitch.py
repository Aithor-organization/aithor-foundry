from __future__ import annotations

"""Runtime kill switch — PDF 5.9 / ASI10 (Rogue Agents).

Before this module the only "kill switch" in AgentShield was a *recommendation
string* inside the incident runbook (``incident.py``): the report told an
operator to halt the agent but shipped no mechanism to actually do it. The PDF
is explicit that the switch must exist per agent / tool / tenant / action type
and that credential revocation and network cut-off must be executable
**independently of the model call path**.

Design notes
------------
* Dependency-free. State lives in a :class:`~agent_shield.state.StateStore`, so
  the default is process-local but a Redis-backed store trips every worker.
* Tripping is a *counter increment*, never a delete. A reset is an explicit,
  audited operator action and it does clear the switch — the earlier claim that
  a concurrent reset "cannot un-trip a live incident" was false. What *is*
  guaranteed: a reset will not clear a trip whose containment sinks are still
  running (:attr:`_in_flight`), so a halt cannot be cancelled before credential
  revocation / egress cut-off have had their chance to run.
* ``on_trip`` sinks let an operator wire credential revocation / egress block
  without AgentShield importing a cloud SDK (the PDF's "independent of the model
  call" requirement is the caller's infrastructure, the trigger is ours).
"""

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .state import InMemoryStateStore, StateStore

# Scope names the PDF enumerates: "에이전트·도구·테넌트·행동 유형별로 즉시 중지".
GLOBAL = "global"
AGENT = "agent"
TOOL = "tool"
TENANT = "tenant"
ACTION = "action"

VALID_SCOPES = (GLOBAL, AGENT, TOOL, TENANT, ACTION)


class AgentHalted(PermissionError):
    """Raised when a kill switch covering the requested operation is tripped."""

    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass
class TripRecord:
    scope: str
    target: str
    reason: str
    at: float
    actor: str = ""
    containment_failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scope": self.scope,
            "target": self.target,
            "reason": self.reason,
            "at": self.at,
            "actor": self.actor,
            "containment_failures": list(self.containment_failures),
        }


@dataclass
class KillSwitch:
    """Per-scope emergency stop with pluggable containment sinks.

    ``store`` is shared with :class:`~agent_shield.runtime.RuntimeGuard` in the
    normal wiring so a trip is visible to every guard decision immediately.
    """

    store: StateStore = field(default_factory=InMemoryStateStore)
    on_trip: list[Callable[[TripRecord], None]] = field(default_factory=list)
    history: list[TripRecord] = field(default_factory=list)
    # Keys whose containment sinks have not finished yet; a reset must not
    # cancel these (see the module docstring).
    _in_flight: set[str] = field(default_factory=set, repr=False)

    # ── trip / reset ─────────────────────────────────────────────────────
    def trip(self, scope: str = GLOBAL, target: str = "*", *, reason: str = "", actor: str = "") -> TripRecord:
        """Halt everything matching ``scope``/``target``.

        Containment sinks run *after* the switch is durably set, and a faulty
        sink can never leave the switch un-tripped (the PDF's whole point is
        that stopping must not depend on a downstream system being healthy).
        """
        if scope not in VALID_SCOPES:
            raise ValueError(f"unknown kill-switch scope: {scope}")
        key = _key(scope, target)
        self.store.incr(key)
        record = TripRecord(scope=scope, target=target, reason=reason, at=time.time(), actor=actor)
        self.history.append(record)
        self._in_flight.add(key)
        try:
            self._run_sinks(record, scope, target, actor)
        finally:
            self._in_flight.discard(key)
        return record

    def _run_sinks(self, record: "TripRecord", scope: str, target: str, actor: str) -> None:
        for sink in self.on_trip:
            try:
                sink(record)
            except Exception as exc:  # noqa: BLE001 — a failing sink must not un-halt…
                # …but silence would hide "credentials were never actually
                # revoked". The switch stays tripped and the failure is
                # surfaced on the record and in the audit log.
                record.containment_failures.append(f"{type(exc).__name__}: {exc}")
                self.history.append(TripRecord(
                    scope=scope, target=target,
                    reason=f"containment_failed: {type(exc).__name__}: {exc}",
                    at=time.time(), actor=actor,
                ))

    def containment_failures(self) -> list[str]:
        """Every containment sink error seen so far — must be paged on."""
        return [r.reason for r in self.history if r.reason.startswith("containment_failed")]

    def reset(self, scope: str = GLOBAL, target: str = "*", *, actor: str = "") -> bool:
        """Clear one switch. Explicit and recorded — never implicit.

        Returns False without clearing when the trip's containment sinks are
        still running: cancelling a halt mid-containment would leave credentials
        live while reporting the incident closed.
        """
        key = _key(scope, target)
        if key in self._in_flight:
            self.history.append(TripRecord(
                scope=scope, target=target, reason="reset_refused_containment_in_flight",
                at=time.time(), actor=actor,
            ))
            return False
        self.store.reset(key)
        self.history.append(TripRecord(scope=scope, target=target, reason="reset", at=time.time(), actor=actor))
        return True

    def reset_all(self, *, actor: str = "") -> None:
        for record in list(self.history):
            if record.reason.startswith("reset"):
                continue
            if _key(record.scope, record.target) in self._in_flight:
                continue
            self.store.reset(_key(record.scope, record.target))
        self.history.append(TripRecord(scope=GLOBAL, target="*", reason="reset_all", at=time.time(), actor=actor))

    # ── query ────────────────────────────────────────────────────────────
    def tripped_reasons(
        self,
        *,
        agent: str | None = None,
        tool: str | None = None,
        tenant: str | None = None,
        action: str | None = None,
    ) -> list[str]:
        """Return every kill-switch reason that covers this operation."""
        reasons: list[str] = []
        if self.store.get_int(_key(GLOBAL, "*")) > 0:
            reasons.append("kill_switch:global")
        for scope, value in ((AGENT, agent), (TOOL, tool), (TENANT, tenant), (ACTION, action)):
            # A scope-wide trip (``trip("tool")`` → target "*") must halt every
            # target in that scope. Checking only the exact name made the
            # wildcard switch report success while stopping nothing.
            if self.store.get_int(_key(scope, "*")) > 0:
                reasons.append(f"kill_switch:{scope}:*")
            if value and self.store.get_int(_key(scope, value)) > 0:
                reasons.append(f"kill_switch:{scope}:{value}")
        return reasons

    def is_tripped(self, **kwargs: Any) -> bool:
        return bool(self.tripped_reasons(**kwargs))

    def assert_live(self, **kwargs: Any) -> None:
        """Raise :class:`AgentHalted` if any covering switch is tripped."""
        reasons = self.tripped_reasons(**kwargs)
        if reasons:
            raise AgentHalted(reasons)

    def coverage(self) -> dict[str, Any]:
        """Does this switch actually halt the fleet, or only this process?

        A kill switch over a process-local store is the most dangerous form of
        the distributed-state gap: the operator sees "halted" while the other
        workers keep executing. Measured with 2 workers: parent halted, child
        not. Check this at startup and fail deployment if it is not fleet-wide.
        """
        shared = bool(getattr(self.store, "shared", False))
        return {
            "store": type(self.store).__name__,
            "fleet_wide": shared,
            "scope": "all workers" if shared else "this process only",
            "warning": None if shared else (
                "kill switch covers ONLY this process — a tripped switch will not "
                "halt other workers. Inject a shared StateStore for fleet-wide halt."
            ),
        }

    def audit_log(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self.history]


def _key(scope: str, target: str) -> str:
    return f"kill:{scope}:{target}"


def credential_revoker(revoke: Callable[[Iterable[str]], None], credential_ids: Iterable[str]) -> Callable[[TripRecord], None]:
    """Build an ``on_trip`` sink that revokes credentials on any trip.

    PDF 5.9: "자격증명 폐기와 네트워크 차단을 모델 호출과 독립적으로 수행할 수
    있는가?" — the revocation call itself belongs to the operator's IAM, so it
    is injected; AgentShield owns only the trigger and the audit trail.
    """
    ids = list(credential_ids)

    def sink(_record: TripRecord) -> None:
        revoke(ids)

    return sink


def egress_blocker(block: Callable[[], None]) -> Callable[[TripRecord], None]:
    """Build an ``on_trip`` sink that cuts network egress (operator-supplied)."""

    def sink(_record: TripRecord) -> None:
        block()

    return sink
