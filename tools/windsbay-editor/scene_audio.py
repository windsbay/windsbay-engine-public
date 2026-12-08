"""Optional authored one-shot WAV audio on existing native scene trigger edges."""
import re
import struct
import wave

from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes, locked_project,
    read_json, replace_bytes, require_plain,
)
from scene_triggers import read_scene_triggers

AUDIO_PATH = "resource/triggers/windsbay.audio.json"
MAX_CUES = 16
_FILE = re.compile(r"resource/sounds/([a-z][a-z0-9_-]{0,47}\.wav)")


def cue_key(row):
    return row["trigger"], row["phase"]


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


def parse_cue(root, row, modes, checked):
    if not isinstance(row, dict):
        raise ProjectError("A scene audio cue must be an object.")
    exact_fields(row, {"trigger", "phase", "wav", "gain"}, AUDIO_PATH)
    key, phase, wav, gain = (row[k] for k in ("trigger", "phase", "wav", "gain"))
    if not isinstance(key, str) or key not in modes:
        raise ProjectError("Scene audio references an unknown trigger.")
    if phase not in ("enter", "exit") or (phase == "exit" and modes[key] == "once"):
        raise ProjectError("Scene audio uses enter/exit; once triggers do not emit exit.")
    if type(gain) not in (int, float) or not 0 < gain <= 1:
        raise ProjectError("Audio gain must be greater than 0 and at most 1.")
    if not isinstance(wav, str) or wav not in checked:
        validate_wav(root, wav)
        checked.add(wav)
    return {**row, "gain": float(gain)}


def read_scene_audio(root, zones):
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
    modes = {zone["id"]: zone["mode"] for zone in zones}
    checked = set()
    result = tuple(sorted((parse_cue(root, cue, modes, checked) for cue in cues), key=cue_key))
    if len({cue_key(cue) for cue in result}) != len(result):
        raise ProjectError("A trigger edge may have only one audio cue.")
    return result


def configure_audio(project, trigger, phase, *, wav=None, gain=None, replace_existing=False, remove=False):
    project.require_editable()
    root = project.root
    path = root / AUDIO_PATH
    with locked_project(root):
        modes = {zone["id"]: zone["mode"] for zone in read_scene_triggers(root)}
        existing_file = existing(path)
        # A remove operation is also the repair path for an invalid or deleted
        # WAV. Validate every surviving cue, but do not read the removed PCM.
        if remove and existing_file:
            data, _ = read_json(path)
            check_version(data, "audioSchemaVersion")
            exact_fields(data, {"audioSchemaVersion", "cues"}, AUDIO_PATH)
            entries = data["cues"]
            if not isinstance(entries, list) or len(entries) > MAX_CUES:
                raise ProjectError(f"At most {MAX_CUES} scene audio cues are supported.")
            matched = [row for row in entries if isinstance(row,dict) and cue_key_safe(row) == (trigger,phase)]
            if len(matched) != 1:
                raise ProjectError("Expected exactly one matching authored audio cue to remove.")
            checked = set()
            cues = {cue_key(row):row for row in
                    (parse_cue(root,item,modes,checked) for item in entries if item is not matched[0])}
            if len(cues) != len(entries) - 1:
                raise ProjectError("Surviving trigger audio cues must have unique edges.")
        else:
            cues = {cue_key(row):row for row in read_scene_audio(root,read_scene_triggers(root))}
            key = (trigger,phase)
            if remove:
                raise ProjectError("No matching scene audio cue to remove.")
            if (key in cues) != replace_existing:
                raise ProjectError("Audio cue already exists; use --replace-existing." if key in cues else "No cue to replace on this edge.")
            cues[key] = parse_cue(root,dict(trigger=trigger,phase=phase,wav=wav,gain=gain),modes,set())
        if len(cues) > MAX_CUES:
            raise ProjectError(f"At most {MAX_CUES} scene audio cues are supported.")
        require_plain(root / "resource", directory=True)
        path.parent.mkdir(exist_ok=True)
        require_plain(path.parent,directory=True)
        content = json_bytes(dict(audioSchemaVersion=1,cues=[cues[k] for k in sorted(cues)]))
        if not existing_file or path.read_bytes() != content:
            replace_bytes(path,content,exclusive=not existing_file)
    return {"resource":AUDIO_PATH,"cues":list(cues[k] for k in sorted(cues))}


def cue_key_safe(row):
    return row.get("trigger"), row.get("phase")


def audio_dependencies(cues):
    return {AUDIO_PATH, *(row["wav"] for row in cues)} if cues else set()


def audio_script_calls(cues):
    lines = []
    for row in cues:
        # A path separator bypasses the legacy alias lookup (which can map
        # arbitrary filenames). Dot stays inside the validated sounds root.
        filename = "." + chr(92) + row["wav"].split("/")[-1]
        lines.append(f'    WBEditorAddAudioCue("{row["trigger"]}", "{row["phase"]}", "{filename}", {row["gain"]:.8f});')
    if cues:
        lines.append('    SetEventHandler("WindsBayEditorTrigger", "WBEditorReadAudioEdge", 0);')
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
