#!/usr/bin/env python3
"""LibreQuake v0.09-beta compiled-map lightmaps (BSP LIGHTING lump) -> raw uint8.

Pure standard library. Sub-commands:

  selftest  build synthetic PACK / BSP29 / BSP2 / BSPX byte strings and check
            that the parsers decode them (and reject corrupt ranges)
  build     read the pinned full.zip, enumerate every compiled map (.bsp) in
            full/id1/pak0.pak, full/id1/pak1.pak and loose full/id1/maps/,
            apply the homogeneity / de-duplication policy, and write one
            verbatim uint8 LIGHTING lump per retained map
  verify    independently re-open the archive, re-derive every retained lump,
            compare byte-for-byte with the samples, re-check the face block
            structure, and reject degenerate output
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "librequake_v009_bsp_baked_lightmap_u8"
SERIES_ID = "bsp_lighting_luxels_u8"
ZIP_BYTES = 115678161
ZIP_SHA256 = "623e463b35811216244f9ba15e0c45abc1765288650b5e3d36a899b35e4bcf3d"
PAK_MEMBERS = ("full/id1/pak0.pak", "full/id1/pak1.pak")
LOOSE_RE = re.compile(r"^full/id1/maps/([A-Za-z0-9_]+)\.bsp$")
PAK_MAP_RE = re.compile(r"^maps/([A-Za-z0-9_]+)\.bsp$")
# Natural-record floor of the repository: a lump with fewer luxels than this
# is "empty or tiny" (brush models, unlit placeholders) and is excluded.
MIN_LIGHTING_BYTES = 1000

BSP29 = 29
HEADER_LUMPS = 15
L_ENTITIES, L_PLANES, L_TEXTURES, L_VERTEXES, L_VISIBILITY, L_NODES, L_TEXINFO, \
    L_FACES, L_LIGHTING, L_CLIPNODES, L_LEAFS, L_MARKSURFACES, L_EDGES, \
    L_SURFEDGES, L_MODELS = range(15)
# BSPX lumps that change the luxel scale, block layout, or style encoding of
# the standard LIGHTING lump; a map carrying any of them is excluded.
BSPX_LAYOUT_CHANGERS = ("LMSHIFT", "DECOUPLED_LM", "LMOFFSET", "LMSTYLE", "LMSTYLE16")


class FormatError(ValueError):
    pass


# --------------------------------------------------------------------------
# PACK
# --------------------------------------------------------------------------
def parse_pack(buf: bytes) -> list[tuple[str, int, int]]:
    """Return [(name, offset, length)] for a Quake PACK file held in memory."""
    if len(buf) < 12 or buf[:4] != b"PACK":
        raise FormatError("not a PACK file (magic)")
    dirofs, dirlen = struct.unpack_from("<ii", buf, 4)
    if dirofs < 12 or dirlen < 0 or dirlen % 64 or dirofs + dirlen > len(buf):
        raise FormatError(f"PACK directory out of range ofs={dirofs} len={dirlen} size={len(buf)}")
    out = []
    names = set()
    for i in range(dirlen // 64):
        p = dirofs + 64 * i
        raw = buf[p:p + 56]
        nul = raw.find(b"\0")
        if nul <= 0:
            raise FormatError(f"PACK entry {i}: empty or unterminated name")
        name = raw[:nul].decode("ascii")
        ofs, ln = struct.unpack_from("<ii", buf, p + 56)
        if ofs < 12 or ln < 0 or ofs + ln > len(buf):
            raise FormatError(f"PACK entry {name}: range out of file ofs={ofs} len={ln}")
        if name in names:
            raise FormatError(f"PACK duplicate entry {name}")
        names.add(name)
        out.append((name, ofs, ln))
    return out


# --------------------------------------------------------------------------
# BSP
# --------------------------------------------------------------------------
def parse_bsp(buf: bytes) -> dict:
    """Parse a Quake BSP29 / BSP2 / 2PSB header, faces, texinfo, geometry, BSPX."""
    if len(buf) < 4 + 8 * HEADER_LUMPS:
        raise FormatError("BSP shorter than header")
    magic = buf[:4]
    if magic == b"BSP2":
        fmt = "BSP2"
    elif magic == b"2PSB":
        fmt = "2PSB"
    elif struct.unpack_from("<i", buf, 0)[0] == BSP29:
        fmt = "BSP29"
    else:
        raise FormatError(f"unknown BSP version/magic {magic!r}")
    lumps = []
    for i in range(HEADER_LUMPS):
        ofs, ln = struct.unpack_from("<ii", buf, 4 + 8 * i)
        if ofs < 0 or ln < 0 or ofs + ln > len(buf):
            raise FormatError(f"lump {i} out of range ofs={ofs} len={ln} size={len(buf)}")
        if ln and ofs < 4 + 8 * HEADER_LUMPS:
            raise FormatError(f"lump {i} overlaps header")
        lumps.append((ofs, ln))

    def lump(i):
        o, n = lumps[i]
        return buf[o:o + n]

    # BSPX: first 4-aligned offset after the highest lump end
    end = max(o + n for o, n in lumps)
    end = (end + 3) & ~3
    bspx = {}
    if end + 8 <= len(buf) and buf[end:end + 4] == b"BSPX":
        (count,) = struct.unpack_from("<i", buf, end + 4)
        if count < 0 or end + 8 + 32 * count > len(buf):
            raise FormatError("BSPX directory out of range")
        for k in range(count):
            p = end + 8 + 32 * k
            raw = buf[p:p + 24]
            name = raw.split(b"\0", 1)[0].decode("ascii")
            o, n = struct.unpack_from("<ii", buf, p + 24)
            if o < 0 or n < 0 or o + n > len(buf):
                raise FormatError(f"BSPX lump {name} out of range")
            bspx[name] = buf[o:o + n]

    if fmt == "BSP29":
        face_fmt, face_sz = "<hhihh4Bi", 20
        edge_fmt, edge_sz = "<HH", 4
    else:
        face_fmt, face_sz = "<iiiii4Bi", 28
        edge_fmt, edge_sz = "<II", 8

    fl = lump(L_FACES)
    if len(fl) % face_sz:
        raise FormatError("faces lump not a multiple of face size")
    faces = []
    for (plane, side, firstedge, numedges, texinfo, s0, s1, s2, s3, lightofs) in struct.iter_unpack(face_fmt, fl):
        faces.append((firstedge, numedges, texinfo, (s0, s1, s2, s3), lightofs))

    tl = lump(L_TEXINFO)
    if len(tl) % 40:
        raise FormatError("texinfo lump not a multiple of 40")
    texinfo = [struct.unpack_from("<8fii", tl, 40 * i) for i in range(len(tl) // 40)]

    vl = lump(L_VERTEXES)
    if len(vl) % 12:
        raise FormatError("vertex lump not a multiple of 12")
    verts = list(struct.iter_unpack("<3f", vl))
    el = lump(L_EDGES)
    if len(el) % edge_sz:
        raise FormatError("edge lump not a multiple of edge size")
    edges = list(struct.iter_unpack(edge_fmt, el))
    sl = lump(L_SURFEDGES)
    if len(sl) % 4:
        raise FormatError("surfedge lump not a multiple of 4")
    surfedges = [x[0] for x in struct.iter_unpack("<i", sl)]

    geometry_sha = hashlib.sha256()
    for i in (L_PLANES, L_VERTEXES, L_EDGES, L_SURFEDGES):
        geometry_sha.update(struct.pack("<I", lumps[i][1]))
        geometry_sha.update(lump(i))

    return {
        "format": fmt,
        "lumps": lumps,
        "lighting": lump(L_LIGHTING),
        "faces": faces,
        "texinfo": texinfo,
        "verts": verts,
        "edges": edges,
        "surfedges": surfedges,
        "bspx": bspx,
        "geometry_sha256": geometry_sha.hexdigest(),
    }


def _to_f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def face_lightmap_size(bsp: dict, face) -> tuple[int, int]:
    """Quake CalcSurfaceExtents: luxel grid (w, h) of a face at the default 16-texel scale."""
    firstedge, numedges, ti, _styles, _ofs = face
    if ti < 0 or ti >= len(bsp["texinfo"]):
        raise FormatError(f"face texinfo index {ti} out of range")
    if numedges < 3 or firstedge < 0 or firstedge + numedges > len(bsp["surfedges"]):
        raise FormatError("face edge range out of range")
    vecs = bsp["texinfo"][ti]
    mins = [math.inf, math.inf]
    maxs = [-math.inf, -math.inf]
    for k in range(numedges):
        se = bsp["surfedges"][firstedge + k]
        e = abs(se)
        if e >= len(bsp["edges"]):
            raise FormatError("surfedge index out of range")
        vi = bsp["edges"][e][0] if se >= 0 else bsp["edges"][e][1]
        if vi >= len(bsp["verts"]):
            raise FormatError("vertex index out of range")
        v = bsp["verts"][vi]
        for j in range(2):
            # QuakeSpasm CalcSurfaceExtents: products/sums in double, result
            # stored in a float32 `val`. Pure double (or pure float32) math
            # mis-sizes ~0.3-3% of faces by one luxel row/column.
            val = _to_f32(v[0] * vecs[4 * j] + v[1] * vecs[4 * j + 1]
                          + v[2] * vecs[4 * j + 2] + vecs[4 * j + 3])
            mins[j] = min(mins[j], val)
            maxs[j] = max(maxs[j], val)
    w = math.ceil(maxs[0] / 16.0) - math.floor(mins[0] / 16.0) + 1
    h = math.ceil(maxs[1] / 16.0) - math.floor(mins[1] / 16.0) + 1
    return w, h


def lit_face_blocks(bsp: dict) -> tuple[list[tuple[int, int, int]], dict]:
    """Return sorted [(lightofs, block_bytes, luxels_per_style)] of lit faces plus a style histogram."""
    n = len(bsp["lighting"])
    lit = []
    style_hist = {}
    for f in bsp["faces"]:
        ofs = f[4]
        if ofs < 0:
            continue
        if ofs >= n:
            raise FormatError(f"face lightofs {ofs} outside LIGHTING lump of {n} bytes")
        nst = 0
        for s in f[3]:
            if s == 255:
                break
            nst += 1
        if nst == 0:
            raise FormatError("lit face with no lightstyle")
        style_hist[nst] = style_hist.get(nst, 0) + 1
        w, h = face_lightmap_size(bsp, f)
        if w < 1 or h < 1 or w > 256 or h > 256:
            raise FormatError(f"implausible luxel extents {w}x{h}")
        lit.append((ofs, w * h * nst, w * h))
    lit.sort()
    return lit, style_hist


def block_layout_report(bsp: dict) -> dict:
    """Describe how the lit faces' style blocks sit in the LIGHTING lump.

    Raises FormatError only when a face lightofs lies outside the lump (or a
    face's geometry/texinfo references are invalid). Everything else is
    reported, not enforced: ericw-tools writes each lit face's style blocks
    (w*h luxels per style, row-major) at a 4-byte aligned lightofs and fills
    the 0-3 byte gap before the next block with zeros. `layout_conforms` is
    True when the blocks tile the lump exactly in that way.
    """
    lt = bsp["lighting"]
    n = len(lt)
    lit, style_hist = lit_face_blocks(bsp)
    pos = 0
    pad = 0
    nonzero_pad = 0
    overflow = 0
    conforms = bool(lit)
    for ofs, ln, _ in lit:
        if ofs != pos:
            conforms = False
        end = ofs + ln
        if end > n:
            overflow += 1
            conforms = False
        nxt = (end + 3) & ~3
        gap = lt[min(end, n):min(nxt, n)]
        nonzero_pad += sum(1 for v in gap if v)
        pad += len(gap)
        pos = max(pos, nxt)
    if n > pos:
        conforms = False
    if nonzero_pad:
        conforms = False
    return {
        "faces": len(bsp["faces"]),
        "lit_faces": len(lit),
        "unlit_faces": len(bsp["faces"]) - len(lit),
        "style_count_histogram": {str(k): v for k, v in sorted(style_hist.items())},
        "lighting_lump_bytes": n,
        "luxel_bytes_in_blocks": sum(x[1] for x in lit),
        "alignment_padding_bytes": pad,
        "nonzero_padding_bytes": nonzero_pad,
        "block_overflow_faces": overflow,
        "layout_conforms": conforms,
        "median_face_luxels": sorted(x[2] for x in lit)[len(lit) // 2] if lit else 0,
    }


# --------------------------------------------------------------------------
# Archive enumeration
# --------------------------------------------------------------------------
def enumerate_maps(zip_path: Path):
    """Yield (map_name, container, bsp_bytes) for every compiled map in full.zip."""
    with zipfile.ZipFile(zip_path) as zf:
        for member in PAK_MEMBERS:
            info = zf.getinfo(member)
            buf = zf.read(info)  # CRC-checked by zipfile
            if len(buf) != info.file_size:
                raise FormatError(f"{member}: size mismatch")
            for name, ofs, ln in parse_pack(buf):
                m = PAK_MAP_RE.match(name)
                if m:
                    yield m.group(1), f"{member.rsplit('/', 1)[1]}:{name}", buf[ofs:ofs + ln]
            del buf
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            m = LOOSE_RE.match(info.filename)
            if m:
                yield m.group(1), info.filename, zf.read(info)


def classify(zip_path: Path) -> tuple[list[dict], list[dict]]:
    """Return (kept, inventory). Deterministic: candidates sorted by map name then container."""
    cands = []
    for name, container, data in enumerate_maps(zip_path):
        bsp = parse_bsp(data)
        rec = {
            "map_name": name,
            "container": container,
            "bsp_bytes": len(data),
            "bsp_sha256": hashlib.sha256(data).hexdigest(),
            "bsp_format": bsp["format"],
            "lighting_bytes": len(bsp["lighting"]),
            "lighting_sha256": hashlib.sha256(bsp["lighting"]).hexdigest(),
            "geometry_sha256": bsp["geometry_sha256"],
            "bspx_lumps": sorted(bsp["bspx"]),
        }
        lmshift = bsp["bspx"].get("LMSHIFT")
        rec["lmshift_values"] = sorted(set(lmshift)) if lmshift is not None else []
        changers = [k for k in BSPX_LAYOUT_CHANGERS if k in bsp["bspx"]]
        if changers == ["LMSHIFT"] and rec["lmshift_values"] == [4]:
            changers = []  # explicit default 16-texel scale is harmless
        rec["bspx_layout_changers"] = changers
        try:
            rec["face_blocks"] = block_layout_report(bsp)
            rec["face_error"] = None
        except FormatError as exc:
            rec["face_error"] = str(exc)
        # keep only the lump bytes; drop parsed geometry to bound memory
        cands.append((rec, bsp["lighting"]))
        del bsp, data
    cands.sort(key=lambda c: (c[0]["map_name"], c[0]["container"]))
    seen_light = {}
    seen_geom = {}
    kept = []
    inventory = []
    for rec, lighting in cands:
        reason = None
        if rec["map_name"].startswith("b_"):
            reason = "brush_model"
        elif rec["lighting_bytes"] < MIN_LIGHTING_BYTES:
            reason = f"lighting_lump_below_{MIN_LIGHTING_BYTES}_bytes"
        else:
            if rec["bspx_layout_changers"]:
                reason = "bspx_layout_changer:" + ",".join(rec["bspx_layout_changers"])
            elif rec["face_error"]:
                reason = "face_reference_outside_lump:" + rec["face_error"]
            elif not rec["face_blocks"]["layout_conforms"]:
                reason = "face_blocks_do_not_tile_lump"
            elif rec["lighting_sha256"] in seen_light:
                reason = "duplicate_lighting_of:" + seen_light[rec["lighting_sha256"]]
            elif rec["geometry_sha256"] in seen_geom:
                reason = "same_geometry_as:" + seen_geom[rec["geometry_sha256"]]
        rec["status"] = "kept" if reason is None else "excluded"
        rec["exclusion_reason"] = reason
        inventory.append(rec)
        if reason is None:
            if rec["map_name"] in {k["map_name"] for k, _ in kept}:
                raise FormatError(f"two distinct kept maps named {rec['map_name']}")
            seen_light[rec["lighting_sha256"]] = rec["map_name"]
            seen_geom[rec["geometry_sha256"]] = rec["map_name"]
            kept.append((rec, lighting))
    return kept, inventory


def check_zip(zip_path: Path) -> None:
    size = zip_path.stat().st_size
    if size != ZIP_BYTES:
        raise SystemExit(f"FATAL: {zip_path} has {size} bytes, expected {ZIP_BYTES}")
    h = hashlib.sha256()
    with zip_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != ZIP_SHA256:
        raise SystemExit("FATAL: full.zip sha256 mismatch")


def u8_stats(b: bytes) -> dict:
    hist = [0] * 256
    for v in b:
        hist[v] += 1
    n = len(b)
    ent = -sum(c / n * math.log2(c / n) for c in hist if c)
    return {
        "min": min(b),
        "max": max(b),
        "distinct": sum(1 for c in hist if c),
        "entropy_bits": round(ent, 4),
        "max_value_fraction": round(max(hist) / n, 6),
        "mean": round(sum(i * c for i, c in enumerate(hist)) / n, 4),
    }


# --------------------------------------------------------------------------
# build / verify
# --------------------------------------------------------------------------
def cmd_build(a) -> None:
    zip_path = Path(a.zip)
    data_root = Path(a.data_root)
    check_zip(zip_path)
    kept, inventory = classify(zip_path)
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    rows = []
    for rec, lighting in kept:
        path = out_dir / f"{rec['map_name']}.u8"
        path.write_bytes(lighting)  # verbatim LIGHTING lump; uint8 so byte order is moot
        st = u8_stats(lighting)
        fb = rec["face_blocks"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": rec["map_name"],
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(lighting),
            "value_count": len(lighting),
            "sha256": rec["lighting_sha256"],
            "luxel_bytes_in_blocks": fb["luxel_bytes_in_blocks"],
            "alignment_padding_bytes": fb["alignment_padding_bytes"],
            "layout_conforms": fb["layout_conforms"],
            "style_count_histogram": fb["style_count_histogram"],
            "median_face_luxels": fb["median_face_luxels"],
            "map_name": rec["map_name"],
            "source_container": rec["container"],
            "bsp_format": rec["bsp_format"],
            "bspx_lumps": rec["bspx_lumps"],
            "faces": fb["faces"],
            "lit_faces": fb["lit_faces"],
            **st,
        })
        print(f"kept {rec['map_name']:<12} {rec['bsp_format']:<5} bytes={len(lighting):>9} "
              f"pad={fb['alignment_padding_bytes']:>6} conforms={fb['layout_conforms']} "
              f"lit_faces={fb['lit_faces']:>6} styles={fb['style_count_histogram']} "
              f"H={st['entropy_bits']} distinct={st['distinct']} src={rec['container']}")
    for rec in inventory:
        if rec["status"] != "kept":
            print(f"excluded {rec['map_name']:<12} lighting={rec['lighting_bytes']:>9} reason={rec['exclusion_reason']} src={rec['container']}")
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    reasons = {}
    for rec in inventory:
        if rec["exclusion_reason"]:
            key = rec["exclusion_reason"].split(":", 1)[0]
            reasons[key] = reasons.get(key, 0) + 1
    stats = {
        "dataset_id": DATASET_ID,
        "zip_sha256": ZIP_SHA256,
        "maps_found": len(inventory),
        "maps_kept": len(rows),
        "exclusions_by_reason": reasons,
        "total_bytes": total,
        "min_lighting_bytes": MIN_LIGHTING_BYTES,
        "median_sample_bytes": sorted(r["sample_size_bytes"] for r in rows)[len(rows) // 2] if rows else 0,
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest(),
        "inventory": inventory,
    }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"maps_found={len(inventory)} maps_kept={len(rows)} total_bytes={total} "
          f"median_bytes={stats['median_sample_bytes']} exclusions={reasons}")
    if len(rows) < 20:
        raise SystemExit(f"FATAL: only {len(rows)} maps kept")


def cmd_verify(a) -> None:
    zip_path = Path(a.zip)
    data_root = Path(a.data_root)
    check_zip(zip_path)
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    if not rows:
        raise SystemExit("FATAL: empty index")
    by_name = {r["map_name"]: r for r in rows}
    if len(by_name) != len(rows):
        raise SystemExit("FATAL: duplicate map names in index")

    # Independent re-derivation: walk the archive again, re-parse every map
    # whose name is indexed, and compare its LIGHTING lump byte-for-byte.
    found = {}
    with zipfile.ZipFile(zip_path) as zf:
        sources = {}
        for r in rows:
            sources.setdefault(r["source_container"].split(":", 1)[0], []).append(r)
        for container, rs in sorted(sources.items()):
            if container.endswith(".pak"):
                buf = zf.read("full/id1/" + container)
                directory = {n: (o, l) for n, o, l in parse_pack(buf)}
                for r in rs:
                    entry = r["source_container"].split(":", 1)[1]
                    o, l = directory[entry]
                    found[r["map_name"]] = buf[o:o + l]
                del buf
            else:
                for r in rs:
                    found[r["map_name"]] = zf.read(container)
    sample_dir = Path(a.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{n}.u8" for n in by_name):
        raise SystemExit("FATAL: sample directory does not match index")
    light_hashes = set()
    geom_hashes = set()
    total = 0
    for name, r in sorted(by_name.items()):
        bsp = parse_bsp(found[name])
        lighting = bsp["lighting"]
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != lighting:
            raise SystemExit(f"FATAL: {name}: sample differs from LIGHTING lump")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            raise SystemExit(f"FATAL: {name}: sha256 mismatch")
        for key, want in (("numeric_kind", "uint"), ("bit_width", 8), ("element_size_bytes", 1),
                          ("endianness", "little"), ("dataset_id", DATASET_ID), ("series_id", SERIES_ID)):
            if r[key] != want:
                raise SystemExit(f"FATAL: {name}: index {key}={r[key]!r}")
        if r["sample_size_bytes"] != len(sample) or r["value_count"] != len(sample):
            raise SystemExit(f"FATAL: {name}: index size fields wrong")
        if len(sample) < MIN_LIGHTING_BYTES or name.startswith("b_"):
            raise SystemExit(f"FATAL: {name}: should have been excluded")
        if any(k in bsp["bspx"] for k in BSPX_LAYOUT_CHANGERS if k != "LMSHIFT"):
            raise SystemExit(f"FATAL: {name}: layout-changing BSPX lump present")
        if "LMSHIFT" in bsp["bspx"] and set(bsp["bspx"]["LMSHIFT"]) != {4}:
            raise SystemExit(f"FATAL: {name}: non-default LMSHIFT")
        # every face lightofs must fall inside the lump (raises otherwise)
        try:
            lit, _ = lit_face_blocks(bsp)
        except FormatError as exc:
            raise SystemExit(f"FATAL: {name}: {exc}")
        if not lit or len(lit) != r["lit_faces"]:
            raise SystemExit(f"FATAL: {name}: lit-face count mismatch")
        if sum(x[1] for x in lit) != r["luxel_bytes_in_blocks"]:
            raise SystemExit(f"FATAL: {name}: luxel block accounting mismatch")
        rep = block_layout_report(bsp)
        if not rep["layout_conforms"] or rep["nonzero_padding_bytes"] or rep["block_overflow_faces"]:
            raise SystemExit(f"FATAL: {name}: face blocks do not tile the lump exactly")
        if (rep["luxel_bytes_in_blocks"] + rep["alignment_padding_bytes"] != len(sample)
                or rep["alignment_padding_bytes"] != r["alignment_padding_bytes"]):
            raise SystemExit(f"FATAL: {name}: block + padding accounting mismatch")
        st = u8_stats(sample)
        if st["distinct"] < 16 or st["max_value_fraction"] > 0.8:
            raise SystemExit(f"FATAL: {name}: degenerate lightmap {st}")
        for k in ("min", "max", "distinct"):
            if r[k] != st[k]:
                raise SystemExit(f"FATAL: {name}: index {k} mismatch")
        h = hashlib.sha256(sample).hexdigest()
        if h in light_hashes:
            raise SystemExit(f"FATAL: {name}: duplicate lightmap")
        if bsp["geometry_sha256"] in geom_hashes:
            raise SystemExit(f"FATAL: {name}: duplicate geometry")
        light_hashes.add(h)
        geom_hashes.add(bsp["geometry_sha256"])
        total += len(sample)
        print(f"ok {name:<12} bytes={len(sample):>9} lit_faces={len(lit):>6} H={st['entropy_bits']}")
    # manifest agreement
    man = Path(a.manifest).read_text()
    m_count = re.search(r"^sample_count\s*=\s*(\d+)", man, re.M)
    m_total = re.search(r"^total_size_bytes\s*=\s*(\d+)", man, re.M)
    if not m_count or int(m_count.group(1)) != len(rows):
        raise SystemExit(f"FATAL: manifest sample_count != {len(rows)}")
    if not m_total or int(m_total.group(1)) != total:
        raise SystemExit(f"FATAL: manifest total_size_bytes != {total}")
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if median < 1000 or total < 100_000:
        raise SystemExit("FATAL: below repository floor")
    print(f"verify_ok samples={len(rows)} total_bytes={total} median_values={median}")


# --------------------------------------------------------------------------
# self-test on synthetic bytes
# --------------------------------------------------------------------------
def _synthetic_bsp(fmt: str, bspx: dict | None = None, ofs2: int = 8) -> tuple[bytes, bytes]:
    """A 32x16 world-unit quad on the XY plane (3x2 luxels) used by three faces:
    face 0 one style at lightofs 0 (6 bytes + 2 zero pad), face 1 two styles at
    lightofs `ofs2` (12 bytes), face 2 unlit (lightofs -1)."""
    verts = [(0, 0, 0), (32, 0, 0), (32, 16, 0), (0, 16, 0)]
    vl = b"".join(struct.pack("<3f", *v) for v in verts)
    if fmt == "BSP29":
        el = struct.pack("<HH", 0, 0) + b"".join(struct.pack("<HH", i, (i + 1) % 4) for i in range(4))
    else:
        el = struct.pack("<II", 0, 0) + b"".join(struct.pack("<II", i, (i + 1) % 4) for i in range(4))
    sl = struct.pack("<4i", 1, 2, 3, 4)
    tl = struct.pack("<8fii", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0)
    lighting = bytes([5, 6, 7, 8, 9, 10, 0, 0,
                      10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120])
    ff = "<hhihh4Bi" if fmt == "BSP29" else "<iiiii4Bi"
    fl = struct.pack(ff, 0, 0, 0, 4, 0, 0, 255, 255, 255, 0)
    fl += struct.pack(ff, 0, 0, 0, 4, 0, 0, 1, 255, 255, ofs2)
    fl += struct.pack(ff, 0, 0, 0, 4, 0, 255, 255, 255, 255, -1)
    pl = struct.pack("<4fi", 0, 0, 1, 0, 2)
    lumps = {L_PLANES: pl, L_VERTEXES: vl, L_TEXINFO: tl, L_FACES: fl,
             L_LIGHTING: lighting, L_EDGES: el, L_SURFEDGES: sl, L_ENTITIES: b"{}\0"}
    head = (b"BSP2" if fmt == "BSP2" else (b"2PSB" if fmt == "2PSB" else struct.pack("<i", 29)))
    body = b""
    dirs = []
    base = 4 + 8 * HEADER_LUMPS
    for i in range(HEADER_LUMPS):
        d = lumps.get(i, b"")
        dirs.append((base + len(body), len(d)))
        body += d
        body += b"\0" * ((-len(body)) % 4)
    out = head + b"".join(struct.pack("<ii", o, n) for o, n in dirs) + body
    if bspx:
        start = len(out)
        hdr = b"BSPX" + struct.pack("<i", len(bspx))
        data_ofs = start + len(hdr) + 32 * len(bspx)
        ents, blob = b"", b""
        for name, payload in bspx.items():
            ents += name.encode().ljust(24, b"\0") + struct.pack("<ii", data_ofs + len(blob), len(payload))
            blob += payload
        out += hdr + ents + blob
    return out, lighting


def cmd_selftest(_a) -> None:
    for fmt in ("BSP29", "BSP2", "2PSB"):
        raw, lighting = _synthetic_bsp(fmt)
        b = parse_bsp(raw)
        assert b["format"] == fmt and b["lighting"] == lighting, fmt
        assert len(b["faces"]) == 3 and b["faces"][1][4] == 8
        assert face_lightmap_size(b, b["faces"][0]) == (3, 2), face_lightmap_size(b, b["faces"][0])
        rep = block_layout_report(b)
        assert rep["lit_faces"] == 2 and rep["unlit_faces"] == 1, rep
        assert rep["luxel_bytes_in_blocks"] == 18 and rep["alignment_padding_bytes"] == 2, rep
        assert rep["layout_conforms"] and rep["block_overflow_faces"] == 0, rep
        assert rep["style_count_histogram"] == {"1": 1, "2": 1}, rep
        assert b["bspx"] == {}
    raw, _ = _synthetic_bsp("BSP29", {"LMSHIFT": bytes([4, 4, 4]), "RGBLIGHTING": b"\1\2\3" * 20})
    b = parse_bsp(raw)
    assert sorted(b["bspx"]) == ["LMSHIFT", "RGBLIGHTING"] and b["bspx"]["LMSHIFT"] == b"\4\4\4"
    # non-conforming layout (gap of 4 instead of aligned) is reported, not fatal
    raw, _ = _synthetic_bsp("BSP29", ofs2=4)
    rep = block_layout_report(parse_bsp(raw))
    assert not rep["layout_conforms"], rep
    # lightofs outside the lump is fatal
    raw, _ = _synthetic_bsp("BSP2", ofs2=20)
    try:
        block_layout_report(parse_bsp(raw))
        raise AssertionError("lightofs range check failed")
    except FormatError:
        pass
    # block overflow (shrink LIGHTING by 1) is reported
    raw, _ = _synthetic_bsp("BSP29")
    raw = bytearray(raw)
    o, n = struct.unpack_from("<ii", raw, 4 + 8 * L_LIGHTING)
    struct.pack_into("<ii", raw, 4 + 8 * L_LIGHTING, o, n - 1)
    assert block_layout_report(parse_bsp(bytes(raw)))["block_overflow_faces"] == 1
    # out-of-range lump rejected
    raw2 = bytearray(raw)
    struct.pack_into("<ii", raw2, 4 + 8 * L_LIGHTING, len(raw2) - 2, 100)
    try:
        parse_bsp(bytes(raw2))
        raise AssertionError("range check failed")
    except FormatError:
        pass
    try:
        parse_bsp(b"IBSP" + b"\0" * 200)
        raise AssertionError("magic check failed")
    except FormatError:
        pass
    # PACK
    files = [("maps/a.bsp", b"x" * 10), ("maps/b_x.bsp", b"yy"), ("gfx/c.lmp", b"zzz")]
    body = b""
    ents = []
    for name, d in files:
        ents.append((name, 12 + len(body), len(d)))
        body += d
    dirofs = 12 + len(body)
    directory = b"".join(n.encode().ljust(56, b"\0") + struct.pack("<ii", o, l) for n, o, l in ents)
    pak = b"PACK" + struct.pack("<ii", dirofs, len(directory)) + body + directory
    got = parse_pack(pak)
    assert got == ents, got
    assert pak[got[0][1]:got[0][1] + got[0][2]] == b"x" * 10
    bad = bytearray(pak)
    struct.pack_into("<i", bad, dirofs + 56 + 4, 10_000)
    try:
        parse_pack(bytes(bad))
        raise AssertionError("PACK range check failed")
    except FormatError:
        pass
    try:
        parse_pack(b"PACK" + struct.pack("<ii", 12, 63) + b"\0" * 63)
        raise AssertionError("PACK dirlen check failed")
    except FormatError:
        pass
    print("selftest_ok parsers=PACK,BSP29,BSP2,2PSB,BSPX")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for c in ("build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--zip", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if c == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    a = ap.parse_args(argv)
    {"selftest": cmd_selftest, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
