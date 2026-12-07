extends SceneTree

const SCENE = "res://windsbay.tscn"
const SOURCE = "res://windsbay-input.json"
const CATALOG = "res://windsbay-catalog.json"


func _initialize() -> void:
    call_deferred("_main")


func _main() -> void:
    var args = OS.get_cmdline_user_args()
    var success = false
    if args == PackedStringArray(["prepare"]):
        success = _prepare()
    elif args.size() == 2 and args[0] == "export":
        success = _export(args[1])
    if not success:
        push_error("WindsBay: cannot transfer scene placements")
    quit(0 if success else 1)


func _prepare() -> bool:
    var data = JSON.parse_string(FileAccess.get_file_as_string(SOURCE))
    if FileAccess.file_exists(SCENE) or not data is Dictionary or data.get("sceneSchemaVersion") != 1:
        return false
    var root = Node3D.new()
    root.name = "WindsBayScene"
    root.set_meta("wb_source_sha256", FileAccess.get_sha256(SOURCE))
    var catalog = JSON.parse_string(FileAccess.get_file_as_string(CATALOG))
    if not catalog is Dictionary or not catalog.get("models") is Array:
        root.free()
        return false
    var previews = {}
    for model: String in catalog.models:
        var document = GLTFDocument.new()
        var state = GLTFState.new()
        if document.append_from_file("res://models/" + model + ".glb", state) != OK:
            root.free()
            return false
        var visual = document.generate_scene(state)
        if visual == null:
            root.free()
            return false
        var packed = PackedScene.new()
        var result = packed.pack(visual)
        visual.free()
        var path = "res://models/" + model + ".tscn"
        if result != OK or ResourceSaver.save(packed, path) != OK:
            root.free()
            return false
        previews[model] = load(path)
    for row in data.objects:
        var model: String = row.model
        if not previews.has(model):
            root.free()
            return false
        var item = Node3D.new()
        item.name = row.id
        item.set_meta("wb_id", row.id)
        item.set_meta("wb_model", model)
        root.add_child(item)
        item.owner = root
        # WindsBay uses the opposite Z axis and the opposite yaw sign.
        item.position = Vector3(row.position[0], row.position[1], -row.position[2])
        item.rotation_degrees.y = -row.yawDegrees
        item.scale = Vector3.ONE * row.get("scale", 1.0)
        var visual = previews[model].instantiate()
        item.add_child(visual)
        visual.owner = root
    var scene = PackedScene.new()
    var saved = scene.pack(root) == OK and ResourceSaver.save(scene, SCENE) == OK
    root.free()
    return saved


func _export(destination: String) -> bool:
    var scene = load(SCENE) as PackedScene
    if scene == null or FileAccess.file_exists(destination):
        return false
    var root = scene.instantiate()
    if not root is Node3D or not root.transform.is_equal_approx(Transform3D.IDENTITY) or not root.has_meta("wb_source_sha256"):
        root.free()
        return false
    var rows = []
    for item in root.get_children():
        if not item is Node3D or not item.has_meta("wb_id") or not item.has_meta("wb_model"):
            root.free()
            return false
        if str(item.name) != item.get_meta("wb_id") or abs(item.rotation.x) > 0.00001 or abs(item.rotation.z) > 0.00001:
            root.free()
            return false
        rows.append({"id": item.get_meta("wb_id"), "model": item.get_meta("wb_model"),
            "position": [item.position.x, item.position.y, -item.position.z], "yawDegrees": -item.rotation_degrees.y,
            "scale": [item.scale.x, item.scale.y, item.scale.z], "copyOf": item.get_meta("wb_copy_of", "")})
    var file = FileAccess.open(destination, FileAccess.WRITE)
    if file == null:
        root.free()
        return false
    file.store_string(JSON.stringify({"version": 1, "sourceSha256": root.get_meta("wb_source_sha256"), "objects": rows}))
    var saved = file.get_error() == OK
    file.close()
    root.free()
    return saved
