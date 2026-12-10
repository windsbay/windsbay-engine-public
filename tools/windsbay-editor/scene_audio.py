"""Optional one-shot WAV audio on native trigger edges and named animation events."""
import re
import struct
import wave

from project_model import (
    BASENAME, ProjectError, check_version, exact_fields, existing, json_bytes, locked_project,
    read_json, replace_bytes, require_plain,
)
from scene_triggers import read_scene_triggers

AUDIO_PATH = "resource/triggers/windsbay.audio.json"
MAX_CUES = 16
_EVENT = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_FILE = re.compile(r"resource/sounds/([a-z][a-z0-9_-]{0,47}\.wav)")


def cue_key(row):
    if "object" in row or "event" in row:
        return "clip", row.get("object"), row.get("event")
    return "edge", row.get("trigger"), row.get("phase")


class _CueWavError(ProjectError):
    def __init__(self, path, detail):
        self.resource = path
        super().__init__(detail)


def validate_wav(root, relative):
    # Narrow authoring profile: uncompressed little-endian PCM, bounded
    # one-shots in the existing sound resource root. No conversion/import.
    filename = _FILE.fullmatch(relative) if isinstance(relative, str) else None
    if not filename:
        raise ProjectError("Use a lowercase PCM WAV directly in resource/sounds.")
    require_plain(root / "resource", directory=True)
    require_plain(root / "resource/sounds", directory=True)
    path = root / relative
    require_plain(path)
    size = path.stat().st_size
    try:
        with path.open("rb") as raw:
            header = raw.read(12)
            if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE" or struct.unpack("<I",header[4:8])[0] + 8 != size:
                raise ValueError("RIFF/WAVE file length does not match.")
            raw.seek(0)
            with wave.open(raw, "rb") as stream:
                channels, width, rate, frames, compression, _ = stream.getparams()
                if not (compression == "NONE" and width == 2 and channels in (1, 2)
                        and 8000 <= rate <= 48000 and 0 < frames <= rate * 15):
                    raise ValueError("Expected 16-bit mono/stereo PCM at 8-48 kHz, up to 15 seconds.")
                if len(stream.readframes(frames + 1)) != frames * channels * width:
                    raise ValueError("PCM sample data is incomplete or not frame-aligned.")
    except (ValueError, EOFError, wave.Error, struct.error) as error:
        raise ProjectError(f"Invalid scene WAV {relative}: {error}") from error


def _event_resolver(root, zones, objects, transitions=None, describe=None):
    # Build only when a clip cue is present; old edge-only authoring never
    # requires a clip reader and keeps the original descriptor/code shape.
    from scene_bindings import descriptors
    from scene_clip_transitions import resolve_transitions

    indexed = {obj.id: obj for obj in objects}
    cache = {}
    describe = describe or (lambda item: descriptors(root, item))

    def event_exists(object_id, event):
        nonlocal transitions
        item = indexed.get(object_id)
        if item is None or not item.clip:
            return False
        if object_id not in cache:
            if transitions is None:
                transitions = resolve_transitions(root, objects, zones=zones, describe=describe)
            states = [item]
            if object_id in transitions:
                states.append(transitions[object_id][1])
            cache[object_id] = {cue for state in states for _, cue in describe(state)[3]}
        return event in cache[object_id]
    return event_exists


