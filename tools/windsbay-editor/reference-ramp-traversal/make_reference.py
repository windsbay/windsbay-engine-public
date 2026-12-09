"""Generate a stock editor project with a narrow, original BSP ramp route."""
import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
EDITOR=HERE.parent
spec=importlib.util.spec_from_file_location('reference_ground_recipe',
    EDITOR/'reference-ground-support'/'make_reference.py')
base=importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def ramp(project,name,z0,z1,rise,color,with_bsp):
    slope=rise/(z1-z0)
    inv=1.0/math.sqrt(1+slope*slope)
    normal=(0.0,inv,-slope*inv)
    corners=((-1.15,0,z0),(-1.15,rise,z1),(1.15,rise,z1),(1.15,0,z0))
    points=[(*p,*normal,color,float(i in (1,2)),float(i >= 2)) for i,p in enumerate(corners)]
    raw=bytearray(base.encode_gm(name,points,base.TRIANGLES))
    if with_bsp:
        # One exact coplanar leaf; collision vertices equal render positions.
        struct.pack_into('<i',raw,4,struct.unpack_from('<i',raw,4)[0] | 2)
        leaf=bytearray(48)
        struct.pack_into('<4fI',leaf,0,*normal,normal[2]*z0,2 << 24)
        leaf[20:26]=bytes((0,0,0,1,0,0))
        raw.extend(struct.pack('<3i',2,4,2))
        raw.extend(leaf)
        raw.extend(b''.join(struct.pack('<3f',*p) for p in corners))
        raw.extend(base.FACES)
    target=project/'resource/models'/(name+'.gm')
    target.write_bytes(raw)
    base.gm_info(target)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    parser.add_argument('--render-only-ramp',action='store_true')
    opt=parser.parse_args()
    if os.name!='nt':
        parser.error('Use the native Windows editor.')
    dest=opt.destination.absolute()
    base._plain_path(dest.parent,directory=True)
    if os.path.lexists(dest):
        parser.error('Choose a new directory.')
    with tempfile.TemporaryDirectory(prefix='.ramp-',dir=dest.parent) as tmp:
        project=Path(tmp)/'project'
        template=EDITOR/'template'
        manifest,_=base.read_json(template/base.MANIFEST)
        base.stage_empty(SimpleNamespace(root=template,manifest={**manifest,'id':'windsbay-ramp-route'}),project,water=False)
        for tag,z0,z1,y,rise,color in (('start',-3,-1,0,0,0xff556f80),
                ('shallow',-1,1,0,.8,0xff6ba781),('landing',1,2,.8,0,0xff7a94a9),
                ('steep',2,3,.8,1.2,0xffbd9c5e)):
            model='ramp_'+tag
            ramp(project,model,z0,z1,rise,color,tag!='shallow' or not opt.render_only_ramp)
            base.edit('add',project,tag,model,'--position',0,y,0)
        base.panel(project,'ramp_traveler',[(-.17,.03,0),(.17,.03,0),(.13,.49,0),(-.13,.49,0)],0xff4ce3e0)
        base.edit('add',project,'traveler','ramp_traveler','--position',0,0,-1.7)
        shutil.copyfile(EDITOR/'reference-ground-support/program/ground_support.c',project/'program/ground_support.c')
        shutil.copyfile(HERE/'program/editor_scene.c',project/'program/editor_scene.c')
        base.Project(project).require_editable()
        result=base.edit('check-scene',project)
        if not result['ok']:
            raise RuntimeError(result)
        project.rename(dest)
    print(json.dumps({'project':str(dest),'renderOnlyRamp':opt.render_only_ramp,'objects':result['objects']}))


if __name__=='__main__':
    main()
