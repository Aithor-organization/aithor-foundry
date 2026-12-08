from __future__ import annotations

from datetime import datetime, timezone

from .analyzers import analyze_project
from .graph import build_threat_graph
from .knowledge import load_skill_knowledge
from .models import CompilerPolicy, ShieldReport
from .policy import _apply_env_secrets, load_policy


class AgentShieldCompiler:
    """L1-L6 security compiler orchestration."""

    def __init__(self, policy: CompilerPolicy | None = None, skills_dir: str | None = None):
        self.policy = policy or CompilerPolicy()
        self.skills_dir = skills_dir

    @classmethod
    def from_policy_file(cls, policy_file: str | None = None, skills_dir: str | None = None) -> "AgentShieldCompiler":
        policy = load_policy(policy_file)
        # Verification secrets never live in the committed policy file, so the
        # CLI/library path picks them up from the environment instead. Without
        # this the keyed-manifest check is unreachable from `scan`.
        _apply_env_secrets(policy)
        return cls(policy=policy, skills_dir=skills_dir)

    def compile(self, target: str) -> ShieldReport:
        graph = build_threat_graph(target)
        findings = analyze_project(target, self.policy)
        skill_knowledge = load_skill_knowledge(self.skills_dir)
        return ShieldReport(
            target=target,
            policy=self.policy,
            graph=graph,
            findings=findings,
            skill_knowledge=skill_knowledge,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )
