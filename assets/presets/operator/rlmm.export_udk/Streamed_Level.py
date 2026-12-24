import bpy
op = bpy.context.active_operator

op.use_selection = False
op.use_active_collection = True
op.resize_textures = True
op.max_texture_size = '4096'
op.export_meshes = True
op.export_actors = True
op.export_materials = True
op.export_gameplay = False
op.export_boosts = True
op.export_volumes = True
op.export_logic = True
op.export_lights = True
op.export_cameras = True
op.export_kismet = False
op.export_archetypes = False
op.export_levels = False
