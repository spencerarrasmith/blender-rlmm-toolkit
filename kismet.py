# SPDX-License-Identifier: GPL-3.0-or-later
"""Kismet, UDK's visual scripting, as a type of node editor.

What the nodes are comes from assets/kismet_nodes.json, which was generated from UDK's and the game's class files:
their names, connectors, settings and default values. Settings keep the names and units that they have in UDK.

UDK draws variables below a node. Blender can't, so they are on the left, below the inputs:
    square      impulses, in on the left and out on the right
    circle      variables that the node reads
    diamond     variables that the node writes, and events
"""
import json
import re
from dataclasses import replace
from pathlib import Path

import blf
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
                       PointerProperty, StringProperty)

from . import matinee, udk_classes as udk
from .udk_definitions import BALL_FOLDER

_DATA = json.loads((Path(__file__).parent / "assets" / "kismet_nodes.json").read_text("utf-8"))
NODES = {node["class"]: node for node in _DATA["nodes"]}
TREE = "RLMM_KismetTree"
PREFIX = "RLMM_"                        # of the nodes' bl_idname. The rest is the name of UDK's class
SEQUENCE = "Sequence"
CUSTOM_BALL = "AddCustomGameBall"       # not a class of UDK's: it becomes several nodes, see _ball_nodes()
OBJECT = "__object"                     # what's added to a setting's name for the Blender object that it refers to
ANY = "SequenceVariable"
KINDS = {"Action": "New Action", "Condition": "New Condition", "Event": "New Event", "Variable": "New Variable"}
# Which variable goes with a setting that gets its own connector
VARIABLE_FOR = {"bool": "SeqVar_Bool", "int": "SeqVar_Int", "byte": "SeqVar_Int", "float": "SeqVar_Float",
                "string": "SeqVar_String", "name": "SeqVar_Name", "vector": "SeqVar_Vector"}


NODES[CUSTOM_BALL] = {
    **NODES["SeqAct_AddGameBall_TA"], "class": CUSTOM_BALL, "title": "Add Custom Game Ball", "parents": [],
    "description": "Replace the game ball with a custom ball archetype",
    "inputs": [{"name": "Add"}], "outputs": [{"name": "Added"}],
    "variables": [link for link in NODES["SeqAct_AddGameBall_TA"]["variables"]
                  if link["name"] in {"SpawnTransform", "SpawnedBall"}],
    "settings": [setting for setting in NODES["SeqAct_AddGameBall_TA"]["settings"] if setting[1] == "SequenceObject"]}

# Nodes that maps for Rocket League have no use for. They stay in kismet_nodes.json, but not in the editor.
# To bring one back, comment out its line.
DISABLED = {
    "SeqEvent_Console",
    "SeqEvent_AnimNotify",
    "SeqEvent_AIReachedRouteActor",
    "SeqEvent_AISeeEnemy",
    "SeqEvent_CrowdAgentReachedDestination",
    "GFxEvent_FSCommand",
    "SeqEvent_HudRenderImage",
    "SeqEvent_HudRenderText",
    "SeqEvent_MobileButton",
    "SeqEvent_MobileInput",
    "SeqEvent_MobileLook",
    "SeqEvent_MobileMotion",
    "SeqEvent_MobileObjectPicker",
    "SeqEvent_MobileRawInput",
    "SeqEvent_MobileSwipe",
    "SeqEvent_MobileTouch",
    "SeqEvent_TouchInput",
    "SeqEvent_MobileTouchInputVolume",
    "SeqEvent_ParticleEvent",
    "SeqEvent_GetInventory",
    "SeqEvent_LOS",
    "SeqEvent_SeeDeath",
    "SeqEvent_ConstraintBroken",
    "SeqEvent_HitWall",
    "SeqEvent_Mover",
    "SeqEvent_ProjectileLanded",
    "SeqEvent_RigidBodyCollision",
    "SeqCond_IsInCombat",
    "SeqCond_IsBenchmarking",
    "SeqCond_IsConsole",
    "SeqCond_IsLoggedIn",
    "SeqCond_IsPIE",
    "SeqCond_MatureLanguage",
    "SeqCond_IsSameTeam",
    "SeqCond_GetServerType",
    "SeqCond_ShowGore",
    "SeqAct_HeadTrackingControl",
    "SeqAct_MITV_Activate",
    "SeqAct_ModifyHealth",
    "SeqAct_AIAbortMoveToActor",
    "SeqAct_AIMoveToActor",
    "SeqAct_ModifyCover",
    "SeqAct_MobileCrowdSpawner",
    "SeqAct_PlayAgentAnimation",
    "SeqAct_GameCrowdPopulationManagerToggle",
    "SeqAct_MobileAddInputZones",
    "SeqAct_MobileClearInputZones",
    "SeqAct_MobileRemoveInputZone",
    "SeqAct_MobileSaveLoadValue",
    "SeqAct_SubstanceSetInputFloat",
    "SeqAct_SubstanceSetInputImg",
    "SeqAct_SubstanceSetInputInt",
    "SeqAct_SubstanceRender",
    # "SeqEvent_Touch",                 # what trigger volumes set off
}


# In UDK, a line between a node and a variable can mean either direction. Here, what a node writes is one of its
# outputs, and what it reads is an input. UDK's own mark for that, bWriteable, isn't set correctly everywhere.
_WRITTEN = {("SeqAct_GetVectorComponents", "X"), ("SeqAct_GetVectorComponents", "Y"),
            ("SeqAct_GetVectorComponents", "Z"), ("SeqAct_GetWeatherEnabled_TA", "Enabled"),
            ("SeqAct_SetObject", "Target"), ("SeqAct_SpawnActor_TA", "Spawned Actor"),
            ("SeqAct_SpawnFXActor_TA", "Spawned FXActor"),
            ("SeqAct_Toggle", "Bool"), ("SeqAct_ToggleHidden", "Bool"), ("SeqAct_ToggleHiddenGame", "Bool")}
_READ = {("SeqAct_CheckRotationAngle_TA", "Actor To Check"), ("SeqAct_Deproject", "X"), ("SeqAct_Deproject", "Y"),
         ("SeqAct_GetFTEState_TA", "CheckpointName"), ("SeqAct_IsInObjectList", "ObjectListVar"),
         ("SeqAct_SetBreakoutBallCharge_TA", "Charge"), ("SeqAct_SetBreakoutBallCharge_TA", "Team"),
         ("SeqAct_SetBreakoutTileDamage_TA", "Damage"), ("SeqAct_SetLocation", "Target")}
# Variables that nothing can be written to
_FIXED = {"InterpData", "SeqVar_ObjectVolume", "SeqVar_RandomFloat", "SeqVar_RandomInt"}
FOLLOW_DELAY = 0.008                    # 120 times a second: at exactly 1/120, rounding could skip every other time
VALUE, ASSIGN = "Value", "Assign"       # the connectors of variables


def _is_a(cls, base):
    return cls == base or base in NODES.get(cls, {}).get("parents", ())


# ------------------------------------------------------------------ settings

_groups = []                            # the property groups that settings need, in the order to register them
_items = {}                             # {type as text: property group with one `value`}


def _refers_to_actor(cls):
    return cls == "Object" or cls in _DATA["actors"]


def _readable(name):
    """A setting's name as the editor shows it: without the b that marks UDK's on/off settings."""
    return re.sub(r"^b(?=[A-Z])", "", name)


def _is_kismet(_, tree):
    return tree.bl_idname == TREE


def _properties(name, kind, default=None, update=None):
    """The Blender properties for a setting: {name: property}"""
    options = {"name": _readable(name), "update": update}
    if kind == "bool":
        return {name: BoolProperty(default=bool(default), **options)}
    if kind == "int":
        return {name: IntProperty(default=default or 0, **options)}
    if kind == "byte":
        return {name: IntProperty(default=default or 0, min=0, max=255, **options)}
    if kind == "float":
        return {name: FloatProperty(default=default or 0.0, precision=3, **options)}
    if kind in ("string", "name"):
        return {name: StringProperty(default=default or "", **options)}
    if kind in ("vector", "rotator", "vector2d"):
        size = 2 if kind == "vector2d" else 3
        return {name: FloatVectorProperty(size=size, default=default or (0.0,) * size, precision=3, **options)}
    if kind in ("color", "linearcolor"):
        return {name: FloatVectorProperty(size=4, default=default or (0.0, 0.0, 0.0, 1.0), min=0.0,
                                          subtype='COLOR_GAMMA' if kind == "color" else 'COLOR', **options)}
    if "enum" in kind:
        values = _DATA["enums"][kind["enum"]]
        return {name: EnumProperty(items=[(v, v, "") for v in values], default=default or values[0], **options)}
    if "struct" in kind:
        return {name: PointerProperty(type=_struct(kind["struct"]), name=_readable(name))}
    if "array" in kind:
        return {name: CollectionProperty(type=_item(kind["array"]), name=_readable(name))}
    if kind.get("class") == ANY:
        items = [(ANY, "None", ""), *((cls, NODES[cls]["title"], cls) for cls in sorted(NODES)
                                      if NODES[cls]["kind"] == "Variable" and cls not in DISABLED)]
        return {name: EnumProperty(items=items, **options)}
    text = {name: StringProperty(default=default or "", **options)}
    if "object" in kind and _refers_to_actor(kind["object"]):
        text[name + OBJECT] = PointerProperty(type=bpy.types.Object, **options)
    return text


def _new_group(name, annotations):
    group = type(name, (bpy.types.PropertyGroup,), {"__annotations__": annotations})
    _groups.append(group)
    return group


def _struct(name):
    if name not in _items:
        annotations = {}
        for field in struct_fields(name):
            annotations.update(_properties(field["name"], field["type"], update=_on_change))
        _items[name] = _new_group(f"RLMM_KismetStruct_{name}", annotations)
    return _items[name]


def struct_fields(name):
    """[{"name", "type"}] of a struct."""
    return _DATA["structs"][name]


def _item(kind):
    if isinstance(kind, dict) and "struct" in kind:
        return _struct(kind["struct"])
    key = json.dumps(kind)
    if key not in _items:
        _items[key] = _new_group(f"RLMM_KismetItem_{len(_items)}", _properties("value", kind, update=_on_change))
    return _items[key]


def _set_default(owner, name, kind, default):
    """For lists and structs, whose defaults Blender can't keep in the property itself."""
    if isinstance(kind, dict) and "array" in kind:
        values = getattr(owner, name)
        values.clear()
        for value in default or [None] * kind.get("size", 0):
            item = values.add()
            if isinstance(kind["array"], dict) and "struct" in kind["array"]:
                _set_fields(item, kind["array"]["struct"], value)
            elif value is not None:
                item.value = value
    elif isinstance(kind, dict) and "struct" in kind:
        _set_fields(getattr(owner, name), kind["struct"], default)


def _set_fields(group, struct, values):
    for field in struct_fields(struct):
        value, kind = (values or {}).get(field["name"]), field["type"]
        if isinstance(kind, dict) and ("array" in kind or "struct" in kind):
            _set_default(group, field["name"], kind, value)
        elif value is not None:
            setattr(group, field["name"], value)


def _draw_setting(layout, owner, name, kind, path, text=None):
    """`path`: how to get to it from the node, for the buttons of lists."""
    text = _readable(name) if text is None else text
    if isinstance(kind, dict) and "array" in kind:
        fixed = "size" in kind
        row = layout.row()
        row.label(text=text)
        if not fixed:
            _list_button(row, path, 'ADD', -1)
        for i, item in enumerate(getattr(owner, name)):
            box = layout.box() if isinstance(kind["array"], dict) and "struct" in kind["array"] else layout
            row = box.row(align=True)
            column = row.column()
            if box != layout:
                _draw_fields(column, item, kind["array"]["struct"], f"{path}[{i}].")
            else:
                _draw_setting(column, item, "value", kind["array"], f"{path}[{i}].value", f"[{i}]")
            if not fixed:
                _list_button(row, path, 'REMOVE', i)
    elif isinstance(kind, dict) and "struct" in kind:
        layout.label(text=text)
        _draw_fields(layout.box(), getattr(owner, name), kind["struct"], path + ".")
    elif isinstance(kind, dict) and "enum" not in kind and kind.get("class") != ANY:
        pointer = name + OBJECT
        if hasattr(owner, pointer):
            layout.prop(owner, pointer, text=text)
            if getattr(owner, pointer):
                return
            text = text and " "
        layout.prop(owner, name, text=text, placeholder="Class'Package.Name'")
    else:
        layout.prop(owner, name, text=text)


def _draw_fields(layout, group, struct, path):
    for field in struct_fields(struct):
        _draw_setting(layout, group, field["name"], field["type"], path + field["name"])


def _list_button(layout, path, action, index):
    button = layout.operator(RLMM_OT_kismet_list.bl_idname, text="", icon=action, emboss=action == 'ADD')
    button.path, button.action, button.index = path, action, index


class _NodeOperator:
    """Works on the node that the button is drawn for, or on the active one."""
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    @staticmethod
    def node(context):
        node = getattr(context, "kismet_node", None) or getattr(context, "active_node", None)
        return node if isinstance(node, KismetNode) else None

    @classmethod
    def poll(cls, context):
        return cls.node(context) is not None


class RLMM_OT_kismet_list(_NodeOperator, bpy.types.Operator):
    bl_idname = "rlmm.kismet_list"
    bl_label = "Change List"
    bl_description = "Add or remove an entry"

    path: StringProperty()
    action: EnumProperty(items=[('ADD', "Add", ""), ('REMOVE', "Remove", "")])
    index: IntProperty()

    def execute(self, context):
        node = self.node(context)
        values = node.path_resolve(self.path)
        if self.action == 'ADD':
            values.add()
        else:
            values.remove(self.index)
        node.sync()
        return {'FINISHED'}


# ------------------------------------------------------------------ sockets

def _color(rgb, strength=1.0, base=0.0):
    return tuple(base + strength * c / 255 for c in rgb)


class _Socket:
    @classmethod
    def draw_color_simple(cls):
        return cls.simple_color


class RLMM_KismetImpulse(_Socket, bpy.types.NodeSocket):
    """An input or output that sets off what it's linked to"""
    bl_label = "Impulse"
    simple_color = (0.8, 0.8, 0.8, 1.0)

    delay: FloatProperty(name="Activate Delay", description="Seconds to wait before passing on an impulse", min=0.0)
    disabled: BoolProperty(name="Disabled", description="Don't let impulses through")

    def draw(self, context, layout, node, text):
        layout.active = not self.disabled
        layout.label(text=text + (f" ({self.delay:g} s)" if self.delay else "") + (" (off)" if self.disabled else ""))

    def draw_color(self, context, node):
        return (0.25, 0.25, 0.25, 1.0) if self.disabled else self.simple_color


class RLMM_KismetVariable(_Socket, bpy.types.NodeSocket):
    """A connector for variables"""
    bl_label = "Variable"
    simple_color = (0.6, 0.6, 0.6, 1.0)

    expected: StringProperty(default=ANY)       # UDK's class of the variables that fit
    setting: StringProperty()                   # the node's setting that they replace
    writes: BoolProperty()
    exposed: BoolProperty()                     # added by the user

    def draw(self, context, layout, node, text):
        layout.label(text=_readable(text) if self.exposed else text)

    def draw_color(self, context, node):
        expected = getattr(node, "ExpectedType", self.expected)         # some stand for another variable
        if expected not in NODES:
            return self.simple_color
        return (*_color(NODES[expected]["color"], 0.8, 0.2), 1.0)


class RLMM_KismetEvent(_Socket, bpy.types.NodeSocket):
    """Links an event to a node that turns events on and off"""
    bl_label = "Event"
    simple_color = (1.0, 0.2, 0.2, 1.0)

    def draw(self, context, layout, node, text):
        layout.label(text=text)

    def draw_color(self, context, node):
        return self.simple_color


# ------------------------------------------------------------------ nodes

class KismetNode:
    """What all nodes have in common. A class for each is made from this in _make_nodes()."""
    udk_class = ""

    @classmethod
    def poll(cls, tree):
        return tree.bl_idname == TREE

    @property
    def data(self):
        return NODES[self.udk_class]

    def init(self, context):
        data = self.data
        for link in data.get("inputs", ()):
            self.add_impulse(self.inputs, link)
        for link in data.get("outputs", ()):
            self.add_impulse(self.outputs, link)
        for link in data.get("variables", ()):
            self.add_variable(link, self.writes(link))
        for name in data.get("events", ()):
            self.inputs.new(RLMM_KismetEvent.__name__, name, use_multi_input=True).display_shape = 'DIAMOND'
        if data["kind"] == "Event":
            self.outputs.new(RLMM_KismetEvent.__name__, "Event").display_shape = 'DIAMOND'
        if data["kind"] == "Variable":
            if self.udk_class not in _FIXED:
                self.add_variable({"name": ASSIGN, "type": self.udk_class})
            self.add_variable({"name": VALUE, "type": self.udk_class}, True)
        for name, _, kind, default, *_ in data["settings"]:
            _set_default(self, name, kind, default)
        self.use_custom_color = True
        self.color = _color(data["color"], 0.16, 0.13)
        self.width = max(140, 7 * len(data["title"]) + 50)
        self.sync()

    def add_impulse(self, sockets, link):
        many = {"use_multi_input": True} if sockets == self.inputs else {}
        socket = sockets.new(RLMM_KismetImpulse.__name__, link["name"], **many)
        socket.display_shape = 'SQUARE'
        socket.delay, socket.disabled = link.get("delay", 0.0), link.get("disabled", False)
        socket.hide = link.get("hidden", False)
        return socket

    def add_variable(self, link, output=False):
        if output:
            socket = self.outputs.new(RLMM_KismetVariable.__name__, link["name"])
        else:
            socket = self.inputs.new(RLMM_KismetVariable.__name__, link["name"],
                                     use_multi_input=link.get("max", 255) != 1)
        socket.expected, socket.setting = link["type"], link.get("property", "")
        socket.writes = link.get("writes", False)
        socket.hide = link.get("hidden", False)
        return socket

    def writes(self, link):
        """Whether this node writes to the variables of a connector, instead of reading them."""
        key = self.udk_class, link["name"]
        if self.data["kind"] == "Event":                # what happened, unless it's one of the event's settings
            return link.get("property") not in {name for name, *_ in self.data["settings"]}
        return key in _WRITTEN or link.get("writes", False) and key not in _READ

    def link_of(self, socket):
        """(position, connector in kismet_nodes.json) that a connector for variables is made from."""
        links = self.data.get("variables", ())
        name = links[0]["name"] if hasattr(self, "NumberOfInputs") and not socket.is_output else socket.name
        return next(((i, link) for i, link in enumerate(links) if link["name"] == name and not socket.exposed),
                    (len(links), {"name": socket.name, "min": 0}))

    def variable_sockets(self):
        return [socket for socket in (*self.inputs, *self.outputs) if socket.bl_idname == RLMM_KismetVariable.__name__]

    def turn(self, socket):
        """Move a connector for variables to the other side, with its links."""
        output, links = not socket.is_output, self.id_data.links
        others = [link.to_node for link in links if link.from_socket == socket] + [
            start.node for link in links if link.to_socket == socket for start in _origins(link.from_socket)]
        new = self.add_variable({"name": socket.name, "type": socket.expected, "property": socket.setting,
                                 "writes": socket.writes, "hidden": socket.hide}, output)
        for node in others:
            if output and isinstance(node, KismetNode) and ASSIGN in node.inputs:
                links.new(new, node.inputs[ASSIGN])
            elif not output and isinstance(node, KismetNode) and VALUE in node.outputs:
                links.new(node.outputs[VALUE], new)
        (self.outputs if socket.is_output else self.inputs).remove(socket)

    def sync(self):
        """Match the connectors to the settings, for nodes where those decide how many there are."""
        if hasattr(self, "LinkCount"):
            _match(self.outputs, [f"Link {i + 1}" for i in range(max(self.LinkCount, 1))],
                   lambda name: self.add_impulse(self.outputs, {"name": name}), rename=True)
        if hasattr(self, "NumberOfInputs"):             # UDK gives all of them the same name
            link = self.data["variables"][0]
            sockets = [socket for socket in self.variable_sockets() if not (socket.is_output or socket.exposed)]
            for i in range(len(sockets), max(self.NumberOfInputs, 1)):
                self.add_variable({**link, "name": f'{link["name"]} {i + 1}'})
            for socket in sockets[max(self.NumberOfInputs, 1):]:
                self.inputs.remove(socket)
        for name, value in (("ClassArray", "ClassName"), ("SupportedValues", "ObjectValue")):
            if values := getattr(self, name, None):     # the last one is what happens if none of the others fit
                names = [_shown(entry, value) or f"Value {i + 1}" for i, entry in enumerate(list(values)[:-1])]
                _match(self.outputs, [*names, "Default"], lambda n: self.add_impulse(self.outputs, {"name": n}),
                       rename=True)

    def draw_label(self):
        title = self.data["title"]
        if getattr(self, "Originator", None):
            title = f"{self.Originator.name} {title}"
        for name in ("EventName", "FindVarName", "VarName", "InputLabel", "OutputLabel", "VariableLabel"):
            if value := getattr(self, name, ""):
                return f'{title} "{value}"'
        return title

    def draw_buttons(self, context, layout):
        """What UDK shows on the node: comments, and the values of variables."""
        if self.ObjComment:
            layout.label(text=self.ObjComment, icon='INFO')
        if not self.bSuppressAutoComment:
            for name, _, _, _, *comment in self.data["settings"]:
                if comment:
                    layout.label(text=f"{_readable(name)}: {_shown(self, name)}")
        if self.data["kind"] == "Variable":
            layout.context_pointer_set("kismet_node", self)
            shown = [(name, kind) for name, group, kind, *_ in self.data["settings"]
                     if group not in {"SequenceObject", "SequenceVariable"}]
            for name, kind in shown:
                _draw_setting(layout, self, name, kind, name, None if kind == "bool" or len(shown) > 1 else "")

    def draw_buttons_ext(self, context, layout):
        layout.context_pointer_set("kismet_node", self)
        layout.use_property_split = True
        layout.use_property_decorate = False
        groups = {}
        for name, group, kind, *_ in self.data["settings"]:
            groups.setdefault(group, []).append((name, kind))
        if hasattr(self, "Originator"):
            groups.setdefault("SequenceEvent", []).insert(0, ("Originator", None))
        if self.udk_class not in groups:
            layout.label(text=self.udk_class)
        for group in reversed(groups):                  # the node's own settings first, then what all of them have
            header, body = layout.panel("rlmm_kismet_" + group, default_closed=group == "SequenceObject")
            header.label(text=group)
            for name, kind in groups[group] if body else ():
                if kind is None:
                    body.prop(self, name)
                else:
                    _draw_setting(body, self, name, kind, name)
        header, body = layout.panel("rlmm_kismet_connectors", default_closed=True)
        header.label(text="Connectors")
        if body:
            self.draw_connectors(body)

    def draw_connectors(self, layout):
        layout.menu(RLMM_MT_kismet_expose.__name__)
        for socket in (*self.inputs, *self.outputs):
            if socket.bl_idname == RLMM_KismetImpulse.__name__:
                layout.label(text=socket.name)
                column = layout.column()
                column.prop(socket, "disabled")
                column.prop(socket, "delay")
        for i, socket in enumerate(self.inputs):
            if getattr(socket, "exposed", False):
                row = layout.row()
                row.label(text=socket.name)
                row.operator(RLMM_OT_kismet_unexpose.bl_idname, text="", icon='X').index = i


