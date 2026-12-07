"""Replace a supported project asset while preserving the scene and resource ID."""

from pathlib import Path

from clip_preview import GltfPreview
from dds_validation import dds_info
from project_model import ProjectError, locked_project, replace_bytes, require_plain, validate_resource
from resource_index import gm_info


_FORMATS = {".gm", ".glb", ".dds"}


def reimport(project, relative, source):
    project.require_editable()
    relative = validate_resource(relative)
    if relative not in project.resources:
        raise ProjectError("Выбери существующий ресурс проекта.")
    target = project.root / relative
    source = Path(source)
    suffix = target.suffix.casefold()
    if suffix not in _FORMATS or source.suffix.casefold() != suffix:
        raise ProjectError("Для повторного импорта поддерживаются GM, GLB и DDS того же типа.")
    require_plain(source)
    if source.stat().st_size > 64 * 1024 * 1024:
        raise ProjectError("Для повторного импорта допустим размер до 64 МиБ.")
    if suffix == ".gm":
        gm_info(source)
    elif suffix == ".glb":
        GltfPreview(source)
    data = source.read_bytes()
    if suffix == ".dds":
        dds_info(data)
    with locked_project(project.root):
        relative_parent = target.parent.relative_to(project.root)
        parent = project.root
        for component in relative_parent.parts:
            parent /= component
            require_plain(parent, directory=True)
        require_plain(target)
        if target.read_bytes() != data:
            replace_bytes(target, data)
    return target
