# An opt-in pair of static native scenes

Both files use the existing scene schema v1 and the same resource library. This is not a second game, separate renderer, general world streamer, collision migration, independent per-scene environment or new save format.

Windows authoring run from this directory (the normal native tools and a qualified owner-local runtime must already be available):

    python -B -X utf8 make_pair.py "C:/path/to/NewPair"
    python -B -X utf8 ../editor.py build "C:/path/to/NewPair/Project" "C:/path/to/Pair.zip" --alternate-scene "C:/path/to/NewPair/Alternate.scene.json"

To review the two saved layouts together before building, point preview at an existing outside directory:

    python -B -X utf8 ../editor.py preview "C:/path/to/NewPair/Project" "C:/path/to/Previews" --alternate-scene "C:/path/to/NewPair/Alternate.scene.json"

Preview uses its usual disposable profile and reports the SHA-256 of the staged alternate bytes. It uses the same scene/model validation and native switch as the ZIP. A missing or invalid destination prevents the preview from starting; fix the snapshot or its resource reference and repeat the same command. Source scene and snapshot stay unchanged. Omitting the option keeps preview single-scene. Persistent pair checkpoint tests still require a guarded ZIP and restored launcher; normal direct launch is unchanged.

Use the existing ZIP restore and Start WindsBay Project.ps1 instructions. In the normal game entry of the small reference project, E uses the ordinary interaction event to toggle between the two layouts. From an existing extension:

    Event("WindsBayEditorRequestSceneSwitch", "sl", "alternate", WBEditorCurrentSceneEpoch());

Targets are exactly primary and alternate. WBEditorCurrentSceneID() and WBEditorCurrentSceneEpoch() read the committed state. One valid request per frame wins; unknown/current/stale/busy requests log and leave the scene unchanged. Each accepted request reports WindsBayEditorSceneSwitch with status (committed or failed), target ID, current epoch, and current object count. A failed stage leaves epoch and draw ownership unchanged. The caller must pass the epoch captured when it queued a delayed request; don't look it up anew inside an expired callback. The two fixed entity banks are runtime internals, not a component API.

The primary must be a saved stock editable v1 scene. The alternate may be another explicit plain v1 snapshot outside program/ and resource/, and its model and texture references must resolve in the primary library. Each scene is limited to 1–64 static objects. Shared camera and environment do not switch. Per-object materials/clips and scene-scoped trigger/observer/action/animation/audio/NPC descriptors are rejected in this mode rather than silently retained. Native geometry validation runs before export and the stock guarded restore checks package hashes. The native transaction keeps the old visible state when a destination object fails its ordinary model load; it does not promise arbitrary tamper recovery or general asynchronous streaming.

Only the isolated package obtains the alternate snapshot; both input files and all input assets remain unchanged. Without --alternate-scene, the standard single-scene build and its original lifecycle remain unchanged. Existing publisher permissions and bundled runtime/SDK rights are unchanged by this example.
