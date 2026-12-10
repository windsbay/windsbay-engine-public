"""WB-RM-1603: reusable scene groups; one undo step per placement."""
from contextlib import nullcontext
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path

from project_model import (
    PROJECT_ID, BASENAME, MAX_SCENE_OBJECTS, SCENE, ProjectError, check_version, exact_fields, json_bytes,
    locked_project, parse_object, read_json, replace_bytes, require_plain, validate_array_parameters,
)
from scene_bindings import binding_path, build_bindings

_GROUP_LIMIT=32


def relative_path(name):
    if not isinstance(name,str) or not PROJECT_ID.fullmatch(name) or len(name)>48:
        raise ProjectError("Group ID must be short lower-case letters, digits and hyphens")
    return f"resource/groups/{name}.group.json"


def spin(x,z,yaw):
    c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
    return c*x+s*z,-s*x+c*z


def angle(yaw):
    return (yaw+180)%360-180


def read_group(path):
    data,_=read_json(path)
    return decode_group(path,data)


def decode_group(path,data):
    check_version(data,"groupSchemaVersion")
    exact_fields(data,{"groupSchemaVersion","id","objects"},str(path))
    name=data["id"]
    if relative_path(name).rsplit("/",1)[1]!=path.name:
        raise ProjectError("Group ID must match its filename")
    rows=data["objects"]
    if not isinstance(rows,list) or not 1<=len(rows)<=_GROUP_LIMIT:
        raise ProjectError("Group needs from 1 to 32 objects")
    members=tuple(map(parse_object,rows))
    if len({member.id.casefold() for member in members})!=len(members):
        raise ProjectError("Group member IDs must be unique")
    dependencies=[]
    for member in members:
        dependencies.append(f"resource/models/{member.model}.gm")
        if member.clip:
            dependencies.append(binding_path("clip",member.clip))
        if member.material:
            dependencies.append(binding_path("material",member.material))
    return name,members,tuple(dict.fromkeys(dependencies))


def group_from_scene(project,name,ids):
    project.require_editable()
    relative=relative_path(name)
    if not 1<=len(ids)<=_GROUP_LIMIT or len(set(ids))!=len(ids):
        raise ProjectError("Select distinct group members")
    members=tuple(project.find(id) for id in ids)
    origin=members[0]
    rows=[]
    for item in members:
        x,z=spin(item.x-origin.x,item.z-origin.z,-origin.yaw)
        local=parse_object(dict(item.as_data(),position=[x,item.y-origin.y,z],
                                yawDegrees=angle(item.yaw-origin.yaw)))
        rows.append(local.as_data())
    # A group captures member clip/material bindings, not scene-only zones
    # or alternate transition bindings from the source scene.
    build_bindings(project.root,members,transitions={})
    content=json_bytes(dict(groupSchemaVersion=1,id=name,objects=rows))
    return dict(group=name,path=relative,anchor=origin.id,objects=rows),content


def make_group(project,name,ids):
    result,content=group_from_scene(project,name,ids)
    with locked_project(project.root):
        require_plain(project.root/"resource",directory=True)
        group=project.root/result["path"]
        group.parent.mkdir(exist_ok=True)
        require_plain(group.parent,directory=True)
        # Publish only complete data; an existing template is never replaced.
        replace_bytes(group, content, exclusive=True)
    return result


@dataclass(frozen=True)
class GroupUpdateReceipt:
    name: str
    written_sha256: str
    previous_bytes: bytes


def update_group(project,name,ids,*,dry_run=False,expected_plan_sha256=None,keep_receipt=False):
    project.require_editable()
    if dry_run == (expected_plan_sha256 is not None):
        raise ProjectError("Use update-group --dry-run, or provide --expected-plan-sha256 to apply")
    relative=relative_path(name)
    group=project.root/relative
    lock=nullcontext() if dry_run else locked_project(project.root)
    with lock:
        require_plain(project.root/"resource",directory=True)
        require_plain(group.parent,directory=True)
        existing,old=read_json(group)
        _,previous,_=decode_group(group,existing)
        if not dry_run:
            scene=project.root/SCENE
            require_plain(scene)
            if scene.read_bytes()!=project.saved_data:
                raise ProjectError("The scene changed during update. Reload it and preview again.")
        proposal,replacement=group_from_scene(project,name,ids)
        models=project.root/"resource/models"
        require_plain(models,directory=True)
        for model in dict.fromkeys(item["model"] for item in proposal["objects"]):
            require_plain(models/f"{model}.gm")
        after=hashlib.sha256(replacement).hexdigest()
        before=hashlib.sha256(old).hexdigest()
        plan={**proposal,"previousObjects":[item.as_data() for item in previous],
              "templateBeforeSHA256":before,"templateAfterSHA256":after}
        # Pin the current template and exactly the proposed template, not
        # unrelated scene edits or the payloads of its referenced assets.
        digest=hashlib.sha256(json_bytes(plan)).hexdigest()
        if not dry_run:
            if digest!=expected_plan_sha256.lower():
                raise ProjectError("The group update plan changed. Preview it again before applying.")
            if old!=replacement:
                replace_bytes(group,replacement)
        result={**plan,"planSHA256":digest,"changed":old!=replacement,"applied":not dry_run}
        if keep_receipt and result["changed"] and result["applied"]:
            # Exact original bytes, including formatting. Only the desktop
            # session opts in; the CLI report remains ordinary JSON.
            result["receipt"]=GroupUpdateReceipt(name,after,old)
        return result


