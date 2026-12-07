"""WB-RM-1602: rest-relative retargeting for editor-compatible glTF rigs.

This pose sampler never modifies either GLB. The target's own inverse-bind
matrices and bone lengths are retained; bone order and indices may differ.
"""
from dataclasses import dataclass
import math

from clip_preview import lookup, normalize, sequence
from project_model import ProjectError

ZERO=(0,0,0)
IDENTITY=(0,0,0,1)
ONE=(1,1,1)


def product(a,b):
    x,y,z,w=a
    X,Y,Z,W=b
    return (w*X+x*W+y*Z-z*Y,w*Y-x*Z+y*W+z*X,
            w*Z+x*Y-y*X+z*W,w*W-x*X-y*Y-z*Z)


def inv(q):
    x,y,z,w=q
    return (-x,-y,-z,w)


def rotate(q,v):
    return product(product(q,(*v,0)),inv(q))[:3]


def uniform(values):
    mean=sum(values)/3
    if mean<=0 or not math.isfinite(mean) or any(
            x<=0 or not math.isclose(x,mean,rel_tol=0.0002,abs_tol=1e-8) for x in values):
        raise ProjectError("Retargeting requires positive uniform joint scales")
    return mean


@dataclass(frozen=True)
class Local:
    translation: tuple
    rotation: tuple
    scale: tuple


def local(node):
    if "matrix" in node:
        raise ProjectError("Retargeting requires TRS on joint ancestors")
    return Local(sequence(node.get("translation",ZERO),3),
                 normalize(sequence(node.get("rotation",IDENTITY),4)),sequence(node.get("scale",ONE),3))


class Skeleton:
    def __init__(self, preview, index):
        self.preview=preview
        joints,_=lookup(preview.skins,index)
        if len(joints)>128:
            raise ProjectError("Retargeting supports at most 128 joints")
        self.by_name={}
        self.name_of={}
        for i in joints:
            name=preview.nodes[i].get("name")
            if not isinstance(name,str) or not name.strip() or name in self.by_name:
                raise ProjectError("Retargeting requires unique nonempty joint names")
            self.by_name[name]=i
            self.name_of[i]=name
        self.local={}
        self.world_basis={-1:(IDENTITY,1.0)}
        self.parent_names={}
        for i in joints:
            p=preview.parents[i]
            while p!=-1 and p not in self.name_of:
                p=preview.parents[p]
            self.parent_names[self.name_of[i]]=self.name_of.get(p)
            self.load_basis(i)

    def load_basis(self,index):
        # GLTF reader already rejects cycles and multiple parents.
        trail=[]
        while index not in self.world_basis:
            trail.append(index)
            index=self.preview.parents[index]
        for joint in reversed(trail):
            parent=self.preview.parents[joint]
            q,scale=self.world_basis[parent]
            row=local(self.preview.nodes[joint])
            self.local[joint]=row
            self.world_basis[joint]=(normalize(product(q,row.rotation)),scale*uniform(row.scale))


class RetargetedClip:
    def __init__(self,source,source_clip,target,source_skin=0,target_skin=0,names=None,motion_scale=1.0):
        self.source=Skeleton(source,source_skin)
        self.target=Skeleton(target,target_skin)
        self.clip=lookup(source.clips,source_clip)
        self.duration=self.clip.duration
        self.name=self.clip.name
        if type(motion_scale) not in (int,float) or not math.isfinite(motion_scale) or not .1<=motion_scale<=10:
            raise ProjectError("Invalid retarget motion scale")
        self.motion_scale=motion_scale
        S,T=self.source,self.target
        correspondence={key:key for key in S.by_name} if names is None else names
        if (not isinstance(correspondence,dict) or
                any(not isinstance(value,str) for value in correspondence.values()) or
                set(correspondence)!=set(S.by_name) or set(correspondence.values())!=set(T.by_name) or
                len(set(correspondence.values()))!=len(correspondence)):
            raise ProjectError("Retargeting requires one target joint for each source joint")
        self.links={}
        for a,b in correspondence.items():
            if correspondence.get(S.parent_names[a])!=T.parent_names[b]:
                raise ProjectError(f"Incompatible joint hierarchy: {a} -> {b}")
            i,j=S.by_name[a],T.by_name[b]
            Q,_=S.world_basis[i]
            R,_=T.world_basis[j]
            qp,qs=S.world_basis[source.parents[i]]
            rp,rs=T.world_basis[target.parents[j]]
            self.links[i]=(j,normalize(product(inv(R),Q)),normalize(product(inv(rp),qp)),qs/rs)
        if not self.clip.channels or any(ch.node not in self.links for ch in self.clip.channels):
            raise ProjectError("Only joint animation channels can be retargeted")

    def transforms(self,seconds):
        if type(seconds) not in (int,float) or not math.isfinite(seconds):
            raise ProjectError("Invalid retarget sample time")
        t=self.clip.start+min(self.duration,max(0.0,seconds))
        result={}
        for channel in self.clip.channels:
            i=channel.node
            j,basis,parent_basis,metric=self.links[i]
            source,target=self.source.local[i],self.target.local[j]
            value=channel.at(t)
            attribute=channel.attribute
            if attribute=="rotation":
                # Local delta, expressed in the target rest bone basis.
                delta=product(inv(source.rotation),value)
                value=normalize(product(target.rotation,product(product(basis,delta),inv(basis))))
            elif attribute=="translation":
                # Transform a parent-space delta, not the source bind position.
                delta=rotate(parent_basis,tuple(a-b for a,b in zip(value,source.translation,strict=True)))
                value=tuple(a+b*metric*self.motion_scale for a,b in zip(target.translation,delta,strict=True))
            elif attribute=="scale":
                ratio=uniform(tuple(a/b for a,b in zip(value,source.scale,strict=True)))
                value=tuple(v*ratio for v in target.scale)
            result[(j,attribute)]=value
        return result

    def sample(self,seconds):
        return self.target.preview.evaluate(self.transforms(seconds))
