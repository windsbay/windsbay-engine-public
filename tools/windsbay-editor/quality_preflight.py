"""Read the actual stock alias choices before changing project texture quality."""
from project_model import ProjectError, existing, read_json, require_plain


def quality_projection(project, current, requested):
    from material_profiles import material_alias, material_diffuse
    from resource_index import gm_info
    from scene_bindings import binding_path, staged_descriptions, validate_material_definition
    from scene_clip_transitions import read_rows, resolve_transitions
    from scene_lod import LOD_PATH, lod_material_proxy, read_lod

    root = project.root
    definitions = {}
    opted = []
    for item in project.objects:
        name = item.material
        if not name:
            continue
        if name not in definitions:
            path = root / binding_path("material", name)
            require_plain(path.parent.parent, directory=True)
            require_plain(path.parent, directory=True)
            require_plain(path)
            doc, _ = read_json(path)
            # Valid legacy FX-only materials keep the old quality-setting flow.
            definitions[name] = validate_material_definition(root, name, doc) if material_diffuse(doc) else None
        if definitions[name]:
            opted.append(item)
    if not opted:
        return []

    describe = staged_descriptions(root)
    ids = {item.id for item in opted}
    transitions = resolve_transitions(root, project.objects,
        rows=[row for row in read_rows(root) if row["object"] in ids], describe=describe)
    entries = [(item, "default") for item in opted]
    entries.extend((item, "alternate") for _, item in transitions.values())
    lod_path = root / LOD_PATH
    if existing(lod_path):
        require_plain(lod_path.parent, directory=True)
        require_plain(lod_path)
        if read_json(lod_path)[0].get("object") in ids:
            entries.append((lod_material_proxy(read_lod(root, project.objects)), "far"))
    checked = {}
    projection = []
    for item, variant in entries:
        technique, paths, fx, sizes = definitions[item.material]
        _, frames, *_ = describe(item)
        for model in dict.fromkeys((item.model, *frames)):
            key = item.material, model
            if key not in checked:
                relative = f"resource/models/{model}.gm"
                original = root / relative
                require_plain(original.parent, directory=True)
                require_plain(original)
                if original.stat().st_size > 64 * 1024 * 1024:
                    raise ProjectError(f"Material {item.material} model exceeds stock alias limit: {relative}")
                content = original.read_bytes()
                textures, _ = gm_info(original)
                for texture in textures:
                    require_plain((root / texture).parent, directory=True)
                    require_plain(root / texture)
                actual = {}
                for quality in dict.fromkeys((current, requested)):
                    alias, baked = material_alias(key, quality, paths[quality], content)
                    alias_path = root / f"resource/models/{alias}.gm"
                    if existing(alias_path):
                        require_plain(alias_path)
                        if alias_path.stat().st_size != len(baked) or alias_path.read_bytes() != baked:
                            raise ProjectError(f"Existing generated material alias differs: {alias}")
                    actual[quality] = dict(texture=paths[quality], size=list(sizes[quality]), stagedModel=alias)
                checked[key] = actual
            actual = checked[key]
            projection.append(dict(object=item.id, state=variant, sourceModel=model, material=item.material,
                                   technique=technique, effect=fx, current=actual[current], requested=actual[requested]))
    return projection

