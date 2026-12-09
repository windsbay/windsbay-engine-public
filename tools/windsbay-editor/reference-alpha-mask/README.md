# Native D3D11 cutout reference

Make three original first-party authoring projects from a stock empty scaffold:
```
python -B make_reference.py D:/work/Cutout --mode mask
python -B make_reference.py D:/work/Opaque --mode opaque
python -B make_reference.py D:/work/Backdrop --mode backdrop
```
Open any project or use the existing editor build/verify-export/restore path with
an independently available matching D3D11 runtime, then ordinary Start WindsBay
Project.ps1. Sources do not include or qualify a Windows runtime for distribution.
The gold screen shares identical positions, textures and lighting between the
first two scenes. With the cutout technique part of the blue panel behind the
gold is visible, not blended with the gold. Use `--depth-passes` to check the
separate depth-pass restriction and `--quality low` to exercise the other DDS.

The mask is texture alpha only; BC3 endpoints 128 and 127 straddle 0.5. Filtering
can move the edge at a texel boundary or in minified views: supply coverage-aware
mips if authoring thinner holes. Masked color survivors still write ordinary
camera depth, but masked objects are omitted from sun-shadow caster / contact
depth passes, not alpha-aware shadows. No changes to collision or blended
transparency. The separate opaque control should not inherit the mask.
