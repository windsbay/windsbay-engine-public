# Native moving BSP passage reference

Create the first-party passage from an empty stock editor skeleton:

    python -B -X utf8 make_passage.py "C:/path/to/NewPassage"
    python -B -X utf8 ../editor.py --release "C:/path/to/QualifiedRelease" --launcher "C:/path/to/StockLauncher.ps1" build "C:/path/to/NewPassage" "C:/path/to/Passage.zip"
    python -B -X utf8 ../editor.py verify-export "C:/path/to/Passage.zip"

Restore the complete archive to a new directory. Use its normal Start WindsBay Project.ps1 as documented in the exported README. The project is local/native, not the existing game. The existing editor and any other project remain unchanged. The recipe uses a fixed native camera through the ordinary view API because this reference owns its controller rather than using the stock fly-camera script.

**Controls:** W/S walk forward/back; A/D step left/right within the passage; E slides the yellow gate out of the passage and back; U unloads the scene; R reloads it to the authored state; Esc exits. The teal traveler moves only if the step is admitted. Do not expect closing while the traveler is in the gate opening; this prevents overlap, not a crushing or pushing simulation.

The four source files use the stock editor world, scene-v1 manifest and lifecycle. The recipe writes three original panels: one yellow gate with a real GM BSP leaf, a render-only floor, and a render-only traveler. The gate's actual non-skinned model supplies both rendering and collision. The slide moves it +2.20 in X, -0.85 in Z and rotates it 0.94 radians in about 0.32 s. The controller queues a command separately from pose confirmation. While moving, the traveler is held, not swept against interpolated poses. At rest, native probes must find the expected old or translated/rotated surface and reject a translation-only check before walking. If the panel has no BSP, drops off the native layer or has a missing model handle, movement stops; reload returns to the authored closed state.

General integrations can reuse program/bsp_segment_step.c with their own valid provider and ownership checks. It calls WindsBayCountLocalFaces and WindsBayTraceLocalFaces at two heights, three parallel segments per attempted step. It fails on unavailable face collection and limits authored steps to 0.25 engine units. It is not a continuous capsule, shape sweep, navigation solver, contact/dynamic platform or collision event system. The model layer is shared with the three reference items; the three gate-pose probes intentionally assume the provided first-party layout, not arbitrary geometry in other scenes. No gameplay, new physics format, saves, parallel-world behavior or renderer changes are implied.
