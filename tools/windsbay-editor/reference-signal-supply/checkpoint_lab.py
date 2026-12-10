"""Fork one checkpoint in an explicitly disposable, exact Signal Supply lab."""
import argparse
from hashlib import sha256
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile

EDITOR = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(EDITOR))
from project_export import _check_name, _plain_path, _plain_stat
from project_model import ProjectError, json_bytes
from restore_export import _directory_key, _fixed_path, _locked_source, _publish, restore_export

_PROJECT = "windsbay-signal-supply-reference"
_RECEIPT = ".signal-supply-disposable-lab.json"
_SAVE = "profile/SaveData/WindsBayQuest-0.7.state"
_OWNER = b"WindsBay Project 1 windsbay-signal-supply-reference"
_PROJECT_PIN = "814e46bf80235e6f806e2fec00ac020ee3f75ed681f740bcba7576af8faf7107"
_LAUNCHER_PIN = "896be9c91d4afd147f21dbd18bd5bdd7e48df064cc82b87c1b24e1fe74314f8c"
_LABEL = "signal-supply-disposable-lab-v1"


def _pin(text):
    if not isinstance(text,str) or not re.fullmatch(r"[a-fA-F0-9]{64}",text):
        raise ProjectError("Use the independently reviewed 64-digit SHA-256.")
    return text.lower()


def _hash(raw):
    return sha256(raw).hexdigest()


def _bytes(path,limit):
    with _locked_source(path) as (stream,_):
        raw=stream.read(limit+1)
        if len(raw)>limit:
            raise ProjectError(f"Oversize Signal Supply input: {path.name}.")
        return raw


def _tree(root):
    entries = {}
    total = 0

    def scan(directory):
        nonlocal total
        _plain_path(directory,directory=True)
        for path in directory.iterdir():
            relative=path.relative_to(root).as_posix()
            kind=_plain_stat(path)
            if len(entries)>=128:
                raise ProjectError("Unexpected files in the exact reference export.")
            if stat.S_ISDIR(kind.st_mode):
                entries[relative+"/"]=None
                scan(path)
            elif stat.S_ISREG(kind.st_mode):
                total += kind.st_size
                if total>32*1024*1024:
                    raise ProjectError("Reference export exceeds its inspected byte limits.")
                entries[relative]=_hash(_bytes(path,kind.st_size))
            else:
                raise ProjectError("Reference export includes a non-regular entry.")
    scan(root)
    return entries


def _project_signature(tree):
    return _hash("".join(f"{key[8:]} {value}\n" for key,value in sorted(tree.items())
                         if key.startswith("project/") and value is not None).encode("ascii"))


def _receipt(root,archive):
    return json_bytes(dict(kind=_LABEL, project=_PROJECT, archiveSHA256=archive,
                           labPathSHA256=_hash(os.path.normcase(str(root)).encode("utf-8"))))


def _assert_receipt(root,archive):
    if _bytes(root/_RECEIPT,4096)!=_receipt(root,archive):
        raise ProjectError("Disposable Signal Supply lab receipt does not match this path and exact archive.")


def _checkpoint(raw):
    try:
        # Only the existing small Signal Supply WINDSBAY-SAVE-2 record,
        # exact opened file, no rewriting or upgrade of its bytes.
        fields=raw.decode("ascii").split()
        if len(fields)!=23 or fields[0]!="WINDSBAY-SAVE-2":
            raise ValueError()
        x,z,yaw,bx,bz,byaw=map(float,fields[1:7])
        if not all(map(math.isfinite,(x,z,yaw,bx,bz,byaw))):
            raise ValueError()
        numbers=fields[7:]
        if not all(re.fullmatch(r"[0-9]",n) for n in numbers):
            raise ValueError()
        flags=list(map(int,numbers[:4]))
        slots=list(map(int,numbers[4:]))
        stage=flags[1]
        if stage not in (2,3) or flags!=[0,stage,1,stage-2] or slots!=[stage+1,1]+[0]*10:
            raise ValueError()
        if (not (x==0 if stage==2 else -2.401<=x<=-2.399) or not -.001<=z<=.001
                or not 3.14059<=yaw<=3.14259 or not 1.249<=bx<=1.251
                or not -6.501<=bz<=-6.499 or not .519<=byaw<=.521):
            raise ValueError()
        return stage
    except (UnicodeError,ValueError,OverflowError) as error:
        raise ProjectError("Checkpoint is not this reference's kit or filed-report record.") from error


def _pwsh():
    exe=shutil.which("pwsh")
    if not exe:
        raise ProjectError("The stock Windows launcher needs PowerShell 7.4 or newer.")
    return exe