def create_group_variant(project, source, name, expected_source_sha256):
    project.require_editable()
    relative=relative_path(name)
    source_path=project.root/relative_path(source)
    target=project.root/relative
    with locked_project(project.root):
        require_plain(project.root/"resource",directory=True)
        require_plain(source_path.parent,directory=True)
        data,raw=read_json(source_path)
        if hashlib.sha256(raw).hexdigest()!=expected_source_sha256:
            raise ProjectError("Template changed; refresh the browser and choose the source again.")
        _,members,_=decode_group(source_path,data)
        # Fork just the descriptor. Models and animations remain shared
        # library resources; neither existing instances nor source change.
        replace_bytes(target,json_bytes({**data,"id":name}),exclusive=True)
    return dict(group=name,path=relative,source=source,objects=[item.as_data() for item in members])


def template_members_in_scene(project,name,expected_sha256):
    project.require_editable()
    relative=relative_path(name)
    group=project.root/relative
    require_plain(project.root/"resource",directory=True)
    require_plain(group.parent,directory=True)
    data,raw=read_json(group)
    if hashlib.sha256(raw).hexdigest()!=expected_sha256:
        raise ProjectError("Template changed; refresh the browser and check again.")
    _,members,_=decode_group(group,data)
    by_id={item.id:item for item in project.objects}
    rows=[]
    for i,member in enumerate(members):
        item=by_id.get(member.id)
        # Reusable templates save authoring IDs, not instance provenance.
        # An instance with a prefixed ID is never mistaken for a source.
        changed={key:[getattr(member,key),getattr(item,key)] for key in ("model","material","clip")
                 if item is not None and getattr(member,key)!=getattr(item,key)}
        rows.append(dict(member=member.id,object=item.id if item is not None else None,
                         anchor=i==0,changedBindings=changed))
    return dict(group=name,path=relative,members=rows)


def compare_group_templates(project, source, target, source_sha256, target_sha256):
    if source==target:
        raise ProjectError("Choose two different templates.")
    require_plain(project.root/"resource",directory=True)
    require_plain(project.root/"resource/groups",directory=True)

    def members(name,digest):
        path=project.root/relative_path(name)
        data,raw=read_json(path)
        if hashlib.sha256(raw).hexdigest()!=digest:
            raise ProjectError("A template changed; refresh the browser and compare again.")
        _,items,_=decode_group(path,data)
        return {item.id:{**item.as_data(),"scale":item.scale} for item in items}

    a,b=members(source,source_sha256),members(target,target_sha256)
    common=a.keys() & b.keys()
    # Report semantic fields, not whitespace or the two valid template IDs.
    # Explicitly retain member order so order-only changes are distinguishable.
    changes=[]
    for name in b:
        if name not in common:
            continue
        old,new=a[name],b[name]
        fields={key:[old.get(key),new.get(key)] for key in dict.fromkeys((*old,*new))
                if old.get(key)!=new.get(key)}
        if fields:
            changes.append({"object":name,"fields":fields})
    return dict(source=source,target=target,sourceAnchor=next(iter(a)),targetAnchor=next(iter(b)),
                added=[name for name in b if name not in a],removed=[name for name in a if name not in b],
                changed=changes,orderChanged=[name for name in a if name in common]!=
                                             [name for name in b if name in common])


def restore_group_update(project,receipt):
    project.require_editable()
    relative=relative_path(receipt.name)
    group=project.root/relative
    with locked_project(project.root):
        require_plain(project.root/"resource",directory=True)
        require_plain(group.parent,directory=True)
        _,current=read_json(group)
        if hashlib.sha256(current).hexdigest()!=receipt.written_sha256:
            raise ProjectError("Template changed after the update; its previous revision was not restored.")
        replace_bytes(group,receipt.previous_bytes)
    return relative



