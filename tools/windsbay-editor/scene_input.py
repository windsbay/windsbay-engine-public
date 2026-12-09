"""Per-project bindings for the two supported stock native input actions."""
import re
from pathlib import Path

from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes, locked_project,
    read_json, replace_bytes, require_plain,
)
from scene_camera import _CONTROL_REPLACES

INPUT_PATH = "resource/environment/windsbay.input.json"
_CONTROL = "program/editor_scene.c"
_DEFAULT = {"interact": "E", "forward": "W"}
_FIXED = frozenset("ADS")
_STOCK_DECL = "int editorInteractHeld;"
_MARKER = "// WB_EDITOR_INPUT_V1"
_PROVIDERS = (
    ("interact = WindsBayHeldKey(69);", "interact = WindsBayHeldKey(editorBoundInteractKey);"),
    ("forward = WindsBayHeldKey(87) -", "forward = WindsBayHeldKey(editorBoundForwardKey) -"),
)
_GENERATED = re.compile(
    r"(?m)^// WB_EDITOR_INPUT_V1\nint editorBoundInteractKey = ([6-9]\d);"
    r"\nint editorBoundForwardKey = ([6-9]\d);$"
)


def validate_input(data):
    check_version(data, "inputSchemaVersion")
    exact_fields(data, {"inputSchemaVersion", *_DEFAULT}, INPUT_PATH)
    bindings = [data[k] for k in _DEFAULT]
    if not all(isinstance(value, str) and re.fullmatch(r"[A-Z]", value) for value in bindings):
        raise ProjectError("Stock input requires one physical A-Z key per supported action.")
    if len(set(bindings)) != len(bindings) or any(value in _FIXED for value in bindings):
        raise ProjectError("Project input key collision: Interact and Forward must differ and cannot use fixed A, D or S.")
    return data


def read_input(root):
    path = root / INPUT_PATH
    if existing(path.parent):
        require_plain(root / "resource", directory=True)
        require_plain(path.parent, directory=True)
    if existing(path):
        return validate_input(read_json(path)[0])
    return None


def stock_variants():
    template = Path(__file__).with_name("template") / _CONTROL
    original = template.read_text(encoding="utf-8-sig")
    camera = original
    for anchor in _CONTROL_REPLACES:
        if camera.count(anchor) != 1:
            raise ProjectError("Stock input runtime anchors do not match the shipped controller.")
        camera = camera.replace(anchor, anchor.replace("2.62", "wbStartViewYaw"))
    return original, camera


def runtime_input_script(root, data):
    path = root / _CONTROL
    if data is None and not existing(path):
        return None
    require_plain(root / "program", directory=True)
    require_plain(path)
    if data is None:
        # Keep old custom controllers outside this feature. Only our stock
        # marker near the header calls for removing a detached generated map.
        with path.open("rb") as source_file:
            if _MARKER.encode("ascii") not in source_file.read(256):
                return None
    if path.stat().st_size > 64 * 1024:
        raise ProjectError("Project input requires a small stock editor_scene.c controller.")
    raw = path.read_bytes()
    # Compare complete normalized controller bytes, not a few text anchors in
    # an arbitrary gameplay script. Only the exact stock/camera variants qualify.
    source = raw.decode("utf-8-sig").replace("\r\n", "\n")
    matches = tuple(_GENERATED.finditer(source))
    if _MARKER in source:
        if source.count(_MARKER) != 1 or len(matches) != 1:
            raise ProjectError("Invalid generated stock input metadata.")
        block = matches[0]
        validate_input({"inputSchemaVersion": 1, **{
            action: chr(int(vk)) for action, vk in zip(_DEFAULT, block.groups(), strict=True)
        }})
        source = source.replace("\n" + block.group(), "", 1)
        for old, bound in _PROVIDERS:
            if source.count(bound) != 1:
                raise ProjectError("Invalid generated stock input provider.")
            source = source.replace(bound, old, 1)
    if source not in stock_variants():
        raise ProjectError("Project input authoring requires the supported stock editor_scene.c controller.")
    if data is not None and any(data[k] != value for k, value in _DEFAULT.items()):
        declarations = (_STOCK_DECL + "\n" + _MARKER +
                        f"\nint editorBoundInteractKey = {ord(data['interact'])};" +
                        f"\nint editorBoundForwardKey = {ord(data['forward'])};")
        source = source.replace(_STOCK_DECL, declarations, 1)
        for old, bound in _PROVIDERS:
            source = source.replace(old, bound, 1)
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return source.replace("\n", newline).encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")


def configure_input(project, *, interact=None, forward=None, reset=False):
    project.require_editable()
    if reset and (interact is not None or forward is not None):
        raise ProjectError("Choose either --reset or one or more project input keys.")
    if not reset and interact is None and forward is None:
        raise ProjectError("Provide --interact, --forward or --reset.")
    path = project.root / INPUT_PATH
    with locked_project(project.root):
        current = read_input(project.root)
        data = {"inputSchemaVersion": 1, **_DEFAULT}
        if not reset:
            if current is not None:
                data.update(current)
            for key, value in (("interact", interact), ("forward", forward)):
                if value is not None:
                    # Only ASCII lower-case equivalents are allowed; never uppercase
                    # multi-byte locale lookalikes or Unicode case-folded names.
                    if not re.fullmatch(r"[A-Za-z]", value):
                        raise ProjectError("Stock input requires one physical A-Z key per supported action.")
                    data[key] = value.upper()
        validate_input(data)
        runtime_input_script(project.root, data)
        require_plain(project.root / "resource", directory=True)
        path.parent.mkdir(exist_ok=True)
        require_plain(path.parent, directory=True)
        had = existing(path)
        if had:
            require_plain(path)
        content = json_bytes(data)
        if not had or path.read_bytes() != content:
            replace_bytes(path, content, exclusive=not had)
    return data


def show_input(project):
    project.require_editable()
    authored = read_input(project.root)
    # Reporting the stored mapping is independent of altering the project.
    return {"authored": authored, "effective": (
        {key: authored[key] for key in _DEFAULT} if authored is not None else dict(_DEFAULT)
    ), "fixed": {"left": "A", "right": "D", "back": "S", "exit": "Escape"}}


def apply_staged_input(root):
    source = runtime_input_script(root, read_input(root))
    if source is not None:
        (root / _CONTROL).write_bytes(source)
