# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes Kismet nodes from text, in the form that UDK's Kismet editor copies them to the clipboard:

    Begin Object Class=SeqAct_Delay Name=SeqAct_Delay_1
       Duration=0.050000
       OutputLinks(0)=(Links=((LinkedOp=SeqAct_Interp'SeqAct_Interp_0',InputLinkIdx=2)),DrawY=-9150)
       ObjPosX=-2240
    End Object

Like a map, it only has what differs from the defaults. The snippets at
https://github.com/RocketLeagueMapmaking/Kismet are such texts.
"""
import re
from dataclasses import dataclass, field

import bpy
import numpy as np
from bpy.props import BoolProperty, StringProperty

from . import nodes as kismet

_ATTRIBUTE = re.compile(r'(\w+)=("[^"]*"|\S+)')
_SETTING = re.compile(r"(\w+)(?:[(\[](\d+)[)\]])?\s*=\s*(.*)", re.DOTALL)
_KEY = re.compile(r"\s*(\w+)(?:[(\[](\d+)[)\]])?\s*=")
_PLAIN = re.compile(r"""\w+'[^']*'|[^,()"]*""")
_REFERENCE = re.compile(r"""(\w+)'"?([^'"]*)"?'""")
_ESCAPED = {"n": "\n", '"': '"', "\\": "\\"}
_MOST_ENTRIES = 1000                    # in a list. Anything longer is a mistake in the text
_MOST_STRETCH = 2.5
_COMMENTS = {"SequenceFrame", "SequenceFrameWrapped"}
# What these say is kept in another way, or only matters to UDK's own editor
_NOT_SETTINGS = {
    "Name", "ObjName", "ObjectArchetype", "ParentSequence", "SequenceObjects", "ObjInstanceVersion", "ObjPosX",
    "ObjPosY", "ObjColor", "DrawWidth", "DrawHeight", "MaxWidth", "InputLinks", "OutputLinks", "VariableLinks",
    "EventLinks", "Originator", "CurrentCloseCount", "DefaultViewX", "DefaultViewY", "DefaultViewZoom"}
_PARTS = {"X": 0, "Y": 1, "Z": 2, "Pitch": 0, "Yaw": 1, "Roll": 2, "R": 0, "G": 1, "B": 2, "A": 3}


class KismetTextError(Exception):
    """Shown to the user as is."""


# ------------------------------------------------------------------ reading

@dataclass
class _Object:
    kind: str
    name: str
    settings: dict = field(default_factory=dict)        # {name: value, or {index: value} for lists}
    parts: list = field(default_factory=list)           # the objects inside

    def entries(self, name):
        """[(index, value)] of a list."""
        return sorted(_entries(self.settings.get(name)).items())


def _entries(value):
    """{index: value} of a list, whichever way it's written."""
    if isinstance(value, list):
        value = dict(enumerate(value))
    if not isinstance(value, dict) or not all(isinstance(key, int) for key in value):
        return {}
    return {i: entry for i, entry in value.items() if i < _MOST_ENTRIES}


def _store(settings, name, index, value):
    if index is None:
        settings[name] = value
    else:
        if not isinstance(settings.get(name), dict):
            settings[name] = {}
        settings[name][int(index)] = value


