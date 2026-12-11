"""Repeat a bounded stock D3D11 capture on one adapter; no FPS benchmark."""
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

from placement_fork import _stock_source
from project_export import _plain_path
from project_model import MANIFEST, ProjectError, json_bytes, rooted_files
from scene_resource_compare import _Fingerprints
from services import launch_saved_preview, require_native_frame

_COUNTERS = (
    "draws", "textured", "colored", "hud", "dx9_loaded", "shadow_casters", "contact_draws",
    "harbor_water_draws", "camera_culled", "stream_discard", "stream_append", "stream_allocations",
)
_FRAME = re.compile(r"WB_D3D11_FRAME " + " ".join(key + r"=(\d{1,10})" for key in _COUNTERS) + "$")
_PPM = re.compile(rb"P6\n([1-9][0-9]{0,4}) ([1-9][0-9]{0,4})\n255\n")
_MAX_RGB_BYTES = 64 * 1024 * 1024


def capture_profile(profile, adapter):
    profile = Path(profile)
    pictures = profile / "Screenshots"
    if not pictures.is_dir():
        raise ProjectError("Repeat preview needs exactly one native P6 capture, not a draw log alone.")
    _plain_path(pictures, directory=True)
    found = sorted(pictures.glob("*.ppm"))
    if len(found) != 1:
        raise ProjectError("Repeat preview needs exactly one native P6 capture per profile.")
    frame, = found
    bytes_on_disk = _plain_path(frame).st_size
    if bytes_on_disk > _MAX_RGB_BYTES:
        raise ProjectError("Native capture exceeds the diagnostic file read budget.")
    raw = frame.read_bytes()
    header = _PPM.match(raw)
    if header is None or len(raw) != bytes_on_disk:
        raise ProjectError("Invalid native packed RGB P6 capture.")
    width,height = map(int, header.groups())
    data = raw[header.end():]
    if len(data) != 3*width*height:
        raise ProjectError("Native RGB capture is truncated or has trailing data.")
    system = profile / "Logs/system.log"
    err = profile / "Logs/error.log"
    if _plain_path(err).st_size:
        raise ProjectError("Repeat preview failed; the native error log is not empty.")
    if _plain_path(system).st_size > 4*1024*1024:
        raise ProjectError("Native log exceeds the diagnostic file read budget.")
    renderer = require_native_frame(profile, adapter)
    raw_log = system.read_bytes()
    traces = [line.split("WB_D3D11_FRAME",1)[1] for line in raw_log.decode("utf-8").splitlines()
              if "WB_D3D11_FRAME" in line]
    records = [_FRAME.fullmatch("WB_D3D11_FRAME"+trail) for trail in traces]
    # On this stock diagnostic entry the renderer emits one first-draw row
    # and one more row when the script captures. Extra or missing rows make
    # the association ambiguous; do not treat a startup row as a capture.
    if len(records) != 2 or any(row is None for row in records):
        raise ProjectError("Expected exactly the first-draw and capture D3D11 counter records.")
    first,captured = (dict(zip(_COUNTERS,map(int,row.groups()),strict=True)) for row in records)
    if not first["draws"] or not captured["draws"] or first["dx9_loaded"] or captured["dx9_loaded"]:
        raise ProjectError("Capture counters do not show native D3D11 drawing without DX9.")
    return {"renderer":renderer,"width":width,"height":height,"capturePath":str(frame),
            "ppmSHA256":sha256(raw).hexdigest(),"pixelsSHA256":sha256(data).hexdigest(),
            "firstDrawCounters":first,"captureCounters":captured,"systemLogSHA256":sha256(raw_log).hexdigest()}


def compare_captures(first, second):
    for key,label in (("engineSHA256","runtime"),("stagedInputSHA256","materialized scene/resources"),
                      ("sourceSceneSHA256","saved scene"),("renderer","renderer/adapter"),
                      ("width","frame width"),("height","frame height"),("pixelsSHA256","RGB pixels"),
                      ("firstDrawCounters","first-draw counters"),("captureCounters","capture counters")):
        if first[key] != second[key]:
            raise ProjectError(f"Repeat preview differs in {label}; inspect the two diagnostic profiles.")


def _staged_inputs(stage):
    names = [MANIFEST, "engine.ini"]
    for group in ("program","resource"):
        names.extend(path.relative_to(stage).as_posix() for path in rooted_files(stage/group))
    reader = _Fingerprints(stage)
    return sha256(json_bytes({name:reader.read(name) for name in sorted(names)})).hexdigest()


def repeat_preview(project, release, launcher, destination, *, adapter):
    if adapter not in ("hardware", "warp"):
        raise ProjectError("Choose one explicit D3D11 adapter for both captures.")
    if os.name != "nt" or project.dirty or project.saved_data is None:
        raise ProjectError("Repeat preview requires a saved stock scene on Windows.")
    _stock_source(project)
    output = Path(destination).absolute()
    _plain_path(output.parent, directory=True)
    target = output.resolve()
    for boundary in (project.root,Path(release),Path(launcher)):
        boundary = boundary.resolve()
        if target.is_relative_to(boundary) or boundary.is_relative_to(target):
            raise ProjectError("Choose a new diagnostics folder outside source and runtime inputs.")
    output.mkdir()
    results = []
    for iteration in (1,2):
        process,details = launch_saved_preview(project,release,launcher,output,diagnostic=True,
                                               adapter=adapter,capture_evidence=True)
        try:
            code = process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            process.terminate();process.wait(timeout=5)
            raise ProjectError(f"Repeat preview run {iteration} timed out.")
        if code:
            raise ProjectError(f"Repeat preview run {iteration} returned {code}; see that profile.")
        frame = capture_profile(details["ProfileDirectory"],adapter)
        frame.update({"engineSHA256":_hash_runtime(Path(details["Executable"])),
                      "stagedInputSHA256":_staged_inputs(Path(details["SceneDirectory"])),
                      "sourceSceneSHA256":details["SavedSceneSHA256"],"profile":details["ProfileDirectory"],
                      "preview":details["PreviewDirectory"],"exitCode":code})
        results.append(frame)
    if results[0]["profile"] == results[1]["profile"]:
        raise ProjectError("Repeat preview must not reuse a runtime profile.")
    compare_captures(*results)
    return {"match":True,"adapter":adapter,"runs":results,"measuresFPS":False}


def _hash_runtime(path):
    _plain_path(path)
    with path.open("rb") as f:
        result = sha256()
        for block in iter(lambda:f.read(1024*1024), b""):
            result.update(block)
    return result.hexdigest()
