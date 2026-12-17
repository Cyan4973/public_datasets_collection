#!/usr/bin/env python3
"""Freedoom v0.13.0 freedoom2.wad -> native uint8 palette-index texture samples.

Subcommands:
  selftest   decode synthetic Doom picture lumps (multiple posts per column,
             transparent gaps, shared column offsets, DeePsea tall posts)
  build      extract freedoom2.wad from the pinned release zip and emit
             one sample per wall patch (P_START..P_END) and flat
             (F_START..F_END) lump, plus samples.jsonl and build_stats.json

Pure standard library. All paths derive from --repo-root/--data-dir.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import zipfile

DATASET_ID = "freedoom_v0130_wad_palette_index_textures_u8"
ZIP_NAME = "freedoom-0.13.0.zip"
ZIP_SIZE = 24143781
ZIP_SHA256 = "3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59"
WAD_MEMBER = "freedoom-0.13.0/freedoom2.wad"
WAD_SIZE = 28787748
WAD_CRC32 = 0x68A76EB5
WAD_SHA256 = "a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b"

SERIES_PATCH = "patch_post_pixels_u8"
SERIES_FLAT = "flat_pixels_u8"

FLAT_SIZE = 4096

# Vanilla Doom animdefs (p_spec.c). (start, end) in WAD order; only the start
# frame of each cycle is kept.
FLAT_ANIMS = [("NUKAGE1", "NUKAGE3"), ("FWATER1", "FWATER4"),
              ("SWATER1", "SWATER4"), ("LAVA1", "LAVA4"), ("BLOOD1", "BLOOD3"),
              ("RROCK05", "RROCK08"), ("SLIME01", "SLIME04"),
              ("SLIME05", "SLIME08"), ("SLIME09", "SLIME12")]
TEXTURE_ANIMS = [("BLODGR1", "BLODGR4"), ("SLADRIP1", "SLADRIP3"),
                 ("BLODRIP1", "BLODRIP4"), ("FIREWALA", "FIREWALL"),
                 ("GSTFONT1", "GSTFONT3"), ("FIRELAV3", "FIRELAVA"),
                 ("FIREMAG1", "FIREMAG3"), ("FIREBLU1", "FIREBLU2"),
                 ("ROCKRED1", "ROCKRED3"), ("BFALL1", "BFALL4"),
                 ("SFALL1", "SFALL4"), ("WFALL1", "WFALL4"),
                 ("DBRAIN1", "DBRAIN4")]

# Near-duplicate policy (same width x height canvases). A later lump (WAD
# order) is dropped when, against an already kept lump, the recolour-aware
# purity in both directions reaches PURITY_MIN (identical canvases score 1.0;
# a pure palette remap of the same drawing also scores 1.0). The edge-map phi
# prefilter is bypassed whenever the plain (recolour-unaware) pixel equality,
# which is a lower bound of purity, already reaches PURITY_MIN, so no kept
# pair can share PURITY_MIN of its pixels. Flats are additionally compared
# with every kept 64x64 patch (row-major canvas): Freedoom ships some wall
# patches a second time as flats, and the flat copy is dropped.
PHI_PREFILTER = 0.35
PURITY_MIN = 0.75
PAIR_LOG_MIN = 0.65

# PLAYPAL ramp structure (palette 0 of Freedoom's PLAYPAL, identical layout to
# Doom's): index ranges that form monotone light->dark shade ramps.
PLAYPAL_RAMPS = [
    ("pink_red", 16, 47), ("tan_brown", 48, 79), ("grey", 80, 111),
    ("green", 112, 127), ("brown", 128, 143), ("dark_brown", 144, 151),
    ("olive", 152, 159), ("yellow_to_brown", 160, 167),
    ("red", 168, 191), ("blue", 192, 207), ("orange", 208, 223),
    ("yellow", 224, 231), ("dark_orange", 232, 235), ("umber", 236, 239),
    ("dark_blue", 240, 247),
]

PATCH_MARKERS = {"P_START": True, "PP_START": True, "P_END": False, "PP_END": False}
FLAT_MARKERS = {"F_START": True, "FF_START": True, "F_END": False, "FF_END": False}
SUB_MARKERS = {f"{k}{n}_{e}" for k in "PF" for n in "123" for e in ("START", "END")}


class DecodeError(Exception):
    pass


def lump_name(raw):
    return raw.split(b"\0", 1)[0].decode("ascii").upper()


def parse_wad(data):
    if len(data) < 12:
        raise DecodeError("short WAD")
    magic, numlumps, diroff = struct.unpack_from("<4sii", data, 0)
    if magic != b"IWAD":
        raise DecodeError(f"bad magic {magic!r}")
    if numlumps <= 0 or diroff < 12 or diroff + 16 * numlumps > len(data):
        raise DecodeError("bad directory")
    lumps = []
    for i in range(numlumps):
        pos, size, raw = struct.unpack_from("<ii8s", data, diroff + 16 * i)
        if size < 0 or pos < 0 or (size and pos + size > len(data)):
            raise DecodeError(f"lump {i} out of range")
        lumps.append((i, lump_name(raw), pos, size))
    return lumps


def decode_patch_posts(data):
    """Return (width, height, left, top, opaque_bytes, canvas_vals, canvas_mask, tall_posts).

    opaque_bytes: post pixels in native order (column 0..w-1, posts in lump
    order). Posts must be strictly increasing and non-overlapping in each
    column so this order equals column-major order of the opaque pixels.
    """
    if len(data) < 8:
        raise DecodeError("short patch header")
    w, h, left, top = struct.unpack_from("<HHhh", data, 0)
    if not (1 <= w <= 4096 and 1 <= h <= 4096):
        raise DecodeError(f"bad patch size {w}x{h}")
    table_end = 8 + 4 * w
    if len(data) < table_end:
        raise DecodeError("column table beyond lump")
    offs = struct.unpack_from(f"<{w}I", data, 8)
    out = bytearray()
    vals = bytearray(w * h)
    mask = bytearray(w * h)
    tall = 0
    n = len(data)
    for x, off in enumerate(offs):
        if off < table_end or off >= n:
            raise DecodeError(f"column {x} offset {off} outside lump")
        p = off
        prev_top = -1
        covered = 0
        while True:
            if p >= n:
                raise DecodeError(f"column {x} runs past lump end")
            raw_top = data[p]
            if raw_top == 0xFF:
                break
            if p + 4 > n:
                raise DecodeError(f"column {x} post header past lump end")
            length = data[p + 1]
            if raw_top <= prev_top:
                abs_top = prev_top + raw_top  # DeePsea tall-patch convention
                tall += 1
            else:
                abs_top = raw_top
            if p + 4 + length > n:
                raise DecodeError(f"column {x} post data past lump end")
            if abs_top < covered:
                raise DecodeError(f"column {x} overlapping/unsorted post")
            if abs_top + length > h:
                raise DecodeError(f"column {x} post beyond height")
            run = data[p + 3:p + 3 + length]
            out += run
            for k in range(length):
                idx = (abs_top + k) * w + x
                vals[idx] = run[k]
                mask[idx] = 1
            covered = abs_top + length
            prev_top = abs_top
            p += 4 + length
    return w, h, left, top, bytes(out), bytes(vals), bytes(mask), tall


def parse_pnames(data):
    (n,) = struct.unpack_from("<i", data, 0)
    if n < 0 or 4 + 8 * n > len(data):
        raise DecodeError("bad PNAMES")
    return [lump_name(data[4 + 8 * i:12 + 8 * i]) for i in range(n)]


def parse_texture1(data, pnames):
    (n,) = struct.unpack_from("<i", data, 0)
    offs = struct.unpack_from(f"<{n}i", data, 4)
    textures = []
    for off in offs:
        name = lump_name(data[off:off + 8])
        _masked, tw, th, _coldir, pc = struct.unpack_from("<iHHih", data, off + 8)
        patches = []
        for k in range(pc):
            _ox, _oy, pidx, _sd, _cm = struct.unpack_from("<hhhhh", data, off + 22 + 10 * k)
            if not 0 <= pidx < len(pnames):
                raise DecodeError(f"texture {name} bad patch index {pidx}")
            patches.append(pnames[pidx])
        textures.append((name, tw, th, patches))
    return textures


def secondary_textures(textures):
    order = {t[0]: i for i, t in enumerate(textures)}
    sec = {}
    notes = []
    for start, end in TEXTURE_ANIMS:
        if start not in order or end not in order:
            notes.append(f"anim {start}..{end}: missing in TEXTURE1")
            continue
        a, b = order[start], order[end]
        if a >= b:
            notes.append(f"anim {start}..{end}: reversed order")
            continue
        for t in textures[a + 1:b + 1]:
            sec[t[0]] = f"texture_animation_frame:{start}..{end}"
    for t in textures:
        if t[0].startswith("SW2") and ("SW1" + t[0][3:]) in order:
            sec.setdefault(t[0], "switch_on_state:" + "SW1" + t[0][3:])
    return sec, notes


def secondary_flats(flat_order):
    pos = {n: i for i, n in enumerate(flat_order)}
    sec = {}
    notes = []
    for start, end in FLAT_ANIMS:
        if start not in pos or end not in pos:
            notes.append(f"anim {start}..{end}: not both present in F range")
            continue
        a, b = pos[start], pos[end]
        if a >= b:
            notes.append(f"anim {start}..{end}: reversed order")
            continue
        for nme in flat_order[a + 1:b + 1]:
            sec[nme] = f"flat_animation_frame:{start}..{end}"
    return sec, notes


_BITS = bytes([0x30] + [0x31] * 255)  # translate: 0 -> '0', nonzero -> '1'


def edge_bits(vals, mask, w):
    """Bitmask (int) of horizontal + vertical changes in the canvas.

    Transparent pixels are folded into the value plane as 0 with their mask so
    that opaque/transparent boundaries count as edges.
    """
    comb = bytes(v if m else 0 for v, m in zip(vals, mask)) if 0 in mask else vals
    a = int.from_bytes(comb, "big")
    b = int.from_bytes(comb[1:] + b"\0", "big")
    c = int.from_bytes(comb[w:] + b"\0" * w, "big")
    n = len(comb)
    h_bits = int((a ^ b).to_bytes(n, "big").translate(_BITS), 2)
    v_bits = int((a ^ c).to_bytes(n, "big").translate(_BITS), 2)
    mk = int.from_bytes(mask, "big")
    mk2 = int((mk ^ int.from_bytes(mask[1:] + b"\0", "big")).to_bytes(n, "big").translate(_BITS), 2)
    return (h_bits | mk2) << n | v_bits, 2 * n


def phi(a, b, n):
    pa, pb, pab = a.bit_count(), b.bit_count(), (a & b).bit_count()
    den = pa * pb * (n - pa) * (n - pb)
    if den == 0:
        return 1.0 if a == b else 0.0
    return (n * pab - pa * pb) / (den ** 0.5)


def plain_equality(av, am, bv, bm):
    """Fraction of union-opaque positions with equal mask and equal value."""
    n = len(av)
    va = bytes(v if m else 0 for v, m in zip(av, am)) if 0 in am else av
    vb = bytes(v if m else 0 for v, m in zip(bv, bm)) if 0 in bm else bv
    d = (int.from_bytes(va, "big") ^ int.from_bytes(vb, "big")) | \
        (int.from_bytes(am, "big") ^ int.from_bytes(bm, "big"))
    same = d.to_bytes(n, "big").count(0)
    both_t = (int.from_bytes(am, "big") | int.from_bytes(bm, "big")).to_bytes(n, "big").count(0)
    u = n - both_t
    return 1.0 if u == 0 else (same - both_t) / u


def purity(av, am, bv, bm):
    """Recolour-aware similarity: min over directions of sum_a max_b count / n."""
    ab = {}
    ba = {}
    n = 0
    for x, mx, y, my in zip(av, am, bv, bm):
        if not mx and not my:
            continue
        sx = x if mx else 256
        sy = y if my else 256
        n += 1
        d = ab.setdefault(sx, {})
        d[sy] = d.get(sy, 0) + 1
        e = ba.setdefault(sy, {})
        e[sx] = e.get(sx, 0) + 1
    if n == 0:
        return 1.0, 1.0, 0
    p1 = sum(max(d.values()) for d in ab.values()) / n
    p2 = sum(max(d.values()) for d in ba.values()) / n
    eq = sum(d.get(k, 0) for k, d in ab.items()) / n
    return min(p1, p2), eq, n


def load_inventory(path):
    rows = {}
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            key = (r["kind"], r["lump"])
            if key in rows:
                raise SystemExit(f"duplicate inventory row {key}")
            rows[key] = r
    return rows


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def read_wad_from_zip(zpath):
    if os.path.getsize(zpath) != ZIP_SIZE:
        raise SystemExit("zip size mismatch")
    if ZIP_SHA256:
        h = hashlib.sha256()
        with open(zpath, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != ZIP_SHA256:
            raise SystemExit("zip sha256 mismatch")
    with zipfile.ZipFile(zpath) as z:
        info = z.getinfo(WAD_MEMBER)
        if info.file_size != WAD_SIZE or info.CRC != WAD_CRC32:
            raise SystemExit("freedoom2.wad member size/CRC mismatch")
        data = z.read(WAD_MEMBER)  # zipfile verifies CRC-32 on read
    if len(data) != WAD_SIZE or data[:4] != b"IWAD":
        raise SystemExit("freedoom2.wad payload invalid")
    if WAD_SHA256 and sha256(data) != WAD_SHA256:
        raise SystemExit("freedoom2.wad sha256 mismatch")
    return data


def colormap_ramp_stats(colormap, playpal):
    """Ordinal evidence from the WAD's own PLAYPAL and COLORMAP.

    Reports (a) whether each PLAYPAL ramp is strictly decreasing in luma
    (0.299R+0.587G+0.114B), (b) per light level, the fraction of ramp indices
    that COLORMAP maps into the same ramp, and the fraction of all 256
    indices mapped to a colour no brighter than the source.
    """
    pal = playpal[:768]
    luma = [0.299 * pal[3 * i] + 0.587 * pal[3 * i + 1] + 0.114 * pal[3 * i + 2] for i in range(256)]
    ramp_of = {}
    ramps = {}
    for name, a, b in PLAYPAL_RAMPS:
        lv = [luma[i] for i in range(a, b + 1)]
        ramps[name] = {"indices": [a, b], "luma_first_last": [round(lv[0]), round(lv[-1])],
                       "strictly_darkening": all(lv[k] > lv[k + 1] for k in range(len(lv) - 1))}
        for i in range(a, b + 1):
            ramp_of[i] = name
    per_level = {}
    same_all = tot_all = 0
    for level in range(1, 32):
        row = colormap[256 * level:256 * (level + 1)]
        same = sum(1 for i in ramp_of if ramp_of.get(row[i]) == ramp_of[i])
        darker = sum(1 for i in range(256) if luma[row[i]] <= luma[i] + 1e-9)
        same_all += same
        tot_all += len(ramp_of)
        per_level[str(level)] = {"same_ramp_fraction": round(same / len(ramp_of), 4),
                                 "no_brighter_fraction": round(darker / 256, 4),
                                 "distinct_targets": len(set(row))}
    return {"ramp_indices": len(ramp_of), "ramps": ramps,
            "all_ramps_strictly_darkening": all(r["strictly_darkening"] for r in ramps.values()),
            "same_ramp_fraction_levels_1_31": round(same_all / tot_all, 4),
            "per_light_level": per_level}


def build(args):
    root = os.path.join(args.repo_root, args.data_dir)
    recipe = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    inv = load_inventory(os.path.join(recipe, "scripts", "lump_inventory_v0.13.0.tsv"))
    zpath = os.path.join(root, "downloads", DATASET_ID, ZIP_NAME)
    data = read_wad_from_zip(zpath)
    ext_dir = os.path.join(root, "extracted", DATASET_ID)
    os.makedirs(ext_dir, exist_ok=True)
    wad_path = os.path.join(ext_dir, "freedoom2.wad")
    with open(wad_path + ".part", "wb") as f:
        f.write(data)
    os.replace(wad_path + ".part", wad_path)

    lumps = parse_wad(data)
    byname = {}
    for i, nme, pos, size in lumps:
        byname.setdefault(nme, (i, pos, size))
    def lump_bytes(nme):
        _, pos, size = byname[nme]
        return data[pos:pos + size]
    playpal = lump_bytes("PLAYPAL")
    colormap = lump_bytes("COLORMAP")
    if len(playpal) != 14 * 768 or len(colormap) < 34 * 256:
        raise SystemExit("unexpected PLAYPAL/COLORMAP size")
    pnames = parse_pnames(lump_bytes("PNAMES"))
    textures = parse_texture1(lump_bytes("TEXTURE1"), pnames)
    tex_sec, tex_notes = secondary_textures(textures)
    users = {}
    for tname, _tw, _th, pl in textures:
        for p in pl:
            users.setdefault(p, set()).add(tname)

    # Region walk.
    region = None
    patches, flats = [], []
    stats = {"skips": {}, "warnings": [], "markers": [], "outside_ranges_graphic_lumps": 0}
    def skip(kind, reason, nme):
        stats["skips"].setdefault(f"{kind}:{reason}", []).append(nme)
    for i, nme, pos, size in lumps:
        if nme in PATCH_MARKERS or nme in FLAT_MARKERS:
            stats["markers"].append(nme)
            start = PATCH_MARKERS.get(nme, FLAT_MARKERS.get(nme))
            kind = "patch" if nme in PATCH_MARKERS else "flat"
            if start:
                if region is not None:
                    raise SystemExit(f"nested marker {nme}")
                region = kind
            else:
                if region != kind:
                    raise SystemExit(f"unbalanced marker {nme}")
                region = None
            continue
        if region is None:
            continue
        if nme in SUB_MARKERS or size == 0:
            skip(region, "zero_size_marker", nme)
            continue
        (patches if region == "patch" else flats).append((i, nme, pos, size))
    if region is not None:
        raise SystemExit("unterminated marker region")

    flat_order = [x[1] for x in flats]
    flat_sec, flat_notes = secondary_flats(flat_order)
    stats["animation_notes"] = tex_notes + flat_notes

    out_root = os.path.join(root, "samples", DATASET_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for s in (SERIES_PATCH, SERIES_FLAT):
        sd = os.path.join(out_root, s)
        os.makedirs(sd, exist_ok=True)
        for fn in os.listdir(sd):
            if fn.endswith(".bin"):
                os.remove(os.path.join(sd, fn))

    rows = []
    pair_log = []
    tall_total = 0
    patch64 = []  # kept 64x64 patches as row-major canvases, for flat cross-check
    for kind, series, items in (("patch", SERIES_PATCH, patches), ("flat", SERIES_FLAT, flats)):
        seen_names = set()
        kept = []  # (meta, vals, mask, edges, nbits)
        hashes = {}
        for i, nme, pos, size in items:
            if nme in seen_names:
                raise SystemExit(f"duplicate {kind} lump name {nme}")
            seen_names.add(nme)
            raw = data[pos:pos + size]
            inv_row = inv.get((kind, nme))
            if inv_row is None:
                raise SystemExit(f"{kind} lump {nme} has no inventory/provenance row")
            if inv_row["disposition"] != "keep":
                skip(kind, "inventory_exclude:" + inv_row["reason"].split(":", 1)[0], nme)
                continue
            if kind == "flat":
                if size != FLAT_SIZE:
                    stats["warnings"].append(f"flat {nme} size {size} != 4096, skipped")
                    skip(kind, "non_4096_flat", nme)
                    continue
                if nme in flat_sec:
                    skip(kind, flat_sec[nme].split(":")[0], nme)
                    continue
                w = h = 64
                left = top = 0
                payload = raw
                vals, mask = raw, b"\x01" * FLAT_SIZE
                tall = 0
            else:
                w, h, left, top, payload, vals, mask, tall = decode_patch_posts(raw)
                u = users.get(nme, set())
                if u and all(t in tex_sec for t in u):
                    skip(kind, "animation_or_switch_secondary", nme)
                    stats.setdefault("secondary_patch_users", {})[nme] = sorted(
                        f"{t}={tex_sec[t]}" for t in u)
                    continue
            if len(payload) == 0 or len(set(payload)) < 2:
                skip(kind, "constant_or_empty", nme)
                continue
            digest = sha256(payload)
            key = (w, h, digest)
            if key in hashes:
                skip(kind, "exact_duplicate", nme)
                pair_log.append((kind, nme, hashes[key], 1.0, 1.0, "exact_duplicate"))
                continue
            edges, nbits = edge_bits(vals, mask, w)
            twin = None
            pools = [(kept, "near_duplicate")]
            if kind == "flat":
                pools.insert(0, (patch64, "cross_series_duplicate"))
            for pool, verdict in pools:
                for meta, kv, km, ke, kn in pool:
                    if (meta["width"], meta["height"]) != (w, h):
                        continue
                    if plain_equality(vals, mask, kv, km) < PURITY_MIN and \
                            phi(edges, ke, nbits) < PHI_PREFILTER:
                        continue
                    pu, eq, _n = purity(vals, mask, kv, km)
                    if pu >= PAIR_LOG_MIN:
                        pair_log.append((kind, nme, meta["lump_name"], round(pu, 4), round(eq, 4),
                                         verdict if pu >= PURITY_MIN else "similar_kept"))
                    if pu >= PURITY_MIN:
                        twin = (meta["lump_name"], verdict)
                        break
                if twin:
                    break
            if twin:
                skip(kind, twin[1], nme)
                continue
            hashes[key] = nme
            tall_total += tall
            fn = f"{nme.lower()}.bin"
            rel = os.path.join("samples", DATASET_ID, series, fn)
            with open(os.path.join(root, rel), "wb") as f:
                f.write(payload)
            meta = {
                "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(payload),
                "value_count": len(payload), "lump_name": nme, "wad_lump_index": i,
                "natural_record_kind": "wad_patch_lump" if kind == "patch" else "wad_flat_lump",
                "width": w, "height": h, "left_offset": left, "top_offset": top,
                "canvas_pixels": w * h, "opaque_pixels": len(payload),
                "source_path": inv_row["source_path"], "tag_blob_sha1": inv_row["tag_blob_sha1"],
                "sha256": digest, "min": min(payload), "max": max(payload),
                "distinct_values": len(set(payload)),
            }
            rows.append(meta)
            kept.append((meta, vals, mask, edges, nbits))
            if kind == "patch" and w == 64 and h == 64:
                patch64.append((meta, vals, mask, edges, nbits))  # canvas is row-major

    rows.sort(key=lambda r: (r["series_id"], r["wad_lump_index"]))
    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "similarity_pairs.tsv"), "w") as f:
        f.write("kind\tlump\tpartner_kept\tpurity\tequal_fraction\tverdict\n")
        for p in pair_log:
            f.write("\t".join(str(x) for x in p) + "\n")

    summ = {}
    for s in (SERIES_PATCH, SERIES_FLAT):
        vc = sorted(r["value_count"] for r in rows if r["series_id"] == s)
        summ[s] = {"samples": len(vc), "values": sum(vc),
                   "median_values": vc[len(vc) // 2] if vc else 0,
                   "min_values": vc[0] if vc else 0, "max_values": vc[-1] if vc else 0,
                   "below_1000": sum(1 for v in vc if v < 1000)}
    stats.update({
        "dataset_id": DATASET_ID, "wad_sha256": sha256(data), "wad_lumps": len(lumps),
        "patch_region_lumps": len(patches), "flat_region_lumps": len(flats),
        "textures": len(textures), "pnames": len(pnames),
        "tall_patch_posts": tall_total, "series": summ,
        "skip_counts": {k: len(v) for k, v in stats["skips"].items()},
        "colormap_ramp_locality": colormap_ramp_stats(colormap, playpal),
        "near_duplicate_policy": {"phi_prefilter": PHI_PREFILTER, "purity_min": PURITY_MIN,
                                  "pair_log_min": PAIR_LOG_MIN,
                                  "flat_vs_patch64_cross_check": True},
    })
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print(json.dumps({k: stats[k] for k in ("series", "skip_counts",
                                             "tall_patch_posts", "warnings", "wad_sha256")},
                     indent=1, sort_keys=True))


# ---------------------------------------------------------------- selftest

def encode_patch(canvas, w, h, share_identical=True, relative_tall=True):
    """Encode a canvas (list of rows, None = transparent) as a Doom picture."""
    cols = []
    for x in range(w):
        posts = []
        y = 0
        while y < h:
            if canvas[y][x] is None:
                y += 1
                continue
            y0 = y
            while y < h and canvas[y][x] is not None and y - y0 < 128:
                y += 1
            posts.append((y0, bytes(canvas[k][x] for k in range(y0, y))))
        blob = bytearray()
        prev = -1
        for y0, px in posts:
            if y0 > prev and y0 <= 254:
                raw = y0
            else:
                if not relative_tall:
                    raise ValueError("tall post needs relative encoding")
                raw = y0 - prev
                if not (0 <= raw <= prev and raw <= 254):
                    raise ValueError("cannot encode tall post")
            blob += bytes([raw, len(px), 0]) + px + b"\0"
            prev = y0
        blob += b"\xff"
        cols.append(bytes(blob))
    header = struct.pack("<HHhh", w, h, 3, -2)
    table_end = 8 + 4 * w
    body = bytearray()
    offs = []
    cache = {}
    for c in cols:
        if share_identical and c in cache:
            offs.append(cache[c])
            continue
        off = table_end + len(body)
        cache[c] = off
        offs.append(off)
        body += c
    return header + struct.pack(f"<{w}I", *offs) + bytes(body)


def selftest(_args):
    import random
    rng = random.Random(1234)
    cases = []
    # 1) multiple posts per column with transparent gaps, two identical columns
    w, h = 7, 40
    cv = [[None] * w for _ in range(h)]
    for x in range(w):
        for y in range(h):
            if (y // 5 + x) % 3 != 0:
                cv[y][x] = rng.randrange(256)
    for y in range(h):
        cv[y][4] = cv[y][2]
    cases.append((cv, w, h))
    # 2) tall patch: posts at rows 0..9, 200..209, 260..269 (relative top)
    w, h = 3, 300
    cv = [[None] * w for _ in range(h)]
    for x in range(w):
        for y in list(range(0, 10)) + list(range(200, 210)) + list(range(260, 270)):
            cv[y][x] = (x * 37 + y) % 256
    cases.append((cv, w, h))
    # 3) fully opaque 64x128 with runs longer than 128
    w, h = 4, 200
    cv = [[(x + y * 3) % 251 for x in range(w)] for y in range(h)]
    cases.append((cv, w, h))
    # 4) empty column
    w, h = 3, 8
    cv = [[None] * w for _ in range(h)]
    cv[2][0] = 5
    cv[7][2] = 9
    cases.append((cv, w, h))
    for n, (cv, w, h) in enumerate(cases):
        lump = encode_patch(cv, w, h)
        dw, dh, left, top, out, vals, mask, tall = decode_patch_posts(lump)
        exp = bytes(cv[y][x] for x in range(w) for y in range(h) if cv[y][x] is not None)
        assert (dw, dh, left, top) == (w, h, 3, -2), n
        assert out == exp, f"case {n} post order mismatch"
        for y in range(h):
            for x in range(w):
                c = cv[y][x]
                assert mask[y * w + x] == (c is not None)
                if c is not None:
                    assert vals[y * w + x] == c
        if n == 1:
            assert tall == 3, tall
    # malformed lumps must be rejected
    good = encode_patch(cases[0][0], cases[0][1], cases[0][2])
    bad = [good[:6], good[:8 + 4 * 7 - 1],
           good[:8] + struct.pack("<I", len(good) + 10) + good[12:],
           good[:-1]]
    w, h = 1, 4
    bad.append(struct.pack("<HHhhI", w, h, 0, 0, 12) + bytes([2, 3, 0, 1, 2, 3, 0, 0xFF]))
    bad.append(struct.pack("<HHhhI", w, h, 0, 0, 12) + bytes([1, 2, 0, 1, 2, 0, 1, 2, 0, 3, 4, 0, 0xFF]))
    for k, b in enumerate(bad):
        try:
            decode_patch_posts(b)
        except DecodeError:
            continue
        raise AssertionError(f"malformed case {k} accepted")
    # WAD directory + markers
    lumps = [("P_START", b""), ("P1_START", b""), ("AAA", good), ("P1_END", b""), ("P_END", b""),
             ("F_START", b""), ("FL1", bytes(range(256)) * 16), ("F_END", b"")]
    body = bytearray()
    dirent = bytearray()
    for nme, b in lumps:
        dirent += struct.pack("<ii8s", 12 + len(body), len(b), nme.encode())
        body += b
    wad = struct.pack("<4sii", b"IWAD", len(lumps), 12 + len(body)) + body + dirent
    parsed = parse_wad(wad)
    assert [p[1] for p in parsed] == [l[0] for l in lumps]
    try:
        parse_wad(b"PWAD" + wad[4:])
        raise AssertionError("PWAD accepted")
    except DecodeError:
        pass
    # similarity: identical and recoloured canvases score 1.0; random ~low
    a = bytes(rng.randrange(256) for _ in range(4096))
    recol = bytes((v * 7 + 3) % 256 for v in a)
    other = bytes(rng.randrange(256) for _ in range(4096))
    m = b"\x01" * 4096
    assert purity(a, m, a, m)[0] == 1.0
    assert purity(a, m, recol, m)[0] == 1.0
    assert purity(a, m, other, m)[0] < 0.2
    ea, n = edge_bits(a, m, 64)
    er, _ = edge_bits(recol, m, 64)
    assert phi(ea, er, n) > 0.99
    print("selftest ok: %d decode cases, %d malformed rejected" % (len(cases), len(bad)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "build"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest(args)
    else:
        selftest(args)
        build(args)


if __name__ == "__main__":
    main()
