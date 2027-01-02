# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed values of Unreal and Rocket League: flags, limits, and names of what they come with."""
import struct

import numpy as np

from .classes import Light, Parameter, ParentMaterial

# Object flags, as UDK sets them
ACTOR = 0x0207000100000000              # has a script state frame
INNER = 0x0007000100000000
STREAMED = 0x0007000000000000
EDITOR_ACTOR = 0x0234000100000000       # not loaded by the game
EDITOR_INNER = 0x0004000100000000
EDITOR_ONLY = 0x0034000000000000        # not even loaded by the game
ASSET = 0x0007000400000000              # public, so it can be used from outside its parent
ARCHETYPE = ASSET | 0x400               # other objects can be made from it
MATERIAL = 0x0007000500000000

UNITS_PER_METER = 100.0
MAX_VERTICES = 65535                    # index buffers are 16-bit
MAX_UV_CHANNELS = 4
MAX_LEAF_TRIANGLES = 5
MAX_TEXTURE_SIZE = 4096
PHYSX_DATA_VERSION = 34079889
BALL_FOLDER = "archetypes.Ball"         # where the package has custom balls

# A light only reaches objects that share a channel with it. Meshes normally have Static, or Dynamic if they move
LIGHT_CHANNELS = Light.channels         # the ones a light normally has
LIGHTING_CHANNELS = (*LIGHT_CHANNELS, "Skybox", *(f"Unnamed_{i}" for i in range(1, 7)))

# Every bOverride_ in PostProcessSettings that is on by default, and the others that Volume.settings may use
POST_PROCESS_SWITCHES = (
    "EnableBloom", "EnableDOF", "EnableMotionBlur", "EnableSceneEffect", "AllowAmbientOcclusion",
    "OverrideRimShaderColor", "Bloom_Scale", "Bloom_Threshold", "Bloom_Tint", "Bloom_ScreenBlendThreshold",
    "Bloom_InterpolationDuration", "DOF_FalloffExponent", "DOF_BlurKernelSize", "DOF_BlurBloomKernelSize",
    "DOF_MaxNearBlurAmount", "DOF_MaxFarBlurAmount", "DOF_FocusType", "DOF_FocusInnerRadius",
    "DOF_FocusDistance", "DOF_FocusPosition", "DOF_InterpolationDuration", "Scene_Desaturation",
    "Scene_HighLights", "Scene_MidTones", "Scene_Shadows", "Scene_InterpolationDuration", "RimShader_Color",
    "RimShader_InterpolationDuration", "Scene_Colorize", "Scene_ImageGrainScale")

# What the game calls things, and how long a boost takes to come back
BOOSTS = {"Pad": ("BoostType_Pad", 4.0, "BoostPad_Small"), "Pill": ("BoostType_Pill", 10.0, "BoostPad_Large")}

# The package of each kind of MeshActor
MESH_ACTORS = {"StaticMeshActor": "Engine", "InterpActor": "Engine", "KActor": "Engine", "CarDemoActor_TA": "tagame",
               "DynamicMeshActor_TA": "tagame", "BreakOutActor_Platform_TA": "tagame"}


# ------------------------------------------------------------------ the engine's materials

SCALAR, VECTOR, TEXTURE = "Scalar", "Vector", "Texture"

_VERTEX_PAINT = {
    "SpecularMultValue": Parameter(SCALAR, "D4D65423-43D76084-49B12DA4-677A6609", 1.0),
    "SpecPower": Parameter(SCALAR, "E3E1940B-48CEEE17-CD632B90-B149EB05", 15.0),
    "Emissive": Parameter(TEXTURE, "83DB6666-4F336C5B-EBC60AB4-2F4AB045"),
    "EmissiveMultiply": Parameter(SCALAR, "FF470B90-42E67F6D-5E28CDBB-473F5F87", 10.0),
    "NormalMultiply": Parameter(VECTOR, "4BA727E8-48652F4E-2683C5B9-7C0822D1", (1.0, 1.0, 1.0, 1.0))}

