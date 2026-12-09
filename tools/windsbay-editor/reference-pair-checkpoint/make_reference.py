"""Generate the paired-scene checkpoint reference in a new directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
sys.path.insert(0, str(EDITOR))
from project_export import _plain_path
from project_model import EXTENSION, MANIFEST, json_bytes, read_json


def itself(script, *args):
    run = subprocess.run([sys.executable, "-B", "-X", "utf8", str(script), *map(str, args)],
                         capture_output=True, encoding="utf-8", timeout=60)
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or run.stdout.strip())
    return json.loads(run.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    opt = parser.parse_args()
    if os.name != "nt":
        parser.error("The reference targets native Windows.")
    out = opt.destination.absolute()
    _plain_path(out.parent, directory=True)
    if os.path.lexists(out):
        parser.error("Choose a destination that does not exist.")
    with tempfile.TemporaryDirectory(prefix=".pair-checkpoint-", dir=out.parent) as temp:
        prepared = Path(temp) / "reference"
        previous = EDITOR / "reference-scene-pair"
        itself(previous / "make_pair.py", prepared)
        project = prepared / "Project"
        manifest, _ = read_json(project / MANIFEST)
        (project / MANIFEST).write_bytes(json_bytes({**manifest, "id": "windsbay-pair-checkpoint-reference"}))
        # Swap only the verified original sample extension in this just-created
        # temp tree. Never edit a user's existing scene or its saved data.
        original, _ = read_json(project / EXTENSION)
        reference, _ = read_json(previous / "extension" / EXTENSION)
        old_file = project / "program" / reference["script"]
        if original != reference or old_file.read_bytes() != (previous / "extension" / "program" / reference["script"]).read_bytes():
            raise RuntimeError("The fixed original scene-pair extension changed.")
        (project / EXTENSION).unlink()
        old_file.unlink()
        itself(EDITOR / "editor.py", "install-extension", project, HERE / "extension")
        if not itself(EDITOR / "editor.py", "check-scene", project)["ok"]:
            raise RuntimeError("The first-party paired checkpoint reference failed stock preflight.")
        hashes = {p.relative_to(prepared).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(prepared.rglob("*")) if p.is_file()}
        prepared.rename(out)
    print(json.dumps({"project": str(out/"Project"), "alternate": str(out/"Alternate.scene.json"),
                      "sourceFiles": hashes}, indent=2))


if __name__ == "__main__":
    main()
