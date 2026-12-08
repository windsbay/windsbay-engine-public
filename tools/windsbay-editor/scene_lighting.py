"""Author complete native D3D11 lighting configurations on editable scenes."""
import re

from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

LIGHTING_PATH = "resource/environment/windsbay.lighting.json"
PROFILES = ("legacy", "day", "dusk", "day-low", "overcast", "coastal-day")
FEATURES = {
    "sunShadows": "d3d11_shadows",
    "contactShadows": "d3d11_contact_shadows",
    "harborWater": "d3d11_water",
    "harborShore": "d3d11_harbor_shore",
}
OWNED = re.compile(rb"^[ \t]*(?:" + b"|".join(key.encode("ascii") for key in
                   ("d3d11_lighting", *FEATURES.values())) + rb")[ \t]*=", re.I)


def validated_lighting(data):
    check_version(data, "lightingSchemaVersion")
    exact_fields(data, {"lightingSchemaVersion", "profile", *FEATURES}, LIGHTING_PATH)
    if data["profile"] not in PROFILES:
        raise ProjectError("Unsupported native D3D11 lighting profile.")
    if any(type(data[field]) is not bool for field in FEATURES):
        raise ProjectError("Lighting features must be true or false.")
    if data["profile"] == "legacy" and any(data[field] for field in FEATURES):
        raise ProjectError("The legacy lighting profile does not support scene lighting features.")
    if data["harborShore"] and not data["harborWater"]:
        raise ProjectError("Harbor shore lighting requires harbor water.")
    return data


def read_lighting(root):
    path = root / LIGHTING_PATH
    if existing(path.parent):
        require_plain(root / "resource", directory=True)
        require_plain(path.parent, directory=True)
    if not existing(path):
        return None
    data, _ = read_json(path)
    return validated_lighting(data)


def configure_lighting(project, profile, **features):
    project.require_editable()
    data = validated_lighting(dict(lightingSchemaVersion=1, profile=profile, **features))
    target = project.root / LIGHTING_PATH
    with locked_project(project.root):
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