def _read_value(text, at=0):
    """(value, where it ends). Values are strings, lists, or dicts for structs. None is an entry left at its default."""
    while text[at:at + 1].isspace():
        at += 1
    start = text[at:at + 1]
    if start == '"':
        found, at = [], at + 1
        while text[at:at + 1] != '"':
            if at >= len(text):
                raise KismetTextError(f"A quote is missing at the end of {text[:60]}")
            if text[at] == "\\" and text[at + 1:at + 2] in _ESCAPED:
                at += 1
                found.append(_ESCAPED[text[at]])
            else:
                found.append(text[at])
            at += 1
        return "".join(found), at + 1
    if start != "(":
        found = _PLAIN.match(text, at)
        return found.group().strip(), found.end()

    fields, items, at, open_entry = {}, [], at + 1, False
    while True:
        while text[at:at + 1].isspace():
            at += 1
        if at >= len(text):
            raise KismetTextError(f"A bracket is missing at the end of {text[:60]}")
        if text[at] in ",)":                                    # nothing where an entry could be
            if not fields and (text[at] == "," or open_entry):
                items.append(None)
            if text[at] == ")":
                return fields or items, at + 1
            at, open_entry = at + 1, True
            continue
        if key := _KEY.match(text, at):
            value, at = _read_value(text, key.end())
            _store(fields, key[1], key[2], value)
        else:
            value, end = _read_value(text, at)
            if end == at:
                raise KismetTextError(f"Can't read {text[:60]}")
            items.append(value)
            at = end
        while text[at:at + 1].isspace():
            at += 1
        if text[at:at + 1] == ",":
            at, open_entry = at + 1, True
        else:
            open_entry = False


def read(text):
    """The objects in a text, each with those inside it."""
    found, inside = [], []
    for line in text.splitlines():
        line = line.strip()
        start = line.lower()
        if start.startswith("begin object"):
            attributes = {key.lower(): value.strip('"') for key, value in _ATTRIBUTE.findall(line)}
            item = _Object(attributes.get("class", ""), attributes.get("name", ""))
            (inside[-1].parts if inside else found).append(item)
            inside.append(item)
        elif start.startswith("end object"):
            if inside:
                inside.pop()
        elif inside and (setting := _SETTING.fullmatch(line)):
            name, index, value = setting.groups()
            try:
                _store(inside[-1].settings, name, index, _read_value(value)[0])
            except RecursionError:
                raise KismetTextError(f"{inside[-1].name}: {name} has too many brackets") from None
    if not found:
        raise KismetTextError("This isn't Kismet. Text copied from UDK's Kismet editor starts with Begin Object")
    if inside:
        raise KismetTextError(f"The text stops in the middle of {inside[-1].name}. Was all of it copied?")
    return found


# ------------------------------------------------------------------ making nodes

