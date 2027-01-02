# SPDX-License-Identifier: GPL-3.0-or-later
"""The "RLMM Toolkit" tab in the 3D viewport's sidebar (press N)."""
import bpy

from .. import __package__ as base_package
from ..export.collision import PREFIX, is_collision, partner
from ..export.scene import RLMM_OT_export_again, RLMM_OT_export_udk, last_export
from ..objects import prefabs
from ..objects.archetypes import RLMM_OT_add_custom_ball, RLMM_OT_archetype_remove
from ..udk.definitions import BALL_FOLDER
from ..browser import shelf
from .outlines import draw_settings


class _SidebarPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "RLMM Toolkit"        # the tab's name; panels that share it share the tab


class RLMM_PT_overlays(_SidebarPanel, bpy.types.Panel):
    bl_label = "Overlays"

    def draw(self, context):
        layout = self.layout
        layout.active = context.space_data.overlay.show_overlays
        draw_settings(layout, context)


class RLMM_PT_map_info(_SidebarPanel, bpy.types.Panel):
    bl_label = "Map Info"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(settings, "title")
        layout.prop(settings, "author")


class RLMM_PT_world(_SidebarPanel, bpy.types.Panel):
    bl_label = "World Properties"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(settings, "mirror_field_type")
        layout.prop(settings, "mirror_field_xy_rotation")
        layout.prop(settings, "can_mirror_training")
        layout.prop(settings, "kill_z")
        layout.prop(settings, "soft_kill")


class RLMM_PT_rendering(_SidebarPanel, bpy.types.Panel):
    bl_label = "Rendering"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(settings, "world_post_process_chain")
        layout.prop(settings, "enable_bloom")
        column = layout.column()
        column.active = settings.enable_bloom
        column.prop(settings, "bloom_scale")
        column.prop(settings, "bloom_threshold")
        column.prop(settings, "bloom_tint")
        layout.prop(settings, "scene_high_lights")
        layout.prop(settings, "scene_mid_tones")
        layout.prop(settings, "scene_shadows")


class RLMM_UL_streamed_levels(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property):
        layout.label(text=item.name or "No name yet", icon='WORLD')


class RLMM_OT_streamed_level_add(bpy.types.Operator):
    """Stream an in-game package"""
    bl_idname = "rlmm.streamed_level_add"
    bl_label = "Add Streamed Level"
    bl_options = {'UNDO', 'INTERNAL'}

    def execute(self, context):
        settings = context.scene.rlmm
        settings.streamed_levels.add()
        settings.streamed_level_index = len(settings.streamed_levels) - 1
        return {'FINISHED'}


class RLMM_OT_streamed_level_remove(bpy.types.Operator):
    """Remove level"""
    bl_idname = "rlmm.streamed_level_remove"
    bl_label = "Remove Streamed Level"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        settings = context.scene.rlmm
        return settings.streamed_level_index < len(settings.streamed_levels)

    def execute(self, context):
        settings = context.scene.rlmm
        settings.streamed_levels.remove(settings.streamed_level_index)
        settings.streamed_level_index = max(min(settings.streamed_level_index, len(settings.streamed_levels) - 1), 0)
        return {'FINISHED'}


class RLMM_PT_streamed_levels(_SidebarPanel, bpy.types.Panel):
    bl_label = "Streamed Levels"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        levels, index = settings.streamed_levels, settings.streamed_level_index
        row = layout.row()
        row.template_list(RLMM_UL_streamed_levels.__name__, "", settings, "streamed_levels", settings,
                          "streamed_level_index", rows=5 if len(levels) > 1 else 3)
        column = row.column(align=True)
        column.operator(RLMM_OT_streamed_level_add.bl_idname, text="", icon='ADD')
        column.operator(RLMM_OT_streamed_level_remove.bl_idname, text="", icon='REMOVE')
        if index < len(levels):
            layout.use_property_split = True
            layout.use_property_decorate = False
            layout.prop(levels[index], "name")
            layout.prop(levels[index], "offset")
            layout.prop(levels[index], "rotation")


class RLMM_UL_archetypes(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property):
        layout.label(text=item.name or "No name yet", icon='SPHERE')


class RLMM_PT_archetypes(_SidebarPanel, bpy.types.Panel):
    bl_label = "Archetypes"

    def draw(self, context):
        layout, settings = self.layout, context.scene.rlmm
        archetypes, index = settings.archetypes, settings.archetype_index
        layout.operator(RLMM_OT_add_custom_ball.bl_idname, icon='SPHERE')
        if not archetypes:
            return
        row = layout.row()
        row.template_list(RLMM_UL_archetypes.__name__, "", settings, "archetypes", settings, "archetype_index",
                          rows=2)
        row.operator(RLMM_OT_archetype_remove.bl_idname, text="", icon='REMOVE')
        if index < len(archetypes):
            archetype = archetypes[index]
            layout.use_property_split = True
            layout.use_property_decorate = False
            layout.prop(archetype, "name")
            layout.prop(archetype, "object")
            layout.prop(archetype, "base_ball")
            layout.prop(archetype, "collision")
            if archetype.collision == 'UCX' and archetype.object and not any(
                    is_collision(obj) and partner(obj) == archetype.object for obj in bpy.data.objects):
                layout.label(text=f"No {PREFIX}{archetype.object.name}", icon='ERROR')
            layout.label(text=f"{BALL_FOLDER}.{archetype.name}", icon='PACKAGE')       # for Kismet


class RLMM_PT_prefabs(_SidebarPanel, bpy.types.Panel):
    bl_label = "Prefabs"

    def draw(self, context):
        layout = self.layout
        layout.active = layout.enabled = context.mode == 'OBJECT'       # other modes have shelves of their own
        if prefabs.draw_button(layout, context, prefabs.PREFABS, "Show Prefabs"):
            layout.label(text="Drag them in from below")


class RLMM_PT_dummy_assets(_SidebarPanel, bpy.types.Panel):
    bl_label = "Dummy Assets"

    def draw(self, context):
        shelf.draw(self.layout, context)


class RLMM_PT_export(_SidebarPanel, bpy.types.Panel):
    bl_label = "Export"

    def draw(self, context):
        layout, last = self.layout, last_export(context.scene)
        column = layout.column(align=True)
        column.operator(RLMM_OT_export_udk.bl_idname, text="Export .udk", icon='EXPORT')
        column.operator(RLMM_OT_export_again.bl_idname, icon='FILE_REFRESH',
                        text=f"Export Again to {last[0].name}" if last else "Export Again")
        column = layout.column()
        column.label(text="Also Copy To:")
        column.prop(context.preferences.addons[base_package].preferences, "copy_folder", text="")


_classes = (RLMM_UL_streamed_levels, RLMM_OT_streamed_level_add, RLMM_OT_streamed_level_remove,
            RLMM_UL_archetypes, RLMM_PT_overlays, RLMM_PT_map_info, RLMM_PT_world, RLMM_PT_rendering,
            RLMM_PT_dummy_assets, RLMM_PT_streamed_levels, RLMM_PT_archetypes, RLMM_PT_prefabs, RLMM_PT_export)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
