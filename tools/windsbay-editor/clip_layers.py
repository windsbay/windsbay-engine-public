"""WB-RM-1602: prepare a named, weighted animation layer on one GLB skeleton."""
import argparse
import json
import math
from pathlib import Path
import struct
import sys

from bake_retarget import bake_samples
from clip_preview import GltfPreview, lookup, normalize, slerp
from clip_retarget import Skeleton
from project_model import ProjectError, read_json


class LayeredClip:
    def __init__(self,rig,base,overlay,mask):
        if len(rig.skins)!=1:
            raise ProjectError("A layered clip requires one skin")
        self.rig=rig
        self.skeleton=Skeleton(rig,0)
        self.base=lookup(rig.clips,base)
        self.overlay=lookup(rig.clips,overlay)
        self.duration=self.base.duration
        self.name=f"{self.base.name} + {self.overlay.name} (WindsBay layer)"
        if not isinstance(mask,dict) or not mask or any(
                name not in self.skeleton.by_name or type(weight) not in (int,float) or
                not math.isfinite(weight) or not 0<=weight<=1 for name,weight in mask.items()):
            raise ProjectError("Mask must map known joint names to weights from 0 to 1")
        self.weights={self.skeleton.by_name[name]:weight for name,weight in mask.items() if weight>0}
        self.base_channels={(c.node,c.attribute):c for c in self.base.channels}
        self.overlay_channels={(c.node,c.attribute):c for c in self.overlay.channels if c.node in self.weights}
        if (not self.duration>0 or not self.overlay.duration>0 or not self.overlay_channels or
                any(node not in self.skeleton.name_of for node,_ in self.base_channels)):
            raise ProjectError("Layer needs timed joint clips and at least one masked overlay track")
        self.tracks=[]
        for j,key in dict.fromkeys((*self.base_channels,*self.overlay_channels)):
            base_channel=self.base_channels.get((j,key))
            overlay_channel=self.overlay_channels.get((j,key))
            if not overlay_channel:
                interpolation=base_channel.interpolation
            elif (self.weights[j]==1 or base_channel is None or base_channel.interpolation=="STEP"):
                interpolation=overlay_channel.interpolation
            else:
                interpolation="LINEAR"
            self.tracks.append((j,key,interpolation))

    def transforms(self,seconds):
        if type(seconds) not in (int,float) or not math.isfinite(seconds):
            raise ProjectError("Invalid layer time")
        # Use the walk's time domain and share normalized phase with the gesture.
        # An unlisted bone (or zero weight) always keeps its base motion.
        elapsed=min(self.duration,max(0.0,seconds))
        base_time=self.base.start+elapsed
        layer_time=self.overlay.start+elapsed/self.duration*self.overlay.duration
        result={key:channel.at(base_time) for key,channel in self.base_channels.items()}
        for (i,attribute),channel in self.overlay_channels.items():
            value=channel.at(layer_time)
            weight=self.weights[i]
            key=(i,attribute)
            if weight==1:
                result[key]=value
                continue
            start=result.get(key,getattr(self.skeleton.local[i],attribute))
            if attribute=="rotation":
                result[key]=slerp(normalize(start),normalize(value),weight)
            else:
                result[key]=tuple(a+(b-a)*weight for a,b in zip(start,value,strict=True))
        return result

    def sample(self,time):
        return self.rig.evaluate(self.transforms(time))


def bake_layers(rig,base,overlay,mask,output,rate=30):
    layers=LayeredClip(rig,base,overlay,mask)
    return bake_samples(rig,output,layers.duration,layers.name,layers.tracks,layers.transforms,rate)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("rig",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--base",type=int,required=True)
    cli.add_argument("--overlay",type=int,required=True)
    cli.add_argument("--mask",type=Path,required=True,help="JSON map of joint names to weights")
    cli.add_argument("--rate",type=int,default=30)
    a=cli.parse_args()
    try:
        mask,_=read_json(a.mask)
        print(json.dumps(bake_layers(GltfPreview(a.rig),a.base,a.overlay,mask,a.output,a.rate)))
    except (OSError,ValueError,TypeError,OverflowError,struct.error) as error:
        sys.exit(f"Layer GLB not saved: {error}")
