# Linux process identity support contract

`foundry/identity.py` `process_identity()` returns the identity of the **existing** process principal.
Windows keeps the `windows-existing-process-token/1` adapter unchanged (TokenUser SID → SHA-256).
Linux uses `linux-kernel-process-credentials/1`. Other platforms remain unavailable.

## What the Linux adapter reads

| Source | Use |
|---|---|
| `os.getresuid()` and `/proc/self/status` `Uid:` (real/effective/saved/fs) | All four must be equal and agree across both sources |
| `/proc/self` link | Must name the current PID (procfs belongs to this PID namespace) |
| `/proc/self/ns/user` inode and link | User namespace scope; inode and link text must agree |
| `/proc/self/uid_map` | Namespace mapping; the uid must lie inside a mapped range |
| `/etc/machine-id` | Host scope (SHA-256 only) |
| `/proc/sys/kernel/random/boot_id` | Kernel boot scope (SHA-256 only) |

All sources are read twice; any difference between the reads blocks. The fingerprint is
SHA-256 over the canonical record of uid, namespace inode, uid_map and the two host hashes.
Raw uid, machine-id and boot_id are never returned, logged or persisted. No credential,
key, login, user namespace or privilege change is created. Environment usernames, PIDs
and constants are never used as identity.

## Fail-closed conditions

`Blocked('Linux process identity unavailable: <CODE>')` with `CREDENTIALS_AMBIGUOUS`
(setuid/transition or source mismatch), `MALFORMED_KERNEL_RECORD`, `PROCFS_UNTRUSTED`,
`USER_NAMESPACE_INCONSISTENT`, `UID_UNMAPPED`, `HOST_ID_INVALID`, `BOOT_ID_INVALID`,
`CHANGED_DURING_QUERY`, `SOURCE_OVERSIZED` or `QUERY_FAILED:<error>`. There is no fallback.

## What it does not claim

`authenticated_process_principal=True` means the kernel credentials established by the
existing login path were read. It is not human presence (`human_presence_verified=False`)
and not a new authentication. A process running as the same uid in the same namespace
and boot is the same principal. Reuse of the same uid does not distinguish account
generations; this is not a persistent account identity equivalent to a Windows SID.

## Scope consequences

- Under a trusted kernel, separate boots with different `boot_id` values produce different
  fingerprints, even with a cloned `machine-id`. This does not guarantee unique host identity:
  cloning a running VM state, forged mounts and host attestation are outside this contract.
- Platform Engine approvals are session-only already; restart or reboot requires fresh review.
- Persistent owner bindings (`foundry/product.py` `owner_binding`) **mismatch after reboot when `boot_id` changes**, or when the
  namespace/host binding differs, and then block. Foundry never deletes or automatically rebinds that state. Continuing requires a
  fresh review and an explicit new store admission (a new store) by the operator. New store
  admission does not authorize rerunning the same operation whose prior effects are `UNKNOWN`:
  reconcile the existing effects and continue to honor all original restrictions first.
- `process_alive()` is unchanged: on Linux liveness is unknown and treated as live. Its legacy
  callers do not support crash reclamation. The platform Engine now has a separate versioned
  kernel-lock/pidfd lease; see `platform_candidate_v014/docs/LINUX_WORKSPACE_RECOVERY.md`.
  That protocol does not migrate or reclaim old PID-only or foreign-scope leases. A legacy/foreign/unknown `platform-owner.json` lease or a `RUNNING` attempt keeps
  the store blocked, and its effects stay **unknown** — removing the lease or row does not make
  a rerun safe. Preserve that state as `UNKNOWN` effect evidence; any recovery needs an explicit
  operator judgement of what the interrupted work may already have done, followed by fresh review.
