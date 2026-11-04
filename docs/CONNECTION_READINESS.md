# Developing usable multi-chat connections

Apply the shared [connection readiness contract](https://github.com/votecoffee/CodexMCPBroker/blob/main/docs/server-development/connection-readiness.md).
Package installation, fresh protocol use, concurrent availability, host activation
and native CAD acceptance are separate evidence layers. Keep actual process
identities, settings backups, measurements and personal reports outside Git.

## Completed stdio payloads

The app-owned stdio provider drops delivered raw lines, typed messages, encoded
replies and outgoing sender contexts before waiting for more work. Input uses
direct `readline()` so an async iterator cannot retain its previously yielded
line. Parse errors, final unterminated frames and EOF keep their existing behavior.
Incoming context propagation remains available to SDK handlers.

The pinned SDK remains the single FD 0/1 claim and restoration authority; the
app uses its existing private wire duplicates, diversion and non-owning text
wrappers. SDK files and global site-packages are not patched. In-process/HTTP
behavior, lazy native admission and the custom owner shutdown fence are unchanged.

## Connection and native budgets

Multiple open chats are ordinary demand. The native standalone design budgets
**24 steady metadata connections and a full 24-connection reconnect overlap**.
All 48 connections use the same `metadata-frontdoors-v2` OS-lock pool, including
owners running release 26.1024.101538. Slots 0–15 retain their **128 MiB** job
commit limit; slots 16–47 use **96 MiB**. The complete metadata-only reservation
is **5 GiB** (16 × 128 + 32 × 96 MiB). The first 24 slots reserve 2.75 GiB.
This reduces the reservation per added slot, not the SDK's measured private commit.
Measure actual normal and transition totals, peaks and host available commit,
not only working set. These are Windows job limits, not estimates of system RSS.
See [Microsoft's job-memory contract](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information).

Native work still requires the original shared **one-owner native lease**. Idle
metadata/guidance never takes it. Native admission removes the metadata memory
limit before calling the backend, retaining the original CAD memory policy and
four-process job bound. This release adds no native memory ceiling and does not
claim a global 5 GiB bound while native work or older legacy generations exist. There
is no native waiting queue: competing native calls return a meaningful busy error.
Uncertain memory-policy readback retains admission and blocks dispatch/replay.

Native job allocation precedes the durable native reservation. If Windows
`CreateJobObject` returns no handle before process creation, the adapter restores
the metadata memory reservation and returns only its newly acquired native lease.
It creates no native claim or mutation receipt. Generic creation, allocated-job
configuration/cleanup and rollback failures remain unassessed and retain admission;
missing PIDs are never used to infer a safe refusal. Existing uncertain rows remain
intact. The launch/resume and owner-shutdown fence covers the complete launch path.

The same pool and indices account for existing 26.1024.101538 and new owners;
never create another pool to hide their overlap. Earlier four-slot `frontends`
and `native-frontends` leases belong to their live legacy owners. Never clear,
reinterpret or bypass those owners' locks. During transition there can be at
most 48 pool supervisors plus four older legacy supervisors. Each native-profile
job has a four-process kernel bound: **208 processes** is the conservative
aggregate job ceiling across 52 such jobs (192 across the 48 pool jobs alone).
Application policy permits one native owner: normally at most 48 supervisors plus
its three private descendants, or 52 plus three during older legacy transition.
These policy totals are not global kernel ceilings. External or
attached FreeCAD GUIs are excluded from owned-job counts and termination rights.
After older legacy chats close naturally, all demand uses the shared 48 slots.

`get_native_workflow` reports its own slot, occupancy, native capacity, configured
memory limit and observed job peak. It also reports sampled unavailable slot indices,
their tiered reservation and the full configured reservation. The sampled occupied
reservation is a metadata budget, not a measured aggregate memory limit when a
native owner has restored its original policy. Occupancy is an OS-lock observation,
not a claim that native CAD is healthy. Excess connections refuse explicitly;
capacity is finite. Supporting more than the documented workload requires a new
measured design review, rather than a hidden cap increase.

Short framework registry transactions have a separate **5-second admission
deadline**. App-owned adapters serialize registry publication/reads and entry
to the original framework ledger lock. They keep the original ledger format,
path checks and native operation bodies. Only known lock-acquisition contention
can wait; publication, transaction and native bodies execute once. Unexpected
errors and uncertain outcomes propagate without replay. HTTP shutdown and backend
close calls are outside the publication lock; their ledger transactions retain
metadata admission. A simultaneous disconnect burst must
pass; sequential EOF alone does not establish this requirement. Live older
generations retain their original implementation and locks.
Private registry directories require the current user's ownership and the
user/SYSTEM ACL policy, pinned by filesystem identity. Existing correct ACLs are
read without recursive rewrites; foreign owners or ACLs refuse on first use.
On Windows local drives, creation returns the original directory handle with its
private owner/DACL already applied. Each child opens relative to a retained,
non-reparse parent handle. The process retains the whole chain without delete
sharing, preventing rename/replacement. Write sharing permits the existing
framework's atomic child-file replacement; it does not authorize ACL repair.
Identity and policy are read through handles before publication and on reuse;
foreign concurrent parent winners refuse before child creation. Reparse observations
refuse before descent and at first pin or reuse. Existing ACLs and
payloads are never repaired. Closed handles, reparse observations or later
identity/permission drift refuse without repinning. These managed metadata checks
require Windows handles; they do not claim portable filesystem race protection.
Native data, receipts and transaction bodies are not repaired or replayed.

## Diagnose before changing capacity

### Closed discovery history

New frontend records use `frontend-history-v1/native-sessions` and
`frontend-history-v1/process-generations` beneath the original state. This is one
fixed compatibility namespace, not a new backend state, a per-release namespace
or an automatically rotating directory. Original legacy histories remain intact;
recovery reads the unique matching owner in either location and refuses duplicate
owner IDs. Legacy and current native receipts, resource records, workspace and
native/metadata capacity locks retain their original configured paths. Native
activation still checks the original receipt barriers and native lease. A full
legacy history does not prevent cheap new discovery, and its unknown entries do
not become closed or successful merely because a new frontend connects.

Initialization uses the original history-admission lock and a layout record bound
to that native state. A nonempty uninitialized namespace, missing layout or changed
binding refuses before publication; existing files are never adopted or repaired.

New process-generation and native-session records use
`frontend-history-v2/<kind>/<owner-id-prefix>/<owner-id>.json` beneath the same
native state root. A state-bound layout marker and private directory checks
protect this deterministic owner index. New owner publication uses the original
history-admission lock and refuses duplicate identities. It does not enumerate
historical generations, require eligible archival candidates or use historical
file counts as live capacity. Existing live metadata/native slots and memory
limits remain unchanged; no native grant or operation moves to another state root.

Recovery reads the unique exact owner record through the original flat layout,
`frontend-history-v1` and the indexed layout, rejecting duplicates instead of
choosing one. Existing records remain at their original paths. New startup still
validates legacy layout bindings and archive receipts; unresolved archive
transactions remain barriers. Older releases cannot read the indexed layout and
must preserve unfamiliar claims as unverified. Reconnecting to an older runtime
can encounter its original historical ceiling; selecting an older runtime does
not migrate the new records back.

The legacy retention policy remains available for explicit maintenance; it is
not part of new connection admission. Under its existing history/recovery and
resource-ledger/publication fences, at most 16 matching pairs are eligible.
The original closed-session policy requires closed, schema-valid headless metadata,
with only the original supervisor ever
observed, a verified four-process job inventory, no native receipt directory and
no resource owner/process/member references, including terminal and other-app
references. The exact owner must now be absent or a different process generation.
Unknown, live-bridge, native-used, dirty, invalid or unverifiable records stay
untouched. No process or resource is released by this policy.

New generations also publish a version-bound `metadata_retention` contract.
An abandoned active pair is eligible only under that exact contract, with matching
host and actual interpreter file identity, the original 48-slot/5 GiB metadata pool
and slot-specific memory policy, and a complete root-only job/journal observation.
The proof additionally relies on durable native launch intent being saved before
creation and child binding/journaling before resume. It is not based solely on the
last sample. Full resource references include unbound, terminal and other-app
records; partial or malformed resource/registration inventories block archival.
Original active records and unknown physical/native outcomes are retained byte for
byte. Absence or PID reuse never creates a successful exit or native-final marker.

An explicit one-time compatibility allowlist can bootstrap history already full
of release `26.1028.090626`, source commit
`b6b577b8f45ba57ce8a17b1202375a7c0f183a19`. It belongs at
`frontend-history-v1/retention-bootstrap-v1.json` beneath the original native state.
This is reviewed installation data, not an automatic scan/adoption endpoint.
Preparation must verify that historical source contract and image, inspect complete
original reference tables under the same history/recovery/publication fences, and
exclude every protected, unknown, live, native-used or otherwise unverifiable owner.
The allowlist uses this exact schema:

```json
{
  "schema_version": 1,
  "native_state_root": "ABSOLUTE_ORIGINAL_STATE",
  "registry_root": "ABSOLUTE_ORIGINAL_REGISTRY",
  "source_commit": "b6b577b8f45ba57ce8a17b1202375a7c0f183a19",
  "legacy_display_version": "26.1028.090626",
  "protected_owners": ["32_LOWERCASE_HEX_OWNER_ID"],
  "pairs": {
    "32_LOWERCASE_HEX_APPROVED_OWNER_ID": {
      "native_sha256": "64_LOWERCASE_HEX_SHA256",
      "generation_sha256": "64_LOWERCASE_HEX_SHA256"
    }
  }
}
```

Use real hashes and identities in place of the descriptive placeholders. Only
owner/system may own or access the approval. A protected owner cannot appear in
`pairs`. Every listed pair still passes all current stateless, receipt, reference,
image and exact-generation checks; changed bytes are ineligible. Unlisted old
records remain protected even if their owners later disappear. The app rechecks
the allowlist revision before publication and commit. There is no permission to
change original outcomes, replay work, require live metadata peers to exit, or
repeat a manual zero-occupancy archival loop. After approved bootstrap pairs free
space, new contracted generations support the same bounded automatic retention.

Legacy eligibility is limited to the reviewed before-resume inventory/claim
implementations in 26.1024.101538 and 26.1026.150856. New sessions publish policy-1
final flags only after backend, management and owner cleanup finish. That policy
requires native validation, native uncertainty and memory uncertainty all false.
Future changes to worker-before-resume journaling or durable claims must review
this policy before continuing to publish its marker.

The original file is renamed through its retained handle **in the same directory**
to an indexed `.archived` name. This preserves inherited Windows ACL flags that a
cross-directory move would convert, while removing only the `.json` admission
entry. File identity, bytes, modification time and owner/DACL are verified before
and after. A private `frontend-history-archive` holds the index, durable per-file
intent/readback receipts and byte-identical before-images. The receipt states
that physical exit is unobserved: absence or PID reuse is not exit zero.

Current-history archival is bounded to 256 transactions and 64 MiB of original plus before-image
payloads. Index and individual receipts each have a 128 KiB read bound. At most
4,096 archived pairs can remain beside each counted namespace; directory scans
are bounded accordingly. This is retained evidence, not deletion or an unlimited
history policy. Capacity exhaustion refuses with the original evidence intact.
Pending transactions, changed committed receipts, revision drift and failed moves
freeze further admission, even if a partial move has freed a slot. There is no
automatic retry, rollback, overwrite, ACL repair or native-operation replay.

Archive inspection/restoration requires explicit source-bound review under the
same locks. Never restore over a new generation or use a fresh state alias to
bypass existing native uncertainty. This history change does not alter native
activation, the native lease, process containment, CAD engines or receipt fences.

Match slot files to actual OS holders and retained process creation identities.
Check the pinned process handle, parent, current job observations and native
lease. An existing lock file alone is not a live owner. A live idle SDK frontend
is not a stale leak. Unknown ownership and uncertain native receipts stay unknown.
Do not terminate another chat, delete reservations, replay writes or launch CAD
to make a health probe pass.

Record loaded/resumable chat demand, explicit headroom and reconnect demand before
choosing a finite steady/overlap target. Record the exact exhausted pool,
selected/running versions, configured limit,
observed owners and safe next action. A successful two-client fixture does not
establish availability for the documented 24-steady/24-reconnect workload. Strictly parse the
actual saved settings and test their unchanged command/args/cwd/environment with
the real SDK and the host's configured timeout.

## Required regression proof

- Cold initialize, full discovery, current guide and a trivial synthetic hash
  read; 48 overlapping clients, then bounded excess refusal and reconnect.
- Include 16 compatible old owners plus 32 new connections in the SAME pool,
  and prove an old observer's 16-slot view does not cause new accounting to omit them.
  Measure actual per-root private commit and process counts across steady and full
  overlap phases, including the test harness and preserved live peers separately.
- Legacy leases and live old generations survive immutable selection updates.
  Metadata alone owns zero native leases and has no private child processes.
- Measure per-job committed-memory limits and peaks for every admitted client.
  A harmless allocation fixture proves limit refusal and native-policy readback;
  it does not establish native model acceptance.
- Idle EOF, EOF while startup waits for the bounded history lock, failed startup,
  busy native admission, and active harmless ownership close must release only
  exact private resources. Wait for lock acquisition only; never retry a body.
- Kill the exact private test parent with a valid pipe writer retained. Record
  the trigger, writer-handle validity, exit status and timestamps before asserts
  or safety cleanup. Retain every observed actor's original process handle and
  require its signaled state; a query error is not proof of exit.
- Preserve live peers, shared/attached references, before-images, uncertainty
  barriers and receipts across owner loss. Check native dispatch did not occur.
- Verify the installed immutable selection and saved-route behavior after
  publication. Then obtain actual host-chat tool discovery separately. Rebooting
  does not repair missing launchers, exhausted pools or retained uncertainty.

Use disposable roots and harmless Python actors for transport/resource tests.
Native geometry, live GUI work and customer jobs retain their own acceptance
requirements. Keep the framework/SDK pins unchanged during this repair.