def _number(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _reference(value):
    """(class, path) of a reference like SoundCue'Package.Group.Name'."""
    found = _REFERENCE.fullmatch(value) if isinstance(value, str) else None
    return found.groups() if found else ("", "")


def _name(path):
    return re.split(r"[.:]", path)[-1]


def _impulses(sockets):
    return [socket for socket in sockets if socket.bl_idname == kismet.RLMM_KismetImpulse.__name__]


class _Maker:
    """Adds the nodes for objects to a tree, and remembers what couldn't be kept."""

    def __init__(self):
        self.count, self.has_matinee = 0, False
        self.unknown, self.unassigned, self.ignored, self.unlinked = set(), set(), set(), set()

    def make(self, tree, objects, center):
        """Returns the new nodes."""
        made = {}                                               # {name in lower case: (node, its object)}
        for item in objects:
            if item.kind in _COMMENTS:
                node = tree.nodes.new("NodeFrame")
                node.label = str(item.settings.get("ObjComment", ""))
                node.width = max(_number(item.settings.get("SizeX"), 128), 30)
                node.height = max(_number(item.settings.get("SizeY"), 64), 30)
            elif item.kind in kismet.IN_EDITOR:
                node = tree.nodes.new(kismet.PREFIX + item.kind)
                self.settings(node, item)
            else:
                self.unknown.add(item.kind or item.name)
                continue
            made[item.name.lower()] = node, item
        for node, item in made.values():
            if node.bl_idname != "NodeFrame":
                self.links(tree, node, item, made)
        self.count += len(made)
        _place(list(made.values()), center)
        return [node for node, _ in made.values()]

    # -------------------------------------------------------------- settings

    def settings(self, node, item):
        kinds = {name: kind for name, _, kind, *_ in node.data["settings"]}
        matinee = item.kind in {"SeqAct_Interp", "InterpData"}
        self.has_matinee |= item.kind == "InterpData" and bool(item.parts)
        for name, value in item.settings.items():
            if name in kinds:
                self.put(node, name, kinds[name], value, item)
            elif name not in _NOT_SETTINGS and not matinee:     # a Matinee has much that goes with its animation
                self.ignored.add(f"{item.kind}: {name}")
        if hasattr(node, "Originator") and (path := _reference(item.settings.get("Originator"))[1]):
            node.Originator = self.actor(path)
        if item.kind == kismet.SEQUENCE:
            node.sequence.name = str(item.settings.get("ObjName") or item.name or "Sequence")
            self.make(node.sequence, item.parts, (0.0, 0.0))
        node.sync()

    def actor(self, path):
        """The scene's object with the name of an actor, if there is one."""
        found = bpy.context.scene.objects.get(_name(path))
        if not found:
            self.unassigned.add(_name(path))
        return found

    def put(self, owner, name, kind, value, item):
        """Set one setting. `owner`: the node, or a struct or list entry in it."""
        if value is None:
            return
        try:
            if isinstance(kind, dict):
                self.put_special(owner, name, kind, value, item)
            elif kind == "bool":
                setattr(owner, name, value.lower() == "true" or _number(value) != 0)
            elif kind in ("int", "byte"):
                setattr(owner, name, int(float(value)))
            elif kind == "float":
                setattr(owner, name, float(value))
            elif kind in ("string", "name"):
                setattr(owner, name, "" if kind == "name" and value == "None" else value)
            else:                                               # vectors, rotators and colors
                scale = {"color": 1 / 255, "rotator": 360 / 65536}.get(kind, 1)
                numbers = list(getattr(owner, name))
                for part, number in value.items():
                    numbers[_PARTS[part]] = float(number) * scale
                setattr(owner, name, numbers)
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError):
            self.ignored.add(f"{item.kind}: {name}")

    def put_special(self, owner, name, kind, value, item):
        if "array" in kind:
            entries, values = getattr(owner, name), _entries(value)
            while len(entries) <= max(values, default=-1):
                entries.add()
            fields = isinstance(kind["array"], dict) and kind["array"].get("struct")
            for i, entry in values.items():
                if fields:
                    self.put_fields(entries[i], fields, entry, item)
                else:
                    self.put(entries[i], "value", kind["array"], entry, item)
        elif "struct" in kind:
            self.put_fields(getattr(owner, name), kind["struct"], value, item)
        elif "enum" in kind:
            setattr(owner, name, value)
        elif value == "None":
            setattr(owner, name, kismet.ANY if kind.get("class") == kismet.ANY else "")
        elif kind.get("class") == kismet.ANY:                   # a type of variable
            setattr(owner, name, _name(_reference(value)[1]))
        else:
            cls, path = _reference(value)
            part = next((part for part in item.parts if part.name == path), None)
            if part and "Template" in part.settings:            # a component around what it shows
                setattr(owner, name, part.settings["Template"])
            elif hasattr(owner, name + kismet.OBJECT) and ("." not in path or "PersistentLevel" in path):
                setattr(owner, name + kismet.OBJECT, self.actor(path))
            elif "." in path:
                setattr(owner, name, f"{cls}'{path}'")
            else:
                raise ValueError(value)

    def put_fields(self, group, struct, value, item):
        kinds = {entry["name"]: entry["type"] for entry in kismet.struct_fields(struct)}
        for name, part in (value or {}).items():
            self.put(group, name, kinds[name], part, item)

    # -------------------------------------------------------------- links

    def links(self, tree, node, item, made):
        def others(references):
            for entry in _entries(references).values():
                name = _name(_reference(entry)[1])
                other = made.get(name.lower())
                if other and isinstance(other[0], kismet.KismetNode):
                    yield other[0]
                else:
                    self.unlinked.add(name or "None")

        def link(start, end):
            if start and end:
                tree.links.new(start, end)
            else:
                self.unlinked.add(item.name)

        for sockets, name in ((node.inputs, "InputLinks"), (node.outputs, "OutputLinks")):
            for i, about in item.entries(name):
                socket = _impulse(sockets, item, name, i)
                if not isinstance(about, dict) or not socket:
                    continue
                socket.delay, socket.disabled = _number(about.get("ActivateDelay")), about.get("bDisabled") == "True"
                if "bHidden" in about:
                    socket.hide = about["bHidden"] == "True"
                for target in _entries(about.get("Links")).values():
                    target = target or {}
                    for other in others([target.get("LinkedOp")]):
                        to = made[_name(_reference(target["LinkedOp"])[1]).lower()][1]
                        link(socket, _impulse(other.inputs, to, "InputLinks", int(_number(target.get("InputLinkIdx")))))
        for about, socket in self.variables(node, item):
            for other in others(about.get("LinkedVariables")):
                if socket and socket.is_output:
                    link(socket, other.inputs.get(kismet.ASSIGN))
                else:
                    link(other.outputs.get(kismet.VALUE), socket)
            if socket and "bHidden" in about:
                socket.hide = about["bHidden"] == "True"
        events = [socket for socket in node.inputs if socket.bl_idname == kismet.RLMM_KismetEvent.__name__]
        for i, about in item.entries("EventLinks"):
            for other in others((about or {}).get("LinkedEvents")):
                link(other.outputs.get("Event"), events[i] if i < len(events) else None)

    @staticmethod
    def variables(node, item):
        """[(what the text says about a connector, the connector)] for variables. Adds those of exposed settings."""
        names = [link["name"] for link in node.data.get("variables", ())]
        free = {}                                               # {name: [connector]}, because some share theirs
        for socket in node.variable_sockets():
            free.setdefault(node.link_of(socket)[1]["name"], []).append(socket)
        for i, about in item.entries("VariableLinks"):
            if not isinstance(about, dict):
                continue
            name = about.get("LinkDesc") or (names[i] if i < len(names) else "")
            setting, exposable = about.get("PropertyName", ""), dict(kismet.exposable(node))
            if free.get(name):
                yield about, free[name].pop(0)
            elif setting in exposable or item.kind == "SeqAct_Interp" and name:     # or a group of a Matinee
                expected = _name(_reference(about.get("ExpectedType"))[1])
                socket = node.add_variable({"name": name or setting, "type": exposable.get(setting) or expected,
                                            "property": setting if setting in exposable else ""})
                socket.exposed = True
                yield about, socket
            else:
                yield about, None

    def notes(self):
        """What the user should know."""
        def names(found):
            return ", ".join(sorted(found))
        if self.unknown:
            yield "Not in the editor, left out: " + names(self.unknown)
        if self.unassigned:
            yield "Objects that aren't in this scene, to choose yourself: " + names(self.unassigned)
        if self.ignored:
            yield "Settings that couldn't be read, left at their default: " + names(self.ignored)
        if self.unlinked:
            yield "Links to these don't fit or aren't in the text, left out: " + names(self.unlinked)
        if self.has_matinee:
            yield "The animation of a Matinee isn't kept yet"