def parse_cue(root, row, modes, checked, event_exists):
    if not isinstance(row, dict):
        raise ProjectError("A scene audio cue must be an object.")
    category, key, match = cue_key(row)
    if category == "clip":
        exact_fields(row, {"object", "event", "wav", "gain"}, AUDIO_PATH)
        if (not isinstance(key, str) or not BASENAME.fullmatch(key) or not isinstance(match, str)
                or not _EVENT.fullmatch(match) or not event_exists(key, match)):
            raise ProjectError("Clip audio requires an existing bound object and authored event in its reachable clips.")
    else:
        exact_fields(row, {"trigger", "phase", "wav", "gain"}, AUDIO_PATH)
        if not isinstance(key, str) or key not in modes:
            raise ProjectError("Scene audio references an unknown trigger.")
        if match not in ("enter", "exit") or (match == "exit" and modes[key] == "once"):
            raise ProjectError("Scene audio uses enter/exit; once triggers do not emit exit.")
    wav, gain = row["wav"], row["gain"]
    if type(gain) not in (int, float) or not 0 < gain <= 1:
        raise ProjectError("Audio gain must be greater than 0 and at most 1.")
    if not isinstance(wav, str) or wav not in checked:
        try:
            validate_wav(root, wav)
        except FileNotFoundError as error:
            # Expose the portable authored path in preflight, not the
            # machine-specific filesystem name of the missing component.
            raise _CueWavError(wav, "Referenced PCM WAV is missing.") from error
        except (OSError, ValueError) as error:
            if isinstance(wav, str) and _FILE.fullmatch(wav):
                raise _CueWavError(wav, str(error)) from error
            raise
        checked.add(wav)
    return {**row, "gain": float(gain)}


def _document(root):
    path = root / AUDIO_PATH
    if not existing(path.parent):
        return ()
    require_plain(root / "resource", directory=True)
    require_plain(path.parent, directory=True)
    if not existing(path):
        return ()
    document, _ = read_json(path)
    check_version(document, "audioSchemaVersion")
    exact_fields(document, {"audioSchemaVersion", "cues"}, AUDIO_PATH)
    cues = document["cues"]
    if not isinstance(cues, list) or len(cues) > MAX_CUES:
        raise ProjectError(f"At most {MAX_CUES} scene audio cues are supported.")
    return cues


def _cue_issue(row, error):
    is_wave = isinstance(error, _CueWavError)
    issue = {"object": None, "resource": error.resource if is_wave else AUDIO_PATH,
             "detail": str(error), "kind": "audio-wav" if is_wave else "audio-cue"}
    if isinstance(row, dict):
        category, target, phase = cue_key(row)
        if isinstance(target, str) and BASENAME.fullmatch(target):
            if category == "clip":
                issue["object"] = target
                if isinstance(phase, str) and _EVENT.fullmatch(phase):
                    issue["event"] = phase
            else:
                issue["trigger"] = target
                if phase in ("enter", "exit"):
                    issue["phase"] = phase
    return issue


def _validated(root, entries, zones, objects, transitions=None, describe=None, *, issues=None):
    modes = {zone["id"]: zone["mode"] for zone in zones}
    checked = set()
    event_exists = _event_resolver(root, zones, objects, transitions, describe)
    parsed = []
    for row in entries:
        try:
            parsed.append(parse_cue(root, row, modes, checked, event_exists))
        except (OSError, ValueError, KeyError, TypeError) as error:
            if issues is None:
                raise
            issues.append(_cue_issue(row, error))
    # One strict validator drives both packaging and the read-only report.
    # A bad cue must not hide an independent problem on another binding.
    result = tuple(sorted(parsed, key=cue_key))
    seen = set()
    for cue in result:
        key = cue_key(cue)
        if key in seen:
            error = ProjectError("An object event or trigger edge may have only one matching audio cue.")
            if issues is None:
                raise error
            issues.append(_cue_issue(cue, error))
        seen.add(key)
    return result


def scene_audio_issues(root, zones, objects=(), *, describe=None, transitions=None):
    issues = []
    _validated(root, _document(root), zones, objects, transitions, describe, issues=issues)
    return issues


def read_scene_audio(root, zones, objects=(), *, transitions=None, describe=None):
    return _validated(root, _document(root), zones, objects, transitions, describe)


