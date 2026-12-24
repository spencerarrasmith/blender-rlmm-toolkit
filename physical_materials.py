# SPDX-License-Identifier: GPL-3.0-or-later
"""Physical materials: what a surface does to cars and the ball.

Blender has nothing like them, and add-ons can't add new kinds of data. So each is a node tree without any nodes.
That gives it a name, and lets objects share it and other files use it, all as with Blender's own materials.
"""
import bpy
from bpy.props import BoolProperty, FloatProperty, StringProperty

TREE = "RLMM_PhysicalMaterial"
STICKY_WALLS = "StickyWalls"            # what map makers usually call theirs
# AkSwitchValues of the game's own physical materials
SOUNDS = ["Ball", "Car", "Dirt", "ForceField", "Glass", "Grass", "Mud", "Rock", "Snow", "Water", "WetPavement"]


def is_physical_material(_, tree):
    return tree.bl_idname == TREE


def _sounds(self, context, text):
    return SOUNDS                       # Blender only shows those that fit the text


class RLMM_PhysicalMaterial(bpy.types.NodeTree):
    """What a surface does to cars and the ball"""
    bl_idname = TREE
    bl_label = "Physical Material"
    bl_icon = 'PHYSICS'

    # The defaults are the game's own
    sticky_wheels: BoolProperty(
        name="Sticky Wheels", description="Wheels hold on to this surface, so cars can drive up walls and ceilings",
        default=False)
    consider_for_ground: BoolProperty(
        name="Consider For Ground", description="Whether this can count as the ground. With this off, the game doesn't "
                                                "end when the ball hits this at 0 seconds", default=True)
    ground_tolerance_z: FloatProperty(
        name="Ground Tolerance Z", description="How level a surface has to be to count as the ground, as the Z of its "
                                               "normal: 1 is flat, 0 is a wall. 0.96 allows a slope of about 16 "
                                               "degrees", min=0.0, max=1.0, precision=3, step=1, default=0.96)
    friction: FloatProperty(
        name="Friction", description="How much this slows down what slides over it. The game uses 0.5 for ice and "
                                     "snow, and 1 for most other surfaces such as grass", min=0.0, soft_max=1.0,
        precision=2, step=5, default=0.7)
    tire_friction_scale: FloatProperty(
        name="Tire Friction Scale", description="How much grip tires have, compared to normal. Newer class files of "
                                                "the game don't have this setting, so it may not do anything",
        min=0.0, soft_max=2.0, precision=2, step=5, default=1.0)
    ak_switch_value: StringProperty(
        name="Ak Switch Value", description="What this sounds like to drive on or hit. The list has the names that the "
                                            "game's own materials use. Empty leaves it to the game", search=_sounds)

    @classmethod
    def poll(cls, context):
        return False                    # there are no nodes to edit, so this isn't a type of editor


class RLMM_OT_physical_material_new(bpy.types.Operator):
    """Add a physical material, or a copy of the one that's there"""
    bl_idname = "rlmm.physical_material_new"
    bl_label = "New Physical Material"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.object is not None

    def execute(self, context):
        settings = context.object.rlmm
        settings.physical_material = settings.physical_material.copy() if settings.physical_material \
            else bpy.data.node_groups.new("PhysicalMaterial", TREE)
        return {'FINISHED'}


def draw(layout, settings):
    """The slot of an object, and the settings of what's in it."""
    slot = layout.column()
    slot.use_property_split = False
    slot.template_ID(settings, "physical_material", new=RLMM_OT_physical_material_new.bl_idname)
    material = settings.physical_material
    if not material:
        return
    column = layout.column()
    column.enabled = not material.library
    column.prop(material, "sticky_wheels")
    column.prop(material, "consider_for_ground")
    row = column.row()
    row.active = material.consider_for_ground
    row.prop(material, "ground_tolerance_z")
    column.prop(material, "friction")
    column.prop(material, "tire_friction_scale")
    column.prop(material, "ak_switch_value")


@bpy.app.handlers.persistent
def upgrade(*_):
    """Up to 0.4.1, Sticky Wheels was a setting of the object itself."""
    sticky = None
    for obj in bpy.data.objects:
        if obj.library or not obj.rlmm.sticky_wheels:
            continue
        if not obj.rlmm.physical_material:
            if not sticky:
                sticky = bpy.data.node_groups.new(STICKY_WALLS, TREE)
                sticky.sticky_wheels = True
            obj.rlmm.physical_material = sticky
        obj.rlmm.sticky_wheels = False


_classes = (RLMM_PhysicalMaterial, RLMM_OT_physical_material_new)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.app.handlers.load_post.append(upgrade)
    bpy.app.timers.register(upgrade, first_interval=0.0)        # for a file that's already open


def unregister():
    if bpy.app.timers.is_registered(upgrade):
        bpy.app.timers.unregister(upgrade)
    bpy.app.handlers.load_post.remove(upgrade)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
