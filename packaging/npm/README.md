# AITHOR Foundry

Inspect Python agent source before running it. Review the proposed change, approve the exact plan in a terminal and export a separate guarded copy. Static review uses the bundled AgentShield analyzer. The optional Docker check runs agent code and requires separate confirmation.

You need Node.js 22+ and CPython 3.12+ on PATH. Set FOUNDRY_PYTHON to the absolute path to a trusted interpreter if needed. Tk is optional for the desktop. The package installs no dependencies, runs no installation hooks and includes no native app or Python runtime.

From the folder containing the verified archive, run the following commands.

~~~sh
npm install -g --ignore-scripts ./aithor-foundry-0.1.0-rc.3.tgz
aithor-foundry doctor --json
aithor-foundry self-test
aithor-foundry inspect ./my-agent --json
aithor-foundry deliver ./my-agent --out ./guarded
aithor-foundry jobs
~~~

After delivery replace JOB_ID with the ID printed at export. Retain the receipt separately and send it through a trusted channel. A valid receipt checks content and does not grant runtime permission.

~~~sh
aithor-foundry receipt JOB_ID > receipt.json
aithor-foundry verify ./guarded --pins ./receipt.json
~~~

Run 'aithor-foundry app' for the optional Tk interface. 'doctor' checks package files and runtime imports, without opening a display. 'self-test' reviews a bundled sample in a disposable workspace. It neither approves nor runs an agent.

Before updating, close Foundry and copy the whole workspace (default ~/FoundryDeliveryCandidate) to a separate location. The first writable open upgrades history tables. Keep the previous archive and backup together. Roll back using that archive and its backup, preserving any new work separately. Uninstall with 'npm uninstall -g aithor-foundry'. The workspace is outside npm and is retained.

Only use a trusted installation and workspace. Local file hashes detect inconsistencies, not a replacement of both the files and manifest. Review findings and residual risks before using any output. No online model or release approval is provided.

To check the optional desktop, run 'aithor-foundry app --check'. For a cold backup, run 'aithor-foundry backup --out ./saved' and retain the returned SHA-256 outside that directory. Restore into an unused folder with 'aithor-foundry restore ./saved --sha256 SAVED_DIGEST --out ./restored'. External exports and model effects are outside the workspace.

In rc.3, `deliver --preview-container` asks before executing a candidate offline in Docker. Image and dependency downloads need the network. `repair` and `optimize` propose separate input drafts. Use `--help` for the supported patterns. For an exported copy, `preflight JOB --require-evidence` checks the local Docker record, current SDK and environment, signed policy and key revocations. Missing evidence stops the check. It never deploys the copy.