def _impulse(sockets, item, name, index):
    """The input or output that a text means by its position. Those of a sequence have their own order here."""
    found = _impulses(sockets)
    about = item.settings.get(name)
    if item.kind == kismet.SEQUENCE and (label := (_entries(about).get(index) or {}).get("LinkDesc")):
        return next((socket for socket in found if socket.name == label), None)
    return found[index] if index < len(found) else None


def _size(node):
    """About how much space a node takes. Blender only knows once it has drawn it."""
    rows = sum(not socket.hide or socket.is_linked for socket in (*node.inputs, *node.outputs))
    rows += 2 if node.data["kind"] == "Variable" else bool(node.ObjComment)
    return node.width + 20, 22 * rows + 50


def _stretch(spots, sizes):
    """How much further apart the spots have to be to fit nodes of these sizes, up to _MOST_STRETCH. Nodes are larger
    here than in UDK, in particular the variables."""
    spots, sizes, most = np.array(spots), np.array(sizes), 1.0
    for i in range(len(spots) - 1):
        apart = spots[i + 1:] - spots[i]
        size = np.where(apart > 0, sizes[i], sizes[i + 1:])             # of the one to the left
        size[:, 1] = np.where(apart[:, 1] < 0, sizes[i, 1], sizes[i + 1:, 1])           # of the upper one
        needed = (size / np.maximum(np.abs(apart), 1e-6)).min(axis=1)
        most = max(most, needed[needed <= _MOST_STRETCH].max(initial=1.0))
    return float(most)


