# SPDX-License-Identifier: GPL-3.0-or-later
"""The game's surfaces for Blender materials.

Each of the engine's materials has a node group. The group's inputs are the parameters that a material
instance can change, and its nodes imitate how it looks.

A material's Surface dropdown lists the file's shader node groups, and that is the only part of it an
add-on can fill. A group with several outputs shows up as a heading with the outputs as its items. So
there is one more group, the menu, that has an output for each material and does nothing else. As soon
as someone picks one, the node gets the group of that material instead. Those groups have names that
start with a dot, which keeps them out of the dropdown.

Dummy Asset is the odd one out. It stands for any material in the game's packages, by name.
"""
import re

import bpy

from ..ui import icons
from ..udk.classes import GameMaterial
from ..udk.definitions import PARENT_MATERIALS, SCALAR, TEXTURE, VECTOR

GROUP_KEY = "rlmm_material"             # the custom property that holds the engine's name for it
VERSION_KEY, VERSION = "rlmm_version", 2        # raise it when the groups change, so that files get the new ones
OLD_DUMMY_KEY = "rlmm_game_material"    # what the boosts' materials had before there were Dummy Assets
DUMMY = "Dummy Asset"
MENU = "RLMM Toolkit"                   # the menu's name, and what it has there instead
OLD_MENU = "Rocket League"


# ------------------------------------------------------------------ building the groups

class _Builder:
    """Adds nodes to a group. Values can be sockets, or constants."""

    def __init__(self, tree):
        self.tree = tree

    def input(self, name):
        """One of the group's inputs. Each use has its own node with only that, or there would be links all over."""
        node = self.node("NodeGroupInput")
        for socket in node.outputs:
            socket.hide = socket.name != name
        return node.outputs[name]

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

    def mix(self, factor, first, second):
        """`first` where the factor is 0, `second` where it's 1. For vectors and colors."""
        node = self.node("ShaderNodeMix", data_type='VECTOR')
        for name, value in (("Factor", factor), ("A", first), ("B", second)):       # it has some for each data type
            self.set(next(socket for socket in node.inputs if socket.name == name and socket.enabled), value)
        return next(socket for socket in node.outputs if socket.enabled)

    def vertex_color(self):
        """(color, alpha) of the active color attribute. A mesh without one counts as white, as in Unreal.

        Without one, Blender's node is black, and its alpha differs between EEVEE and Cycles. So this looks at the
        mesh's own count: the index is -1 without any. Alpha is 0 for objects that don't have such an index."""
        node = self.node("ShaderNodeVertexColor")
        index = self.node("ShaderNodeAttribute", attribute_type='OBJECT',
                          attribute_name="color_attributes.render_color_index").outputs
        painted = self.math('MULTIPLY', self.math('GREATER_THAN', index["Fac"], -0.5), index["Alpha"])
        alpha = self.math('MULTIPLY_ADD', node.outputs["Alpha"], painted, self.math('SUBTRACT', 1.0, painted))
        return self.mix(painted, (1.0,) * 3, node.outputs["Color"]), alpha

    def output(self, shader):
        self.tree.links.new(shader.outputs[0], self.node("NodeGroupOutput").inputs[0])


def _level_coloration_lit(b):
    b.output(b.node("ShaderNodeBsdfDiffuse", b.input("Color")))


def _level_coloration_unlit(b):
    b.output(b.node("ShaderNodeEmission", b.input("Color")))


def _painted(b, diffuse, normal):
    """What both vertex paint materials do with their blended diffuse color and (unpacked) normal."""
    shader = b.node("ShaderNodeBsdfPrincipled")
    bump = b.vector('MULTIPLY_ADD', b.vector('MULTIPLY', normal, b.input("NormalMultiply")), (0.5,) * 3, (0.5,) * 3)
    normal_map = b.node("ShaderNodeNormalMap")
    b.set(normal_map.inputs["Color"], bump)
    # The roughness that gives a highlight about as big as this specular power
    roughness = b.math('POWER', b.math('DIVIDE', 2.0, b.math('ADD', b.input("SpecPower"), 2.0)), 0.25)
    for name, value in (
            ("Base Color", diffuse), ("Roughness", roughness), ("Normal", normal_map.outputs[0]),
            ("Specular Tint", b.scaled(b.input("Spec"), b.input("SpecularMultValue"))),
            ("Emission Color", b.input("Emissive")), ("Emission Strength", b.input("EmissiveMultiply"))):
        b.set(shader.inputs[name], value)
    b.output(shader)


