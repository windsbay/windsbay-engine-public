# Ordered Objectives: native authoring route

The stock WindsBay editor can now author a small **session-local** route without
writing project script. This standalone recipe compiles 1–8 ordered objectives
into the existing API-v1 extension. It uses the stock ground-aim Interact event
and native Quest HUD; a second location cannot fulfill the first objective.
A held key is not a second request. Once complete, further use does not advance.

1. Make a separate editable stock project (`python -B editor.py new PROJECT --id objectives-yard --empty`).
   For a source-only checkout use the blank skeleton method in the existing Signal Supply recipe; the CLI template may require the optional quay assets. Place visible geometry at the stations yourself. No models are embedded here.
2. Copy `example.json` outside the project. Set a short title, step labels and
   nonoverlapping ground rectangles, in quest order. The sample stations stand
   at X/Z coordinates (-1.25, 0) and (0.75, 0); the first lies at the default
   starting ground aim. Rectangles are inclusive and may not even touch.
3. `python -B reference-objectives/author.py PROJECT OBJECTIVES.json`
4. `python -B editor.py check-scene PROJECT`, then build, verify and restore with
   the existing compatible guarded Windows runtime and stock launcher. Use a
   fresh isolated instance. Test with the project's configured Interact binding.

This is an isolated stock editor workflow, not an arbitrary custom-script merge.
The recipe won't overwrite another extension, a leftover target script or a
currently held stock editor lock. Install only after finishing scene edits/closing
other authoring tools, before adding any competing Interact owner. Keep the author JSON. To revise the same installed stock route:

    python -B reference-objectives/author.py PROJECT NEW.json --previous OLD.json --dry-run
    python -B reference-objectives/author.py PROJECT NEW.json --previous OLD.json --apply-plan REVIEWED_SHA256

The old recipe must reproduce the installed generated script exactly; a hand
edit, unrelated extension or changed reviewed inputs are refused. Only
`program/ordered_objectives.c` can change, atomically, under the editor
writer lock. A no-op does not rewrite it. Changes take effect at the next
launch; there is no hot reload or persisted quest progress. Run the same
authoring preflight, guarded packaging and runtime checks for the updated route. Rectangles use
absolute ground X/Z at 0.001 precision; they neither follow transformed geometry
nor model physics. Keep station positions and rectangles in sync when editing.
Text is deliberately bounded plain ASCII. Scope is the ordinary Windows D3D11
stock scene (no GUI project editor, overlay redesign or general game quest API).
Progress resets when the authored scene unloads/reloads or restarts. No save,
inventory, reward, dependency binaries or external assets are created by this tool.

