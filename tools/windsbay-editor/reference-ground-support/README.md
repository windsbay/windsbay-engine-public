# Native BSP grounding and bounded step reference

Generate an original authoring project from the stock empty scaffold:

    python -B make_reference.py D:/work/GroundSupport

Use the existing editor build/verify-export with a compatible native D3D11
runtime, then restore and start with the regular Start WindsBay Project.ps1.
W/S move along the flat strips, A/D move across, R reloads the scene lifetime,
Esc exits. The teal traveler climbs the measured low step, drops onto the
measured lower floor, and stops before the higher edge or leaving supported
footprint. The controller does not guess support from render bounds.

The reusable \`program/ground_support.c\` does five bounded native vertical
BSP segment probes and reports actual support. The candidate must have all
five hits at both the intermediate midpoint and destination, an allowed
height spread, and known live scene actors. The midpoint uses the same
existing height envelope to reject an unsupported seam that the endpoints
alone could straddle. It does not make this a continuous sweep or promise
detection of holes between the sampled points. Controller
limits: horizontal segments up to 0.25 units; rise up to 0.24; supported drop
up to 0.36. Current standing support and vertical landing samples are reacquired; while falling, movement
is held horizontally. An unsupported move (including a true gap) is refused,
not a fall into the void. Use \`--render-only\` for exactly the same visible floor
panels with BSP absent; they cannot ground the traveler. The first-party
source is intentionally a bounded flat-floor example, not collision sweeping
through air, wall/ceiling collision, slopes, friction, dynamic platforms, a
capsule controller, savegame or a replacement for the existing runtime.
