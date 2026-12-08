"""A checked authored start camera for the native editor runtime skeleton."""
import math
import re

from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

CAMERA_PATH = "resource/environment/windsbay.camera.json"
_WORLD = "program/editor_world.c"
_CONTROL = "program/editor_scene.c"
_DEFAULT_GLOBALS = "float editorViewX = -4.25;\nfloat editorViewZ = 5.2;"
_DEFAULT_VIEW = "return WindsBaySetView(editorViewX, 4.35, editorViewZ, 0.41, 2.62);"
_AUTHORED_VIEW = "return WindsBaySetView(editorViewX, wbStartViewY, editorViewZ, wbStartViewPitch, wbStartViewYaw);"
_NUM = r"-?\d+\.\d{8}"
_VARIABLES = ("editorViewX", "editorViewZ", "wbStartViewY", "wbStartViewPitch", "wbStartViewYaw")
_MARKED_GLOBALS = re.compile(r"(?m)^// WB_START_CAMERA_V1\n" +
    "\n".join(rf"float {key} = {_NUM};" for key in _VARIABLES) + "$")
_CONTROL_REPLACES = (
    "editorViewX = editorViewX + 2.5 * dt * (cos(2.62) * sideways + sin(2.62) * forward);",
    "editorViewZ = editorViewZ + 2.5 * dt * (0.0 - sin(2.62) * sideways + cos(2.62) * forward);",
    'Event("WindsBayEditorRequestInteract", "fff", editorViewX + 6.0 * sin(2.62),\n'
    '            0.64, editorViewZ + 6.0 * cos(2.62));',
)


def _number(value, lo, hi):
    return type(value) in (float, int) and lo <= value <= hi


def validate_camera(data):
    check_version(data, "cameraSchemaVersion")
    exact_fields(data, {"cameraSchemaVersion", "position", "pitchDegrees", "yawDegrees", "distance"}, CAMERA_PATH)
    xyz = data["position"]
    if not isinstance(xyz, list) or len(xyz) != 3 or not all(_number(v, -1000, 1000) for v in xyz):
        raise ProjectError("Start camera needs finite XYZ coordinates within -1000..1000.")
    if not _number(data["pitchDegrees"], -80, 80) or not _number(data["yawDegrees"], -180, 180):
        raise ProjectError("Start camera needs pitch -80..80 and yaw -180..180 degrees.")
    if not _number(data["distance"], 1, 45):
        raise ProjectError("Start camera orbit distance must be 1..45.")
    return {**data, "position": list(map(float, xyz)),
            **{k: float(data[k]) for k in ("pitchDegrees", "yawDegrees", "distance")}}


def read_start_camera(root):
    path = root / CAMERA_PATH
    if existing(path.parent):
        require_plain(root / "resource", directory=True)
        require_plain(path.parent, directory=True)
    return validate_camera(read_json(path)[0]) if existing(path) else None


def runtime_camera_scripts(root, data):
    # Only use known stock anchors or this version's exact generated markers.
    # Older supported projects and a project reopened from ZIP are both safe.
    x, y, z = data["position"]
    pitch, yaw = (math.radians(data[key]) for key in ("pitchDegrees", "yawDegrees"))
    output = {}
    for relative in (_WORLD, _CONTROL):
        path = root / relative
        require_plain(root / "program", directory=True)
        require_plain(path)
        raw = path.read_bytes()
        source = raw.decode("utf-8-sig").replace("\r\n", "\n")
        if relative == _WORLD:
            generated = "// WB_START_CAMERA_V1\n" + "\n".join(
                f"float {key} = {value:.8f};" for key, value in zip(_VARIABLES, (x, z, y, pitch, yaw)))
            if source.count(_DEFAULT_GLOBALS) == 1 and source.count(_DEFAULT_VIEW) == 1 and not _MARKED_GLOBALS.search(source):
                source = source.replace(_DEFAULT_GLOBALS, generated).replace(_DEFAULT_VIEW, _AUTHORED_VIEW)
            elif source.count(_AUTHORED_VIEW) == 1 and len(_MARKED_GLOBALS.findall(source)) == 1:
                source = _MARKED_GLOBALS.sub(generated, source)
            else:
                raise ProjectError("Start camera is unavailable: the project uses an unsupported custom editor_world.c.")
        elif all(source.count(old) == 1 for old in _CONTROL_REPLACES):
            for old in _CONTROL_REPLACES:
                source = source.replace(old, old.replace("2.62", "wbStartViewYaw"))
        elif not all(source.count(old.replace("2.62", "wbStartViewYaw")) == 1 for old in _CONTROL_REPLACES):
            raise ProjectError("Start camera is unavailable: the project uses an unsupported custom editor_scene.c.")
        nl = "\r\n" if b"\r\n" in raw else "\n"
        output[path] = source.replace("\n", nl).encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
    return output


def configure_start_camera(project, data):
    project.require_editable()
    data = validate_camera({"cameraSchemaVersion": 1, **data})
    target = project.root / CAMERA_PATH
    with locked_project(project.root):
        runtime_camera_scripts(project.root, data)
        require_plain(project.root / "resource", directory=True)
        target.parent.mkdir(exist_ok=True)
        require_plain(target.parent, directory=True)
        had = existing(target)
        if had:
            require_plain(target)
        content = json_bytes(data)
        if not had or target.read_bytes() != content:
            replace_bytes(target, content, exclusive=not had)
    return data


def apply_staged_start_camera(root):
    data = read_start_camera(root)
    if data is not None:
        for path, content in runtime_camera_scripts(root, data).items():
            path.write_bytes(content)
