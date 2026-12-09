"""Author a fixed-camera D3D11 test station for an above-horizon sun direction."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
sys.path.insert(0, str(EDITOR))
from bake_actor import encode_gm
from material_profiles import remap_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, read_json, stage_empty
from resource_index import gm_info


def editor(*args):
    run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(EDITOR / "editor.py"), *map(str, args)],
                         capture_output=True, encoding="utf-8", timeout=45)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or run.stdout.strip())
    return json.loads(run.stdout)


def make_panel(project):
    # All three equal-albedo targets reuse these exact original vertices and
    # one tiny uniform BC1 texture; only the instance's world normal differs.
    coords = [(-.56, 0), (.56, 0), (.56, 1.65), (-.56, 1.65)]
    mesh = [(*p, 0, 0, 0, 1, 0xffffffff, float(i in (1, 2)), float(i >= 2))
            for i, p in enumerate(coords)]
    raw = encode_gm("light_station_panel", mesh, [(0, 1, 2), (0, 2, 3)])
    texture = "resource/textures/light_station_gray.dds"
    file = project / texture
    file.parent.mkdir(exist_ok=True)
    h = [0] * 32
    h[0], h[1], h[2], h[3], h[4], h[5] = 0x20534444, 124, 0x81007, 4, 4, 8
    h[19], h[20], h[21], h[27] = 32, 4, int.from_bytes(b"DXT1", "little"), 0x1000
    file.write_bytes(struct.pack("<32I", *h) + struct.pack("<HHI", 0xBDF7, 0, 0))
    model = project / "resource/models/light_station_panel.gm"
    model.write_bytes(remap_gm(raw, texture))
    if gm_info(model)[0] != [texture]:
        raise RuntimeError("The station must use its single original BC1 texture.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    opt = parser.parse_args()
    if os.name != "nt":
        parser.error("The reference recipe targets native Windows.")
    out = opt.destination.absolute()
    _plain_path(out.parent, directory=True)
    if os.path.lexists(out):
        parser.error("Choose a destination that does not exist.")
    with tempfile.TemporaryDirectory(prefix=".sun-station-", dir=out.parent) as temp:
        project = Path(temp) / "Project"
        template = EDITOR / "template"
        manifest, _ = read_json(template / MANIFEST)
        stage_empty(SimpleNamespace(root=template, manifest={**manifest, "id": "windsbay-sun-direction-reference"}),
                    project, water=False)
        make_panel(project)
        editor("add", project, "west-panel", "light_station_panel", "--position", -1.30, 0, 0, "--yaw", -53)
        editor("add", project, "control-panel", "light_station_panel", "--position", 0, 0, 0)
        editor("add", project, "east-panel", "light_station_panel", "--position", 1.30, 0, 0, "--yaw", 53)
        editor("configure-start-camera", project, "--position", 0, 2.45, 5.2, "--yaw", 180, "--pitch", 16, "--distance", 5)
        editor("install-extension", project, HERE / "extension")
        editor("configure-lighting", project, "day", "--sun-direction", -.85, .42, -.30)
        Project(project).require_editable()
        if not editor("check-scene", project)["ok"]:
            raise RuntimeError("The authored station failed stock preflight.")
        hashes = {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(project.rglob("*")) if p.is_file()}
        project.rename(out)
    print(json.dumps({"project": str(out), "files": hashes}, indent=2))


if __name__ == "__main__":
    main()
