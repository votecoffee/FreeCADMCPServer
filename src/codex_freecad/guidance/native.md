# Standalone native profile

The Windows connection uses an app-owned stable entry/cwd and a reviewed retained
runtime selection. Metadata reports selected and running snapshot/version separately;
selection does not establish live native health. Ordinary startup never installs or
changes profile. Original inherited UTF-8 pipes and the independent pinned-parent
watcher remain in force. New connections can select an update while live peers keep
their original documents, runtime and shared admission.

Reconnect lifecycle observations may release only proven departed process claims.
Native barriers, unbound intents, unknown identities and operation receipts stay;
process exit never acknowledges an uncertain write. Legacy claims without retained
generation evidence remain visible for inspection. No user/attached GUI is terminated.

This explicit profile uses the existing shared FreeCAD engine and tools. A headless connection
owns one lazy FreeCADCmd worker; live mode attaches only to the explicitly pinned existing bridge.
Never launch a user GUI, choose another route after failure, or terminate an attached process.
The read-only offline fallback and any GUI/shared-host acceptance remain separate.

Read this guide and `get_workflow` first. In the builtin-only headless profile, idle
`freecad_status`, `list_documents`, `list_capabilities` and `describe_capability` do not
start FreeCAD or acquire native capacity. The installed builtin registry is freshly validated
for catalog/schema reads. Idle status reports null backend PID/FreeCAD version and explicitly
unassessed native health. It is not a native availability check. Once this connection owns a
native worker, these calls use its active registry and documents until explicit release.
Live attachments and external extension configurations still require their native backend.
Discover the native capability descriptions before modeling.
Use `review_native_target` before opening an FCStd or choosing a save/export target. It reports
the exact workspace path and SHA-256, or `absent`, without opening a native document. Native FCStd
loading is trusted code execution, not a ZIP sandbox. Separate native validation uses generated
disposable files. Inspect documents and pass `expected_revision` to edits, import and Undo. Save/export
also compare the latest inspected document revision and the reviewed target bytes. A stale target
is refused again by the native engine. Explicit overwrite still preserves a byte-identical backup.

Create a named document, apply one atomic operations batch, inspect valid geometry, review a new
FCStd target, save, review a new STEP/BREP/STL target and export explicit final object names. Reopen
only after reviewing the saved source. Use the returned revision and source/output hashes as
evidence. Save headless work explicitly before disconnecting; unsaved owned documents are not
automatically persisted. Live/headless documents and Undo histories are independent.

The shared pool is sized for 48 metadata connections: 24 steady chats and 24 overlapping reconnects.
Existing 101538 owners and new clients share the SAME slot locks. Slots 0..15 reserve 128 MiB;
slots 16..47 reserve 96 MiB. The complete metadata reservation is 5 GiB, including old owners.
This reduces the reservation in added slots; actual private commit must be measured separately.
Short registry transactions have a separate 5-second admission deadline. Only lock acquisition
may wait; publication, native operations and uncertain outcomes are never replayed.
Pre-101538 four-slot owners, if present, are reported separately and remain untouched; their
old memory policy is not represented as newly capped. Metadata and native capacity are separate. The
first actual native-state call reserves one shared native slot. Call `release_native_session` after saving
every headless document to release the owned worker while keeping metadata usable. Release
compares fresh document revisions, labels and saved file hashes, requires no active transaction
or unresolved receipt, then verifies natural exit through the original process handle, drained
readers and an empty retained job before releasing capacity and restoring the metadata memory
reservation. Busy, dirty, unknown or failed drains retain ownership; no forced stop is used.
The next native call starts lazily. Live release only detaches, leaving the user GUI and its
documents open. Other native calls return busy before dispatch; there is no waiting work queue.
Save work before closing the owning connection. Failed backend cleanup retains the lease;
process death releases its OS lock without reconciling uncertain native effects.
Each native connection allows one active request and no automatic replay. Mutations have durable
dispatched/reply-received/uncertain receipts.
Any ambiguous dispatch or failed receipt persistence disables further native work. A fresh client
also refuses unresolved receipts in the same state directory. Preserve the original files,
receipts and resource barriers for inspection; deleting state or restarting is not reconciliation.
Read-only inspection remains allowed if the original transport can still answer. A native error
after dispatch is conservatively uncertain in this candidate, even when the engine may have
rolled the batch back; no rollback or no-effects claim is inferred from an exception string.

The adapter owns its Windows job, exact child creation handles and ledger generation. Its four
process budget includes the root, native worker and possible runtime helpers; it is not a memory
cap. Worker launch is suspended until containment and durable identity binding precede execution.
After obtaining the single native lease, the adapter restores the previous CAD memory policy
before dispatch, retaining the same four-process containment. Memory-policy readback uncertainty
keeps that lease and blocks native replay. Read connection occupancy and memory limits/peaks
through this guide's metadata response; availability is not native model acceptance.
EOF first closes the client/owned worker, manager and resource session; the hard exit is deferred.
Independent parent-death and pipe guards remain active. Attachment cleanup is detach-only.

Source/package checks and harmless process fixtures do not establish FreeCAD recompute, geometry,
native file validity, GUI behavior or installed Codex activation. Prior isolated native acceptance
has its own retained evidence and scope; it is neither reset to a blanket pending label nor
re-established by metadata availability. Reuse requires matching domain bytes, target and policies;
a changed native boundary requires its own isolated validation. Shared-host, arbitrary Python,
controller and SCM routes are not part of this profile.
