# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the node trees into the Kismet of a map, as udk/classes.py describes it."""
import re
from dataclasses import replace

import bpy

from ..udk import classes as udk
from ..udk.definitions import BALL_FOLDER
from .nodes import (ANY, DATA, NODES, OBJECT, SEQUENCE, TREE, CustomBallNode, KismetNode, MatineeNode, RLMM_KismetEvent,
                    RLMM_KismetImpulse, RLMM_KismetVariable, SequenceNode, is_a, origins, struct_fields, tidy, upgrade)

FOLLOW_DELAY = 0.008                    # 120 times a second: at exactly 1/120, rounding could skip every other time

_PACKAGES = {cls: "tagame" if package == "TAGame" else package
             for package, classes in DATA["packages"].items() for cls in classes}


def _package(cls):
    return _PACKAGES.get(cls, "Engine")


class _Export:
    """Turns the nodes of trees into udk.KismetNodes."""

    def __init__(self, placed, animations=None, repeats=None):
        self.repeats = repeats or {}                            # {id of something in the map: its other copies}
        self.placed, self.missing, self.unusable, self.still = placed, set(), set(), set()
        self.animations = animations or {}                         # {what MatineeNode.animation says: Animation}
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
        """The same value as udk/package.py takes it, with what objects and references stand for."""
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
            elif isinstance(node, CustomBallNode):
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
                    settings=self.settings(node), is_matinee=is_a(node.udk_class, "SeqAct_Interp"))
                if getattr(node, "Originator", None):
                    item.title = node.draw_label()
                self.connectors(node, item, variables)

        linked = {}                                             # {input: [output]}
        for link in tree.links:
            linked.setdefault(link.to_socket, []).append(link.from_socket)

        def sources(socket):
            for start in linked.get(socket, ()):
                yield from (origin for origin in origins(start) if origin.node in made)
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

        more += self.repeat(list(made.values()))
        for node, item in made.items():
            if isinstance(node, MatineeNode):
                below += 300
                more += self.animate(node, item, below)
            if isinstance(node, SequenceNode) and node.sequence:
                self.sequence(item, self.tree(node.sequence), node.sequence.name)
        return [*made.values(), *starts.values(), *more]

    def repeat(self, nodes):
        """Events and variables once more for each other copy of their object. Returns the new nodes."""
        more = []
        for node in nodes:
            setting = next((s for s in node.settings if s[0] in ("ObjValue", "Originator")
                            and id(s[2]) in self.repeats), None)
            if not setting:
                continue
            x, y = node.location
            again = [replace(node, location=(x + 20 * i, y + 20 * i), settings=[
                (*s[:2], actor) if s is setting else s for s in node.settings])
                for i, actor in enumerate(self.repeats[id(setting[2])], 1)]
            for other in nodes:
                for links in (*(variable.links for variable in other.variables), *(found for _, found in other.events)):
                    if any(link is node for link in links):
                        links += again
            more += again
        return more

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
    """A connector for variables as udk/classes.py has it, from one in kismet_nodes.json."""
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
    """A udk.KismetNode that isn't from a tree."""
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
    pairs: (what moves, where to), as udk/classes.py has them"""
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
            if isinstance(node, MatineeNode) and node.track}


def to_udk(placed, followers=(), own=True, archetypes=(), animations=None, repeats=None):
    """All of the file's Kismet as (udk.KismetNodes, warnings). `placed`: {object: what it is in the map}.
    followers: (what moves, where to) of things that should keep up with others. own: whether to include the trees.
    archetypes: objects that stand for one. At least one variable has to refer to each.
    animations: what matinee.animations() returns. repeats: {id of something in the map: its other copies}.

    A map has one main sequence. With several trees, that is the one called Main_Sequence, or an empty one, and the
    others become sequences in it."""
    upgrade()
    tidy()
    trees = [tree for tree in bpy.data.node_groups if tree.bl_idname == TREE and tree.nodes and own]
    nested = {node.sequence for tree in trees for node in tree.nodes if isinstance(node, SequenceNode)}
    trees = [tree for tree in trees if tree not in nested]
    export, nodes = _Export(placed, animations, repeats), []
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