def _shown(owner, name):
    """A setting's value as short text."""
    value = getattr(owner, name + OBJECT, None) or getattr(owner, name)
    if isinstance(value, float):
        return f"{value:g}"
    return value.name if isinstance(value, bpy.types.ID) else str(value)


def _match(sockets, names, add, rename=False):
    """Give `sockets` these names. Links stay with the name, or with the position if `rename`, which is only for the
    impulses among them."""
    if rename:
        impulses = [socket for socket in sockets if socket.bl_idname == RLMM_KismetImpulse.__name__]
        for name, socket in zip(names, impulses):
            if socket.name != name:
                socket.name = name
        for i in reversed(range(len(names), len(impulses))):            # they come first
            sockets.remove(sockets[i])
        for i in range(len(impulses), len(names)):
            add(names[i])
            sockets.move(len(sockets) - 1, i)
        return
    if [socket.name for socket in sockets] == names:
        return
    for socket in list(sockets):
        if socket.name not in names:
            sockets.remove(socket)
    for i, name in enumerate(names):
        if name not in sockets:
            add(name)
        at = sockets.find(name)
        if at != i:
            sockets.move(at, i)


class _SequenceNode(KismetNode):
    """A sequence within a sequence. Its connectors are the Sequence Activated events, Finish Sequence actions and
    External Variables inside."""

    def init(self, context):
        super().init(context)
        self.sequence = bpy.data.node_groups.new("Sequence", TREE)

    def copy(self, node):
        if node.sequence:
            self.sequence = node.sequence.copy()

    def sync(self):
        inside = sorted(self.sequence.nodes, key=lambda node: -node.location.y) if self.sequence else []

        def names(cls, label):
            return list(dict.fromkeys(getattr(node, label) for node in inside if node.bl_idname == PREFIX + cls))
        inputs = names("SeqEvent_SequenceActivated", "InputLabel")
        outputs = names("SeqAct_FinishSequence", "OutputLabel")
        variables, written = {}, set()
        for node in inside:
            if node.bl_idname == PREFIX + "SeqVar_External" and node.VariableLabel not in (*inputs, *outputs):
                variables[node.VariableLabel] = node.ExpectedType
                if ASSIGN in node.inputs and node.inputs[ASSIGN].is_linked:
                    written.add(node.VariableLabel)
        for socket in self.variable_sockets():
            if socket.name in variables and socket.is_output != (socket.name in written):
                self.turn(socket)

        def match(sockets, impulses, others):
            _match(sockets, [*impulses, *others],
                   lambda name: self.add_impulse(sockets, {"name": name}) if name in impulses else
                   self.add_variable({"name": name, "type": variables[name]}, sockets == self.outputs))
        match(self.inputs, inputs, [name for name in variables if name not in written])
        match(self.outputs, outputs, [name for name in variables if name in written])
        for socket in self.variable_sockets():
            if socket.expected != variables.get(socket.name, socket.expected):
                socket.expected = variables[socket.name]

    def draw_label(self):
        return self.sequence.name if self.sequence else self.data["title"]

    def draw_buttons(self, context, layout):
        super().draw_buttons(context, layout)
        layout.context_pointer_set("kismet_node", self)
        layout.operator(RLMM_OT_kismet_open.bl_idname, icon='NODETREE')

    def draw_buttons_ext(self, context, layout):
        if self.sequence:
            layout.prop(self.sequence, "name")
        super().draw_buttons_ext(context, layout)


def _on_change(self, context):
    """A setting changed that connectors may depend on."""
    if isinstance(self, KismetNode):
        self.sync()
    _tidy_soon()


def _make_nodes():
    taken = set(dir(bpy.types.Node)) | set(dir(_SequenceNode))
    classes = []
    for name, data in NODES.items():
        if name in DISABLED or data["kind"] == "Special" and name != SEQUENCE:  # comments are Blender's frames
            continue
        annotations = {}
        for setting, _, kind, default, *_ in data["settings"]:
            if setting in taken:
                raise ValueError(f"{name}.{setting} is taken")
            annotations.update(_properties(setting, kind, default, _on_change))
        if data["kind"] == "Event":
            annotations["Originator"] = PointerProperty(
                name="Originator", type=bpy.types.Object, description="The object that this event is about, such as a "
                                                                      "trigger. Not all events need one")
        if name == SEQUENCE:
            annotations["sequence"] = PointerProperty(type=bpy.types.NodeTree, poll=_is_kismet)
        base = {SEQUENCE: _SequenceNode, CUSTOM_BALL: _CustomBallNode,
                "SeqAct_Interp": _MatineeNode}.get(name, KismetNode)
        annotations.update(getattr(base, "properties", {}))
        classes.append(type(PREFIX + name, (base, bpy.types.Node), {
            "bl_idname": PREFIX + name, "bl_label": data["title"],
            "bl_description": data.get("description", f"{name}, from {data['package']}"),
            "udk_class": name, "__annotations__": annotations}))
    return classes


# ------------------------------------------------------------------ the tree

class RLMM_KismetTree(bpy.types.NodeTree):
    """Kismet visual programming editor"""
    bl_idname = TREE
    bl_label = "Kismet"
    bl_icon = 'EVENT_K'         # has to be one of Blender's own, and few of those are green

    @classmethod
    def valid_socket_type(cls, socket_type):
        return socket_type in {RLMM_KismetImpulse.__name__, RLMM_KismetVariable.__name__, RLMM_KismetEvent.__name__}

    def update(self):
        _tidy_soon()


def _custom_balls():
    """The archetypes that the dropdown of _CustomBallNode has."""
    return [archetype for archetype in bpy.context.scene.rlmm.archetypes if archetype.object]


_ball_items = []                        # Blender needs the texts of a dropdown to be kept


def _list_balls(self, context):
    _ball_items[:] = [("NONE", "None", "No ball chosen", 0), *(
        (f"BALL_{i}", ball.name, f"{BALL_FOLDER}.{ball.name}", i) for i, ball in enumerate(_custom_balls(), 1))]
    return _ball_items


def _get_ball(self):
    return next((i for i, ball in enumerate(_custom_balls(), 1) if ball.object == self.ball), 0)


def _set_ball(self, i):
    self.ball = _custom_balls()[i - 1].object if i else None


