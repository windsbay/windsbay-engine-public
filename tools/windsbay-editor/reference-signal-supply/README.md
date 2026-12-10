# Signal Supply: native WindsBay reference project

A small, original editor-authored yard. Collect one repair kit from the supply stand, carry it to the terminal, and file the supply report. Success opens a gate, switches the beacon animation, updates the HUD, and awards exactly one seal. Restarting the same isolated instance restores the kit or the reported state and starts at the last confirmed station without repeating the award.

## Author and export on Windows

From tools/windsbay-editor in a checkout of WindsBay, using a fresh authoring directory:

    py -3 -B reference-signal-supply/make_reference.py D:/work/SignalSupply
    py -3 -B editor.py inspect D:/work/SignalSupply
    py -3 -B editor.py check-scene D:/work/SignalSupply

The recipe calls the same stock editor commands as a manual author: the stock empty-scene skeleton (no binary quay sample needed), add, create-material, bind, configure-trigger, configure-scene-action, configure-clip-transition, configure-scene-audio, configure-start-camera, configure-lighting and install-extension. It stops if the destination already exists. Open the new authoring project with editor.py gui, if desired. No Godot, Blender, private project, network access, installed game or engine source change is required.

Use an independently available, compatible Windows x64 D3D11 Release directory and the stock Start WindsBay Project.ps1 launcher accepted by the existing editor. The source recipe does not obtain or distribute those runtime dependencies.

    py -3 -B editor.py --release D:/qualified/Release --launcher "D:/qualified/Start WindsBay Project.ps1" build D:/work/SignalSupply D:/work/SignalSupply-Internal.zip
    py -3 -B editor.py verify-export D:/work/SignalSupply-Internal.zip

Expand the verified export into a new directory. From that directory:

    & './Start WindsBay Project.ps1' -ReleaseDirectory './Release' -ProjectDirectory './project' -InstanceDirectory 'D:/work/SignalSupply-Instance'

Create a **new or empty instance directory** the first time. Reuse only that reference instance on later launches; do not point this sample to a pre-existing game or profile. The launcher checks the project ID in its instance marker, refuses mismatched/unmarked nonempty instances and stages a fresh scene while keeping the owned profile. The sample additionally rejects nonmatching native quest state instead of overwriting it. Do not bypass the launcher by opening engine.exe with an arbitrary profile. Local runtime archives may contain separately licensed libraries; a source checkout or passing native test is not a permission to redistribute them.

## Run and read the example

- Press **E** at the starting gold stand to collect the kit. **D** moves the viewpoint to the right, toward the blue terminal; use **WASD** to aim, then **E** to report. **Esc** exits. The HUD displays status and inventory. Reuse the same launcher instance on restart after either step.
- Stock native input emits WindsBayEditorRequestInteract(x, y, z). The extension accepts two small ground regions and uses only original reference logic. It commits three things together via the existing quest API: progress, claim/reward flags, and six inventory slots. It does not add a save schema. Native item ID 3 is a repair kit; ID 4 is the reward seal. UI, action and sound change only after successful save. Native WINDSBAY-SAVE-2 reads the result on a new process, not an editor autosave.
- A saved checkpoint returns the stock camera and interaction aim to the supply stand after pickup, or to the terminal after filing. The camera keeps the authored height, pitch and yaw. This restores the confirmed station, not the last freely navigated position; a rejected record does not reposition the camera. An in-process scene reload keeps the current viewpoint.
- The extension projects progress into existing trigger edges; the gate transform and beacon animation are authored in the editor. Confirmation audio has its own edge and is only fired after a fresh commit. Loading a saved report is silent and does not grant another seal.
- Geometry poses, DDS pixels, effect declaration and PCM tone are generated from source here. No other game's asset, personal file, external image or audio is used. The sample source is distributed under the repository's LICENSE.txt; the procedure does not change FMOD or other dependency terms.

This is one bounded reference, not generalized save slots, a level-streaming demo, a visible manual acceptance, Windows 11 coverage, or a 1.0 release.

The gate's enter action additionally requires the named `supply-reported`
prerequisite. A trigger edge alone does not open it. The reference publishes
the flag only after successful native commit or an independently validated read;
reopening or reloading after a saved report is silent. The flag itself is not
stored; the existing native quest record remains the source of truth.


## Fork one checkpoint in a disposable reference lab

This optional Windows test workflow handles only the exact reviewed stock
Signal Supply project payload in a guarded local export. It does not import or
copy a real user/game profile. Start from an independently trusted archive
SHA, not one obtained from a file of unknown origin.

    py -3 -B reference-signal-supply/checkpoint_lab.py INTERNAL.zip D:/work/SupplyLab --archive-sha256 ARCHIVE_SHA

This prepares the verified Export tree and a lab receipt, not a running game.
Use the normal bundled launcher in SupplyLab/export with ReleaseDirectory
and ProjectDirectory pointing at the restored bundle and InstanceDirectory
set to SupplyLab/instance. Play the disposable sample until it records a kit
or filed report. Close that sample process before forking. Compute the SHA-256
of SupplyLab/instance/profile/SaveData/WindsBayQuest-0.7.state and supply it
as the separately reviewed checkpoint pin:

    py -3 -B reference-signal-supply/checkpoint_lab.py INTERNAL.zip D:/work/SupplyBranch --archive-sha256 ARCHIVE_SHA --fork-from D:/work/SupplyLab --checkpoint-sha256 SAVE_SHA

The new lab independently restores the *same* guarded archive and prepares its
owner using the stock launcher without starting the scene. The instance is
seeded with exactly one existing checkpoint, not player settings, logs, or
other saves. Use the same normal launcher with SupplyBranch/instance. Progress
in one lab cannot update the other. The source receipt, root path, exact
restored payload, owner marker and save bytes must match. Occupied destination,
another archive, changed receipt, redirected path, mismatched save, running
sample, or additional save file refuses without publishing a partial lab.
These are local fixture checks, not cryptographic proof of personal profile
ownership or a generic save migration or distributable package.

