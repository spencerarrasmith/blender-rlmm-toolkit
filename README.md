# Blender RLMM Toolkit
A Blender 5.0+ plugin for Rocket League Mapmaking

## Overview
This plugin allows for the creation of fully-featured Rocket League maps entirely within Blender. By extending and repurposing various features within Blender, and implementing a .udk file exporter, UDK can be entirely avoided.

## Installation
From the Releases section, download the latest .zip. In Blender, go to `Edit` > `Preferences` > `Add-ons` > `v` (top right of window) > `Install from Disk...` and select the downloaded .zip. Verify that it has installed and is enabled. No additional Python packages or configuration is required.

### RLMM Toolkit
This step is optional. [RLMM Toolkit](https://github.com/RocketLeagueMapmaking/RLMM-Toolkit) with its [Blender plugin](https://github.com/spencerarrasmith/blender-rlmm-toolkit-plugin) can install and update this add-on, and tells it where Rocket League and the Dummy Assets are. The folders are shown in `Edit` > `Preferences` > `Add-ons` > `RLMM Toolkit`.

## Use
The general workflow is to model the map, assign materials, add gameplay objects such as player spawns, then implement any gameplay logic in the plugin's Kismet editor. Export the map directly as a .udk file to try it out in Rocket League!

I will begin building out better tutorials and more information over the coming weeks. For now, please message me directly for help.

## Roadmap
This is a very young project and will improve and grow over time. Below is a list of missing or in-progress features which are on the development roadmap.

### Prefab Library
I would like to include standard map pieces and various other useful models within the plugin itself.

### Lightmaps
For now, maps can be opened in UDK for the final lightmap bake.

### Dummy Asset Integration
I am still determining the best way to implement references to Dummy Assets.

### Detail Objects
Various actor classes used for level detail are currently missing:

* Fog volumes
* Particle systems
* Decals

### Debugging and Corner Cases
Please let me know any and all issues, corner cases, missing features, etc as you discover them!