class _CustomBallNode(KismetNode):
    """Destroys all balls and adds one from the scene's archetypes. Remembers which by its object, so that it can be
    renamed."""
    properties = {
        "ball": PointerProperty(type=bpy.types.Object),
        "ball_archetype": EnumProperty(name="Ball Archetype", description="Custom ball to add", items=_list_balls,
                                       get=_get_ball, set=_set_ball)}

    def init(self, context):
        super().init(context)
        self.width = 230
        if balls := _custom_balls():
            self.ball = balls[0].object

    def draw_buttons(self, context, layout):
        super().draw_buttons(context, layout)
        layout.label(text="Ball Archetype")
        layout.prop(self, "ball_archetype", text="")

    def draw_buttons_ext(self, context, layout):
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "ball_archetype")
        super().draw_buttons_ext(context, layout)


_track_items = []                       # as above


def _list_tracks(self, context):
    names = matinee.track_names(bpy.context.scene)
    _track_items[:] = [("NONE", "None", "No animation", 0), *(
        (f"TRACK_{i}", name, "Objects: " + ", ".join(
            obj.name for obj, _ in matinee.tracks(bpy.context.scene, name)), i) for i, name in enumerate(names, 1))]
    if self.track and self.track not in names:
        _track_items.append(("MISSING", f"{self.track} (missing)", "No object has a track with this name",
                             len(names) + 1))
    return _track_items


def _get_track(self):
    names = matinee.track_names(bpy.context.scene)
    if not self.track:
        return 0
    return names.index(self.track) + 1 if self.track in names else len(names) + 1


def _set_track(self, i):
    names = matinee.track_names(bpy.context.scene)
    if i <= len(names):                                         # otherwise it stays the missing one
        self.track = names[i - 1] if i else ""


class _MatineeNode(KismetNode):
    """Plays the NLA tracks that have a name. Its connectors for what they move are only made for the export."""
    properties = {
        "track": StringProperty(),
        "nla_track": EnumProperty(name="NLA Track", description="Animation to play. Moves every object with an NLA "
                                  "track of this name", items=_list_tracks, get=_get_track, set=_set_track),
        "move_frame": EnumProperty(name="Move Frame", description="What the movement is relative to", items=(
            ('IMF_World', "World", "Move exactly as in Blender"),
            ('IMF_RelativeToInitial', "Relative To Initial", "Move from where the object is when this starts")))}

    def init(self, context):
        super().init(context)
        self.width = 180

    @property
    def animation(self):
        """The key of what it plays in what matinee.animations() returns."""
        return self.track, self.move_frame == 'IMF_RelativeToInitial'

    def draw_buttons(self, context, layout):
        super().draw_buttons(context, layout)
        layout.label(text="NLA Track")
        layout.prop(self, "nla_track", text="")
        if self.track and (found := matinee.span(context.scene, self.track)):
            first, last, count = found
            layout.label(text=f"{count} object{'s' * (count != 1)}, "
                              f"{matinee.seconds(context.scene, last - first):.2f} s", icon='TIME')

    def draw_buttons_ext(self, context, layout):
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "nla_track")
        layout.prop(self, "move_frame")
        super().draw_buttons_ext(context, layout)


def _origins(socket, passed=()):
    """The outputs that a link from `socket` really comes from, past reroutes."""
    if socket.node.bl_idname != "NodeReroute":
        yield socket
    elif socket.node not in passed:
        for link in socket.node.inputs[0].links:
            yield from _origins(link.from_socket, (*passed, socket.node))


def _fits(start, end):
    """Whether UDK would allow a link between these."""
    if start.bl_idname != end.bl_idname:
        return False
    if start.bl_idname != RLMM_KismetVariable.__name__:
        return True
    held = [socket for socket in (start, end)
            if isinstance(socket.node, KismetNode) and socket.node.data["kind"] == "Variable"]
    if len(held) != 1:                                                  # always a variable and a node that uses it
        return False
    given = getattr(held[0].node, "ExpectedType", held[0].expected)     # some stand for another variable
    wanted = (end if held[0] == start else start).expected
    if held[0] == start and wanted == "SeqVar_Vector" and _is_a(given, "SeqVar_Object"):
        return True                                                     # it's read as the object's location
    return ANY in (given, wanted) or _is_a(given, wanted)


def tidy():
    """What can't be done while Blender is still changing a tree: remove links that UDK wouldn't allow, and update
    the connectors of nested sequences."""
    trees = [tree for tree in bpy.data.node_groups if tree.bl_idname == TREE and not tree.library]
    for tree in trees:
        for node in tree.nodes:
            if isinstance(node, _SequenceNode):
                node.sync()
    for tree in trees:
        for link in list(tree.links):
            if link.to_node.bl_idname != "NodeReroute" and not all(
                    _fits(start, link.to_socket) for start in _origins(link.from_socket)):
                tree.links.remove(link)
            elif not link.is_valid:
                link.is_valid = True                            # Kismet may go in circles, Blender's trees may not


def _tidy_soon():
    if not bpy.app.timers.is_registered(tidy):
        bpy.app.timers.register(tidy, first_interval=0.0)


@bpy.app.handlers.persistent
def _upgrade(*_):
    """In files from 0.4.1 and earlier, all connectors for variables were inputs."""
    for tree in bpy.data.node_groups:
        if tree.bl_idname != TREE or tree.library:
            continue
        nodes = [node for node in tree.nodes if isinstance(node, KismetNode)]
        for node in nodes:
            if node.data["kind"] == "Variable" and node.udk_class not in _FIXED and ASSIGN not in node.inputs:
                node.add_variable({"name": ASSIGN, "type": node.udk_class})
        for node in nodes:
            written = {link["name"] for link in node.data.get("variables", ()) if node.writes(link)}
            for socket in node.variable_sockets():
                if socket.name in written and not socket.is_output and not socket.exposed:
                    node.turn(socket)


@bpy.app.handlers.persistent
def _keep_trees(*_):
    """Blender doesn't save what nothing uses, which would be all of a map's Kismet."""
    for tree in bpy.data.node_groups:
        if tree.bl_idname == TREE and not tree.users and not tree.library:
            tree.use_fake_user = True


# ------------------------------------------------------------------ export

_PACKAGES = {cls: "tagame" if package == "TAGame" else package
             for package, classes in _DATA["packages"].items() for cls in classes}


def _package(cls):
    return _PACKAGES.get(cls, "Engine")


