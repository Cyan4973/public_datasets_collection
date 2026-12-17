#!/usr/bin/env python3
"""Independent verifier for freedoom_v0130_wad_palette_index_textures_u8.

Re-reads freedoom2.wad straight from the pinned release zip (not the build's
extracted copy), walks the directory with its own parser, decodes every wall
patch to a 2-D canvas with its own column decoder, and checks that each
sample equals the canvas' opaque pixels read in column-major order (x outer,
y inner). Flats must equal the raw 4096-byte lump. It also re-derives the
inventory, animation/switch and constant-sample policies, re-checks every
dropped near-duplicate against its kept partner, re-checks index fields and
manifest totals, and rejects degenerate or duplicated samples.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import zipfile

DATASET_ID = "freedoom_v0130_wad_palette_index_textures_u8"
SERIES = {"patch_post_pixels_u8": "patch", "flat_pixels_u8": "flat"}


def fail(msg):
    print("VERIFY FAIL:", msg)
    sys.exit(1)


def name8(b):
    s = b[:8]
    z = s.find(b"\0")
    return (s if z < 0 else s[:z]).decode("ascii").upper()


def canvas_decode(lump):
    """Doom picture -> (w, h, grid) where grid[x][y] is an int or None."""
    w, h = struct.unpack("<HH", lump[:4])
    if w == 0 or h == 0:
        fail("zero-size picture")
    grid = [[None] * h for _ in range(w)]
    for x in range(w):
        (off,) = struct.unpack("<I", lump[8 + 4 * x:12 + 4 * x])
        if not (8 + 4 * w <= off < len(lump)):
            fail(f"column offset out of lump at x={x}")
        top = -1
        while True:
            td = lump[off]
            if td == 255:
                break
            ln = lump[off + 1]
            top = top + td if td <= top else td
            if off + 4 + ln > len(lump) or top + ln > h:
                fail(f"post out of bounds at x={x}")
            for k in range(ln):
                if grid[x][top + k] is not None:
                    fail(f"pixel written twice at x={x}")
                grid[x][top + k] = lump[off + 3 + k]
            off += ln + 4
    return w, h, grid


def selftest():
    # 2x5 picture: column 0 posts at rows 0-1 and 3; column 1 shares col 0
    lump = struct.pack("<HHhhII", 2, 5, 0, 0, 16, 16) + bytes(
        [0, 2, 0, 10, 11, 0, 3, 1, 0, 12, 0, 255])
    w, h, g = canvas_decode(lump)
    assert (w, h) == (2, 5) and g[0] == [10, 11, None, 12, None] and g[1] == g[0]
    # tall: posts at 0 (len 1) then relative 0 -> row 0+0 would overlap; use
    # rows 0 and 200 then 260 (relative 60 <= 200)
    lump = struct.pack("<HHhhI", 1, 300, 0, 0, 12) + bytes(
        [0, 1, 0, 1, 0, 200, 1, 0, 2, 0, 60, 1, 0, 3, 0, 255])
    w, h, g = canvas_decode(lump)
    assert [y for y in range(300) if g[0][y] is not None] == [0, 200, 260]


def recolour_purity(a, b):
    ab, ba = {}, {}
    n = 0
    for x, y in zip(a, b):
        if x is None and y is None:
            continue
        x = 256 if x is None else x
        y = 256 if y is None else y
        n += 1
        ab.setdefault(x, {}).setdefault(y, 0)
        ab[x][y] += 1
        ba.setdefault(y, {}).setdefault(x, 0)
        ba[y][x] += 1
    if not n:
        return 1.0
    return min(sum(max(d.values()) for d in ab.values()),
               sum(max(d.values()) for d in ba.values())) / n


def load_manifest_series(path):
    """Tiny TOML subset reader for [[series]] id/sample_count/total_size_bytes."""
    series, cur = {}, None
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line == "[[series]]":
            cur = {}
            continue
        if line.startswith("[") and not line.startswith("[[series"):
            cur = None
            continue
        m = re.match(r'(\w+)\s*=\s*(.+)$', line)
        if cur is not None and m:
            k, v = m.group(1), m.group(2).strip()
            if k == "id":
                cur["id"] = v.strip('"')
                series[cur["id"]] = cur
            elif k in ("sample_count", "total_size_bytes", "bit_width"):
                cur[k] = int(v)
    return series


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    args = ap.parse_args()
    selftest()
    root = os.path.join(args.repo_root, args.data_dir)
    recipe = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.join(recipe, "scripts"))
    import freedoom_wad as B  # constants only (pins, policy lists)

    zpath = os.path.join(root, "downloads", DATASET_ID, B.ZIP_NAME)
    if os.path.getsize(zpath) != B.ZIP_SIZE:
        fail("zip size")
    with zipfile.ZipFile(zpath) as z:
        wad = z.read(B.WAD_MEMBER)
    if len(wad) != B.WAD_SIZE or wad[:4] != b"IWAD":
        fail("wad payload")
    if B.WAD_SHA256 and hashlib.sha256(wad).hexdigest() != B.WAD_SHA256:
        fail("wad sha256")

    n, diroff = struct.unpack("<ii", wad[4:12])
    dirents = []
    for i in range(n):
        e = wad[diroff + 16 * i: diroff + 16 * i + 16]
        pos, size = struct.unpack("<ii", e[:8])
        dirents.append((i, name8(e[8:]), pos, size))
    lookup = {}
    for i, nm, pos, size in dirents:
        lookup.setdefault(nm, wad[pos:pos + size])

    # region membership by independent marker scan
    region_of = {}
    state = None
    for i, nm, pos, size in dirents:
        if nm in ("P_START", "PP_START"):
            state = "patch"
        elif nm in ("F_START", "FF_START"):
            state = "flat"
        elif nm in ("P_END", "PP_END", "F_END", "FF_END"):
            state = None
        elif state and size > 0:
            region_of[(state, nm)] = (i, wad[pos:pos + size])

    # texture usage
    pn = lookup["PNAMES"]
    (npn,) = struct.unpack("<i", pn[:4])
    pnames = [name8(pn[4 + 8 * k:]) for k in range(npn)]
    tx = lookup["TEXTURE1"]
    (nt,) = struct.unpack("<i", tx[:4])
    tex = []
    for k in range(nt):
        (o,) = struct.unpack("<i", tx[4 + 4 * k:8 + 4 * k])
        (pc,) = struct.unpack("<h", tx[o + 20:o + 22])
        pl = [pnames[struct.unpack("<h", tx[o + 22 + 10 * j + 4:o + 22 + 10 * j + 6])[0]]
              for j in range(pc)]
        tex.append((name8(tx[o:]), pl))
    torder = [t[0] for t in tex]
    secondary = set()
    for a, b in B.TEXTURE_ANIMS:
        if a in torder and b in torder and torder.index(a) < torder.index(b):
            secondary.update(torder[torder.index(a) + 1:torder.index(b) + 1])
    secondary.update(t for t in torder if t.startswith("SW2") and "SW1" + t[3:] in torder)
    users = {}
    for t, pl in tex:
        for p in pl:
            users.setdefault(p, set()).add(t)
    forder = [nm for (k, nm) in sorted(region_of, key=lambda kn: region_of[kn][0]) if k == "flat"]
    fsec = set()
    for a, b in B.FLAT_ANIMS:
        if a in forder and b in forder and forder.index(a) < forder.index(b):
            fsec.update(forder[forder.index(a) + 1:forder.index(b) + 1])

    inv = {}
    with open(os.path.join(recipe, "scripts", "lump_inventory_v0.13.0.tsv"), encoding="utf-8") as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            r = dict(zip(hdr, line.rstrip("\n").split("\t")))
            inv[(r["kind"], r["lump"])] = r

    # candidates = in-region, inventory keep, valid size, not secondary, not constant
    cand = {}
    grids = {}
    for (kind, nm), (i, lump) in region_of.items():
        if (kind, nm) not in inv:
            fail(f"region lump {kind}:{nm} missing from inventory")
        if inv[(kind, nm)]["disposition"] != "keep":
            continue
        if kind == "flat":
            if len(lump) != 4096 or nm in fsec:
                continue
            payload = lump
            g = (64, 64, [[lump[y * 64 + x] for y in range(64)] for x in range(64)])
        else:
            u = users.get(nm, set())
            if u and u <= secondary:
                continue
            w, h, grid = canvas_decode(lump)
            payload = bytes(v for col in grid for v in col if v is not None)
            g = (w, h, grid)
        if len(set(payload)) < 2:
            continue
        cand[(kind, nm)] = (i, payload)
        grids[(kind, nm)] = g

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8")]
    emitted = {}
    hashes = set()
    totals = {s: [0, 0] for s in SERIES}
    for r in rows:
        s = r["series_id"]
        if s not in SERIES:
            fail(f"unknown series {s}")
        kind = SERIES[s]
        key = (kind, r["lump_name"])
        if key not in cand:
            fail(f"emitted lump {key} not an eligible candidate")
        p = os.path.join(root, r["sample_path"])
        b = open(p, "rb").read()
        if b != cand[key][1]:
            fail(f"sample bytes differ from independent decode: {key}")
        exp = {"dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 8,
               "endianness": "little", "element_size_bytes": 1,
               "sample_size_bytes": len(b), "value_count": len(b),
               "wad_lump_index": cand[key][0], "min": min(b), "max": max(b),
               "natural_record_kind": "wad_patch_lump" if kind == "patch" else "wad_flat_lump"}
        for k, v in exp.items():
            if r.get(k) != v:
                fail(f"index field {k} mismatch for {key}: {r.get(k)} != {v}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{s}/"):
            fail("sample path layout")
        if len(set(b)) < 2:
            fail(f"constant sample {key}")
        h = hashlib.sha256(b).hexdigest()
        if h != r["sha256"] or h in hashes:
            fail(f"hash mismatch or duplicate sample {key}")
        hashes.add(h)
        emitted[key] = r
        totals[s][0] += 1
        totals[s][1] += len(b)
    # no stray files
    for s in SERIES:
        d = os.path.join(root, "samples", DATASET_ID, s)
        files = {f for f in os.listdir(d) if f.endswith(".bin")}
        want = {os.path.basename(r["sample_path"]) for r in rows if r["series_id"] == s}
        if files != want:
            fail(f"stray or missing sample files in {s}")

    # every eligible candidate not emitted must be an exact/near duplicate of
    # an emitted lump that precedes it in WAD order
    pairs = {}
    with open(os.path.join(root, "filtered", DATASET_ID, "similarity_pairs.tsv"), encoding="utf-8") as f:
        f.readline()
        for line in f:
            kind, lump, partner, pu, eq, verdict = line.rstrip("\n").split("\t")
            if verdict in ("exact_duplicate", "near_duplicate"):
                pairs[(kind, lump)] = (kind, partner)
            elif verdict == "cross_series_duplicate":
                if kind != "flat":
                    fail(f"cross-series drop of non-flat {lump}")
                pairs[(kind, lump)] = ("patch", partner)
    for key in cand:
        if key in emitted:
            continue
        kind, nm = key
        pkey = pairs.get(key)
        if pkey is None or pkey not in emitted:
            fail(f"eligible lump {key} dropped without an emitted twin")
        if pkey[0] == kind and cand[pkey][0] >= cand[key][0]:
            fail(f"twin {pkey} does not precede {nm}")
        partner = pkey[1]
        ga, gb = grids[key], grids[pkey]
        if ga[:2] != gb[:2]:
            fail(f"twin dims differ {key}")
        fa = [v for col in ga[2] for v in col]
        fb = [v for col in gb[2] for v in col]
        if recolour_purity(fa, fb) < B.PURITY_MIN:
            fail(f"twin purity below threshold {key}~{partner}")

    # independent near-twin scan over everything kept: (a) same-series samples
    # of equal length must not share PURITY_MIN of their bytes; (b) same-size
    # canvases (column-major, incl. flats vs 64x64 patches across series) must
    # not share PURITY_MIN of their union-opaque pixels.
    def plain_eq_bytes(a, b):
        n = len(a)
        return ((int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(n, "big").count(0)) / n
    by_len = {}
    for key in emitted:
        by_len.setdefault((key[0], len(cand[key][1])), []).append(key)
    worst = (0.0, None)
    for ks in by_len.values():
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                e = plain_eq_bytes(cand[ks[i]][1], cand[ks[j]][1])
                worst = max(worst, (e, (ks[i], ks[j])))
                if e >= B.PURITY_MIN:
                    fail(f"kept near-twin samples {ks[i]} ~ {ks[j]}: byte equality {e:.3f}")
    canv = {}
    for key in emitted:
        w, h, grid = grids[key]
        v = bytes(0 if p is None else p for col in grid for p in col)
        m = bytes(0 if p is None else 1 for col in grid for p in col)
        canv.setdefault((w, h), []).append((key, int.from_bytes(v, "big"), int.from_bytes(m, "big"), m.count(0)))
    cworst = (0.0, None)
    for (w, h), items in canv.items():
        n = w * h
        for i in range(len(items)):
            ka, va, ma, ta = items[i]
            for j in range(i + 1, len(items)):
                kb, vb, mb, tb = items[j]
                same = ((va ^ vb) | (ma ^ mb)).to_bytes(n, "big").count(0)
                both_t = (ma | mb).to_bytes(n, "big").count(0)
                u = n - both_t
                e = 1.0 if u == 0 else (same - both_t) / u
                cworst = max(cworst, (e, (ka, kb)))
                if e >= B.PURITY_MIN:
                    fail(f"kept near-twin canvases {ka} ~ {kb}: pixel equality {e:.3f}")
    print(f"near-twin scan ok: max same-length byte equality {worst[0]:.3f} {worst[1]}; "
          f"max same-size canvas equality {cworst[0]:.3f} {cworst[1]}")

    man = load_manifest_series(os.path.join(recipe, "manifest.toml"))
    for s, (cnt, byt) in totals.items():
        m = man.get(s)
        if m is None:
            fail(f"series {s} missing from manifest")
        if m.get("sample_count") != cnt or m.get("total_size_bytes") != byt:
            fail(f"manifest totals mismatch for {s}: manifest {m.get('sample_count')}/"
                 f"{m.get('total_size_bytes')} vs realized {cnt}/{byt}")
        vc = sorted(r["value_count"] for r in rows if r["series_id"] == s)
        med = vc[len(vc) // 2]
        if cnt < 20 or med < 1000:
            fail(f"series {s} below floor: {cnt} samples, median {med}")
        print(f"verified {s}: {cnt} samples, {byt} values, median {med}")
    print(f"verify ok: {len(rows)} samples; {len(cand) - len(emitted)} duplicate drops re-checked")


if __name__ == "__main__":
    main()
