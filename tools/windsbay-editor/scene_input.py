"""Project-local remapping of the existing stock controller actions."""
import re
from pathlib import Path

from project_model import (
    ProjectError, exact_fields, existing, json_bytes, locked_project, read_json,
    replace_bytes, require_plain,
)
from scene_camera import _CONTROL_REPLACES

INPUT_PATH = "resource/environment/windsbay.input.json"
_CONTROL = "program/editor_scene.c"
_DEFAULT = {"interact": "E", "forward": "W", "left": "A", "right": "D", "back": "S"}
_ACTIONS = {1: ("interact", "forward"), 2: tuple(_DEFAULT)}
_STOCK_DECL = "int editorInteractHeld;"
_MARKER = "// WB_EDITOR_INPUT_V"
_KEY_NAMES = {action: f"editorBound{action.capitalize()}Key" for action in _DEFAULT}
_PROVIDERS = {
    action: (f"WindsBayHeldKey({ord(key)})", f"WindsBayHeldKey({_KEY_NAMES[action]})")
    for action, key in _DEFAULT.items()
}
_GENERATED = {
    version: re.compile(
        rf"(?m)^{_MARKER}{version}"
        + "".join(rf"\nint {_KEY_NAMES[action]} = (6[5-9]|[78]\d|90);" for action in actions)
        + "$")
    for version, actions in _ACTIONS.items()
}


def validate_input(data):
    version = data.get("inputSchemaVersion")
    if type(version) is not int or version not in _ACTIONS:
        raise ProjectError("Unsupported stock input schema version.")
    actions = _ACTIONS[version]
    exact_fields(data, {"inputSchemaVersion", *actions}, INPUT_PATH)
    if any(not isinstance(value, str) or not re.fullmatch(r"[A-Z]", value)
           for value in (data[action] for action in actions)):
        raise ProjectError("Stock input requires one physical A-Z key per supported action.")
    bindings = {**_DEFAULT, **{action: data[action] for action in actions}}
    if len(set(bindings.values())) != len(bindings):
        raise ProjectError("Project input key collision: Interact, Forward, Left, Right and Back need distinct keys.")
    return data


def _effective(data):
    return {action: data.get(action, key) for action, key in _DEFAULT.items()}


def _document(bindings):
    version = (1 if all(bindings[action] == _DEFAULT[action] for action in ("left", "right", "back"))
               else 2)
    return validate_input({"inputSchemaVersion": version,
                           **{action: bindings[action] for action in _ACTIONS[version]}})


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


def _substitute(source, actions, *, restore=False):
    for action in actions:
        old, bound = _PROVIDERS[action]
        if restore:
            old, bound = bound, old
        if source.count(old) != 1:
            raise ProjectError(f"Invalid stock input provider for {action}.")
        source = source.replace(old, bound, 1)
    return source


def runtime_input_script(root, data):
    path = root / _CONTROL
    if data is None and not existing(path):
        return None
    require_plain(root / "program", directory=True)
    require_plain(path)
    if data is None:
        # Keep custom controllers outside this feature unless they use our marker.
        with path.open("rb") as source_file:
            if _MARKER.encode("ascii") not in source_file.read(256):
                return None
    if path.stat().st_size > 64 * 1024:
        raise ProjectError("Project input requires a small stock editor_scene.c controller.")
    raw = path.read_bytes()
    source = raw.decode("utf-8-sig").replace("\r\n", "\n")
    if _MARKER in source:
        matches = [(version, match) for version, pattern in _GENERATED.items()
                   for match in pattern.finditer(source)]
        if source.count(_MARKER) != 1 or len(matches) != 1:
            raise ProjectError("Invalid generated stock input metadata.")
        version, block = matches[0]
        actions = _ACTIONS[version]
        validate_input({"inputSchemaVersion": version, **{
            action: chr(int(vk)) for action, vk in zip(actions, block.groups(), strict=True)
        }})
        source = source.replace("\n" + block.group(), "", 1)
        source = _substitute(source, actions, restore=True)
    if source not in stock_variants():
        raise ProjectError("Project input authoring requires the supported stock editor_scene.c controller.")
    if data is not None:
        validate_input(data)
        if _effective(data) != _DEFAULT:
            version = data["inputSchemaVersion"]
            actions = _ACTIONS[version]
            if source.count(_STOCK_DECL) != 1:
                raise ProjectError("Stock input requires exactly one interaction edge state.")
            declarations = "\n".join(f"int {_KEY_NAMES[action]} = {ord(data[action])};" for action in actions)
            source = source.replace(_STOCK_DECL, f"{_STOCK_DECL}\n{_MARKER}{version}\n{declarations}", 1)
            source = _substitute(source, actions)
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return source.replace("\n", newline).encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")


def configure_input(project, *, interact=None, forward=None, left=None, right=None, back=None, reset=False):
    project.require_editable()
    updates = {action: key for action, key in (
        ("interact", interact), ("forward", forward), ("left", left), ("right", right), ("back", back)
    ) if key is not None}
    if reset and updates:
        raise ProjectError("Choose either --reset or one or more project input keys.")
    if not reset and not updates:
        raise ProjectError("Provide at least one of --interact, --forward, --left, --right, --back or --reset.")
    if any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z]", key) for key in updates.values()):
        raise ProjectError("Stock input requires one physical A-Z key per supported action.")
    path = project.root / INPUT_PATH
    with locked_project(project.root):
        current = read_input(project.root)
        bindings = dict(_DEFAULT) if reset or current is None else _effective(current)
        bindings.update({action: key.upper() for action, key in updates.items()})
        data = _document(bindings)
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
    return {"authored": authored, "effective": _effective(authored or {}), "fixed": {"exit": "Escape"}}


def apply_staged_input(root):
    source = runtime_input_script(root, read_input(root))
    if source is not None:
        (root / _CONTROL).write_bytes(source)