class _Export:
    """Turns the nodes of trees into udk_classes.KismetNodes."""

    def __init__(self, placed, animations=None):
        self.placed, self.missing, self.unusable, self.still = placed, set(), set(), set()
        self.animations = animations or {}                         # {what _MatineeNode.animation says: Animation}
        self.used = set()                                       # the objects that it refers to
        self.no_ball = set()

    def plain(self, owner, name, kind, path):
        """A setting's value, in the same form as the defaults in kismet_nodes.json. Objects are Blender's."""
        if isinstance(kind, dict) and "array" in kind:
            if isinstance(kind["array"], dict) and "struct" in kind["array"]:
                return [self.fields(item, kind["array"]["struct"], path) for item in getattr(owner, name)]
            return [self.plain(item, "value", kind["array"], path) for item in getattr(owner, name)]
        value = getattr(owner, name + OBJECT, None) or getattr(owner, name)
        if isinstance(kind, dict) and "struct" in kind:
            return self.fields(value, kind["struct"], path)
        if isinstance(value, str) and value == ANY:
            return ""
        if isinstance(value, float):
            return round(value, 6)
        return value if isinstance(value, (bool, int, str, bpy.types.ID)) else [round(v, 6) for v in value]

    def fields(self, group, struct, path):
        return {field["name"]: self.plain(group, field["name"], field["type"], path)
                for field in struct_fields(struct)}

    def resolve(self, kind, value, path):
        """The same value as udk_package takes it, with what objects and references stand for."""
        if not isinstance(kind, dict) or "enum" in kind:
            return value
        if "array" in kind:
            return [self.resolve(kind["array"], item, path) for item in value]
        if "struct" in kind:
            return [(field["name"], field["type"], self.resolve(field["type"], value[field["name"]], path))
                    for field in struct_fields(kind["struct"])]
        if isinstance(value, bpy.types.ID):
            if value not in self.placed:
                self.missing.add(value.name)
            self.used.add(value)
            return self.placed.get(value)
        if not value:
            return None
        if value in NODES:                                      # a type of variable
            return udk.Reference("Core", "Class", f"{_package(value)}.{value}")
        found = re.fullmatch(r"(\w+)'([\w-]+(?:\.[\w-]+)*)'", value.strip())
        cls, target = found.groups() if found else (None, "")
        if cls and cls.lower() == "class":
            name = target.rpartition(".")[2]
            return udk.Reference("Core", "Class", f"{_package(name)}.{name}")
        if "." not in target:
            self.unusable.add(path)
            return None
        return udk.Reference(_package(cls), cls, target)

    def settings(self, node):
        found = []
        for name, _, kind, default, *_ in node.data["settings"]:
            path = f"{node.name}: {name}"
            value = self.plain(node, name, kind, path)
            if value != _rounded(default):
                if node.udk_class == "SeqVar_Bool" and name == "bValue":        # it's a number there
                    kind, value = "int", int(value)
                found.append((name, kind, self.resolve(kind, value, path)))
                if name == "AutoCloseCount":                    # the first time counts from this
                    found.append(("CurrentCloseCount", kind, value))
        if originator := getattr(node, "Originator", None):
            found.append(("Originator", {"object": "Actor"}, self.resolve({"object": "Actor"}, originator, node.name)))
        return found

    def tree(self, tree):
        made = {}                                               # {node: KismetNode}
        variables = {}                                          # {socket: KismetVariable}
        starts, more = {}, []                                   # for custom balls, which become several nodes
        below = max((int(-node.location_absolute.y) for node in tree.nodes), default=0)
        for node in tree.nodes:
            x, y = node.location_absolute
            if node.bl_idname == "NodeFrame":
                made[node] = udk.KismetNode("SequenceFrame", location=(int(x), int(-y)), settings=[
                    ("SizeX", "int", int(node.width)), ("SizeY", "int", int(node.height)),
                    ("bDrawBox", "bool", True), ("ObjComment", "string", node.label)])
            elif isinstance(node, _CustomBallNode):
                ball = self.placed.get(node.ball)
                if not isinstance(ball, udk.Ball):
                    self.no_ball.add(node.name)
                    continue
                below += 500
                nodes = _ball_nodes(ball.name, node.ObjComment or node.data["title"], (int(x), below))
                starts[node], made[node], *others = nodes
                more += others
                for socket, impulse in ((node.inputs[0], starts[node].inputs[0]),
                                        (node.outputs[0], made[node].outputs[0])):
                    impulse.delay, impulse.disabled = socket.delay, socket.disabled
                variables.update((socket, _named(made[node].variables, socket.name))
                                 for socket in node.variable_sockets())
            elif isinstance(node, KismetNode):
                data = node.data
                item = made[node] = udk.KismetNode(
                    node.udk_class, _package(node.udk_class), data["version"], location=(int(x), int(-y)),
                    settings=self.settings(node), is_matinee=_is_a(node.udk_class, "SeqAct_Interp"))
                if getattr(node, "Originator", None):
                    item.title = node.draw_label()
                self.connectors(node, item, variables)

        linked = {}                                             # {input: [output]}
        for link in tree.links:
            linked.setdefault(link.to_socket, []).append(link.from_socket)

        def sources(socket):
            for start in linked.get(socket, ()):
                yield from (origin for origin in _origins(start) if origin.node in made)
        for node, item in made.items():
            if not isinstance(node, KismetNode):
                continue
            impulses = [s for s in node.inputs if s.bl_idname == RLMM_KismetImpulse.__name__]
            for i, socket in enumerate(impulses):
                for start in sources(socket):
                    outputs = [s for s in start.node.outputs if s.bl_idname == RLMM_KismetImpulse.__name__]
                    made[start.node].outputs[outputs.index(start)].links.append((starts.get(node, item), i))
            for socket in node.inputs:
                for start in sources(socket) if socket.bl_idname == RLMM_KismetVariable.__name__ else ():
                    if socket in variables:
                        variables[socket].links.append(made[start.node])
                    else:                                       # the Assign of a variable
                        variables[start].links.append(item)
            events = [s for s in node.inputs if s.bl_idname == RLMM_KismetEvent.__name__]
            item.events = [(socket.name, [made[start.node] for start in sources(socket)]) for socket in events]

        for node, item in made.items():
            if item.is_matinee:
                below += 300
                more += self.animate(node, item, below)
            if isinstance(node, _SequenceNode) and node.sequence:
                self.sequence(item, self.tree(node.sequence), node.sequence.name)
        return [*made.values(), *starts.values(), *more]

    def animate(self, node, item, y):
        """Give a Matinee its animation. Returns the nodes that this takes."""
        animation = self.animations.get(node.animation)
        if not animation or not animation.groups:
            self.still.add(node.name)
            return []
        more, x = [], item.location[0]
        data = _named(item.variables, "Data")
        if not data.links or data.links[0].animation:           # none, or another Matinee's
            more.append(_new_node("InterpData", (x, y)))
            data.links = more[:]
        data.links[0].animation = animation
        for group in animation.groups:
            connector = next((variable for variable in item.variables if variable.name == group.name), None)
            if not connector:
                connector = udk.KismetVariable(group.name, "SeqVar_Object", least=0)
                item.variables.append(connector)
            if not connector.links:                             # otherwise something else is to move like this
                connector.links = [_new_node("SeqVar_Object", (x + 100 * (len(more) + i), y),
                                             ("ObjValue", {"object": "Object"}, actor))
                                   for i, actor in enumerate(group.actors)]
                more += connector.links
        return more

    @staticmethod
    def sequence(item, nodes, name):
        """Put nodes into a sequence, and connect it to those inside that stand for its connectors."""
        item.nodes, item.title = nodes, name
        for connectors, cls, label in (
                (item.inputs, "SeqEvent_SequenceActivated", "InputLabel"),
                (item.outputs, "SeqAct_FinishSequence", "OutputLabel"),
                (item.variables, "SeqVar_External", "VariableLabel")):
            default = next(default for setting, _, _, default, *_ in NODES[cls]["settings"] if setting == label)
            inside = {dict((s[0], s[2]) for s in node.settings).get(label, default): node
                      for node in nodes if node.kind == cls}
            for connector in connectors:
                connector.inside = inside.get(connector.name)

    @staticmethod
    def connectors(node, item, variables):
        def impulses(sockets):
            return [udk.KismetImpulse(s.name, s.delay, s.disabled, s.hide) for s in sockets
                    if s.bl_idname == RLMM_KismetImpulse.__name__]
        item.inputs, item.outputs = impulses(node.inputs), impulses(node.outputs)
        if node.data["kind"] == "Variable":
            return
        found = [(*node.link_of(socket), socket) for socket in node.variable_sockets()]
        for _, link, socket in sorted(found, key=lambda entry: entry[0]):       # in UDK's order
            variables[socket] = _connector(link, socket.expected, setting=socket.setting, writes=socket.writes,
                                           hidden=socket.hide)
            item.variables.append(variables[socket])


