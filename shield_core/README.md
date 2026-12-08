# AgentShield static compiler (bundled)

Part of AgentShield (AITHOR), Apache-2.0 (`LICENSE`, `NOTICE`): only the modules
its static compiler imports. Foundry runs it on every admitted source and candidate, in a separate process with a time limit.

- The modules are unchanged copies. `agent_shield/__init__.py` is Foundry's own one-line file; the upstream one imports the whole product.
- `lock.json` pins every file by SHA-256 and names the upstream commit. A changed, added or missing file stops the check, and
  an installed check that does not finish blocks the approval (`docs/SECURITY_REVIEW.md`).
- Refresh with `python3 packaging/bundle_shield.py <AgentShield checkout> --version <version>` and review the diff.
- Foundry's own stricter check of the same files is `foundry/source_check.py`; it is not part of AgentShield.
- An operator's own `cores.lock.json` with a `shield` entry replaces this copy in source runs. The packaged app always uses this copy.