def _assert_stopped(instance):
    scenes=instance/"scenes"
    _plain_path(scenes,directory=True)
    env={**os.environ,"WINDSBAY_LAB_SCENES":str(scenes)+os.sep}
    code=("$p=$env:WINDSBAY_LAB_SCENES;"
          "if(Get-Process -Name 'engine-offline' -ErrorAction SilentlyContinue | "
          "Where-Object {$_.Path -and $_.Path.StartsWith($p,[StringComparison]::OrdinalIgnoreCase)}) { exit 7 }")
    p=sp.run([_pwsh(),"-NoProfile","-NoLogo","-NonInteractive","-Command",code],
             env=env,capture_output=True,timeout=12,creationflags=sp.CREATE_NO_WINDOW)
    if p.returncode:
        raise ProjectError("Close this disposable lab before forking its checkpoint.")


def _snapshot(source,archive,expected):
    _assert_receipt(source,archive)
    instance=source/"instance"
    if _bytes(instance/".windsbay-project",512)!=_OWNER:
        raise ProjectError("Source instance marker does not belong to Signal Supply.")
    _assert_stopped(instance)
    save=instance/_SAVE
    _plain_path(save.parent,directory=True)
    if {p.name for p in save.parent.iterdir()}!={save.name}:
        raise ProjectError("Only one known checkpoint is allowed in this disposable lab SaveData.")
    raw=_bytes(save,512)
    if _hash(raw)!=expected:
        raise ProjectError("Disposable checkpoint differs from the independently pinned SHA-256.")
    return raw,_checkpoint(raw)


def _stock_marker(export,temp):
    boot=temp/"stock-marker"
    p=sp.run([_pwsh(),"-NoProfile","-NoLogo","-NonInteractive","-File",str(EDITOR/"prepare_launch.ps1"),
              "-Launcher",str(export/"Start WindsBay Project.ps1"),"-Release",str(export/"Release"),
              "-Project",str(export/"project"),"-Instance",str(boot)],
             capture_output=True,timeout=60,creationflags=sp.CREATE_NO_WINDOW)
    if p.returncode or _bytes(boot/".windsbay-project",512)!=_OWNER:
        raise ProjectError("Stock no-launch preparation did not produce the expected Signal Supply owner.")
    return _OWNER


def create_lab(archive,archive_sha,destination,*,source=None,checkpoint_sha=None):
    if os.name!="nt":
        raise ProjectError("Disposable lab preparation requires the stock Windows restore.")
    archive,destination=_fixed_path(archive),_fixed_path(destination)
    expected=_pin(archive_sha)
    _check_name(destination.name)
    parent=_directory_key(_plain_path(destination.parent,directory=True))
    if os.path.lexists(destination):
        raise ProjectError("Choose a new, unoccupied lab path.")
    if (source is None)!=(checkpoint_sha is None):
        raise ProjectError("Forking requires a source disposable lab and exact checkpoint SHA-256.")
    if source is not None:
        source=_fixed_path(source)
        if destination==source or source in destination.parents:
            raise ProjectError("Choose a separate lab destination outside the source lab.")
        save_pin=_pin(checkpoint_sha)
        raw,progress=_snapshot(source,expected,save_pin)
    with tempfile.TemporaryDirectory(prefix=".signal-lab-",dir=destination.parent) as tmp:
        temp=Path(tmp)
        stage=temp/"lab"
        stage.mkdir()
        export=stage/"export"
        restore_export(archive,export,expected)
        verified=_tree(export)
        if (_project_signature(verified)!=_PROJECT_PIN or
                verified.get("Start WindsBay Project.ps1")!=_LAUNCHER_PIN):
            raise ProjectError("Archive is not the exact reviewed stock Signal Supply reference payload.")
        if source is not None:
            if _tree(source/"export")!=verified:
                raise ProjectError("Source lab export differs from the exact reviewed archive.")
            marker=_stock_marker(export,temp)
            save=stage/"instance"/_SAVE
            save.parent.mkdir(parents=True)
            save.write_bytes(raw)
            (stage/"instance"/".windsbay-project").write_bytes(marker)
            if _bytes(save,512)!=raw or _snapshot(source,expected,save_pin)!=(raw,progress):
                raise ProjectError("Checkpoint or source owner changed during lab preparation.")
            if _tree(source/"export")!=verified:
                raise ProjectError("Source lab export changed during lab preparation.")
        (stage/_RECEIPT).write_bytes(_receipt(destination,expected))
        _publish(stage,destination,parent)
    return dict(ok=True, lab=str(destination), archiveSHA256=expected, project=_PROJECT,
                checkpointSHA256=save_pin if source is not None else None,
                progress=progress if source is not None else None)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--archive-sha256",required=True)
    parser.add_argument("--fork-from",type=Path)
    parser.add_argument("--checkpoint-sha256")
    args=parser.parse_args()
    try:
        result=create_lab(args.archive,args.archive_sha256,args.destination,
                          source=args.fork_from,checkpoint_sha=args.checkpoint_sha256)
    except (OSError,ValueError,sp.SubprocessError) as error:
        parser.exit(2,f"{error}\n")
    print(json_bytes(result).decode("utf-8"),end="")


if __name__=="__main__":
    main()