def _unpacked(b, normal):
    return b.vector('MULTIPLY_ADD', normal, (2.0,) * 3, (-1.0,) * 3)


def _vertex_paint_2tex(b):
    color, alpha = b.vertex_color()
    diffuse = b.mix(alpha, b.input("Diffuse2"), b.input("Diffuse"))
    normal = b.mix(alpha, b.input("Normal2"), b.input("Normal"))
    _painted(b, b.vector('MULTIPLY', diffuse, color), _unpacked(b, normal))


def _vertex_paint_4tex(b):
    color, alpha = b.vertex_color()
    weights = [*b.node("ShaderNodeSeparateXYZ", color).outputs, alpha]

    def mix(values):
        parts = [b.scaled(value, weight) for value, weight in zip(values, weights)]
        return b.vector('ADD', b.vector('ADD', parts[0], parts[1]), b.vector('ADD', parts[2], parts[3]))

    _painted(b, mix(b.input(n) for n in ("Diffuse", "Diffuse2", "Diffuse3", "Diffuse4")),
             mix(_unpacked(b, b.input(n)) for n in ("Normal", "Normal2", "Normal3", "Normal4")))


def _dummy_asset(b):
    checker = b.node("ShaderNodeTexChecker", b.node("ShaderNodeTexCoord").outputs["UV"],
                     (0.8, 0.8, 0.8, 1.0), (0.25, 0.25, 0.25, 1.0), 8.0)
    b.output(b.node("ShaderNodeBsdfDiffuse", b.vector('MULTIPLY', checker.outputs["Color"], b.input("Color"))))


_NODES = {
    "VertexPaint_2Tex_Color": _vertex_paint_2tex, "VertexPaint_4Tex": _vertex_paint_4tex,
    "LevelColorationLitMaterial": _level_coloration_lit, "LevelColorationUnlitMaterial": _level_coloration_unlit,
    DUMMY: _dummy_asset}                # in the order of the dropdown


# ------------------------------------------------------------------ laying out their nodes

def _height(node):
    """About how tall a node is drawn. Blender only knows once it's on screen."""
    if node.bl_idname == "ShaderNodeBsdfPrincipled":
        return 400                      # most of its inputs are in closed panels
    rows = {"ShaderNodeMath": 2, "ShaderNodeVectorMath": 1, "ShaderNodeNormalMap": 2, "ShaderNodeVertexColor": 1,
            "ShaderNodeAttribute": 2, "ShaderNodeTexCoord": 2, "ShaderNodeMix": 3}.get(node.bl_idname, 0)
    rows += sum(not socket.hide and socket.enabled for socket in node.outputs)
    rows += sum(4 if socket.type == 'VECTOR' and not socket.is_linked and not socket.hide_value else 1
                for socket in node.inputs if not socket.hide and socket.enabled)
    return 35 + 22 * rows


def _arrange(tree):
    """Put the nodes in columns, so that every link goes from left to right."""
    targets = {node: [] for node in tree.nodes}         # node: [(node it's linked to, which of its inputs)]
    for link in tree.links:
        targets[link.from_node].append((link.to_node, list(link.to_node.inputs).index(link.to_socket)))

    columns = {}                                        # node: the number of columns to its right

    def column_of(node):
        if node not in columns:
            columns[node] = max((column_of(target) + 1 for target, _ in targets[node]), default=0)
        return columns[node]

    x, middles = 0.0, {}
    for column in range(max(map(column_of, tree.nodes)) + 1):
        nodes = [node for node in tree.nodes if columns[node] == column]
        x -= max(node.width for node in nodes) + 60
        # As close as possible to what they're linked to, in the order of the inputs there
        wanted = {node: sum(middles[target] - 22 * i for target, i in targets[node]) / max(len(targets[node]), 1)
                  for node in nodes}
        nodes.sort(key=lambda node: -wanted[node])
        tops, y = [], 0.0
        for node in nodes:
            tops.append(y)
            y -= _height(node) + 30
        shift = sum(wanted[node] - top + _height(node) / 2 for node, top in zip(nodes, tops)) / len(nodes)
        for node, top in zip(nodes, tops):
            node.location = x, top + shift
            middles[node] = top + shift - _height(node) / 2


# ------------------------------------------------------------------ the groups themselves

