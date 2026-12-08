# Linux workspace reopening after owner termination

The platform Engine uses a persistent `platform-owner.lock` inode with an exclusive
kernel `flock` and a `foundry-linux-workspace-owner/1` lease. Normal close verifies
and removes only its own owner record; the lock file stays in place. Do not delete,
replace, or copy the lock/owner files while using a workspace. This is a trusted
local operator workspace, not a security boundary against another same-user writer
or an assurance of network-filesystem, VM-clone or power-loss durability.

After an abnormal owner exit, normal opening of **the same workspace** may proceed
only when the kernel lock can be acquired, the recorded kernel principal/boot and
PID namespace scope matches, and pidfd reports that the owner exited or no such PID
exists. A live or reused PID, foreign boot/namespace, denied/unsupported query,
malformed record or changed lock blocks opening. Raw host/namespace identity is not
stored; the scope is a digest. The global process_alive adapter and non-Linux lease
path are unchanged. Windows execution was not validated by the Linux tests.

Before replacing a confirmed-dead scoped lease, exact old owner bytes and their hash
and death evidence are written under `platform-owner-history/`. Owner replacement
is atomic while the kernel lock is held. An incomplete temporary/history file is
preserved on error. Historical records are not proof that interrupted work had no
effect. Files are synced, but power-failure recovery has not been tested.
Initial owner publication is exclusive, so a legacy writer appearing during startup
is not overwritten. Linux `renameat2(RENAME_NOREPLACE)` publishes a single-link
owner atomically; missing libc/kernel/filesystem support fails without a fallback.
A crash before publication leaves only a temporary file; a crash after publication
leaves one owner link that remains subject to the same death/scope checks.

For stores left by the earlier hard-link publisher, the owner reader accepts only
a canonical versioned owner with exactly two links: `platform-owner.json` and one
same-inode `platform-owner-<32 lowercase hex>.tmp` sibling. Reads are bounded and
check inode/metadata stability. Other links remain blocked. Inspection is read-only;
reopening still requires flock, matching scope and confirmed owner death. Replacement
archives exact old owner bytes and leaves the old temporary alias intact. This
exception applies only to lease reading, not general product/source file reading.

If publication succeeds but startup fails before returning from lease acquisition,
while holding the lock the initializer compares its candidate inode and exact bytes.
Only its own matching record is renamed to `platform-owner-aborted-<instance>.json`,
without overwriting any file. This preserves evidence and removes the active orphan
path; the original initialization error is still raised. No ledger or SDK operation
has started at that point. A different writer's record is never intentionally
retired. A changed owner is preserved. Retirement failures are attached as exception
notes; if an active lease remains, normal ownership checks still block unsafe takeover. A second directory-sync failure
after a successful retirement is also reported: current path effects are observable,
but crash/power-loss durability is not guaranteed. There is no hostile same-user
race, network-filesystem or power-loss guarantee.

Opening does not run SDK code or repeat actions. Existing interrupted job phases
become UNKNOWN_RECOVERY_REQUIRED with an origin record through the existing Engine
startup logic. Existing STARTED/ERROR SDK rows remain unconfirmed, even when an
output file exists. Approvals are not inherited. Inspect the records first; use the
existing candidate recovery action only when appropriate. Candidate recovery
quarantines candidate/staging and records its moves; it does not cancel/retry SDK
work, resolve an unknown attempt, or retire an exported package. The UI does not
provide automatic resolution of unknown SDK effects. This is a no-automatic-retry
contract: the existing manual SDK check API is not blocked solely by a previous
unconfirmed attempt. Do not manually retry unknown effects without reconciliation.
The new module is included in the producer revision. Old jobs keep their original
plan/revision pins; reopening does not rebind them to changed code. Listing and
candidate quarantine remain distinct from approving/applying a new change.

## Old or otherwise unprovable ownership

PID-only legacy stale leases have no host/boot/PID-namespace binding. They are never
automatically upgraded or reclaimed. A legacy store that was normally closed has
no stale owner record and can acquire the new lease on normal opening. Foreign or
legacy stale stores can be inspected without acquiring/deleting a lease:

```
python -B -m platform_candidate_v014.workspace_lease /absolute/workspace
```

This bounded inspector reads a stable SQLite file into an in-memory database and
returns stored job states, SDK events and evidence hashes. It refuses journal/WAL
sidecars, oversized/unreadable/linked files (except the exact owner pair above) and invalid databases. It does not create
SQLite sidecars, migrate, recover or authenticate records. It is a snapshot, not a
live status display or an atomic snapshot against a hostile writer. No Engine or
product method may be substituted to bypass an ownership failure.

There is no automatic same-store recovery for legacy/foreign/unknown leases. Keep
them intact. New store admission requires fresh review and does not authorize
repeating an operation whose earlier effects remain UNKNOWN. Existing user stores
were not migrated or repaired by this change.

## Regression commands and scope

`python -B -m unittest platform_candidate_v014.tests_workspace_lease -v` exercises
normal close, live owners, real termination of test-owned child processes, staged
candidate recovery, preserved unconfirmed SDK records, PID reuse/live PID refusal,
injected permission/unsupported queries, scope mismatch, legacy read-only inspection,
lock links, and initialization failure. Test child gates delay real Engine calls;
they do not execute the installed SDK or models. No display is needed.

`python -B -m platform_candidate_v014.tests` retains the existing headless general
regressions. Actual SDK termination/orphan behavior, physical host restart, Windows
runtime and power/network-filesystem failures are separate unverified boundaries.

`python -B -m unittest platform_candidate_v014.tests_workspace_lease_publication -v`
adds old two-link crash inspection/reopen, real child termination immediately after
new atomic publication, post-publication sync failure, moved-then-error injection,
retirement failure, live/foreign/unknown link refusals, competing owner preservation,
and unavailable publication support. Filesystem errors are injected, not physical
power failures. These tests execute no SDK, model or UI. SQLite test readers use
explicit connection closing; warning capture plus collection checks ResourceWarning.
