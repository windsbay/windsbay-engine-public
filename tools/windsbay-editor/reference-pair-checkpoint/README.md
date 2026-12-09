# Native scene-pair checkpoint reference

Generate an original reference in an empty location, then use the existing
ordinary guarded package workflow with a runtime that supports the new
checkpoint library:

    python -B -X utf8 make_reference.py "C:/path/to/NewPairCheckpoint"
    python -B -X utf8 ../editor.py build "C:/path/to/NewPairCheckpoint/Project" "C:/path/to/Checkpoint.zip" --alternate-scene "C:/path/to/NewPairCheckpoint/Alternate.scene.json"
    python -B -X utf8 ../editor.py verify-export "C:/path/to/Checkpoint.zip"

Restore the complete archive to a separate directory and use Start WindsBay
Project.ps1. Keep the same independently scoped InstanceDirectory when
reopening this reference. E switches between the original pair of authored
static scenes. The first successful native move to alternate records the
named observatory-visited milestone. Subsequent visits or a move back to
primary preserve it. Exiting and starting an entirely fresh process restores
the previously committed scene and named progress without resaving or awarding
anything on startup. A missing file starts fresh; an invalid, foreign or
unavailable checkpoint keeps the scene in read-only mode. There is deliberately
no fallback into a game save or automatic rewrite of corrupt bytes.

The separate native WINDSBAY_PAIR_CHECKPOINT_SCRIPT_LIBRARY exposes:

- Read(project, layout, event) via WindsBayReadPairCheckpoint: 0 missing,
  1 loaded, -1 invalid record/data, -2 foreign project/layout/event,
  -3 missing owned launcher context or unavailable storage.
- WindsBayPairCheckpointScene, WindsBayPairCheckpointRevision and
  WindsBayPairCheckpointProgress return the most recent successful read only.
- WindsBayCommitPairCheckpoint(project,layout,event,expectedRevision,scene,progress)
  returns the positive committed revision, or the same errors above plus -4
  when expectedRevision no longer matches disk. Revision 0 can create only
  a missing record. Progress is an explicit 0/1 monotonic named milestone.
  Read again after conflict; the sample itself blocks input/reopens rather
  than automatically overwriting a competing checkpoint.

Project/layout identity is emitted by the stock paired exporter over the
project ID, two canonical static scene snapshots and their model/texture
byte closures. Every Read and Commit requires the exact protected Windows
launcher project profile marker. Scripts cannot supply a path. Storage is
a single named sidecar in that profile's SaveData, not WB-SAVE-2, older
harbor data, or a full save-slot manager. Commits take a no-sharing file
lock, compare the disk revision, and use the existing hardened temporary
write/flush/replace path. File format is versioned canonical text and an
accidental-corruption checksum, not a signature, encryption, or detection
of a complete older valid record forced onto disk by an outside program.
The lock coordinates ordinary writers that use this API. Native legacy
quest and slice schema/API remain unchanged.

This is Windows local only with direct staged paired scenes, one active scene
and one milestone per project/instance. There is no streaming, mid-transition
save, gameplay/quest/inventory/schema migration, new GUI, or public runtime
qualification. A post-transition save refusal is logged and a bounded
same-session attempt returns to the previous scene; the on-disk checkpoint
remains untouched and reopening restores the last committed result.

For compatibility, use a different explicit event ID if the meaning of the
named milestone changes without a new scene layout. The on-disk first line
is version, project ID, exact 64-hex layout ID, authored event ID, scene ID,
positive revision and 0/1 progress. The second line is eight lowercase hex
FNV-1a checksum digits over the first complete line (including its newline).
Both lines are canonical UTF-8/ASCII; do not edit or import these records by
hand. A coherent rollback to another complete valid old record made outside
the writer is not detectable by this narrow schema.