def _parameters(name):
    return PARENT_MATERIALS[name].parameters if name in PARENT_MATERIALS else {}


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
    _arrange(tree)
    tree[VERSION_KEY] = VERSION


def _update_group(tree):
    """Bring a group from an older version of the add-on up to date, and the inputs that nobody changed."""
    nodes = [node for material in bpy.data.materials if material.node_tree and not material.library
             for node in material.node_tree.nodes if node.bl_idname == "ShaderNodeGroup" and node.node_tree == tree]
    for name, parameter in _parameters(tree[GROUP_KEY]).items():
        socket = tree.interface.items_tree.get(name)
        if parameter.kind != TEXTURE or socket is None:
            continue
        old, new = tuple(socket.default_value), _texture_default(tree[GROUP_KEY], name)
        for node in nodes if old != new else ():
            if tuple(node.inputs[name].default_value) == old:
                node.inputs[name].default_value = new
        socket.default_value = new
    if tree[GROUP_KEY] == DUMMY and "Color" not in tree.interface.items_tree:
        _add_dummy_color(tree)
        for node in nodes:
            node.inputs["Color"].default_value = 1.0, 1.0, 1.0, 1.0
    _add_nodes(tree)


def _add_dummy_color(tree):
    socket = tree.interface.new_socket("Color", in_out='INPUT', socket_type="NodeSocketColor")
    socket.default_value = 1.0, 1.0, 1.0, 1.0
    socket.description = "To tell materials apart in Blender. The game doesn't use it"


def _add_group(parent, data=None):
    tree = (data or bpy.data).node_groups.new("." + parent, "ShaderNodeTree")
    tree[GROUP_KEY] = parent
    tree.interface.new_socket("Surface", in_out='OUTPUT', socket_type="NodeSocketShader")
    for name, parameter in _parameters(parent).items():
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
    if parent == DUMMY:
        _add_dummy_color(tree)
    _add_nodes(tree)
    return tree


def _complete_menu():
    """Add the menu, or what an older version of the add-on didn't have in it."""
    tree = _find_group(MENU) or _find_group(OLD_MENU) or bpy.data.node_groups.new(MENU, "ShaderNodeTree")
    if tree.get(GROUP_KEY) != MENU:
        tree.name = tree[GROUP_KEY] = MENU
    for name in _NODES:
        if name not in tree.interface.items_tree:
            tree.interface.new_socket(name, in_out='OUTPUT', socket_type="NodeSocketShader")


def _find_group(name, data=None):
    return next((tree for tree in (data or bpy.data).node_groups if tree.get(GROUP_KEY) == name and not tree.library), None)


@bpy.app.handlers.persistent
def ensure_menu(*_):
    """Add the menu if this file doesn't have it. Blender doesn't save it, as no material keeps using it."""
    _complete_menu()
    for tree in bpy.data.node_groups:
        if tree.get(GROUP_KEY) not in _NODES or tree.library:
            continue
        if not tree.name.startswith("."):       # from before there was a menu
            tree.name = "." + tree.name
        if tree.get(VERSION_KEY, 0) < VERSION:
            _update_group(tree)
    for material in bpy.data.materials:
        if material.library or OLD_DUMMY_KEY not in material:
            continue
        if _surface(material)[0] is None:
            make_dummy(material, material[OLD_DUMMY_KEY])
        del material[OLD_DUMMY_KEY]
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
            if name in _NODES and not node.label:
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

def make_dummy(material, reference, data=None):
    """Give a material the Dummy Asset surface, and return its node. `reference` is written as UDK does: Class'Path'.
    `data`: where the material is, if not in the open file."""
    tree = material.node_tree
    output = tree.get_output_node('ALL') or tree.nodes.new("ShaderNodeOutputMaterial")
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = _find_group(DUMMY, data) or _add_group(DUMMY, data)
    node.label = DUMMY
    node.location = output.location.x - 200, output.location.y
    tree.links.new(node.outputs[0], output.inputs["Surface"])
    material.rlmm.dummy_asset = reference
    return node


def use_dummy(mesh, reference):
    """Replace the mesh's material with a Dummy Asset for one of the game's, which all such meshes share."""
    material = next((m for m in bpy.data.materials if not m.library and is_dummy(m)
                     and m.rlmm.dummy_asset.strip() == reference), None)
    if material is None:
        material = bpy.data.materials.new(reference.strip("'").rpartition(".")[2])
        material.node_tree.nodes.clear()
        make_dummy(material, reference)
    own = mesh.materials[0] if mesh.materials else None
    mesh.materials.clear()
    mesh.materials.append(material)
    if own and not own.users:
        bpy.data.materials.remove(own)