def configure_audio(project, target, match, *, wav=None, gain=None, replace_existing=False, remove=False, clip=False):
    project.require_editable()
    root = project.root
    path = root / AUDIO_PATH
    category = "clip" if clip else "edge"
    key = category, target, match
    with locked_project(root):
        saved = type(project)(root)
        zones = read_scene_triggers(root)
        existing_file = existing(path)
        # Removal also repairs an invalid/deleted source WAV or event:
        # only validate the rows that survive the requested deletion.
        entries = _document(root)
        matched = [row for row in entries if isinstance(row, dict) and cue_key(row) == key]
        if len(matched) > 1:
            raise ProjectError("Expected exactly one matching authored audio cue.")
        if remove and not matched:
            raise ProjectError("No matching scene audio cue to remove.")
        if not remove and bool(matched) != replace_existing:
            raise ProjectError("Audio cue already exists; use --replace-existing." if matched else "No matching cue to replace.")
        kept = [row for row in entries if not matched or row is not matched[0]]
        if not remove:
            row = dict(object=target, event=match) if clip else dict(trigger=target, phase=match)
            kept.append(dict(row, wav=wav, gain=gain))
        if len(kept) > MAX_CUES:
            raise ProjectError(f"At most {MAX_CUES} scene audio cues are supported.")
        cues = _validated(root, kept, zones, saved.objects)
        require_plain(root / "resource", directory=True)
        path.parent.mkdir(exist_ok=True)
        require_plain(path.parent, directory=True)
        content = json_bytes(dict(audioSchemaVersion=1, cues=list(cues)))
        if not existing_file or path.read_bytes() != content:
            replace_bytes(path, content, exclusive=not existing_file)
    return {"resource": AUDIO_PATH, "cues": list(cues)}


def audio_dependencies(cues):
    return {AUDIO_PATH, *(row["wav"] for row in cues)} if cues else set()


def audio_script_calls(cues):
    lines = []
    for row in cues:
        # A path separator bypasses the legacy alias lookup (which can map
        # arbitrary filenames). Dot stays inside the validated sounds root.
        filename = "." + chr(92) + row["wav"].split("/")[-1]
        category, target, match = cue_key(row)
        add = "WBEditorAddClipAudioCue" if category == "clip" else "WBEditorAddAudioCue"
        lines.append(f'    {add}("{target}", "{match}", "{filename}", {row["gain"]:.8f});')
    if any(cue_key(row)[0] == "edge" for row in cues):
        lines.append('    SetEventHandler("WindsBayEditorTrigger", "WBEditorReadAudioEdge", 0);')
    if any(cue_key(row)[0] == "clip" for row in cues):
        lines.append('    SetEventHandler("WindsBayEditorClipEvent", "WBEditorReadAudioClipEvent", 0);')
    return lines


AUDIO_RUNTIME = """
object wbSceneSound;
int wbSceneSoundReady;
int wbSceneAudioCount;
string wbSceneAudioZone[16];
string wbSceneAudioPhase[16];
string wbSceneAudioWav[16];
float wbSceneAudioGain[16];
int wbSceneAudioVoice[16];

void WBEditorAddAudioCue(string zone, string phase, string file, float gain)
{
    int slot;
    slot = wbSceneAudioCount;
    if (slot >= 16) return;
    wbSceneAudioZone[slot] = zone;
    wbSceneAudioPhase[slot] = phase;
    wbSceneAudioWav[slot] = file;
    wbSceneAudioGain[slot] = gain;
    wbSceneAudioCount++;
}

void WBEditorStopAudioCue(int slot)
{
    int voice;
    voice = wbSceneAudioVoice[slot];
    wbSceneAudioVoice[slot] = 0;
    // Zero and -1 are special native handles; never perform a global stop.
    if (voice == 0 || voice == -1) return;
    if (SendMessage(&wbSceneSound, "ll", 77009, voice) != 0)
        SendMessage(&wbSceneSound, "lll", 77004, voice, 0);
}

void WBEditorUnloadAudio()
{
    int slot;
    if (wbSceneSoundReady != 0)
    {
        for (slot = 0; slot < wbSceneAudioCount; slot++) WBEditorStopAudioCue(slot);
        DeleteClass(wbSceneSound);
        wbSceneSoundReady = 0;
    }
    wbSceneAudioCount = 0;
}

void WBEditorReadAudioEdge()
{
    string zone;
    string cue;
    string phase;
    int slot;
    int voice;
    zone = GetEventData();
    cue = GetEventData();
    phase = GetEventData();
    for (slot = 0; slot < wbSceneAudioCount; slot++)
    {
        if (wbSceneAudioZone[slot] == zone && wbSceneAudioPhase[slot] == phase)
        {
            if (wbSceneSoundReady == 0)
                wbSceneSoundReady = CreateEntity(&wbSceneSound, "sound");
            if (wbSceneSoundReady == 0)
            {
                Trace("WB_EDITOR_AUDIO_UNAVAILABLE zone=" + zone);
                return;
            }
            WBEditorStopAudioCue(slot);
            // Create paused, set authored FX gain, then resume only this voice.
            voice = SendMessage(&wbSceneSound, "lsllll", 77003, wbSceneAudioWav[slot], 4, 1, 1, 0);
            if (voice == 0 || voice == -1)
            {
                Trace("WB_EDITOR_AUDIO_UNAVAILABLE zone=" + zone);
                return;
            }
            SendMessage(&wbSceneSound, "llf", 77008, voice, wbSceneAudioGain[slot]);
            SendMessage(&wbSceneSound, "lll", 77012, voice, 0);
            wbSceneAudioVoice[slot] = voice;
            Trace("WB_EDITOR_AUDIO_PLAY zone=" + zone + " phase=" + phase + " file=" + wbSceneAudioWav[slot] +
                " gain=" + wbSceneAudioGain[slot] + " voice=" + voice);
            return;
        }
    }
}
"""