def _place(made, center):
    """Put nodes around `center`, arranged as in the text."""
    if not made:
        return
    spots = [(_number(item.settings.get("ObjPosX")), -_number(item.settings.get("ObjPosY"))) for _, item in made]
    nodes = [(spot, _size(node)) for (node, _), spot in zip(made, spots) if node.bl_idname != "NodeFrame"]
    stretch = _stretch(*zip(*nodes)) if nodes else 1.0
    middle = [(min(values) + max(values)) / 2 for values in zip(*spots)]
    for (node, _), spot in zip(made, spots):
        node.location = [at + (value - half) * stretch for at, value, half in zip(center, spot, middle)]
        if node.bl_idname == "NodeFrame":
            node.width, node.height = node.width * stretch, node.height * stretch


# ------------------------------------------------------------------ in the editor

class RLMM_OT_kismet_from_text(bpy.types.Operator):
    bl_idname = "rlmm.kismet_from_text"
    bl_label = "Create Nodes"
    bl_options = {'UNDO'}

    clipboard: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return "Add the nodes in the text you copied" if properties.clipboard else "Add the nodes in the text above"

    @classmethod
    def poll(cls, context):
        return kismet.shows_kismet(context)

    def execute(self, context):
        manager, space = context.window_manager, context.space_data
        try:
            objects = read(manager.clipboard if self.clipboard else manager.rlmm_kismet_text)
        except KismetTextError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        tree = space.edit_tree
        if not tree:
            tree = space.node_tree = bpy.data.node_groups.new("Main_Sequence", kismet.TREE)
        if region := next((region for region in context.area.regions if region.type == 'WINDOW'), None):
            space.cursor_location_from_region(region.width // 2, region.height // 2)
        for node in tree.nodes:
            node.select = False
        maker = _Maker()
        nodes = maker.make(tree, objects, space.cursor_location)
        for node in nodes:
            node.select = True
        if nodes:
            tree.nodes.active = nodes[0]
        kismet.tidy()
        for note in maker.notes():
            self.report({'WARNING'}, note)
        self.report({'INFO'}, f"Added {maker.count} nodes")
        if nodes and not self.clipboard:
            manager.rlmm_kismet_text = ""                       # ready for the next one
        return {'FINISHED'}


class RLMM_PT_kismet_text(bpy.types.Panel):
    bl_label = "Paste Kismet"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "RLMM Toolkit"

    @classmethod
    def poll(cls, context):
        return kismet.shows_kismet(context)

    def draw(self, context):
        layout = self.layout
        if hasattr(layout, "textbox"):                          # Blender 5.3. Other fields only take the first line
            layout.textbox(context.window_manager, "rlmm_kismet_text", text="", initial_visible_lines=10,
                           placeholder="Kismet copied from UDK")
            layout.operator(RLMM_OT_kismet_from_text.bl_idname, icon='NODETREE').clipboard = False
        layout.operator(RLMM_OT_kismet_from_text.bl_idname, text="Create from Clipboard",
                        icon='PASTEDOWN').clipboard = True


_classes = (RLMM_OT_kismet_from_text, RLMM_PT_kismet_text)


def register():
    bpy.types.WindowManager.rlmm_kismet_text = StringProperty(
        name="Kismet", description="Text copied from UDK's Kismet editor, starting with Begin Object",
        options={'SKIP_SAVE'})
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.rlmm_kismet_text
