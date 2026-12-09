"""Author an original native machine demonstration with a sound at a clip event."""
from pathlib import Path
import argparse
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import wave

HERE=Path(__file__).resolve().parent
EDITOR=HERE.parent
sys.path.insert(0,str(EDITOR))
from bake_actor import encode_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, json_bytes, read_json, stage_empty


def cli(*args):
    p=subprocess.run([sys.executable,"-B","-X","utf8",str(EDITOR/"editor.py"),*map(str,args)],
                     capture_output=True,encoding="utf-8",timeout=30)
    if p.returncode:
        raise RuntimeError(p.stderr or p.stdout)
    return json.loads(p.stdout)


def frame(root,name,color,height):
    xy=((-0.44,0.0),(0.44,0.0),(0.35,height),(-0.35,height))
    verts=[(x,y,0.0,0.0,0.0,1.0,color,float(i in (1,2)),float(i >= 2))
           for i,(x,y) in enumerate(xy)]
    (root/"resource/models"/(name+".gm")).write_bytes(encode_gm(name,verts,[(0,1,2),(0,2,3)]))


def tone(path,hz,length):
    rate=22050
    frames=round(rate*length)
    with wave.open(str(path),"wb") as s:
        s.setparams((1,2,rate,frames,"NONE","not compressed"))
        s.writeframes(b"".join(struct.pack("<h",round(2800*math.sin(2*math.pi*hz*i/rate)
                             *min(1.0,i/180.0,(frames-i-1)/180.0))) for i in range(frames)))


CONTROL = """
int clipAudioReferenceEngaged;

void ClipAudioReferenceInteract()
{
    float x;
    float y;
    float z;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    clipAudioReferenceEngaged = 1 - clipAudioReferenceEngaged;
    if (clipAudioReferenceEngaged != 0)
        Event("WindsBayEditorTriggerPosition", "fff", 0.0, 0.0, 0.0);
    else Event("WindsBayEditorTriggerPosition", "fff", 2.0, 0.0, 0.0);
}

void ClipAudioReferenceScene()
{
    string phase;
    int epoch;
    int count;
    phase = GetEventData();
    epoch = GetEventData();
    count = GetEventData();
    if (phase == "loaded")
    {
        clipAudioReferenceEngaged = 0;
        Event("WindsBayEditorTriggerPosition", "fff", 2.0, 0.0, 0.0);
    }
}

void WindsBayExtensionReady()
{
    clipAudioReferenceEngaged = 0;
    Event("WindsBayEditorTriggerPosition", "fff", 2.0, 0.0, 0.0);
    SetEventHandler("WindsBayEditorRequestInteract", "ClipAudioReferenceInteract", 0);
    SetEventHandler("WindsBayEditorSceneLifecycle", "ClipAudioReferenceScene", 0);
}
"""


def stage(project):
    template=EDITOR/"template"
    manifest,_=read_json(template/MANIFEST)
    stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"windsbay-clip-audio-reference"}),project,water=False)
    Project(project).require_editable()
    animations=project/"resource/animations";animations.mkdir()
    sounds=project/"resource/sounds";sounds.mkdir()
    tones=(("cog-lock",660,2.0),("zone-tap",330,0.4))
    for name,hz,length in tones: tone(sounds/(name+".wav"),hz,length)
    events = {
        "reference_idle":[{"frame":1,"id":"idle-noise"}],
        "reference_drive":[{"frame":0,"id":"drive-start"},{"frame":2,"id":"cog-lock"}],
    }
    for k,color in (("reference_idle",0xffc48b37),("reference_drive",0xff55b9d1)):
        frames=[]
        for i in range(4):
            name=k+str(i)
            frame(project,name,color,1.05+(.19 if k=="reference_drive" else .05)*i)
            frames.append(name)
        (animations/(k+".clip.json")).write_bytes(json_bytes(
            {"schemaVersion":1,"id":k,"fps":4,"frames":frames,"events":events[k]}))
    cli("add",project,"main-cog","reference_idle0","--position",-0.75,0,0)
    cli("add",project,"other-cog","reference_drive0","--position",0.75,0,0)
    cli("bind",project,"main-cog","--clip","reference_idle")
    cli("bind",project,"other-cog","--clip","reference_drive")
    cli("configure-trigger",project,"engage","--cue","engage","--min",-.25,-15,-15,"--max",.25,15,15)
    cli("configure-clip-transition",project,"main-cog","engage","reference_drive")
    cli("configure-clip-audio",project,"main-cog","cog-lock","--wav","resource/sounds/cog-lock.wav","--gain",0.4)
    cli("configure-scene-audio",project,"engage","enter","--wav","resource/sounds/zone-tap.wav","--gain",0.2)
    cli("configure-start-camera",project,"--position",0,2.4,5,"--yaw",180,"--pitch",25,"--distance",5)
    with tempfile.TemporaryDirectory(prefix=".clip-audio-extension-",dir=project.parent) as tmp:
        extension=Path(tmp)
        (extension/"program").mkdir()
        (extension/"program/clip_audio_reference.c").write_text(CONTROL,encoding="ascii",newline="\n")
        (extension/"windsbay.extension.json").write_bytes(json_bytes({
            "extensionApiVersion":1,"id":"clip-audio-reference","script":"clip_audio_reference.c"}))
        cli("install-extension",project,extension)
    if not cli("check-scene",project)["ok"]:
        raise RuntimeError("The authored native scene failed preflight.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    opt=parser.parse_args()
    if os.name!="nt":
        parser.error("Choose the Windows WindsBay editor environment.")
    target=opt.destination.absolute()
    _plain_path(target.parent,directory=True)
    if os.path.lexists(target):
        parser.error("Choose a new project destination.")
    with tempfile.TemporaryDirectory(prefix=".clip-audio-",dir=target.parent) as temp:
        project=Path(temp)/"project"
        stage(project)
        project.rename(target)
    print(json.dumps({"project":str(target),"cues":cli("list-scene-audio",target)["cues"]},indent=2))


if __name__=="__main__":
    main()
