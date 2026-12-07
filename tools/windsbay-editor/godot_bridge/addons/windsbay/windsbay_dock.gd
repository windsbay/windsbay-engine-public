@tool
extends EditorPlugin

const SCENE = "res://windsbay.tscn"
var dock: VBoxContainer
var models: ItemList
var status: Label
var build_button: Button
var build_thread: Thread
var picker: FileDialog


func _enter_tree() -> void:
    dock = VBoxContainer.new()
    dock.name = "WindsBay"
    models = ItemList.new()
    models.size_flags_vertical = Control.SIZE_EXPAND_FILL
    models.custom_minimum_size = Vector2(165, 170)
    dock.add_child(models)
    var catalog = _read("res://windsbay-catalog.json")
    for model: String in catalog.get("models", []):
        models.add_item(model)
    _button("Добавить модель", _add_model)
    _button("Дублировать выбранный", _duplicate)
    build_button = _button("Собрать ZIP WindsBay…", _pick_archive)
    status = Label.new()
    status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
    dock.add_child(status)
    picker = FileDialog.new()
    picker.title = "Собрать новый архив WindsBay"
    picker.access = FileDialog.ACCESS_FILESYSTEM
    picker.file_mode = FileDialog.FILE_MODE_SAVE_FILE
    picker.add_filter("*.zip", "Архив WindsBay")
    picker.file_selected.connect(_build_archive)
    dock.add_child(picker)
    add_control_to_dock(DOCK_SLOT_RIGHT_BL, dock)


func _exit_tree() -> void:
    if build_thread != null:
        build_thread.wait_to_finish()
    remove_control_from_docks(dock)
    dock.queue_free()


func _button(label: String, action: Callable) -> Button:
    var button = Button.new()
    button.text = label
    button.pressed.connect(action)
    dock.add_child(button)
    return button


func _read(path: String) -> Dictionary:
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    return data if data is Dictionary else {}


func _root() -> Node3D:
    var root = EditorInterface.get_edited_scene_root() as Node3D
    if root == null or root.scene_file_path != SCENE:
        status.text = "Откройте сцену WindsBay."
        return null
    return root


func _selected(root: Node3D) -> Node3D:
    var chosen = EditorInterface.get_selection().get_selected_nodes()
    if chosen.size() == 1 and chosen[0] is Node3D and chosen[0].get_parent() == root and chosen[0].has_meta("wb_id"):
        return chosen[0]
    return null


func _add_model() -> void:
    var root = _root()
    var chosen = models.get_selected_items()
    if root == null or chosen.is_empty():
        return
    var model = models.get_item_text(chosen[0])
    var anchor = _selected(root)
    var place = Transform3D.IDENTITY
    if anchor != null:
        place.origin = anchor.position + Vector3(1.25, 0, 0)
    _add(root, model, model, place, "")


func _duplicate() -> void:
    var root = _root()
    if root == null:
        return
    var existing = _selected(root)
    if existing == null:
        status.text = "Выберите объект первого уровня."
        return
    var place = existing.transform
    place.origin += Vector3(1.25, 0, 0)
    _add(root, existing.get_meta("wb_model"), str(existing.name), place,
        existing.get_meta("wb_copy_of", str(existing.name)))


func _add(root: Node3D, model: String, stem: String, place: Transform3D, copy_of: String) -> void:
    if root.get_child_count() >= 64:
        status.text = "Достигнут предел 64 объектов."
        return
    var scene = load("res://models/" + model + ".tscn") as PackedScene
    if scene == null:
        status.text = "Отсутствует предпросмотр модели."
        return
    var base = stem.substr(0, 58).to_lower()
    var serial = 1
    while root.has_node(base + "-" + str(serial)):
        serial += 1
    var item = Node3D.new()
    item.name = base + "-" + str(serial)
    item.set_meta("wb_id", str(item.name))
    item.set_meta("wb_model", model)
    item.set_meta("wb_copy_of", copy_of)
    item.transform = place
    var visual = scene.instantiate()
    item.add_child(visual)
    var undo = get_undo_redo()
    undo.create_action("WindsBay: добавить объект")
    undo.add_do_method(root, "add_child", item)
    undo.add_do_property(item, "owner", root)
    undo.add_do_property(visual, "owner", root)
    undo.add_undo_method(root, "remove_child", item)
    undo.add_do_reference(item)
    undo.commit_action()
    var selection = EditorInterface.get_selection()
    selection.clear()
    selection.add_node(item)
    status.text = "Добавлен объект %s." % item.name


func _pick_archive() -> void:
    if _root() != null:
        picker.popup_centered_ratio(0.7)


func _build_archive(path: String) -> void:
    if _root() == null or build_thread != null:
        return
    if not path.to_lower().ends_with(".zip"):
        path += ".zip"
    if FileAccess.file_exists(path):
        status.text = "Выберите имя нового ZIP."
        return
    if EditorInterface.save_scene() != OK:
        status.text = "Не удалось сохранить сцену Godot."
        return
    var config = _read("res://windsbay-tool.json")
    for key in ["python", "editor", "source", "runtime", "launcher"]:
        if not config.get(key) is String or config[key].is_empty():
            status.text = "Подготовьте сцену заново из WindsBay Editor."
            return
    var arguments = PackedStringArray(["-B", "-X", "utf8", config.editor,
        "--release", config.runtime, "--launcher", config.launcher, "godot-build",
        config.source, ProjectSettings.globalize_path("res://"), path, "--godot", OS.get_executable_path()])
    build_thread = Thread.new()
    var started = build_thread.start(_run_build.bind(config.python, arguments))
    if started != OK:
        build_thread = null
        status.text = "Не удалось запустить упаковку."
        return
    build_button.disabled = true
    status.text = "Сборка WindsBay…"


func _run_build(python: String, arguments: PackedStringArray) -> Dictionary:
    var output: Array = []
    var code = OS.execute(python, arguments, output, true)
    return {"code": code, "output": str(output[0]) if not output.is_empty() else ""}


func _process(_delta: float) -> void:
    if build_thread == null or build_thread.is_alive():
        return
    var result: Dictionary = build_thread.wait_to_finish()
    build_thread = null
    build_button.disabled = false
    var report = JSON.parse_string(result.output) if result.code == 0 else null
    status.text = ("Собрано: %s" % report.path.get_file()) if report is Dictionary else result.output.strip_edges().left(280)
    if status.text.is_empty():
        status.text = "Не удалось собрать ZIP WindsBay."
