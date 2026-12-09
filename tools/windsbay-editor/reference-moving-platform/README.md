# Moving-platform reference (native scene v1)

This original standalone authoring example turns the existing flat ground and
moving obstacle primitives into a small traversable native reference. It uses
the stock Windows editor and runtime, with no change to default projects or
any new manifest type, model format, or runtime dependency.

From this directory, run `python -B make_reference.py NEW_PROJECT` with a
nonexistent destination under an existing ordinary directory. The recipe
authors the scene through the existing editor actions, and generates its own
planar meshes. Open the project in the stock editor or package with the usual
`editor.py build`, restore via `restore-export` with the exact ZIP SHA-256,
and use the guarded `Start WindsBay Project.ps1`. No binaries are shipped here.

At startup the rider stands on the brown deck. Tap **E** or **Q** to translate
it by 0.20 units; held keys don't repeat. Go forward with **W** to reach the
green landing, and the deck will move without taking the rider with it.
**A/S/D** move on supported surfaces, **R** reloads the scene, **Esc** exits.

The controller reserves height 0.04 solely for the deck's BSP and 0.00 solely
for the static landing. It samples five points using real vertical native
rays, rechecks the rider's bounded three-lane two-height wall probes, and
requires two opposite pose sentinels (old trailing miss, new leading hit).
Model transform acceptance is not support confirmation. The rider remains
still until the native shifted deck is observed. Loss or unload clears
attachment; ambiguous/incomplete pose locks out this controller until reload.
An authored overlapping landing band permits step-off without crossing an
unsupported gap. A change to this layout requires reviewing these bands,
walls, footprint, and sentinel bounds explicitly; native hit depth is not a
general per-entity contact ID.

Scope is four specific editor slots, horizontal translation, single upright
wall, planar support and fixed step size. No body/capsule sweep, friction,
moving floor dynamics, arbitrary geometric support identity, rider crush or
push, rotating platforms, falling from this reference, scripted streaming,
or change to any player save/game project.