def _connector(link, expected=None, **changes):
    """A connector for variables as udk_classes has it, from one in kismet_nodes.json."""
    kind = link.get("any", expected or link["type"])
    return replace(udk.KismetVariable(
        link["name"], kind, _package(kind), setting=link.get("property", ""), writes=link.get("writes", False),
        never_read=link.get("never_read", False), modifies=link.get("modifies", False), any_kind="any" in link,
        hidden=link.get("hidden", False), least=link.get("min", 1), most=link.get("max", 255)), **changes)


def _named(connectors, name):
    return next(connector for connector in connectors if connector.name == name)


def _rounded(value):
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return {key: _rounded(item) for key, item in value.items()} if isinstance(value, dict) else value


def _new_node(cls, location, *settings):
    """A udk_classes.KismetNode that isn't from a tree."""
    data = NODES[cls]
    return udk.KismetNode(
        cls, _package(cls), data["version"], location=location, settings=list(settings),
        inputs=[udk.KismetImpulse(link["name"]) for link in data.get("inputs") or ()],
        outputs=[udk.KismetImpulse(link["name"]) for link in data.get("outputs") or ()],
        variables=[_connector(link) for link in data.get("variables") or ()])


def _ball_nodes(name, title, corner):
    """What replaces the ball with the map's own one, as AddCustomGameBall in the Kismet Library does it.
    Returns the node that starts it, the one that adds the ball, and the others.

    The game wants the archetype's full name, which starts with that of the map's file. So that the file can be
    renamed, the nodes find out what that is: a player's WorldInfo is in the level, in the world, in the file."""
    nodes = []

    def add(cls, x, y, *settings):
        nodes.append(_new_node(cls, (corner[0] + x, corner[1] + y), *settings))
        return nodes[-1]
    found = player = add("SeqVar_Player", 20, 160)
    steps = []
    for i, wanted in enumerate(("WorldInfo", "Outer", "Outer", "Outer", "Name")):
        step = add("SeqAct_GetProperty", 60 + 200 * i, 60, ("ObjComment", "string", wanted),
                   ("PropertyName", "name", wanted))
        kind = "String" if wanted == "Name" else "Object"
        result = add(f"SeqVar_{kind}", 140 + 200 * i, 160)
        _named(step.variables, "Target").links.append(found)
        _named(step.variables, kind).links.append(result)
        steps.append(step)
        found = result
    texts = [add("SeqVar_String", 1080, 220, ("StrValue", "string", "Ball_TA'")), found,
             add("SeqVar_String", 1220, 220, ("StrValue", "string", f".{BALL_FOLDER}.{name}'"))]
    join = add("SeqAct_ConvertToString", 1080, 60, ("bIncludeVarComment", "bool", False),
               ("VarSeparator", "string", ""), ("NumberOfInputs", "int", len(texts)))
    archetype = add("SeqVar_String", 1360, 220)
    written = _named(join.variables, "Output")
    written.links.append(archetype)
    join.variables = [*(replace(_named(join.variables, "Inputs"), links=[text]) for text in texts), written]
    clear, last = (add("SeqAct_AddGameBall_TA", x, 60) for x in (1440, 1860))
    for node in (clear, last):
        _named(node.variables, "Instigator").links.append(player)
    last.variables.append(udk.KismetVariable("BallArchetype", "SeqVar_String", links=[archetype],
                                             setting="BallArchetype", least=0))
    steps += [join, clear]
    for one, other in zip(steps, steps[1:]):
        one.outputs[0].links.append((other, 0 if other is not clear else 2))            # its DestroyAll
    _named(clear.outputs, "DestroyedAll").links.append((last, 0))                       # its Add
    add("SequenceFrame", 0, 0, ("SizeX", "int", 2300), ("SizeY", "int", 320), ("bDrawBox", "bool", True),
        ("ObjComment", "string", title))
    return [steps[0], last, *(node for node in nodes if node is not steps[0] and node is not last)]


def _follow(pairs, y):
    """Nodes, from `y` down, that keep teleporting actors to others for as long as the map runs.
    pairs: (what moves, where to), as udk_classes has them"""
    start = _new_node("SeqEvent_LevelLoaded", (0, y))
    nodes = [start]
    for i, pair in enumerate(pairs):
        teleport = _new_node("SeqAct_Teleport", (300, y + 250 * i))
        start.outputs[0].links.append((teleport, 0))
        teleport.outputs[0].links.append((teleport, 0))
        teleport.outputs[0].delay = FOLLOW_DELAY
        nodes.append(teleport)
        for k, actor in enumerate(pair):
            variable = _new_node("SeqVar_Object", (260 + 130 * k, y + 250 * i + 110),
                                 ("ObjValue", {"object": "Object"}, actor))
            teleport.variables[k].links.append(variable)        # Target, Destination
            nodes.append(variable)
    return nodes


def tracks():
    """What all the Matinees play, as matinee.animations() wants it."""
    return {node.animation for tree in bpy.data.node_groups if tree.bl_idname == TREE for node in tree.nodes
            if isinstance(node, _MatineeNode) and node.track}


def to_udk(placed, followers=(), own=True, archetypes=(), animations=None):
    """All of the file's Kismet as (udk_classes.KismetNodes, warnings). `placed`: {object: what it is in the map}.
    followers: (what moves, where to) of things that should keep up with others. own: whether to include the trees.
    archetypes: objects that stand for one. At least one variable has to refer to each.
    animations: what matinee.animations() returns.

    A map has one main sequence. With several trees, that is the one called Main_Sequence, or an empty one, and the
    others become sequences in it."""
    _upgrade()
    tidy()
    trees = [tree for tree in bpy.data.node_groups if tree.bl_idname == TREE and tree.nodes and own]
    nested = {node.sequence for tree in trees for node in tree.nodes if isinstance(node, _SequenceNode)}
    trees = [tree for tree in trees if tree not in nested]
    export, nodes = _Export(placed, animations), []
    for tree in trees:
        inside = export.tree(tree)
        if len(trees) == 1 or tree.name == "Main_Sequence":
            nodes += inside
        else:
            item = udk.KismetNode(SEQUENCE, location=(0, 200 * len(nodes)))
            export.sequence(item, inside, tree.name)
            nodes.append(item)
    if followers:
        nodes += _follow(followers, max((node.location[1] for node in nodes), default=-600) + 600)
    y = max((node.location[1] for node in nodes), default=-300) + 300
    for i, obj in enumerate(obj for obj in archetypes if obj not in export.used):
        nodes.append(_new_node("SeqVar_Object", (150 * i, y), ("ObjComment", "string", placed[obj].name),
                               ("ObjValue", {"object": "Object"}, placed[obj])))
    warnings = []
    if export.missing:
        warnings.append("Kismet refers to objects that aren't in the map: " + ", ".join(sorted(export.missing)))
    if export.unusable:
        warnings.append("Kismet settings that aren't full names like SoundCue'Package.Group.Name', ignored: "
                        + ", ".join(sorted(export.unusable)))
    if export.no_ball:
        warnings.append("No ball from the Archetypes chosen, left out: " + ", ".join(sorted(export.no_ball)))
    if export.still:
        warnings.append("Matinees with no NLA track, or one that moves nothing in the map: "
                         + ", ".join(sorted(export.still)))
    return nodes, warnings


# ------------------------------------------------------------------ operators

