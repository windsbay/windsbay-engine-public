"""Author complete native D3D11 lighting configurations on editable scenes."""
import re

from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

LIGHTING_PATH = "resource/environment/windsbay.lighting.json"
_UNPINNED = object()
PROFILES = ("legacy", "day", "dusk", "day-low", "overcast", "coastal-day")
SUN_KEY = "d3d11_sun_direction"
POINT_KEY = "d3d11_point_light"
FEATURES = {
    "sunShadows": "d3d11_shadows",
    "contactShadows": "d3d11_contact_shadows",
    "harborWater": "d3d11_water",
    "harborShore": "d3d11_harbor_shore",
}
OWNED = re.compile(rb"^[ \t]*(?:" + b"|".join(key.encode("ascii") for key in
                   ("d3d11_lighting", SUN_KEY, POINT_KEY, *FEATURES.values())) + rb")[ \t]*=", re.I)


def validated_lighting(data):
    check_version(data, "lightingSchemaVersion")
    fields = {"lightingSchemaVersion", "profile", *FEATURES}
    if "sunDirection" in data:
        fields.add("sunDirection")
    if "pointLight" in data:
        fields.add("pointLight")
    exact_fields(data, fields, LIGHTING_PATH)
    if data["profile"] not in PROFILES:
        raise ProjectError("Unsupported native D3D11 lighting profile.")
    if any(type(data[field]) is not bool for field in FEATURES):
        raise ProjectError("Lighting features must be true or false.")
    if data["profile"] == "legacy" and any(data[field] for field in FEATURES):
        raise ProjectError("The legacy lighting profile does not support scene lighting features.")
    if data["harborShore"] and not data["harborWater"]:
        raise ProjectError("Harbor shore lighting requires harbor water.")
    if "sunDirection" in data:
        if data["profile"] == "legacy" or any(data[field] for field in FEATURES):
            raise ProjectError("Authored sun direction requires a non-legacy direct-only lighting profile.")
        sun = data["sunDirection"]
        if (not isinstance(sun, list) or len(sun) != 3 or
                not all(type(v) in (float, int) and -1 <= v <= 1 for v in sun) or
                sun[1] < 0.001 or sum(v * v for v in sun) < 0.00001):
            raise ProjectError("Sun direction needs three finite X,Y,Z within [-1,1], pointing above the horizon.")
    if "pointLight" in data:
        if data["profile"] == "legacy" or any(data[field] for field in FEATURES):
            raise ProjectError("Authored point light requires a non-legacy direct-only lighting profile.")
        light = data["pointLight"]
        if not isinstance(light, dict):
            raise ProjectError("Point light needs position, radius, linearRgb and intensity.")
        exact_fields(light, {"position", "radius", "linearRgb", "intensity"}, LIGHTING_PATH)
        def number(value, lo, hi):
            return type(value) in (float, int) and lo <= value <= hi
        for key, lo, hi in (("position", -1000, 1000), ("linearRgb", 0, 1)):
            values = light[key]
            if not isinstance(values, list) or len(values) != 3 or not all(number(v, lo, hi) for v in values):
                raise ProjectError(f"Point light {key} needs three finite values within [{lo},{hi}].")
        if (max(light["linearRgb"]) < .001 or not number(light["radius"], .1, 100)
                or not number(light["intensity"], .01, 8)):
            raise ProjectError("Point light needs nonblack linear RGB, radius .1..100 and intensity .01..8.")
    return data


def _lighting_path(root):
    path = root / LIGHTING_PATH
    require_plain(root / "resource", directory=True)
    if existing(path.parent):
        require_plain(path.parent, directory=True)
    if existing(path):
        require_plain(path)
    return path


def read_lighting_snapshot(root):
    path = _lighting_path(root)
    if not existing(path):
        return None, None
    data, raw = read_json(path)
    return validated_lighting(data), raw


def read_lighting(root):
    return read_lighting_snapshot(root)[0]


def _lighting_bytes(path):
    if existing(path):
        require_plain(path)
        # Match the existing sidecar parser's bounded input.
        with path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ProjectError("Lighting settings are too large.")
        return raw
    return None


def restore_lighting_edit(project, expected, target):
    project.require_editable()
    with locked_project(project.root):
        project.require_history_scene_revision()
        path = _lighting_path(project.root)
        if _lighting_bytes(path) != expected:
            raise ProjectError("Lighting settings changed on disk; reload the project before retrying.")
        if target is None:
            # First stamped revision was the editor's own newly created file.
            path.unlink()
        else:
            path.parent.mkdir(exist_ok=True)
            require_plain(path.parent, directory=True)
            replace_bytes(path, target, exclusive=expected is None)


def configure_lighting(project, profile, *, sun_direction=None, point_light=None,
                       expected_bytes=_UNPINNED, record_history=False, **features):
    project.require_editable()
    data = dict(lightingSchemaVersion=1, profile=profile, **features)
    if sun_direction is not None:
        data["sunDirection"] = sun_direction
    if point_light is not None:
        if not isinstance(point_light, (list, tuple)) or len(point_light) != 8:
            raise ProjectError("Point light requires X Y Z radius R G B intensity.")
        data["pointLight"] = dict(position=list(point_light[:3]), radius=point_light[3],
                                  linearRgb=list(point_light[4:7]), intensity=point_light[7])
    data = validated_lighting(data)
    content = json_bytes(data)
    with locked_project(project.root):
        target = _lighting_path(project.root)
        before = _lighting_bytes(target)
        if expected_bytes is not _UNPINNED and before != expected_bytes:
            raise ProjectError("Lighting settings changed on disk; reload the project before retrying.")
        if before != content:
            # Applying the same validated settings must not rewrite arbitrary
            # formatting, consume another Undo entry, or disturb a redo branch.
            if before is not None and record_history and read_lighting(project.root) == data:
                return data
            target.parent.mkdir(exist_ok=True)
            require_plain(target.parent, directory=True)
            replace_bytes(target, content, exclusive=before is None)
            if record_history:
                project.record_lighting_edit(before, content)
    return data


def apply_staged_lighting(root):
    data = read_lighting(root)
    if data is None:
        return
    path = root / "engine.ini"
    original = path.read_bytes()
    bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
    text = original[len(bom):]
    newline = b"\r\n" if b"\r\n" in text else b"\n"
    keys = [("d3d11_lighting", data["profile"])]
    keys.extend((key, int(data[field])) for field, key in FEATURES.items())
    if "sunDirection" in data:
        # Preserve numeric precision and give the native bootstrap one complete value.
        keys.append((SUN_KEY, ",".join(format(value, ".9g") for value in data["sunDirection"])))
    if "pointLight" in data:
        point = data["pointLight"]
        values = (*point["position"], point["radius"], *point["linearRgb"], point["intensity"])
        keys.append((POINT_KEY, ",".join(format(value, ".9g") for value in values)))
    # Replace managed global keys only on the staged copy; leave named sections,
    # other settings and their comments untouched. Re-staging an export is stable.
    lines = []
    global_part = True
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith(b"["):
            global_part = False
        if not global_part or not OWNED.match(line):
            lines.append(line)
    settings = b"".join(f"{key} = {value}".encode("ascii") + newline for key, value in keys)
    path.write_bytes(bom + settings + b"".join(lines))
