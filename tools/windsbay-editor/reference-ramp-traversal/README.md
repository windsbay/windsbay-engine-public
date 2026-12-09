# Native ramp route reference (WB-NATIVE-PHYS-RAMP-01)

Run make_reference.py with a fresh project directory on Windows. The generated editor scene supports one authored path with level landings, one shallow ramp and an over-limit control ramp; it generates original planar geometry, with optional render-only control. W/S follow the route, R reloads, Esc exits.

Gait policy: sample the actual BSP along a 3x3 footprint plus a midpoint between accepted steps. Any missing sample, abrupt change, unsupported height or adjacent rise/run over 0.6 rejects the step without changing pose. It is a bounded reference for authored planes, not a proof of continuous body collision; it does not support gaps between probes, true sweep, falling, stairs, moving ramps, dynamic bodies or arbitrary slopes outside the scripted envelope. No native binary or renderer changes.