def preview_points(members, width, height):
    '''Fit local X/Z positions with one scale, independent of geometry or scene.'''
    if not members:
        return ()
    xs, zs = [item.x for item in members], [item.z for item in members]
    cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    scale = min(max(width - 28, 1) / max(max(xs) - min(xs), 1),
                max(height - 28, 1) / max(max(zs) - min(zs), 1))
    return tuple((width / 2 + (item.x - cx) * scale,
                  height / 2 + (item.z - cz) * scale) for item in members)


def group_name(prefix,name):
    text=f"{prefix}-{name}"
    if len(text)<=64:
        return text
    digest=hashlib.sha256(text.casefold().encode("ascii")).hexdigest()[:10]
    return f"{text[:53]}-{digest}"


def choose_prefix(occupied,members,base):
    for i in range(1,len(occupied)+2):
        prefix=base if i==1 else f"{base}-{i}"
        if not any(group_name(prefix,m.id).casefold() in occupied for m in members):
            return prefix
    raise ProjectError("No unused prefix for this group")


@dataclass(frozen=True)
class GroupRow:
    position: tuple
    yaw: float
    scale: float
    count: int
    spacing: float

    def placements(self):
        # The entered distance is between anchors in scene units, not scaled
        # by the size of each module. Local +X follows the group's rotation.
        validate_array_parameters(self.count,(self.spacing,0,0),MAX_SCENE_OBJECTS)
        x,y,z=self.position
        dx,dz=spin(self.spacing,0,self.yaw)
        return tuple((None,(x+i*dx,y,z+i*dz),self.yaw,self.scale) for i in range(self.count))


def place_group(project,name,prefix,position,yaw=0,scale=1):
    """Keep the editor's single-instance action on the same placement rules."""
    return place_group_series(project,name,((prefix,position,yaw,scale),))


def place_group_series(project,name,placements,*,dry_run=False,expected_objects=None):
    """Plan all instances before one scene change (or return the plan only)."""
    project.require_editable()
    relative=relative_path(name)
    group_path=project.root/relative
    require_plain(project.root/"resource",directory=True)
    require_plain(group_path.parent,directory=True)
    _,members,_=read_group(group_path)
    if not placements:
        raise ProjectError("Specify at least one group placement")
    used={item.id.casefold() for item in project.objects}
    if len(used)+len(members)*len(placements)>MAX_SCENE_OBJECTS:
        raise ProjectError(f"This group placement would exceed the {MAX_SCENE_OBJECTS} object limit")
    models=project.root/"resource/models"
    require_plain(models,directory=True)
    for model in dict.fromkeys(item.model for item in members):
        project.require_model(model)
        # The project model index is a snapshot; recheck resources at commit.
        try:
            require_plain(models/f"{model}.gm")
        except FileNotFoundError as error:
            raise ProjectError(f"Missing model {model}.gm; refresh the resource list.") from error

    created=[]
    for prefix,position,yaw,scale in placements:
        # Reserve against the live scene and earlier instances in this edit.
        # CLI callers still provide explicit prefixes for deterministic plans.
        if prefix is None:
            prefix=choose_prefix(used,members,name[:28])
        if not isinstance(prefix,str) or not BASENAME.fullmatch(prefix) or len(prefix)>40:
            raise ProjectError("Invalid group instance prefix")
        root=parse_object(dict(id=prefix,model=members[0].model,position=list(position),
                               yawDegrees=yaw,scale=scale))
        for item in members:
            x,z=spin(item.x*root.scale,item.z*root.scale,root.yaw)
            new=parse_object(dict(item.as_data(),id=group_name(root.id,item.id),
                position=[root.x+x,root.y+item.y*root.scale,root.z+z],
                yawDegrees=angle(root.yaw+item.yaw),scale=root.scale*item.scale))
            if new.id.casefold() in used:
                raise ProjectError(f"Object name already exists: {new.id}")
            created.append(new)
            used.add(new.id.casefold())
    combined=[*project.objects,*created]
    # Check inherited assets and scene-wide clip/event budgets for the whole
    # series before any instance becomes visible or adds an undo record.
    build_bindings(project.root,combined)
    result=tuple(created)
    if expected_objects is not None and result!=expected_objects:
        raise ProjectError("Placement changed. Open the preview again before placing this group.")
    if not dry_run:
        project.change_group_placement(combined, result)
    return result