def parse_reference(reference, *kinds):
    """The udk GameMaterial for something like Material'Package.Group.Name', or None. `kinds`: classes to accept."""
    kinds = kinds or ("Material", "DecalMaterial", "MaterialInstanceConstant", "MaterialInstanceTimeVarying")
    found = re.fullmatch(rf"({'|'.join(kinds)})'([\w-]+(?:\.[\w-]+)+)'", reference.strip())
    return found and GameMaterial(*found.groups())


def is_dummy(material):
    return _surface(material)[0] == DUMMY


def game_material(material):
    """The udk GameMaterial that a Dummy Asset stands for, or None."""
    return parse_reference(material.rlmm.dummy_asset) if is_dummy(material) else None


def reacts_to_ball(material):
    """Whether the game only shows the material properly on a DynamicMeshActor_TA. `material` may be None."""
    return material is not None and is_dummy(material) and material.rlmm.dynamic_mesh_actor


# ------------------------------------------------------------------ reading materials

def _surface(material):
    """(name, node) of the group node that a material has as its surface, or (None, None) if it's not one of these."""
    tree = material.node_tree
    output = tree and tree.get_output_node('ALL')
    socket = output and output.inputs["Surface"]
    while socket and socket.is_linked:
        node = socket.links[0].from_node
        if node.bl_idname == "NodeReroute":
            socket = node.inputs[0]
            continue
        name = node.node_tree.get(GROUP_KEY) if node.bl_idname == "ShaderNodeGroup" and node.node_tree else None
        return (name, node) if name in _NODES else (None, None)
    return None, None


def surface_group(material):
    """The group node of a material that becomes an instance of one of the PARENT_MATERIALS. Otherwise None."""
    name, node = _surface(material)
    return node if name in PARENT_MATERIALS else None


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
    """The images of a material, with what can be set for each. That is kept with the image, because it also
    becomes one texture, however many materials use it."""
    bl_label = "RLMM Toolkit"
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
        return bool(cls.images(context))

    def draw_header(self, context):
        self.layout.label(text="", icon_value=icons.logo())

    def draw(self, context):
        for image, names in self.images(context).items():
            row = self.layout.row()
            row.label(text=f"{', '.join(names)}: {image.name}", icon='IMAGE_DATA')
            if parse_reference(image.rlmm.dummy_asset, "Texture2D"):
                self.layout.label(text=image.rlmm.dummy_asset, icon='PACKAGE')      # the game has its own pixels
            else:
                row.prop(image.rlmm, "no_mipmaps")


def _draw_dummy_asset(self, context):
    """Right below the Surface dropdown."""
    material = context.material
    if not material or not is_dummy(material):
        return
    column = self.layout.column()
    column.use_property_split = False
    column.label(text="In-Game Material:")
    column.prop(material.rlmm, "dummy_asset", text="", placeholder="Material'Package.Group.Name'")
    if material.rlmm.dummy_asset and not game_material(material):
        column.label(text="Not a full name like Material'Package.Group.Name'", icon='ERROR')
    column.prop(material.rlmm, "dynamic_mesh_actor")


_extended = []                          # the panels with that


def _extend_surface_panels():
    """EEVEE and Cycles each have their own. Cycles is an add-on too, so it may come after this one."""
    for name in ("EEVEE_MATERIAL_PT_surface", "CYCLES_MATERIAL_PT_surface"):
        panel = getattr(bpy.types, name, None)
        if panel and panel not in _extended:
            panel.append(_draw_dummy_asset)
            _extended.append(panel)


def _finish_register():
    """What has to wait until Blender is done starting up."""
    ensure_menu()
    _extend_surface_panels()


def register():
    bpy.utils.register_class(RLMM_PT_material)
    bpy.app.handlers.load_post.append(ensure_menu)
    bpy.app.handlers.depsgraph_update_post.append(_watch_menu)
    bpy.app.timers.register(_finish_register, first_interval=0.0)


def unregister():
    while _extended:
        _extended.pop().remove(_draw_dummy_asset)
    for timer in (_finish_register, apply_choices):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    bpy.app.handlers.depsgraph_update_post.remove(_watch_menu)
    bpy.app.handlers.load_post.remove(ensure_menu)
    bpy.utils.unregister_class(RLMM_PT_material)
