# SPDX-License-Identifier: GPL-3.0-or-later
"""Convert > RLMM Toolkit: makes meshes the actors and volumes that the Add menu has.

They keep their shape. The exporter does the rest, as it does for an added object whose mesh was edited."""
import bpy
from bpy.app.translations import contexts
from bpy.props import EnumProperty

from ..ui import icons
from .add import ACTORS, FORCE_VOLUME, GOAL, TYPE_KEY, VOLUMES, add_goal_point, mark


class _StaticMesh:
    """Mesh which never moves"""
    # Described like the operators in the Add menu, which doesn't need one for this: it's what any mesh is
    bl_label = "Static Mesh"
    marker_type = ""
    actor_type = 'StaticMeshActor'


_ACTORS = ((_StaticMesh, 'MESH_CUBE'), *ACTORS)


def _kind(operator):
    """What the object of an operator from the Add menu is: a value of TYPE_KEY or of the actor_type setting."""
    return operator.marker_type or operator.actor_type


_KINDS = {_kind(operator): operator for operator, _ in (*_ACTORS, *VOLUMES)}


def _can_convert(obj):
    """Whether it's a mesh of the user's own, and not one that stands for something else, such as a boost."""
    return obj.type == 'MESH' and not obj.library and (TYPE_KEY not in obj or obj[TYPE_KEY] in _KINDS)


class RLMM_OT_convert(bpy.types.Operator):
    bl_idname = "rlmm.convert"
    bl_label = "Convert To"
    bl_options = {'REGISTER', 'UNDO'}

    target: EnumProperty(
        name="Target", items=[(kind, operator.bl_label, operator.__doc__) for kind, operator in _KINDS.items()])

    @classmethod
    def description(cls, context, properties):
        return _KINDS[properties.target].__doc__

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT' and any(_can_convert(obj) for obj in context.selected_objects):
            return True
        cls.poll_message_set("Select a mesh in Object Mode")
        return False

    def execute(self, context):
        operator = _KINDS[self.target]
        chosen = [obj for obj in context.selected_objects if _can_convert(obj)]
        if skipped := len(context.selected_objects) - len(chosen):
            self.report({'WARNING'}, f"Only meshes can be converted, skipped {skipped}")
        for obj in chosen:
            if TYPE_KEY in obj:
                self._clear(obj)
            if operator.actor_type:
                obj.rlmm.actor_type = operator.actor_type
                continue
            mark(obj, operator.marker_type, operator.wireframe)
            if self.target == FORCE_VOLUME:
                obj.show_axis = True                            # it pushes along X
            elif self.target == GOAL and not obj.rlmm.goal_orientation and not obj.rlmm.goal_direction:
                add_goal_point(obj)
        return {'FINISHED'}

    @staticmethod
    def _clear(obj):
        """Undo what mark() does."""
        if _KINDS[obj[TYPE_KEY]].wireframe:
            obj.display_type, obj.show_all_edges, obj.hide_render = 'TEXTURED', False, False
        if obj[TYPE_KEY] == FORCE_VOLUME:
            obj.show_axis = False
        del obj[TYPE_KEY]


class RLMM_MT_convert(bpy.types.Menu):
    bl_idname = "RLMM_MT_convert"
    bl_label = "RLMM Toolkit"

    def draw(self, context):
        for title, entries in ("Actors", _ACTORS), ("Volumes", VOLUMES):
            column = self.layout.column()
            column.label(text=title)
            column.separator()
            for operator, icon in entries:
                column.operator(RLMM_OT_convert.bl_idname, text=operator.bl_label, icon=icon).target = _kind(operator)
            if entries is _ACTORS:
                self.layout.separator()


def _draw_menu(self, context):
    self.layout.separator()
    self.layout.menu(RLMM_MT_convert.bl_idname, icon_value=icons.logo())


class _ContextLayout:
    """The layout of the right-click menu, with the Convert menu in place of its Convert To.

    Blender makes that list from an operator, so nothing can be added to it. The menu has the same and more."""

    def __init__(self, layout):
        object.__setattr__(self, "_layout", layout)

    def __getattr__(self, name):
        return getattr(self._layout, name)

    def __setattr__(self, name, value):
        setattr(self._layout, name, value)

    def operator_menu_enum(self, operator, *arguments, **options):
        if operator == "object.convert":
            self._layout.menu("VIEW3D_MT_object_convert", text="Convert To", text_ctxt=contexts.operator_default)
        else:
            self._layout.operator_menu_enum(operator, *arguments, **options)


class _ContextMenu:
    """What the right-click menu's own draw function gets as self."""

    def __init__(self, menu):
        self._menu, self.layout = menu, _ContextLayout(menu.layout)

    def __getattr__(self, name):
        return getattr(self._menu, name)


def _draw_context_menu(self, context):
    _draw_context_menu.original(_ContextMenu(self), context)


def _swap_in_context_menu(old, new):
    """Exchange one of the functions that draw the right-click menu. Those that add-ons added are in the same list."""
    functions = bpy.types.VIEW3D_MT_object_context_menu._dyn_ui_initialize()
    if old in functions:
        functions[functions.index(old)] = new


def register():
    bpy.utils.register_class(RLMM_OT_convert)
    bpy.utils.register_class(RLMM_MT_convert)
    bpy.types.VIEW3D_MT_object_convert.append(_draw_menu)
    functions = bpy.types.VIEW3D_MT_object_context_menu._dyn_ui_initialize()
    _draw_context_menu.original = next(
        (function for function in functions if function.__qualname__ == "VIEW3D_MT_object_context_menu.draw"), None)
    _swap_in_context_menu(_draw_context_menu.original, _draw_context_menu)


def unregister():
    _swap_in_context_menu(_draw_context_menu, _draw_context_menu.original)
    bpy.types.VIEW3D_MT_object_convert.remove(_draw_menu)
    bpy.utils.unregister_class(RLMM_MT_convert)
    bpy.utils.unregister_class(RLMM_OT_convert)
