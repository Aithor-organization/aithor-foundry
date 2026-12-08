# Security policy

Foundry is a security-relevant tool: a flaw that lets an input outside an
admitted profile be accepted, lets an approval be reused or forged, or lets a
candidate change go unnoticed at recheck is a vulnerability.

## Reporting

Report vulnerabilities privately through GitHub: **Security → Report a
vulnerability** on this repository. Do not open a public issue for them.

Include the Foundry commit, your OS and Python version, the input folder (or a
minimal reproduction) and what was accepted or bypassed.

## Scope

In scope: profile admission, approval binding, candidate and recheck integrity,
export manifests and the captured-byte consumer.

Out of scope: behavior of the agents you inspect, the third-party SDKs they
use, and risks the static checks (bundled AgentShield and Foundry's source
check, `docs/SECURITY_REVIEW.md`) cannot see.

## Supported versions

Only the latest commit on `main` is supported during the alpha.
