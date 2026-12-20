"""Pure-stdlib parser for SuperTuxKart .spm meshes (SP mesh format, version 1).

Mirrors stk-code src/graphics/sp_mesh_loader.cpp (commit
d9801c670f13b46e3d522c476ba5550123b03eff), SPMeshLoader::createMesh and
decompressSPM:

  "SP" | u8 (version<<3 | type) | u8 flags | f32[6] bbox
  u16 material_count, per material: u8 len, tex1, u8 len, tex2
  u16 object_count, per object: u16 buffer_count, per buffer:
      u32 vertex_count (<= 65535), u32 index_count, u16 material_id
      per vertex: f32[3] position
                  [u32 packed normal]                       if flags & 1
                  [u8 colour id, + u8 r,g,b unless id==128] if flags & 2
                  if material has tex1:
                      f16 u, f16 v                          (m_all_uvs[0..1])
                      [f16 u2, f16 v2]                      if material has tex2
                      [u32 packed tangent]                  if flags & 4
                  [i16[4] joints, f16[4] weights]           skinned (SPMA) only
      indices: u16 if vertex_count > 255 else u8, index_count of them
  type: 0 = SPMS (unsupported), 1 = SPMA (skinned, armature data follows),
        anything else = SPMN (static).  Only SPMN is accepted here, and the
        parser requires that it consumes the file exactly.
"""
import struct


class SpmError(ValueError):
    pass


def parse_static(data, want_v=False):
    """Parse an SPMN mesh. Returns dict with the U (and optionally V) half-float
    bit patterns as Python lists of ints, in file order (buffer by buffer,
    vertex by vertex), plus structural statistics."""
    n = len(data)
    if n < 30 or data[:2] != b"SP":
        raise SpmError("not an SPM file")
    vbyte = data[2]
    version = vbyte >> 3
    if version != 1:
        raise SpmError("unsupported SPM version %d" % version)
    kind = vbyte & ~0x08 & 0xFF
    if kind == 0:
        raise SpmError("SPMS (space partitioned) not supported")
    if kind == 1:
        raise SpmError("SPMA (skinned/animated) excluded")
    flags = data[3]
    read_normal = bool(flags & 1)
    read_vcolor = bool(flags >> 1 & 1)
    read_tangent = bool(flags >> 2 & 1)
    p = 4 + 24
    (nmat,) = struct.unpack_from("<H", data, p)
    p += 2
    mats = []
    for _ in range(nmat):
        names = []
        for _k in range(2):
            ln = data[p]
            p += 1
            names.append(data[p:p + ln])
            p += ln
        mats.append((len(names[0]) > 0, len(names[1]) > 0))
    if p > n:
        raise SpmError("truncated material table")
    (nobj,) = struct.unpack_from("<H", data, p)
    p += 2
    u_out = []
    v_out = [] if want_v else None
    total_v = uv_v = buffers = uv_buffers = 0
    for _ in range(nobj):
        (nbuf,) = struct.unpack_from("<H", data, p)
        p += 2
        for _b in range(nbuf):
            vc, ic, mid = struct.unpack_from("<IIH", data, p)
            p += 10
            if vc > 65535:
                raise SpmError("vertex count %d > 65535" % vc)
            if vc == 0 or ic == 0:
                raise SpmError("empty buffer")
            if mid >= len(mats):
                raise SpmError("material id %d out of range %d" % (mid, len(mats)))
            uv1, uv2 = mats[mid]
            buffers += 1
            total_v += vc
            if uv1:
                uv_buffers += 1
                uv_v += vc
            for _v in range(vc):
                p += 12
                if read_normal:
                    p += 4
                if read_vcolor:
                    ci = data[p]
                    p += 1 if ci == 128 else 4
                if uv1:
                    u, v = struct.unpack_from("<HH", data, p)
                    u_out.append(u)
                    if want_v:
                        v_out.append(v)
                    p += 4
                    if uv2:
                        p += 4
                    if read_tangent:
                        p += 4
                if p > n:
                    raise SpmError("truncated vertex data")
            p += ic * (2 if vc > 255 else 1)
            if p > n:
                raise SpmError("truncated index data")
    if p != n:
        raise SpmError("parser consumed %d of %d bytes" % (p, n))
    return {
        "flags": flags,
        "materials": len(mats),
        "objects": nobj,
        "buffers": buffers,
        "uv_buffers": uv_buffers,
        "vertices": total_v,
        "uv_vertices": uv_v,
        "u": u_out,
        "v": v_out,
    }


