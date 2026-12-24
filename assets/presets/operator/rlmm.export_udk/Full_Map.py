import bpy
op = bpy.context.active_operator

op.use_selection = False
op.use_active_collection = False
op.resize_textures = True
op.max_texture_size = '4096'
op.export_meshes = True
op.export_actors = True
op.export_materials = True
op.export_gameplay = True
op.export_boosts = True
op.export_volumes = True
op.export_logic = True
op.export_lights = True
op.export_cameras = True
op.export_kismet = True
op.export_archetypes = True
op.export_levels = True
