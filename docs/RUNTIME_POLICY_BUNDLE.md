# Runtime policy bundle (`foundry-runtime-policy/v1`)

Every A export carries two extra files. Foundry produces them and binds them into the package; it does not enforce
the policy, sign it or hold any key. Code: `platform_candidate_v014/runtime_policy.py`. Tests: `platform_candidate_v014/tests_runtime_policy.py`.

| File | Written by | Content |
|---|---|---|
| `runtime-policy.json` | Foundry | Envelope `{policy, sha256}` |
| `signing-request.json` | Foundry | `policy_sha256` = the envelope `sha256`, the subject trees, the approved plan hash and the evidence hashes |
| `runtime-policy.sig.json` | Organization signer, outside Foundry | Detached signature over `policy_sha256`. Kept **outside** the package tree, because the package file set and manifest are closed |

`sha256` is SHA-256 of the policy in the Studio B canonical form (sorted compact UTF-8 JSON, no trailing newline). The file bytes themselves use the product canonical form like every other package JSON.
The manifest pins both files, so a changed byte fails `consumer.consume` with `TREE_PIN_MISMATCH`.

## What the policy states

Only values Foundry can justify from the static review:

- `default: deny`; `tools` is the single admitted `transform` tool for the PydanticAI, Google ADK and OpenAI Agents profiles
  and empty for LangGraph, facilities, CrewAI Flow and raw-function profiles.
- `entrypoint.input_schema` and every `args_schema` are built from the profile's own declared argument envelope;
  every object schema has `additionalProperties: false` and requires all declared keys; strings carry the reviewed `maxLength`.
- Budgets per invocation: `llm_calls: 0`, `subprocess_spawns: 0`, `tool_calls` = number of tools (the admitted grammars hold no
  model call, subprocess or network effect). `network.egress: none`. `isolation.min_level: L2`, read-only filesystem.
- `studio_defined`: `wall_seconds`, `cost_usd`, `max_stop_seconds`, `same_call_repeat_limit` — Foundry has no basis for them.
- `approval` names the reviewed plan hash with `approval_transferred: false`; nothing in the package grants approval.
- `expires_at` = `issued_at` + 30 days. Expiry is checked by Studio; the static consumer reports `expiry_checked: false`.
- `enforcement: NOT_ENFORCED_BY_FOUNDRY`, `signature.status: PENDING_ORG_SIGNATURE`, a non-empty `unverified` list.
  When AgentShield did not review the candidate, `unverified` also names `shield_static_review`;
  `evidence.security_review` is the candidate review status (`REVIEWED` or `NOT_RUN`, see `docs/SECURITY_REVIEW.md`).
- `entrypoint.input_rules` appears only when the plan turned on the invisible-character rule. The guard in the candidate
  source enforces it; the field lists the refused code-point ranges so Studio can refuse the same inputs at the call boundary.

## What the consumer checks

`consumer._admit` re-derives the policy from the package's own `original/` bytes and the caller's pins, after every earlier
check, so existing refusal codes are unchanged. Refusals carry the `RUNTIME_POLICY_` prefix: `DIGEST_MISMATCH`,
`SHAPE_UNSUPPORTED`, `DEFAULT_NOT_DENY`, `SCHEMA_NOT_STRICT`, `UNVERIFIED_EMPTY`, `STATUS_INFLATED`, `AUTHORITY_INFLATION`,
`LIFETIME_INVALID`, `NOT_DERIVED_FROM_REVIEW`, `SIGNING_REQUEST_MISMATCH`. The handoff's `runtime_policy` block must name the same digest.

## Studio obligations

Studio accepts these before it runs an exported package. The security review cites them as `studio:<n>`
(`platform_candidate_v014/security_review.py` `STUDIO_OBLIGATIONS` holds the same list).

1. refuse to run on an envelope digest mismatch, expiry, revocation, or a missing, invalid or untrusted signature
2. default deny: refuse to register or call any tool not listed in tools
3. check every call argument against its args_schema and the approved scope
4. stop when a budget or loop limit is exceeded
5. refuse to run in an environment below isolation.min_level
6. record every refusal with a structured code
7. stop within the Studio-defined max_stop_seconds and switch to kill_switch.fallback_mode
8. only narrow the policy; widening it requires a new Foundry review

## Not covered

B exports (the Studio B envelope has a fixed file set and its profile has no tools), signature handling, expiry and every
runtime obligation — those belong to the organization signer and to Studio.
