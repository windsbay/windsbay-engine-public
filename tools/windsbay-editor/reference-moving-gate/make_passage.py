"""Author a small native training passage, with one first-party GM BSP gate."""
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
from project_export import _plain_path
from project_model import MANIFEST, Project, read_json, stage_empty
from resource_index import gm_info


def editor(*args):
    run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(EDITOR / "editor.py"), *map(str, args)],
                         capture_output=True, encoding="utf-8", timeout=45)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or run.stdout.strip())
    return json.loads(run.stdout)


def make_panel(project, name, coords, rgba, collision=False):
    # Source geometry and BSP use the exact same four first-party vertices.
    points = [(*p, 0, 0, 1, rgba, float(i in (1, 2)), float(i >= 2)) for i, p in enumerate(coords)]
    faces = [(0, 1, 2), (0, 2, 3)]
    payload = bytearray(encode_gm(name, points, faces))
    if collision:
        assert len(coords) == 4 and all(z == 0 for x, y, z in coords)
        # One leaf for this specific planar gate, not a general BSP baker.
        # rdf.h: presence bit 1, BSP_NODE's nfaces starts at bit 24,
        # and packed 24-bit face indices start at byte 20 of the node.
        # The second index uses one spare node-sized storage unit.
        struct.pack_into("<i", payload, 4, struct.unpack_from("<i", payload, 4)[0] | 2)
        leaf = bytearray(48)
        struct.pack_into("<4fI", leaf, 0, 0, 0, 1, 0, 2 << 24)
        leaf[20:26] = bytes((0, 0, 0, 1, 0, 0))
        payload.extend(struct.pack("<3i", 2, 4, 2))
        payload.extend(leaf)
        payload.extend(b"".join(struct.pack("<3f", *p) for p in coords))
        payload.extend(bytes((0, 0, 0, 1, 0, 0, 2, 0, 0, 0, 0, 0, 2, 0, 0, 3, 0, 0)))
    path = project / "resource/models" / (name + ".gm")
    path.write_bytes(payload)
    gm_info(path)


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
    with tempfile.TemporaryDirectory(prefix=".moving-gate-", dir=out.parent) as temp:
        project = Path(temp) / "Project"
        template = EDITOR / "template"
        manifest, _ = read_json(template / MANIFEST)
        # Reuse the stock empty-skeleton whitelist instead of any omitted
        # historical sample binaries.
        stage_empty(SimpleNamespace(root=template, manifest={**manifest, "id": "windsbay-moving-gate-reference"}),
                    project, water=False)
        make_panel(project, "passage_gate", [(-.92, 0, 0), (.92, 0, 0), (.92, 1.65, 0), (-.92, 1.65, 0)],
                   0xFFD58D26, collision=True)
        make_panel(project, "passage_traveler", [(-.23, .08, 0), (.23, .08, 0), (.15, .55, 0), (-.15, .55, 0)],
                   0xFF3FC9CF)
        make_panel(project, "passage_floor", [(-1.22, -.04, -2.7), (1.22, -.04, -2.7),
                                             (1.22, -.04, 2.7), (-1.22, -.04, 2.7)], 0xFF435866)
        editor("add", project, "sliding-gate", "passage_gate", "--position", 0, 0, .25)
        editor("add", project, "traveler", "passage_traveler", "--position", 0, 0, -2)
        editor("add", project, "passage", "passage_floor", "--position", 0, 0, 0)
        mainfile = project / "program/editor_scene.c"
        mainfile.write_bytes((HERE / "program/editor_scene.c").read_bytes())
        helper = project / "program/bsp_segment_step.c"
        helper.write_bytes((HERE / "program/bsp_segment_step.c").read_bytes())
        Project(project).require_editable()
        if not editor("check-scene", project)["ok"]:
            raise RuntimeError("The authored passage failed stock preflight.")
        hashes = {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(project.rglob("*")) if p.is_file()}
        project.rename(out)
    print(json.dumps({"project": str(out), "files": hashes}, indent=2))


if __name__ == "__main__":
    main()
