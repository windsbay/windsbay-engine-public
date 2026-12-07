"""Optional FBX authoring import. Blender normalizes data; the existing GLB importer validates GM."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from import_glb import import_mesh

FBX_MAGIC = b"Kaydara FBX Binary  \0\x1a\0"
MAX_INPUT = 16 * 1024 * 1024
BRIDGE = Path(__file__).with_name("blender_fbx_bridge.py")


def plain(path, directory=False):
    mode = path.lstat()
    ok = stat.S_ISDIR(mode.st_mode) if directory else stat.S_ISREG(mode.st_mode)
    if not ok or getattr(mode, "st_file_attributes", 0) & 0x400:
        raise ValueError("Expected a regular local path, not a symlink or reparse point")


def build_fbx(source, out, asset, blender):
    source, out, blender = Path(source).absolute(), Path(out).absolute(), Path(blender).absolute()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", asset):
        raise ValueError("Invalid asset ID: use a lowercase Latin letter then letters, digits or underscore")
    if source.suffix.lower() != ".fbx":
        raise ValueError("Choose a .fbx model")
    plain(source)
    plain(blender)
    plain(out.parent, directory=True)
    if out.exists():
        raise ValueError("Choose a fresh output directory")
    with source.open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    if not (raw.startswith(FBX_MAGIC) and len(raw) > len(FBX_MAGIC) + 4):
        raise ValueError("Expected binary FBX, not ASCII FBX or another file type")
    if len(raw) > MAX_INPUT:
        raise ValueError("FBX exceeds the 16 MiB authoring limit")
    with tempfile.TemporaryDirectory(prefix="windsbay-fbx-", dir=out.parent) as temp:
        stage = Path(temp)
        copied = stage / "model.fbx"
        glb = stage / "normalized.glb"
        copied.write_bytes(raw)
        command = [str(blender), "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "2", "--python", str(BRIDGE),
                   "--", str(copied), str(glb)]
        result = subprocess.run(command, cwd=stage, capture_output=True, timeout=90,
                                encoding="utf-8", errors="replace")
        marker = re.search(r"(?m)^WB_FBX_BRIDGE_OK Blender=(\S+)", result.stdout)
        if result.returncode or not marker:
            error = next((line.split("WindsBay FBX: ", 1)[-1] for line in
                          (result.stderr + "\n" + result.stdout).splitlines()
                          if "ValueError: WindsBay FBX: " in line),
                         "Blender could not import this FBX; use a single static mesh with UVs")
            raise ValueError(error)
        staged = stage / "checked"
        mesh = import_mesh(glb, staged, asset)
        report = {"importProfile": "static-fbx-v1", "blender": marker[1],
                  "fbxSHA256": hashlib.sha256(raw).hexdigest(),
                  "intermediateGLBSHA256": mesh["sourceSHA256"], **mesh}
        (staged / "fbx-provenance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        shutil.copyfile(glb, staged / "normalized.glb")
        # No default model is overwritten. On Windows os.rename refuses an existing directory.
        staged.rename(out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--asset-id", required=True)
    parser.add_argument("--blender", type=Path, required=True)
    p = parser.parse_args()
    try:
        report = build_fbx(p.source, p.output, p.asset_id, p.blender)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(2, f"FBX import failed: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
