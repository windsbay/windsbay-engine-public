"""Run in Blender, never inside the WindsBay runtime. Binary static FBX -> restricted GLB."""
from pathlib import Path
import math
import sys
import bpy
from io_scene_fbx import import_fbx


def stop(message):
    raise ValueError(f"WindsBay FBX: {message}")


def main():
    source, target = map(Path, sys.argv[sys.argv.index("--") + 1:])
    if bpy.app.version[:2] != (4, 5):
        stop("the tested bridge requires Blender 4.5 LTS")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Reject the texture path before Blender reads a referenced or embedded image.
    # This first importer never silently drops a textured material.
    def no_images(*args, **kwargs):
        stop("referenced or embedded textures are not supported by this static bridge")
    if not callable(getattr(import_fbx, "blen_read_texture_image", None)):
        stop("unsupported Blender FBX add-on")
    import_fbx.blen_read_texture_image = no_images
    status = bpy.ops.import_scene.fbx(filepath=str(source), use_image_search=False,
                                      use_anim=True, use_custom_props=False)
    if "FINISHED" not in status:
        stop("Blender could not read this binary FBX")
    scene = bpy.context.scene
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    if len(meshes) != 1 or any(obj.type not in {"MESH", "EMPTY"} for obj in scene.objects):
        stop("expected a single static mesh (empty transform parents are allowed)")
    if any(obj.animation_data for obj in scene.objects) or len(bpy.data.actions):
        stop("animation and rigs are not supported")
    obj = meshes[0]
    if obj.data.shape_keys or obj.modifiers or obj.constraints or obj.data.color_attributes:
        stop("shape keys, modifiers, constraints and vertex colors are not supported")
    if len(obj.data.uv_layers) != 1 or not obj.data.polygons:
        stop("the mesh needs faces and exactly one UV channel")
    slots = list(obj.data.materials)
    if len(slots) > 1:
        stop("expected at most one opaque flat material")
    if slots and slots[0]:
        authored = slots[0]
        color = tuple(authored.diffuse_color)
        if authored.use_nodes:
            shaders = [node for node in authored.node_tree.nodes if node.type == "BSDF_PRINCIPLED"]
            if len(shaders) != 1:
                stop("expected a single diffuse color")
            base, alpha = shaders[0].inputs["Base Color"], shaders[0].inputs["Alpha"]
            if base.is_linked or alpha.is_linked or alpha.default_value != 1:
                stop("base color must be a flat opaque color")
            color = tuple(base.default_value)
        if color[3] != 1:
            stop("transparency is not supported")
        # Blender may synthesize FBX specular nodes even for simple materials.
        # GM only preserves opaque diffuse color in v1, so export that explicitly.
        material = bpy.data.materials.new("WindsBayOpaque")
        material.use_nodes = True
        material.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = color
        obj.data.materials.clear()
        obj.data.materials.append(material)
    matrix = obj.matrix_world.copy()
    if not all(math.isfinite(x) for row in matrix for x in row) or matrix.to_3x3().determinant() <= 1e-10:
        stop("degenerate or mirrored world transform")
    # Apply the whole FBX world transform, including units/orientation and empty-parent transforms.
    # The existing GLB importer deliberately accepts identity transforms only.
    obj.parent = None
    obj.matrix_world = matrix
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if "FINISHED" not in bpy.ops.object.transform_apply(location=True, rotation=True, scale=True):
        stop("could not bake world transforms")
    result = bpy.ops.export_scene.gltf(
        filepath=str(target), export_format="GLB", use_selection=True,
        export_animations=False, export_skins=False, export_morph=False,
        export_materials="EXPORT", export_image_format="NONE", export_vertex_color="NONE",
        export_texcoords=True, export_normals=True, export_tangents=False,
        export_extras=False, export_draco_mesh_compression_enable=False)
    if "FINISHED" not in result or not target.is_file():
        stop("could not produce intermediate GLB")
    print("WB_FBX_BRIDGE_OK Blender=" + bpy.app.version_string, flush=True)


if __name__ == "__main__":
    main()
