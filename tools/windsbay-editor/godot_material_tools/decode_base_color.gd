extends SceneTree


func _initialize() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 2:
        quit(2)
        return
    var image := Image.new()
    if image.load_png_from_buffer(FileAccess.get_file_as_bytes(args[0])) != OK:
        push_error("Невозможно прочитать PNG текстуры")
        quit(2)
        return
    if image.detect_alpha() != Image.ALPHA_NONE:
        push_error("Материал WindsBay требует непрозрачный PNG")
        quit(2)
        return
    image.convert(Image.FORMAT_RGB8)
    if image.get_size() != Vector2i(256, 256):
        image.resize(256, 256, Image.INTERPOLATE_LANCZOS)
    var output := FileAccess.open(args[1], FileAccess.WRITE)
    if output == null:
        quit(2)
        return
    output.store_buffer(image.get_data())
    var status := output.get_error()
    output.close()
    quit(0 if status == OK else 2)
