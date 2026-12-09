"""Create both static v1 layouts and assets without using a game project or runtime binary."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
sys.path.insert(0, str(EDITOR))
from bake_actor import encode_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, json_bytes, parse_object, read_json, stage_empty
from resource_index import gm_info


def editor(*args):
    run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(EDITOR / "editor.py"), *map(str, args)],
                         capture_output=True, encoding="utf-8", timeout=45)
    if run.returncode:
        raise RuntimeError(run.stderr.strip())
    return json.loads(run.stdout)


def make_panel(project, name, width, heights, color):
    # Three first-party flat signs. Their shapes and positions, not a loaded
    # screenshot, distinguish the two layouts on the same stock camera.
    h1, h2 = heights
    coords = [(-width/2, 0), (width/2, 0), (width/2, h2), (-width/2, h1)]
    points = [(x, y, 0, 0, 0, 1, color, float(i in (1, 2)), float(i >= 2))
              for i, (x, y) in enumerate(coords)]
    output = project / "resource/models" / (name + ".gm")
    output.write_bytes(encode_gm(name, points, [(0, 1, 2), (0, 2, 3)]))
    gm_info(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    opt = parser.parse_args()
    if os.name != "nt":
        parser.error("This native authoring recipe targets Windows.")
    out = opt.destination.absolute()
    _plain_path(out.parent, directory=True)
    if os.path.lexists(out):
        parser.error("Choose a destination that does not exist.")
    with tempfile.TemporaryDirectory(prefix=".scene-pair-", dir=out.parent) as temp:
        prepared = Path(temp) / "prepared"
        prepared.mkdir()
        project = prepared / "Project"
        # Public source omits the historical binary sample assets that the
        # default template manifest names. Reuse the stock empty-skeleton
        # whitelist directly; no binary sample is supplied or patched in.
        template = EDITOR / "template"
        manifest, _ = read_json(template / MANIFEST)
        stage_empty(SimpleNamespace(root=template,
                                    manifest={**manifest, "id": "windsbay-scene-pair-reference"}),
                    project, water=False)
        Project(project).require_editable()
        make_panel(project, "pair_amber", 2.8, (2.1, 1.7), 0xFFE59334)
        make_panel(project, "pair_blue", 1.15, (1.9, 2.25), 0xFF337ABA)
        make_panel(project, "pair_green", 1.55, (1.25, 1.7), 0xFF43AD82)
        editor("add", project, "primary-sign", "pair_amber", "--position", 0, 0, 0)
        editor("configure-start-camera", project, "--position", 0, 2.8, 6, "--yaw", 180, "--pitch", 25, "--distance", 6)
        editor("install-extension", project, HERE / "extension")
        alternate = [parse_object(dict(id="west-sign", model="pair_blue", position=[-1.35, 0, 0],
                                       yawDegrees=0)),
                     parse_object(dict(id="east-sign", model="pair_green", position=[1.05, 0.1, 0],
                                       yawDegrees=12, scale=1.08))]
        (prepared / "Alternate.scene.json").write_bytes(json_bytes(dict(sceneSchemaVersion=1,
                                                                       objects=[o.as_data() for o in alternate])))
        report = editor("check-scene", project)
        if not report["ok"]:
            raise RuntimeError("The authored primary scene failed stock preflight.")
        hashes = {p.relative_to(prepared).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(prepared.rglob("*")) if p.is_file()}
        prepared.rename(out)
    print(json.dumps({"project": str(out/"Project"), "alternate": str(out/"Alternate.scene.json"),
                      "sourceFiles": hashes}, indent=2))


if __name__ == "__main__":
    main()
