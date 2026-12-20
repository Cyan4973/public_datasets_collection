"""GLB header parsing and WEIGHTS_0 span planning (pure stdlib).

Used by download.sh (via plan_spans.py) to decide which byte spans of each
remote .glb to fetch, and by build.py to slice the fetched spans. verify.py
does NOT import this module; it re-derives everything on its own.
"""
import json
import struct

GLB_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
FLOAT = 5126
VEC4_BYTES = 16
MIN_VERTICES = 1000
MAX_VERTICES = 500000
# Extensions that replace or re-encode vertex buffers; a model using any of
# them is excluded whole (its accessors would not point at raw BIN floats).
GEOMETRY_EXTENSIONS = {
    "KHR_draco_mesh_compression",
    "EXT_meshopt_compression",
    "KHR_meshopt_compression",
    "KHR_mesh_quantization",
}


def head_length(buf):
    """Bytes needed for the full GLB header: 12 + JSON chunk + BIN chunk header."""
    if len(buf) < 20:
        raise ValueError("short GLB header")
    magic, version, total = struct.unpack_from("<4sII", buf, 0)
    if magic != GLB_MAGIC or version != 2:
        raise ValueError("not a GLB v2 file")
    jlen, jtype = struct.unpack_from("<II", buf, 12)
    if jtype != CHUNK_JSON or jlen == 0 or jlen % 4:
        raise ValueError("first chunk is not a JSON chunk")
    need = 20 + jlen + 8
    if need > total:
        raise ValueError("JSON chunk overruns the declared GLB length")
    return need


def parse_head(buf):
    """Return (total_length, json_length, bin_length, doc) from a complete header."""
    need = head_length(buf)
    if len(buf) < need:
        raise ValueError("incomplete GLB header")
    total = struct.unpack_from("<I", buf, 8)[0]
    jlen = struct.unpack_from("<I", buf, 12)[0]
    doc = json.loads(buf[20:20 + jlen].decode("utf-8").rstrip(" \x00"))
    blen, btype = struct.unpack_from("<II", buf, 20 + jlen)
    if btype != CHUNK_BIN:
        raise ValueError("second chunk is not a BIN chunk")
    if 20 + jlen + 8 + blen > total:
        raise ValueError("BIN chunk overruns the declared GLB length")
    return total, jlen, blen, doc


def plan(doc, total, jlen, blen):
    """Decide eligibility and the WEIGHTS_0 byte spans of one model.

    Returns (status, spans, vertices). status is "ok" or an exclusion reason.
    spans: list of (accessor_index, absolute_offset, length, count, stride)
    in glTF mesh/primitive order, one entry per distinct accessor.
    """
    if str(doc.get("asset", {}).get("version")) != "2.0":
        return "not_gltf2", [], 0
    used = set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))
    if used & GEOMETRY_EXTENSIONS:
        return "geometry_extension", [], 0
    accessors = doc.get("accessors", [])
    views = doc.get("bufferViews", [])
    order = []
    seen = set()
    for mesh in doc.get("meshes", []):
        for prim in mesh.get("primitives", []):
            attrs = prim.get("attributes", {})
            if "WEIGHTS_0" not in attrs:
                continue
            if prim.get("extensions"):
                return "primitive_extension", [], 0
            if "WEIGHTS_1" in attrs:
                return "more_than_4_influences", [], 0
            a = attrs["WEIGHTS_0"]
            if a not in seen:
                seen.add(a)
                order.append(a)
    if not order:
        return "no_skin_weights", [], 0
    buffers = doc.get("buffers", [])
    if not buffers or "uri" in buffers[0]:
        return "no_glb_bin_buffer", [], 0
    spans = []
    vertices = 0
    base = 20 + jlen + 8
    for a in order:
        acc = accessors[a]
        if acc.get("componentType") != FLOAT or acc.get("type") != "VEC4":
            return "non_float_vec4_weights", [], 0
        if acc.get("normalized", False):
            return "normalized_weights", [], 0
        if "sparse" in acc or "bufferView" not in acc or acc.get("extensions"):
            return "sparse_or_viewless_accessor", [], 0
        view = views[acc["bufferView"]]
        if view.get("buffer", 0) != 0 or view.get("extensions"):
            return "foreign_buffer_view", [], 0
        stride = view.get("byteStride") or VEC4_BYTES
        if stride < VEC4_BYTES or stride % 4:
            return "bad_stride", [], 0
        count = int(acc["count"])
        if count <= 0:
            return "empty_accessor", [], 0
        start = int(view.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
        length = (count - 1) * stride + VEC4_BYTES
        if int(acc.get("byteOffset", 0)) + length > int(view["byteLength"]):
            return "accessor_overruns_view", [], 0
        if start + length > blen:
            return "accessor_overruns_bin", [], 0
        spans.append((a, base + start, length, count, stride))
        vertices += count
    if vertices < MIN_VERTICES:
        return "fewer_than_1000_vertices", [], vertices
    if vertices > MAX_VERTICES:
        return "more_than_500000_vertices", [], vertices
    return "ok", spans, vertices


def read_vec4(span, count, stride):
    """Yield (w0, w1, w2, w3) per vertex from one fetched accessor span."""
    if len(span) != (count - 1) * stride + VEC4_BYTES:
        raise ValueError("span length mismatch")
    unpack = struct.Struct("<4f").unpack_from
    for i in range(count):
        yield unpack(span, i * stride)