class RLMM_OT_kismet_open(_NodeOperator, bpy.types.Operator):
    bl_idname = "rlmm.kismet_open"
    bl_label = "Open Sequence"
    bl_description = "Show what's inside this sequence. The path at the top of the editor leads back"

    @classmethod
    def poll(cls, context):
        return getattr(cls.node(context), "sequence", None) and context.space_data.type == 'NODE_EDITOR'

    def execute(self, context):
        node = self.node(context)
        context.space_data.path.append(node.sequence, node=node)
        return {'FINISHED'}


class RLMM_OT_kismet_expose(_NodeOperator, bpy.types.Operator):
    bl_idname = "rlmm.kismet_expose"
    bl_label = "Expose Variable"
    bl_description = "Add a connector for this setting, so that a variable can replace it"

    setting: StringProperty()

    def execute(self, context):
        node = self.node(context)
        socket = node.add_variable({"name": self.setting, "type": dict(exposable(node))[self.setting],
                                    "property": self.setting})
        socket.exposed = True
        return {'FINISHED'}


class RLMM_OT_kismet_unexpose(_NodeOperator, bpy.types.Operator):
    bl_idname = "rlmm.kismet_unexpose"
    bl_label = "Remove Connector"
    bl_description = "Remove this connector and its links"

    index: IntProperty()

    def execute(self, context):
        node = self.node(context)
        node.inputs.remove(node.inputs[self.index])
        return {'FINISHED'}


def exposable(node):
    """[(setting, class of its variables)] of the settings that don't have a connector yet."""
    found = {socket.setting for socket in node.variable_sockets()}
    for name, group, kind, *_ in node.data["settings"]:
        if group == "SequenceObject" or name in found or node.data["kind"] == "Variable":
            continue
        kind = kind.get("array", kind) if isinstance(kind, dict) else kind
        if isinstance(kind, dict):
            if "object" in kind:
                yield name, "SeqVar_Object"
        elif kind in VARIABLE_FOR:
            yield name, VARIABLE_FOR[kind]


class RLMM_MT_kismet_expose(bpy.types.Menu):
    bl_label = "Expose Variable"

    def draw(self, context):
        node = _NodeOperator.node(context)
        for name, _ in exposable(node) if node else ():
            self.layout.operator(RLMM_OT_kismet_expose.bl_idname, text=_readable(name)).setting = name


# ------------------------------------------------------------------ menus

def shows_kismet(context):
    return getattr(context.space_data, "tree_type", "") == TREE


def _add_button(layout, name, text=None, **settings):
    button = layout.operator("node.add_node", text=text or NODES[name]["title"])
    button.type, button.use_transform = PREFIX + name, True
    for key, value in settings.items():
        setting = button.settings.add()
        setting.name, setting.value = key, value


def _make_menus():
    """A menu for each kind of node, with one for each category in it, as in UDK."""
    menus = []

    def new_menu(name, label, draw):
        menu = type(f"RLMM_MT_kismet_{name}", (bpy.types.Menu,), {
            "bl_idname": f"RLMM_MT_kismet_{name}", "bl_label": label, "draw": draw,
            "bl_options": {'SEARCH_ON_KEY_PRESS'}})
        menus.append(menu)
        return menu.bl_idname

    def draw_menu(submenus, names):
        titles = [NODES[name]["title"] for name in names]

        def draw(self, context):
            for submenu in submenus:
                self.layout.menu(submenu)
            self.layout.operator_context = 'INVOKE_REGION_WIN'
            for name, title in zip(names, titles):
                _add_button(self.layout, name, f"{title} ({name})" if titles.count(title) > 1 else title)
        return draw

    for kind, label in KINDS.items():
        categories = {}
        for name, data in NODES.items():
            if data["kind"] == kind and name not in DISABLED:
                categories.setdefault(data.get("category", ""), []).append(name)
        for names in categories.values():
            names.sort(key=lambda name: NODES[name]["title"].lower())
        submenus = [new_menu(f"{kind}_{i}", category, draw_menu([], categories[category]))
                    for i, category in enumerate(sorted(categories, key=str.lower)) if category]
        new_menu(kind, label, draw_menu(submenus, categories.get("", [])))
    return menus


def _draw_add_menu(self, context):
    if not shows_kismet(context):
        return
    layout = self.layout
    if context.object:
        name = context.object.name
        _add_button(layout, "SeqVar_Object", f'New Object Var Using "{name}"',
                    **{"ObjValue" + OBJECT: repr(context.object)})
        _add_button(layout, "SeqEvent_Touch", f'New Touch Event Using "{name}"', Originator=repr(context.object))
        layout.separator()
    for kind in KINDS:
        layout.menu(f"RLMM_MT_kismet_{kind}")
    layout.separator()
    _add_button(layout, SEQUENCE, "New Sequence")
    button = layout.operator("node.add_node", text="New Comment")
    button.type, button.use_transform = "NodeFrame", True


def _draw_above():
    """Text above the nodes that only run on clients, as in UDK."""
    context = bpy.context
    tree = context.space_data.edit_tree if shows_kismet(context) else None
    if not tree:
        return
    to_region, ui_scale = context.region.view2d.view_to_region, context.preferences.system.ui_scale
    zoom = (to_region(1000, 0, clip=False)[0] - to_region(0, 0, clip=False)[0]) / 1000
    size = 11 * ui_scale * zoom
    if size < 4:                                                # nobody could read it
        return
    blf.size(0, size)
    blf.color(0, 1.0, 0.85, 0.3, 1.0)
    for node in tree.nodes:
        if getattr(node, "bClientSideOnly", False):
            x, y = to_region(*(node.location_absolute * ui_scale), clip=False)
            if node.hide:                                       # collapsed nodes grow upwards with their connectors
                most = max(sum(not socket.hide for socket in sockets) for sockets in (node.inputs, node.outputs))
                y += (5 + 5 * max(most - 4, 0)) * ui_scale * zoom
            blf.position(0, x, y + size / 2, 0)
            blf.draw(0, "Client Side Only")


def _draw_context_menu(self, context):
    if shows_kismet(context) and _NodeOperator.node(context):
        self.layout.separator()
        self.layout.menu(RLMM_MT_kismet_expose.__name__)


# ------------------------------------------------------------------ registration

_node_classes = _make_nodes()
IN_EDITOR = {cls.udk_class for cls in _node_classes}
_menus = _make_menus()
_drawing = None                         # the handle of _draw_above
_classes = (*_groups, RLMM_KismetImpulse, RLMM_KismetVariable, RLMM_KismetEvent, RLMM_KismetTree, *_node_classes,
            RLMM_OT_kismet_list, RLMM_OT_kismet_open, RLMM_OT_kismet_expose, RLMM_OT_kismet_unexpose,
            RLMM_MT_kismet_expose, *_menus)


def register():
    global _drawing
    for cls in _classes:
        bpy.utils.register_class(cls)
    _drawing = bpy.types.SpaceNodeEditor.draw_handler_add(_draw_above, (), 'WINDOW', 'POST_PIXEL')
    bpy.types.NODE_MT_add.append(_draw_add_menu)
    bpy.types.NODE_MT_context_menu.append(_draw_context_menu)
    bpy.app.handlers.save_pre.append(_keep_trees)
    bpy.app.handlers.load_post.append(_upgrade)
    bpy.app.timers.register(_upgrade, first_interval=0.0)       # for a file that's already open


def unregister():
    bpy.types.SpaceNodeEditor.draw_handler_remove(_drawing, 'WINDOW')
    bpy.app.handlers.load_post.remove(_upgrade)
    bpy.app.handlers.save_pre.remove(_keep_trees)
    for timer in (tidy, _upgrade):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    bpy.types.NODE_MT_context_menu.remove(_draw_context_menu)
    bpy.types.NODE_MT_add.remove(_draw_add_menu)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
