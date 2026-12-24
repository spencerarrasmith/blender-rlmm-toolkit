# SPDX-License-Identifier: GPL-3.0-or-later
"""Rocket League's surfaces for Blender materials.

Each of the engine's materials has a node group. The group's inputs are the parameters that a material
instance can change, and its nodes imitate how it looks.

A material's Surface dropdown lists the file's shader node groups, and that is the only part of it an
add-on can fill. A group with several outputs shows up as a heading with the outputs as its items. So
there is one more group, the menu, that has an output for each material and does nothing else. As soon
as someone picks one, the node gets the group of that material instead. Those groups have names that
start with a dot, which keeps them out of the dropdown.
"""
import re

import bpy

from . import icons
from .udk_writer import PARENT_MATERIALS, SCALAR, TEXTURE, VECTOR, GameMaterial

GROUP_KEY = "rlmm_material"             # the custom property that holds the engine's name for it
VERSION_KEY, VERSION = "rlmm_version", 1        # raise it when the groups change, so that files get the new ones
GAME_KEY = "rlmm_game_material"         # the custom property of a material that stands for one of the game's own
MENU = "Rocket League"                  # the menu's name, and what it has there instead


# ------------------------------------------------------------------ building the groups

class _Builder:
    """Adds nodes to a group. Values can be sockets, or constants."""

    def __init__(self, tree):
        self.tree = tree
        self.inputs = self.node("NodeGroupInput").outputs

    def node(self, kind, *values, **settings):
        node = self.tree.nodes.new(kind)
        for name, value in settings.items():
            setattr(node, name, value)
        for socket, value in zip(node.inputs, values):
            self.set(socket, value)
        return node

    def set(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        else:
            socket.default_value = value

    def math(self, operation, *values):
        return self.node("ShaderNodeMath", *values, operation=operation).outputs[0]

    def vector(self, operation, *values):
        return self.node("ShaderNodeVectorMath", *values, operation=operation).outputs[0]

    def scaled(self, vector, factor):
        node = self.node("ShaderNodeVectorMath", vector, operation='SCALE')
        self.set(node.inputs["Scale"], factor)
        return node.outputs[0]

    def vertex_color(self):
        """Color and alpha of the active color attribute. A mesh without one counts as white, as in Unreal.

        Without one, Blender's node is black, and its alpha differs between EEVEE and Cycles. So this looks at the
        mesh's own count: the index is -1 without any. Alpha is 0 for objects that don't have such an index."""
        node = self.node("ShaderNodeVertexColor")
        channels = self.node("ShaderNodeSeparateColor", node.outputs["Color"]).outputs
        index = self.node("ShaderNodeAttribute", attribute_type='OBJECT',
                          attribute_name="color_attributes.render_color_index").outputs
        painted = self.math('MULTIPLY', self.math('GREATER_THAN', index["Fac"], -0.5), index["Alpha"])
        missing = self.math('SUBTRACT', 1.0, painted)
        return [self.math('MULTIPLY_ADD', value, painted, missing) for value in (*channels, node.outputs["Alpha"])]

    def output(self, shader):
        self.tree.links.new(shader.outputs[0], self.node("NodeGroupOutput").inputs[0])


def _level_coloration_lit(b):
    b.output(b.node("ShaderNodeBsdfDiffuse", b.inputs["Color"]))


def _level_coloration_unlit(b):
    b.output(b.node("ShaderNodeEmission", b.inputs["Color"]))


def _painted(b, diffuse, normal):
    """What both vertex paint materials do with their blended diffuse color and (unpacked) normal."""
    get = b.inputs
    shader = b.node("ShaderNodeBsdfPrincipled")
    bump = b.vector('MULTIPLY_ADD', b.vector('MULTIPLY', normal, get["NormalMultiply"]), (0.5,) * 3, (0.5,) * 3)
    normal_map = b.node("ShaderNodeNormalMap")
    b.set(normal_map.inputs["Color"], bump)
    # The roughness that gives a highlight about as big as this specular power
    roughness = b.math('POWER', b.math('DIVIDE', 2.0, b.math('ADD', get["SpecPower"], 2.0)), 0.25)
    for name, value in (
            ("Base Color", diffuse), ("Roughness", roughness), ("Normal", normal_map.outputs[0]),
            ("Specular Tint", b.scaled(get["Spec"], get["SpecularMultValue"])),
            ("Emission Color", get["Emissive"]), ("Emission Strength", get["EmissiveMultiply"])):
        b.set(shader.inputs[name], value)
    b.output(shader)


def _unpacked(b, name):
    return b.vector('MULTIPLY_ADD', b.inputs[name], (2.0,) * 3, (-1.0,) * 3)


def _vertex_paint_2tex(b):
    red, green, blue, alpha = b.vertex_color()

    def mix(second, first):
        return b.vector('ADD', b.scaled(first, alpha), b.scaled(second, b.math('SUBTRACT', 1.0, alpha)))

    tint = b.node("ShaderNodeCombineXYZ", red, green, blue).outputs[0]
    _painted(b, b.vector('MULTIPLY', mix(b.inputs["Diffuse2"], b.inputs["Diffuse"]), tint),
             mix(_unpacked(b, "Normal2"), _unpacked(b, "Normal")))


def _vertex_paint_4tex(b):
    weights = b.vertex_color()

    def mix(values):
        parts = [b.scaled(value, weight) for value, weight in zip(values, weights)]
        return b.vector('ADD', b.vector('ADD', parts[0], parts[1]), b.vector('ADD', parts[2], parts[3]))

    _painted(b, mix(b.inputs[n] for n in ("Diffuse", "Diffuse2", "Diffuse3", "Diffuse4")),
             mix(_unpacked(b, n) for n in ("Normal", "Normal2", "Normal3", "Normal4")))


_NODES = {
    "VertexPaint_2Tex_Color": _vertex_paint_2tex, "VertexPaint_4Tex": _vertex_paint_4tex,
    "LevelColorationLitMaterial": _level_coloration_lit, "LevelColorationUnlitMaterial": _level_coloration_unlit}


def _texture_default(parent, name):
    """What to show where there's no texture."""
    if name.startswith("Normal"):
        return 0.5, 0.5, 1.0, 1.0       # flat
    # The four are added up, so the ones without a texture have to be black
    gray = name == "Diffuse" or name == "Diffuse2" and parent != "VertexPaint_4Tex"
    return (0.5, 0.5, 0.5, 1.0) if gray else (0.0, 0.0, 0.0, 1.0)


def _add_nodes(tree):
    tree.nodes.clear()
    _NODES[tree[GROUP_KEY]](_Builder(tree))
    for column, node in enumerate(tree.nodes):
        node.location = 200 * (column // 6), -180 * (column % 6)
    tree[VERSION_KEY] = VERSION


def _update_group(tree):
    """Bring a group from an older version of the add-on up to date, and the inputs that nobody changed."""
    nodes = [node for material in bpy.data.materials if material.node_tree and not material.library
             for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeGroup" and node.node_tree == tree]
    for name, parameter in PARENT_MATERIALS[tree[GROUP_KEY]].parameters.items():
        socket = tree.interface.items_tree.get(name)
        if parameter.kind != TEXTURE or socket is None:
            continue
        old, new = tuple(socket.default_value), _texture_default(tree[GROUP_KEY], name)
        for node in nodes if old != new else ():
            if tuple(node.inputs[name].default_value) == old:
                node.inputs[name].default_value = new
        socket.default_value = new
    _add_nodes(tree)


def _add_group(parent):
    tree = bpy.data.node_groups.new("." + parent, "ShaderNodeTree")
    tree[GROUP_KEY] = parent
    tree.interface.new_socket("Surface", in_out='OUTPUT', socket_type="NodeSocketShader")
    for name, parameter in PARENT_MATERIALS[parent].parameters.items():
        if parameter.kind == SCALAR:
            kind, default = "NodeSocketFloat", parameter.default
        elif parameter.kind == VECTOR and name == "Color":
            kind, default = "NodeSocketColor", (*parameter.default[:3], 1.0)
        elif parameter.kind == VECTOR:
            kind, default = "NodeSocketVector", parameter.default[:3]
        else:
            kind, default = "NodeSocketColor", _texture_default(parent, name)
        socket = tree.interface.new_socket(name, in_out='INPUT', socket_type=kind)
        socket.default_value = default
    _add_nodes(tree)
    return tree


def _add_menu():
    tree = bpy.data.node_groups.new(MENU, "ShaderNodeTree")
    tree[GROUP_KEY] = MENU
    for parent in PARENT_MATERIALS:
        tree.interface.new_socket(parent, in_out='OUTPUT', socket_type="NodeSocketShader")


def _find_group(name):
    return next((tree for tree in bpy.data.node_groups if tree.get(GROUP_KEY) == name and not tree.library), None)


@bpy.app.handlers.persistent
def ensure_menu(*_):
    """Add the menu if this file doesn't have it. Blender doesn't save it, as no material keeps using it."""
    if _find_group(MENU) is None:
        _add_menu()
    for tree in bpy.data.node_groups:
        if tree.get(GROUP_KEY) not in PARENT_MATERIALS or tree.library:
            continue
        if not tree.name.startswith("."):       # from before there was a menu
            tree.name = "." + tree.name
        if tree.get(VERSION_KEY, 0) < VERSION:
            _update_group(tree)
    apply_choices()


# ------------------------------------------------------------------ picking from the menu

def apply_choices():
    """Give every node that still has the menu the group for the output it was picked by."""
    for material in bpy.data.materials:
        tree = material.node_tree
        for node in tree.nodes if tree and not material.library else ():
            if node.bl_idname != "ShaderNodeGroup" or not node.node_tree:
                continue
            name = node.node_tree.get(GROUP_KEY)
            if name in PARENT_MATERIALS and not node.label:
                node.label = name               # or the dropdown would show the dot
            if name != MENU:
                continue
            chosen = next((output for output in node.outputs if output.is_linked), None)
            if chosen is None:
                continue                        # just added in the Shader Editor
            parent, targets = chosen.name, [link.to_socket for link in chosen.links]
            node.node_tree = _find_group(parent) or _add_group(parent)
            node.label = parent
            for target in targets:
                tree.links.new(node.outputs[0], target)


@bpy.app.handlers.persistent
def _watch_menu(*_):
    """Runs after every change, so it only checks whether the menu is in use. Changing things has to wait
    until Blender is done with its update."""
    menu = _find_group(MENU)
    if menu and menu.users and not bpy.app.timers.is_registered(apply_choices):
        bpy.app.timers.register(apply_choices, first_interval=0.0)


# ------------------------------------------------------------------ the game's own materials

def use_game_material(mesh, reference):
    """Make the mesh's material stand for one of the game's. `reference` is written as UDK does: Class'Path'."""
    name = reference.strip("'").rpartition(".")[2]
    if not mesh.materials:
        mesh.materials.append(bpy.data.materials.new(name))
    own = mesh.materials[0]
    material = next((m for m in bpy.data.materials if m.get(GAME_KEY) == reference and not m.library), None)
    if material is None:
        own.name = name
        own[GAME_KEY] = reference
    elif material != own:
        mesh.materials[0] = material
        if not own.users:
            bpy.data.materials.remove(own)


def parse_reference(reference):
    """The udk_writer.GameMaterial for something like Material'Package.Group.Name', or None."""
    found = re.fullmatch(r"(Material|MaterialInstanceConstant)'(\w+(?:\.\w+)+)'", reference)
    return found and GameMaterial(*found.groups())


def game_material(material):
    """The udk_writer.GameMaterial that a material stands for, or None."""
    return parse_reference(str(material.get(GAME_KEY, "")))


# ------------------------------------------------------------------ reading materials

def surface_group(material):
    """The group node that a material has as its surface, if it's one of these. Otherwise None."""
    tree = material.node_tree
    output = tree and tree.get_output_node('ALL')
    socket = output and output.inputs["Surface"]
    while socket and socket.is_linked:
        node = socket.links[0].from_node
        if node.bl_idname == "NodeReroute":
            socket = node.inputs[0]
            continue
        ours = (node.bl_idname == "ShaderNodeGroup" and node.node_tree
                and node.node_tree.get(GROUP_KEY) in PARENT_MATERIALS)
        return node if ours else None
    return None


def _source(socket):
    """The output that is plugged into an input, or None."""
    while socket.is_linked:
        source = socket.links[0].from_socket
        if source.node.bl_idname != "NodeReroute":
            return source
        socket = source.node.inputs[0]
    return None


def read_parameters(node):
    """The parameters of such a node as {name: value}, and the inputs with links that can't be used.

    A texture's value is an image, or a color as (r, g, b) in linear light."""
    values, unusable = {}, []
    for name, parameter in PARENT_MATERIALS[node.node_tree[GROUP_KEY]].parameters.items():
        socket = node.inputs.get(name)
        if socket is None:
            continue
        if source := _source(socket):
            kind = source.node.bl_idname
            image = source.node.image if kind == "ShaderNodeTexImage" and source.name == "Color" else None
            if parameter.kind == TEXTURE and image:
                values[name] = image
                continue
            if kind in {"ShaderNodeRGB", "ShaderNodeValue"}:
                socket = source
            else:
                unusable.append(name)
        value = socket.default_value
        if parameter.kind == TEXTURE:
            values[name] = tuple(value[:3]) if hasattr(value, "__len__") else (value,) * 3
            continue
        if parameter.kind == SCALAR:
            values[name] = float(value if isinstance(value, float) else sum(value[:3]) / 3)
        else:
            values[name] = (*value[:3], parameter.default[3]) if hasattr(value, "__len__") else (
                *(value,) * 3, parameter.default[3])
    return values, unusable


class RLMM_PT_material(bpy.types.Panel):
    """What a material is exported as, if that is one of the game's own. Otherwise its images, with what can be
    set for each. That is kept with the image, because it also becomes one texture, however many materials use it."""
    bl_label = "Rocket League"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"
    bl_order = 10000                    # at the bottom, as for objects

    @staticmethod
    def images(context):
        """{image: names of the inputs it's plugged into}"""
        node = context.material and surface_group(context.material)
        found = {}
        for name, value in read_parameters(node)[0].items() if node else ():
            if isinstance(value, bpy.types.Image):
                found.setdefault(value, []).append(name)
        return found

    @classmethod
    def poll(cls, context):
        return bool(context.material and game_material(context.material) or cls.images(context))

    def draw_header(self, context):
        self.layout.label(text="", icon_value=icons.logo())

    def draw(self, context):
        if game_material(context.material) and not surface_group(context.material):
            self.layout.label(text="Exported as the game's own material:")
            self.layout.label(text=context.material[GAME_KEY], icon='MATERIAL')
        for image, names in self.images(context).items():
            row = self.layout.row()
            row.label(text=f"{', '.join(names)}: {image.name}", icon='IMAGE_DATA')
            row.prop(image.rlmm, "no_mipmaps")


def register():
    bpy.utils.register_class(RLMM_PT_material)
    bpy.app.handlers.load_post.append(ensure_menu)
    bpy.app.handlers.depsgraph_update_post.append(_watch_menu)
    bpy.app.timers.register(ensure_menu, first_interval=0.0)        # for the open file, which is locked until later


def unregister():
    for timer in (ensure_menu, apply_choices):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    bpy.app.handlers.depsgraph_update_post.remove(_watch_menu)
    bpy.app.handlers.load_post.remove(ensure_menu)
    bpy.utils.unregister_class(RLMM_PT_material)