PARENT_MATERIALS = {
    # Diffuse2 to Diffuse by the vertices' alpha, times their color
    "VertexPaint_2Tex_Color": ParentMaterial("905D5BA8-4836D1C5-FA121184-76FB3087", {
        "Diffuse": Parameter(TEXTURE, "58E49976-497C1059-FBF50696-4A94CA86"),
        "Diffuse2": Parameter(TEXTURE, "968C694F-41E7A9D0-B05477AF-CEC75175"),
        "Normal": Parameter(TEXTURE, "5C3956C4-4C358858-AF034E91-6C9C27DA"),
        "Normal2": Parameter(TEXTURE, "48D402D7-4E60FE46-4A4D569D-1A544867"),
        "Spec": Parameter(TEXTURE, "3900E298-406195EE-947190A7-F5CA9242"), **_VERTEX_PAINT}),
    # The sum of the four, times the vertices' red, green, blue and alpha
    "VertexPaint_4Tex": ParentMaterial("9AD24AA6-454BDF74-16B867B9-7ACB5F10", {
        "Diffuse": Parameter(TEXTURE, "F7031B51-4F96FCED-15BBE5A9-A38214D0"),
        "Diffuse2": Parameter(TEXTURE, "91B61AC3-4A3EF175-2E66869E-9CEBAD08"),
        "Diffuse3": Parameter(TEXTURE, "082438DD-4333E431-EB8AE9AB-4F505974"),
        "Diffuse4": Parameter(TEXTURE, "5E0302EC-4FD1240B-D15CED9F-D80D23FE"),
        "Normal": Parameter(TEXTURE, "02824343-4121F8C2-BA5273AA-6971CCFD"),
        "Normal2": Parameter(TEXTURE, "F0157DF5-4188AD64-B8193281-D8799F34"),
        "Normal3": Parameter(TEXTURE, "12F7829B-4F283F10-BCAD75B3-FA4E32EF"),
        "Normal4": Parameter(TEXTURE, "86147938-4FF5C9B7-79A7F7B2-36982D58"),
        "Spec": Parameter(TEXTURE, "3900E298-406195EE-947190A7-F5CA9242"), **_VERTEX_PAINT}),
    "LevelColorationLitMaterial": ParentMaterial("666A8337-498B0A5F-8D7A0BBA-39A2D709", {
        "Color": Parameter(VECTOR, "5222EDDE-4926B482-8A0D60A2-FC49F05B", (0.5, 0.5, 0.5, 0.0))}),
    "LevelColorationUnlitMaterial": ParentMaterial("B7A32600-4C5C25D9-F0C1199C-89C84A94", {
        "Color": Parameter(VECTOR, "5F85042F-4E921373-782FB1A2-7CF4356E", (1.0, 0.0, 0.0, 0.0))}),
}


# ------------------------------------------------------------------ geometry

# FStaticMeshTriangle: the source geometry, which UDK rebuilds the mesh from
RAW_TRIANGLE = np.dtype([
    ("positions", "<f4", (3, 3)), ("uvs", "<f4", (3, 8, 2)), ("colors", "u1", 12),
    ("material", "<i4"), ("fragment", "<i4"), ("smoothing", "<u4"), ("num_uvs", "<i4"),
    ("tangent_x", "<f4", (3, 3)), ("tangent_y", "<f4", (3, 3)), ("tangent_z", "<f4", (3, 3)),
    ("override_basis", "<i4"), ("explicit_normals", "<i4")])

# A box brush the way UDK's cube builder makes it: corners by the sign of (x, y, z), sides by corner
BOX_CORNERS = np.array([(1, -1, -1), (1, -1, 1), (-1, -1, 1), (-1, -1, -1),
                        (-1, 1, 1), (-1, 1, -1), (1, 1, 1), (1, 1, -1)])
BOX_SIDES = [(0, 1, 2, 3), (3, 2, 4, 5), (5, 4, 6, 7), (7, 6, 1, 0), (2, 1, 6, 4), (0, 3, 5, 7)]
BOX_DIRECTIONS = np.array([(0, -1, 0), (-1, 0, 0), (0, 0, -1), (0, 1, 0), (1, 0, 0), (0, 0, 1)])
BOX_SIDE_AXES = [(0, 1, 2), (1, 3, 2), (3, 4, 2), (4, 0, 2), (5, 3, 1), (2, 3, 4)]     # normal, texture U and V
VOLUME_FLAGS = 3584
BOX_LIGHTMASS = struct.pack("<2if i 5f".replace(" ", ""), 0, 0, 1.0, 0, 2.0, 0.0, 1.0, 1.0, 1.0)
