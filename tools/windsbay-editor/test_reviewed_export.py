"""Exercise scene export through the real EditorWindow action with a supplied QA fixture.

Run on Windows: python -B -X utf8 test_reviewed_export.py STOCK_PROJECT
QUALIFIED_RELEASE STOCK_LAUNCHER NEW_WORK_DIRECTORY. No Tk window or runtime
launch. Use a disposable fixture with one authored object and a second model.
"""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
import sys
import types
from unittest.mock import patch
import zipfile

from editor_ui import EditorWindow
from project_model import EXTENSION, SCENE, Project, ProjectError, locked_project
import project_export
import services
from verify_export import verify_export


def run(fixture, release, launcher, work):
    work.mkdir()
    source = work / "source"
    shutil.copytree(fixture, source)
    target = source / SCENE
    original = target.read_bytes()
    project = Project(source)
    model = next(m for m in sorted(project.models) if m != project.objects[0].model)
    project.add("draft", model, 1, 0, 0)
    draft = project.scene_data()
    assert project.undo() and project.redo() and project.scene_data() == draft
    status = types.SimpleNamespace(set=lambda _value: None)
    root = types.SimpleNamespace(update_idletasks=lambda: None)
    checks = []

    def window(project):
        return types.SimpleNamespace(current=lambda: project, root=root, status=status,
                                     release=release, launcher=launcher)

    def publish(name, scene=project):
        return EditorWindow.export_to(window(scene), work / (name + ".zip"))

    def fail(name, error, marker=None, scene=project):
        try:
            publish(name, scene)
        except error as ex:
            if marker is not None:
                assert marker in str(ex), (name, str(ex))
        else:
            raise AssertionError(f"Unexpected export success: {name}")
        assert not (work / (name + ".zip")).exists()
        assert not list(work.glob(".windsbay-export-*.tmp"))
        checks.append(name)

    draft_receipt = publish("draft")
    with zipfile.ZipFile(draft_receipt["path"]) as archive:
        assert json.loads(archive.read("project/" + SCENE)) == draft
    verify_export(Path(draft_receipt["path"]), draft_receipt["sha256"])
    assert target.read_bytes() == original and project.dirty
    assert project.can_undo and not project.can_redo
    checks.append("draft-keeps-disk-history")
    assert project.undo() and project.can_redo
    undo = publish("undo")
    with zipfile.ZipFile(undo["path"]) as archive:
        assert json.loads(archive.read("project/" + SCENE)) == project.scene_data()
    verify_export(Path(undo["path"]), undo["sha256"])
    assert project.can_redo and project.redo() and project.scene_data() == draft
    checks.append("undo-export-preserves-redo-and-readback")
    assert project.undo()
    project.add("different", model, -1, 0, 0)
    assert not project.can_redo and project.dirty
    checks.append("new-edit-invalidates-redo")

    # An independently opened editor saves before the stale GUI tries export.
    newer = Project(source)
    newer.add("outside", model, 2, 0, 0)
    newer.save()
    concurrent = target.read_bytes()
    fail("early-external-save", ProjectError, "changed on disk")
    assert target.read_bytes() == concurrent
    assert project.dirty and project.can_undo
    project.reload()
    assert project.scene_data() == newer.scene_data()
    target.unlink()
    fail("deleted-source-scene", ProjectError, "changed on disk")
    target.write_bytes(concurrent)
    with locked_project(source):
        fail("busy-project-lock", ProjectError)
        assert (source / ".windsbay-editor.lock").is_file()
    assert not (source / ".windsbay-editor.lock").exists()

    # Real late archive path: write an actual new editor revision after the Zip
    # is fully written/hashed but before the guarded publish callback is entered.
    raw_hash = project_export._hash_file
    late = []

    def race(path, *args, **kwargs):
        result = raw_hash(path, *args, **kwargs)
        if path.name.startswith(".windsbay-export-") and path.suffix == ".tmp":
            assert not late
            subprocess.run(
                [sys.executable, "-B", str(Path(__file__).with_name("editor.py")),
                 "add", str(source), "late", model, "--position", "3", "0", "0"],
                capture_output=True, check=True, timeout=30,
            )
            late.append(target.read_bytes())
        return result

    with patch.object(project_export, "_hash_file", side_effect=race):
        fail("late-external-save", ProjectError, "changed on disk")
    assert len(late) == 1 and target.read_bytes() == late[0]
    assert not (source / ".windsbay-editor.lock").exists()
    project.reload()
    stale_staging = Project.materialize

    def change_staged(instance, dest):
        stale_staging(instance, dest)
        staged = Project(dest)
        staged.add("unreviewed", model, 4, 0, 0)
        staged.save()

    with patch.object(Project, "materialize", change_staged):
        fail("wrong-staged-scene", ProjectError, "differs from the reviewed export")

    # Last-moment existing destination must retain its original bytes.
    real_publication = services._export_publication
    occupied = work / "occupied.zip"

    @contextmanager
    def occupy(revision):
        occupied.write_bytes(b"untouched others' archive")
        with real_publication(revision):
            yield

    with patch.object(services, "_export_publication", occupy):
        try:
            publish("occupied")
        except FileExistsError:
            pass
        else:
            raise AssertionError("Overwrote an existing destination")
    assert occupied.read_bytes() == b"untouched others' archive"
    assert not list(work.glob(".windsbay-export-*.tmp"))
    assert not (source / ".windsbay-editor.lock").exists()
    checks.append("late-no-clobber")

    # Script-only remains exportable, but has a real "no scene present" base.
    legacy_root = work / "legacy-source"
    shutil.copytree(source, legacy_root)
    (legacy_root / SCENE).unlink()
    if (legacy_root / EXTENSION).exists():
        (legacy_root / EXTENSION).unlink()
    legacy = Project(legacy_root)
    assert not legacy.editable
    verify_export(Path(publish("script-only", legacy)["path"]))
    checks.append("script-only-export")
    (legacy_root / SCENE).write_bytes(late[0])
    fail("new-scene-appeared", ProjectError, "changed on disk", legacy)

    clean = publish("reopened", Project(source))
    verify_export(Path(clean["path"]), clean["sha256"])
    assert target.read_bytes() == late[0]
    assert not list(work.glob("windsbay-export-*"))
    checks.append("reopen-and-retry")
    return {"checks": checks, "draft": draft_receipt, "undo": undo, "reopened": clean}


if __name__ == "__main__":
    print(json.dumps(run(*map(Path, sys.argv[1:])), indent=2))
