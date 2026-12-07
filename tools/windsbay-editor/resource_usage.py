"""Find direct and indexed transitive dependencies of authored scene objects."""
from collections import defaultdict, deque

from project_model import ProjectError, require_plain, validate_resource


def object_bindings(item):
    """These paths are authored bindings, not materialized aliases or pending UI values."""
    return {
        "model": f"resource/models/{item.model}.gm",
        "material": f"resource/materials/{item.material}.material.json" if item.material else None,
        "clip": f"resource/animations/{item.clip}.clip.json" if item.clip else None,
    }


def binding_location(project, index, name, kind):
    project.require_editable()
    if index is None or project.root != index.root:
        raise ProjectError("Индекс ресурсов относится к другой сцене.")
    item = project.find(name)
    bindings = object_bindings(item)
    if kind not in bindings:
        raise ProjectError("Неизвестный вид привязки.")
    path = bindings[kind]
    result = {"object": name, "binding": kind, "resource": path}
    if path is None:
        return {**result, "status": "unassigned"}
    try:
        # Check the live path even with an older Resource Browser index.
        file = project.root / path
        require_plain(project.root / "resource", directory=True)
        require_plain(file.parent, directory=True)
        require_plain(file)
    except FileNotFoundError:
        return {**result, "status": "missing"}
    except (OSError, ProjectError):
        return {**result, "status": "unavailable"}
    record = index.get(path)
    if record is None:
        return {**result, "status": "not-indexed"}
    if record.kind != kind or record.relative_path != path:
        return {**result, "status": "unavailable"}
    return {**result, "status": "found", "hasIssues": bool(record.error or record.missing)}


def asset_usage(project, index, relative):
    project.require_editable()
    relative = validate_resource(relative)
    if project.root != index.root:
        raise ProjectError("Индекс ресурсов относится к другой сцене.")
    target = relative.casefold()
    names = {target: relative}
    reverse = defaultdict(list)
    for record in index.records.values():
        key = record.relative_path
        # Indexed source files and glTF sub-records are not distinct scene assets.
        if key != record.key or not key.startswith("resource/"):
            continue
        key_folded = key.casefold()
        names[key_folded] = key
        for path in record.dependencies:
            if path.startswith("resource/"):
                reverse[path.casefold()].append(key_folded)
                names.setdefault(path.casefold(), path)
    # Reverse breadth-first search yields one deterministic shortest chain per binding;
    # visit each resource once even with cyclic or shared indexed dependencies.
    next_node = {target: None}
    queue = deque([target])
    while queue:
        node = queue.popleft()
        for parent in sorted(set(reverse.get(node, ()))):
            if parent not in next_node:
                next_node[parent] = node
                queue.append(parent)

    found = []
    for item in project.objects:
        uses = []
        for slot, path in object_bindings(item).items():
            if path is None:
                continue
            node = path.casefold()
            if node not in next_node:
                continue
            chain = []
            while node is not None:
                chain.append(names.get(node, path))
                node = next_node[node]
            uses.append({"binding": slot, "direct": len(chain) == 1, "chain": chain})
        if uses:
            found.append({"object": item.id, "uses": uses})
    return {"resource": names[target], "objects": found, "scope": "authored-scene-bindings"}
