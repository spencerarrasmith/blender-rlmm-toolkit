# SPDX-License-Identifier: GPL-3.0-or-later
"""Rocket League's surfaces for Blender materials.

A material's Surface dropdown lists the file's shader node groups, and that is the only part of it an
add-on can fill. So each of the engine's materials gets a node group with its name. The group's inputs
are the parameters that a material instance can change, and its nodes imitate how it looks.
"""
import bpy

from .udk_writer import PARENT_MATERIALS, SCALAR, TEXTURE, VECTOR

GROUP_KEY = "rlmm_material"             # the custom property that holds the engine's name for it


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
        """Color and alpha of the active color attribute. A mesh without one counts as white, as in Unreal."""
        node = self.node("ShaderNodeVertexColor")
        channels = self.node("ShaderNodeSeparateColor", node.outputs["Color"]).outputs
        total = self.math('ADD', self.math('ADD', channels[0], channels[1]),
                          self.math('ADD', channels[2], node.outputs["Alpha"]))
        missing = self.math('LESS_THAN', total, 1e-4)
        return [self.math('ADD', value, missing) for value in (*channels, node.outputs["Alpha"])]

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


def _texture_default(name):
    """What to show where there's no texture."""
    if name.startswith("Normal"):
        return 0.5, 0.5, 1.0, 1.0       # flat
    return (0.5, 0.5, 0.5, 1.0) if name.startswith("Diffuse") else (0.0, 0.0, 0.0, 1.0)


def _add_group(parent):
    tree = bpy.data.node_groups.new(parent, "ShaderNodeTree")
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
            kind, default = "NodeSocketColor", _texture_default(name)
        socket = tree.interface.new_socket(name, in_out='INPUT', socket_type=kind)
        socket.default_value = default
    _NODES[parent](_Builder(tree))
    for column, node in enumerate(tree.nodes):
        node.location = 200 * (column // 6), -180 * (column % 6)


@bpy.app.handlers.persistent
def ensure_groups(*_):
    """Add the groups this file doesn't have. Blender doesn't save the ones that no material uses."""
    present = {tree.get(GROUP_KEY) for tree in bpy.data.node_groups}
    for parent in PARENT_MATERIALS:
        if parent not in present:
            _add_group(parent)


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


def read_parameters(node):
    """The scalars and vectors of such a node as {name: value}, and the names of inputs with links that can't be used."""
    values, unusable = {}, []
    for name, parameter in PARENT_MATERIALS[node.node_tree[GROUP_KEY]].parameters.items():
        socket = node.inputs.get(name)
        if socket is None:
            continue
        if socket.is_linked:
            source = socket.links[0].from_node
            if parameter.kind != TEXTURE and source.bl_idname in {"ShaderNodeRGB", "ShaderNodeValue"}:
                socket = source.outputs[0]
            else:
                unusable.append(name)
        if parameter.kind == TEXTURE:
            continue
        value = socket.default_value
        if parameter.kind == SCALAR:
            values[name] = float(value if isinstance(value, float) else sum(value[:3]) / 3)
        else:
            values[name] = (*value[:3], parameter.default[3]) if hasattr(value, "__len__") else (
                *(value,) * 3, parameter.default[3])
    return values, unusable


def register():
    bpy.app.handlers.load_post.append(ensure_groups)
    bpy.app.timers.register(ensure_groups, first_interval=0.0)      # for the open file, which is locked until later


def unregister():
    if bpy.app.timers.is_registered(ensure_groups):
        bpy.app.timers.unregister(ensure_groups)
    bpy.app.handlers.load_post.remove(ensure_groups)
