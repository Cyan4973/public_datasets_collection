"""Minimal pure-stdlib glTF 2.0 attribute reader for the Poly Haven recipe.

Only what the recipe needs: resolve the NORMAL / TEXCOORD_0 (and, for
statistics only, POSITION) accessors of every mesh primitive and slice their
raw little-endian float32 words out of the external .bin buffer, honouring
bufferView.byteOffset, accessor.byteOffset and bufferView.byteStride.

Eligibility (an asset failing any rule is skipped with a reason):
  * every entry of extensionsUsed / extensionsRequired is geometry-neutral
    (KHR_materials_* or KHR_texture_transform, which only affect shading and
    texture sampling); anything else (Draco, KHR_mesh_quantization,
    EXT_meshopt_compression, ...) skips the asset, as does any
    primitive-level extension
  * exactly one buffer, an external relative uri (the pinned .bin), whose
    byteLength equals the .bin size
  * no sparse accessors on any used attribute
  * NORMAL: componentType 5126, type VEC3, not normalized
  * TEXCOORD_0 (when present): componentType 5126, type VEC2, not normalized
  * at least one primitive with NORMAL
Primitives are visited in mesh order then primitive order; an accessor index
already visited (shared by two primitives) is emitted only once.
"""

import json
import math
import struct

FLOAT = 5126
ELEM = {"VEC2": 2, "VEC3": 3}


class Skip(Exception):
    """Asset is not eligible; message is the reason."""


def load_gltf(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _accessor_view(doc, acc_index, want_type, attr):
    accessors = doc.get("accessors", [])
    if not isinstance(acc_index, int) or not 0 <= acc_index < len(accessors):
        raise Skip(f"{attr}: bad accessor index {acc_index}")
    acc = accessors[acc_index]
    if "sparse" in acc:
        raise Skip(f"{attr}: sparse accessor")
    if acc.get("componentType") != FLOAT:
        raise Skip(f"{attr}: componentType {acc.get('componentType')}")
    if acc.get("type") != want_type:
        raise Skip(f"{attr}: type {acc.get('type')}")
    if acc.get("normalized", False):
        raise Skip(f"{attr}: normalized")
    if "bufferView" not in acc:
        raise Skip(f"{attr}: accessor without bufferView")
    views = doc.get("bufferViews", [])
    bv_index = acc["bufferView"]
    if not isinstance(bv_index, int) or not 0 <= bv_index < len(views):
        raise Skip(f"{attr}: bad bufferView {bv_index}")
    bv = views[bv_index]
    if bv.get("buffer", -1) != 0:
        raise Skip(f"{attr}: bufferView not on buffer 0")
    ncomp = ELEM[want_type]
    elem = 4 * ncomp
    count = int(acc.get("count", 0))
    if count <= 0:
        raise Skip(f"{attr}: count {count}")
    stride = int(bv.get("byteStride", 0)) or elem
    if stride < elem or stride % 4:
        raise Skip(f"{attr}: bad byteStride {stride}")
    bv_off = int(bv.get("byteOffset", 0))
    bv_len = int(bv["byteLength"])
    acc_off = int(acc.get("byteOffset", 0))
    if acc_off % 4 or bv_off % 4:
        raise Skip(f"{attr}: misaligned offsets")
    if acc_off + stride * (count - 1) + elem > bv_len:
        raise Skip(f"{attr}: accessor overruns bufferView")
    return {
        "start": bv_off + acc_off,
        "stride": stride,
        "elem": elem,
        "count": count,
        "ncomp": ncomp,
        "bv_end": bv_off + bv_len,
    }


def geometry_neutral_extension(name):
    """Material/texture-sampling extensions that never touch vertex buffers."""
    return name.startswith("KHR_materials_") or name == "KHR_texture_transform"


def plan(doc):
    """Return (bin_uri, buffer_len, normal_views, texcoord_views, position_views, info)."""
    exts = sorted(set(doc.get("extensionsUsed", []) + doc.get("extensionsRequired", [])))
    bad = [e for e in exts if not geometry_neutral_extension(e)]
    if bad:
        raise Skip("extensions: " + ",".join(bad))
    asset = doc.get("asset", {})
    if str(asset.get("version", "")) != "2.0":
        raise Skip(f"asset.version {asset.get('version')}")
    buffers = doc.get("buffers", [])
    if len(buffers) != 1:
        raise Skip(f"{len(buffers)} buffers")
    uri = buffers[0].get("uri", "")
    if not uri or uri.startswith("data:") or "/" in uri or "\\" in uri:
        raise Skip(f"buffer uri {uri[:40]!r}")
    buf_len = int(buffers[0]["byteLength"])
    seen = {"NORMAL": set(), "TEXCOORD_0": set(), "POSITION": set()}
    out = {"NORMAL": [], "TEXCOORD_0": [], "POSITION": []}
    prims = 0
    prims_no_uv = 0
    prims_uv1 = 0
    modes = {}
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            prims += 1
            if prim.get("extensions"):
                raise Skip("primitive extensions: " + ",".join(sorted(prim["extensions"])))
            attrs = prim.get("attributes", {})
            mode = prim.get("mode", 4)
            modes[mode] = modes.get(mode, 0) + 1
            if "TEXCOORD_0" not in attrs:
                prims_no_uv += 1
            if "TEXCOORD_1" in attrs:
                prims_uv1 += 1
            for attr, typ in (("NORMAL", "VEC3"), ("TEXCOORD_0", "VEC2"), ("POSITION", "VEC3")):
                if attr not in attrs:
                    continue
                idx = attrs[attr]
                if idx in seen[attr]:
                    continue
                seen[attr].add(idx)
                view = _accessor_view(doc, idx, typ, attr)
                if view["bv_end"] > buf_len:
                    raise Skip(f"{attr}: bufferView beyond buffer")
                out[attr].append(view)
    if not out["NORMAL"]:
        raise Skip("no NORMAL attribute")
    info = {
        "generator": asset.get("generator", ""),
        "material_extensions": exts,
        "primitives": prims,
        "primitives_without_texcoord0": prims_no_uv,
        "primitives_with_texcoord1": prims_uv1,
        "modes": {str(k): v for k, v in sorted(modes.items(), key=lambda kv: str(kv[0]))},
    }
    return uri, buf_len, out["NORMAL"], out["TEXCOORD_0"], out["POSITION"], info


def gather(blob, views):
    """Concatenate the raw float32 words of the given accessor views."""
    parts = []
    for v in views:
        s, st, el, n = v["start"], v["stride"], v["elem"], v["count"]
        if st == el:
            parts.append(blob[s:s + el * n])
        else:
            parts.append(b"".join(blob[s + i * st:s + i * st + el] for i in range(n)))
    data = b"".join(parts)
    expect = sum(v["elem"] * v["count"] for v in views)
    if len(data) != expect:
        raise Skip("short buffer slice")
    return data


def float_stats(data):
    vals = struct.unpack(f"<{len(data) // 4}f", data)
    finite = all(math.isfinite(x) for x in vals)
    return vals, finite