# Inject these additions only when the project chooses a clip-event cue. Edge-only
# projects retain the originally authored native script byte for byte.
_CLIP_AUDIO_RUNTIME = """
void WBEditorAddClipAudioCue(string objectId, string eventId, string file, float gain)
{
    int slot;
    slot = wbSceneAudioCount;
    if (slot >= 16) return;
    WBEditorAddAudioCue(objectId, eventId, file, gain);
    wbSceneAudioIsClip[slot] = 1;
}

void WBEditorReadAudioClipEvent()
{
    string objectId;
    string eventId;
    int frame;
    int slot;
    objectId = GetEventData();
    eventId = GetEventData();
    frame = GetEventData();
    for (slot = 0; slot < wbSceneAudioCount; slot++)
    {
        if (wbSceneAudioIsClip[slot] != 0 && wbSceneAudioZone[slot] == objectId && wbSceneAudioPhase[slot] == eventId)
        {
            WBEditorPlayAudioSlot(slot, " clip=" + objectId + " event=" + eventId + " frame=" + frame);
            return;
        }
    }
}
"""


def compile_audio_runtime(cues):
    if not any(cue_key(row)[0] == "clip" for row in cues):
        return AUDIO_RUNTIME
    old_reader = AUDIO_RUNTIME.index("void WBEditorReadAudioEdge")
    old_play = AUDIO_RUNTIME.index("            if (wbSceneSoundReady", old_reader)
    old_trace = AUDIO_RUNTIME.index('            Trace("WB_EDITOR_AUDIO_PLAY', old_play)
    play = "\n".join(line[8:] for line in AUDIO_RUNTIME[old_play:old_trace].splitlines())
    play = play.replace(' + zone);', ' + detail);').replace('UNAVAILABLE zone=', 'UNAVAILABLE')
    helper = ("void WBEditorPlayAudioSlot(int slot, string detail)\n{\n    int voice;\n" + play +
              '\n    Trace("WB_EDITOR_AUDIO_PLAY" + detail + " file=" + wbSceneAudioWav[slot] +\n'
              '        " gain=" + wbSceneAudioGain[slot] + " voice=" + voice);\n}\n\n')
    edge = AUDIO_RUNTIME[old_reader:old_play].replace("    int voice;\n", "").replace(
        "if (wbSceneAudioZone[slot]", "if (wbSceneAudioIsClip[slot] == 0 && wbSceneAudioZone[slot]")
    edge += '            WBEditorPlayAudioSlot(slot, " zone=" + zone + " phase=" + phase);\n            return;\n        }\n    }\n}\n'
    base = AUDIO_RUNTIME[:old_reader].replace("int wbSceneAudioCount;", "int wbSceneAudioCount;\nint wbSceneAudioIsClip[16];")
    base = base.replace("    wbSceneAudioZone[slot] = zone;", "    wbSceneAudioIsClip[slot] = 0;\n    wbSceneAudioZone[slot] = zone;")
    return base + helper + edge + _CLIP_AUDIO_RUNTIME
