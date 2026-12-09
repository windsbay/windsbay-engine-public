# Authored D3D11 directional light station

A local first-party scene with three equal-albedo panels sharing one mesh and
one original BC1 texture. Their world-space facet normals differ. The two
outer facets respond oppositely to the light, while the central control faces
away from both authored directions.

    python -B -X utf8 make_station.py "C:/path/to/NewStation"
    python -B -X utf8 ../editor.py configure-lighting "C:/path/to/NewStation" day --sun-direction -0.85 0.42 -0.30
    python -B -X utf8 ../editor.py configure-lighting "C:/path/to/NewStation" day --sun-direction 0.85 0.42 -0.30
    python -B -X utf8 ../editor.py show-lighting "C:/path/to/NewStation"
    python -B -X utf8 ../editor.py check-scene "C:/path/to/NewStation"

Use an independently qualified runtime that supports the new direction, and
the usual native editor preview or guarded project build / verification /
ordinary Start WindsBay Project launch procedure. Existing PCM packaging
qualification still applies independently; an updated renderer binary does
not automatically qualify for public packaging.

The optional sunDirection field in the current lighting-v1 descriptor
contains world X/Y/Z pointing **toward** the source. It must be finite,
above the horizon, not near zero and within [-1,1] per component. The
renderer normalizes it. Only a non-legacy direct-only preset supports this
option. Sun shadows, contact shadows, water and shore are out of scope with
an override; their existing preset behavior without an override is unchanged.
The renderer applies the direction at project boot, not at every frame or a
scene transition. Reopen the ordinary scene after changing it. To restore
the preset's built-in direction, run configure-lighting with no
--sun-direction and normally relaunch. The editor edits only the authored
descriptor; its generated INI key is confined to detached runtime copies.

This is actual native D3D11 directional illumination with the existing shader.
It adds no light rig, point lights, exposure changes, material change, new
shader, interactive time of day, cross-scene configuration, shadow/water
claims, or third-party assets. The existing sky shader also sees the current
sun vector where applicable; compare unchanged interior control pixels, not
arbitrary sky pixels.
