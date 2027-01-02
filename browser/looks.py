# SPDX-License-Identifier: GPL-3.0-or-later
"""What materials look like, as far as Dummy Assets tell: a texture or a color."""
import numpy as np

from ..udk.reader import BadPackage

MAX_DEPTH = 8                           # of instances of instances, and of nodes that lead to others
OPEN_PACKAGES = 8                       # how many others stay in memory

# Parts of names that tell what a texture is for
_COLOR = ("diffuse", "albedo", "basecolor", "base_color", "color", "colour", "main")
_OTHER = ("normal", "mask", "rough", "spec", "noise", "cube", "env", "reflect", "distort", "height", "detail", "ao")
_ENDINGS = ("_n", "_m", "_s", "_r", "_rgb", "_nrm", "_msk")


def _rank(name):
    """Lower is more likely to be what one sees. 3 and up isn't."""
    name = name.lower()
    if any(part in name for part in _OTHER) or name.endswith(_ENDINGS):
        return 3
    return 0 if any(part in name for part in _COLOR) or name.endswith(("_d", "_c")) else 1


class Looks:
    def __init__(self, contents, size):
        """`size`: the longest side that a texture should have."""
        self._contents, self._size = contents, size
        self._packages, self._pictures, self._found = {}, {}, {}

    def picture(self, package, reference):
        """A texture's pixels, or None."""
        key = package.reference_text(reference)
        if key not in self._pictures:
            try:
                self._pictures[key] = package.texture(reference, self._size)
            except (BadPackage, ValueError):
                self._pictures[key] = None
        return self._pictures[key]

    def forget(self):
        """Free the memory. Materials of the same package often share textures, others rarely do."""
        self._pictures.clear()
        self._found.clear()

    def material(self, package, reference):
        """Its pixels, or a color of three numbers from 0 to 1 in sRGB, or None."""
        key = package.reference_text(reference)
        if key not in self._found:
            self._found[key] = self._material(package, reference)
        return self._found[key]

    def _material(self, package, reference, depth=0):
        package, reference = self._resolve(package, reference)
        if not package or depth > MAX_DEPTH:
            return None
        try:
            properties, _ = package.properties(reference)
            if package.entry(reference).kind in {"Material", "DecalMaterial"}:
                return self._of_nodes(package, properties)
            return self._of_instance(package, properties, depth)
        except (BadPackage, ValueError):
            return None

    def _resolve(self, package, reference):
        """Where an object is: in this package, or in another file. (None, 0) if it isn't there."""
        if reference >= 0:
            return (package, reference) if reference else (None, 0)
        path = package.path(reference)
        title = path.partition(".")[0]
        if title.lower() not in self._packages:
            file = self._contents.find_package(title)
            if len(self._packages) >= OPEN_PACKAGES:
                del self._packages[next(iter(self._packages))]
            other = file and self._contents.open(file)
            self._packages[title.lower()] = other and (other, {
                other.path(i + 1).lower(): i + 1 for i in range(len(other.exports))})
        found = self._packages[title.lower()]
        number = found[1].get(path.lower(), 0) if found else 0
        return (found[0], number) if number else (None, 0)

    def _of_instance(self, package, properties, depth):
        choices = []
        for value in package.structs(properties.get("TextureParameterValues")):
            if texture := value.get("ParameterValue", 0):
                name = value.get("ParameterName", "")
                choices.append((min(3, max(_rank(name), _rank(package.entry(texture).name))), texture))
        if picture := self._best(package, choices, 1):
            return picture[0]
        for value in package.structs(properties.get("VectorParameterValues")):
            if _rank(value.get("ParameterName", "")) == 0 and "ParameterValue" in value:
                return _to_srgb(value["ParameterValue"])
        found = self._material(package, properties.get("Parent", 0), depth + 1)
        if found is None and (picture := self._best(package, choices, 3)):
            return picture[0]
        return found

    def _of_nodes(self, package, properties):
        unlit = properties.get("LightingModel") == "MLM_Unlit"
        for name in ("EmissiveColor", "DiffuseColor") if unlit else ("DiffuseColor", "EmissiveColor"):
            node = properties.get(name, {}).get("Expression", 0)
            if node > 0:
                found = self._of_node(package, node)
                if found is not None:
                    return found
        nodes, choices = properties.get("Expressions"), []
        for node in nodes.array("<i4", nodes.unpack("i")).tolist() if nodes else ():
            if node > 0 and package.entry(node).kind.startswith("MaterialExpressionTexture"):
                if texture := package.properties(node)[0].get("Texture", 0):
                    choices.append((_rank(package.entry(texture).name), texture))
        picture = self._best(package, choices, 3)
        return picture and picture[0]

    def _of_node(self, package, node, depth=0):
        values, _ = package.properties(node)
        if texture := values.get("Texture", 0):
            picture = self._best(package, [(0, texture)], 3)
            return picture and picture[0]
        kind = package.entry(node).kind
        if "VectorParameter" in kind and "DefaultValue" in values:
            return _to_srgb(values["DefaultValue"])
        if kind == "MaterialExpressionConstant3Vector":
            return _to_srgb([values.get(name, 0.0) for name in "RGB"])
        if depth < MAX_DEPTH:                                   # what goes into it, the first that is something
            for value in values.values():
                if isinstance(value, dict) and isinstance(value.get("Expression"), int) and value["Expression"] > 0:
                    found = self._of_node(package, value["Expression"], depth + 1)
                    if found is not None:
                        return found
        return None

    def _best(self, package, choices, worst):
        """[the pixels of the most likely texture], or None."""
        for rank, texture in sorted(choices, key=lambda choice: choice[0]):
            if rank > worst:
                break
            owner, number = self._resolve(package, texture)
            picture = self.picture(owner, number) if owner and owner.entry(number).kind == "Texture2D" else None
            if picture is not None:
                return [picture]
        return None


def _to_srgb(color):
    return tuple(float(value) for value in np.clip(np.nan_to_num(color[:3]), 0.0, 1.0) ** (1 / 2.2))


def average(look):
    """The color of a material in linear light, as Blender has it."""
    if look is None:
        return 1.0, 1.0, 1.0
    color = look[:, :, :3].mean(axis=(0, 1)) / 255 if isinstance(look, np.ndarray) else np.array(look)
    return tuple(float(value) for value in color ** 2.2)