def half_to_float(h):
    """Independent bit-level IEEE binary16 decode (no struct 'e')."""
    s = -1.0 if h & 0x8000 else 1.0
    e = (h >> 10) & 0x1F
    m = h & 0x3FF
    if e == 0:
        return s * m * 2.0 ** -24
    if e == 31:
        return float("nan") if m else s * float("inf")
    return s * (1.0 + m / 1024.0) * 2.0 ** (e - 15)


def build_synthetic(objects, materials, flags, kind=2):
    """Write an SPM file. materials: list of (tex1, tex2) byte strings.
    objects: list of buffers lists; buffer = (mat_id, vertices, indices) where
    vertex = dict(u=, v=, color=None|(r,g,b))."""
    out = bytearray(b"SP")
    out.append((1 << 3) | kind)
    out.append(flags)
    out += struct.pack("<6f", 0, 0, 0, 1, 1, 1)
    out += struct.pack("<H", len(materials))
    for t1, t2 in materials:
        out.append(len(t1)); out += t1
        out.append(len(t2)); out += t2
    out += struct.pack("<H", len(objects))
    for bufs in objects:
        out += struct.pack("<H", len(bufs))
        for mid, verts, idx in bufs:
            out += struct.pack("<IIH", len(verts), len(idx), mid)
            t1, t2 = materials[mid]
            for k, vx in enumerate(verts):
                out += struct.pack("<3f", k, -k, 0.5 * k)
                if flags & 1:
                    out += struct.pack("<I", 0x12345678)
                if flags & 2:
                    if vx.get("color") is None:
                        out.append(128)
                    else:
                        out.append(7); out += bytes(vx["color"])
                if t1:
                    out += struct.pack("<HH", vx["u"], vx["v"])
                    if t2:
                        out += struct.pack("<HH", 0x1111, 0x2222)
                    if flags & 4:
                        out += struct.pack("<I", 0x9ABCDEF0)
            fmt = "<%dH" % len(idx) if len(verts) > 255 else "<%dB" % len(idx)
            out += struct.pack(fmt, *idx)
    return bytes(out)


def selftest():
    import random
    rng = random.Random(7)
    for flags in range(8):
        mats = [(b"a.png", b""), (b"", b""), (b"b.png", b"lm.png")]
        objs, exp_u, exp_v = [], [], []
        for _o in range(2):
            bufs = []
            for mid in (0, 1, 2):
                nv = rng.choice([3, 255, 256, 300])
                verts = []
                for _k in range(nv):
                    vx = {"u": rng.randrange(65536), "v": rng.randrange(65536),
                          "color": None if rng.random() < 0.5 else (1, 2, 3)}
                    verts.append(vx)
                    if mats[mid][0]:
                        exp_u.append(vx["u"]); exp_v.append(vx["v"])
                idx = [rng.randrange(nv) for _ in range(rng.choice([3, 6, 9]))]
                bufs.append((mid, verts, idx))
            objs.append(bufs)
        blob = build_synthetic(objs, mats, flags)
        r = parse_static(blob, want_v=True)
        assert r["u"] == exp_u and r["v"] == exp_v, flags
        for bad in (blob + b"\0", blob[:-1]):
            try:
                parse_static(bad)
            except SpmError:
                pass
            else:
                raise AssertionError("length check failed")
    try:
        parse_static(build_synthetic([], [], 0, kind=1))
    except SpmError:
        pass
    else:
        raise AssertionError("SPMA accepted")
    assert half_to_float(0x3C00) == 1.0 and half_to_float(0xC000) == -2.0
    assert half_to_float(0x0001) == 2.0 ** -24 and half_to_float(0x7BFF) == 65504.0
    for h in range(0, 65536, 37):
        if (h >> 10) & 0x1F != 31:
            assert half_to_float(h) == struct.unpack("<e", struct.pack("<H", h))[0], h
    return True


if __name__ == "__main__":
    selftest()
    print("spm selftest ok")
