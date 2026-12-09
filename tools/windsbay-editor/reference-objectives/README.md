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
other authoring tools, before adding any competing Interact owner. Re-author on a
clean fork to revise installed objectives; keep the author JSON. Rectangles use
absolute ground X/Z at 0.001 precision; they neither follow transformed geometry
nor model physics. Keep station positions and rectangles in sync when editing.
Text is deliberately bounded plain ASCII. Scope is the ordinary Windows D3D11
stock scene (no GUI project editor, overlay redesign or general game quest API).
Progress resets when the authored scene unloads/reloads or restarts. No save,
inventory, reward, dependency binaries or external assets are created by this tool.

