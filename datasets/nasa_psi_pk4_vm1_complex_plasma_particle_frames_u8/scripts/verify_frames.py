#!/usr/bin/env python3
"""Independent re-derivation of the PK-4 VM1 particle-frame output.

Does not import scripts/pk4avi.py or scripts/build_frames.py. From the local
downloads only, it re-parses each clip header (RIFF tree walk, avih, strf,
palette, indx), the fetched ix00 chunks, recomputes the 8 probe positions and
the dropped-frame advance, checks the 24-byte in-band acquisition record at
the start of stored row 479 (word0 = timer frequency in [1.49e9, 1.50e9]),
crops it away (stored rows 0-478 kept), re-screens every probe on the
1600x479 crop with a histogram and a breadth-first 4-connected region search,
applies the same keep rule (>= 1,000 pixels >= 40 AND largest region of
pixels >= 128 <= 1,000 pixels AND >= 30 regions of pixels >= 40 with >= 3
pixels each; first and last passing probe, at most 2 per
clip) and checks that the sample files, index rows and manifest totals agree
exactly. Rejects constant, low-diversity, duplicated, near-duplicated
(MAD < 0.45 on every 97th pixel) or mis-sized frames, stray sample files and
missing samples.
"""
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8"
SERIES_ID = "vm1_grey_u8"
W, H = 1600, 480
FRAME = W * H
HC = H - 1
CROPPED = W * HC
NPROBE, LEVEL, MIN_BRIGHT, CAP, MIN_DISTINCT = 8, 40, 1000, 2, 32
BLOB_LEVEL, BLOB_MAX = 128, 1000
NEAR_DUP_MAD, SUB_STEP = 0.45, 97
MIN_PARTICLES, PARTICLE_PX = 30, 3


def component_sizes(px, level):
    """Sizes of the 4-connected components of pixels >= level via depth-first flood fill."""
    todo = {i for i, v in enumerate(px) if v >= level} if max(px) >= level else set()
    sizes = []
    while todo:
        stack = [todo.pop()]
        n = 0
        while stack:
            i = stack.pop()
            n += 1
            x = i % W
            for nb in ((i - 1) if x else -1, (i + 1) if x < W - 1 else -1, i - W, i + W):
                if nb in todo:
                    todo.remove(nb)
                    stack.append(nb)
        sizes.append(n)
    return sizes


def region_max(px):
    return max(component_sizes(px, BLOB_LEVEL), default=0)


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def riff_find(d, path):
    """Return (offset, size) of the payload reached by a list of fourcc/list-type names."""
    off, end = 12, len(d)
    result = None
    for name in path:
        found = None
        while off + 8 <= end:
            cid = d[off:off + 4]
            sz = int.from_bytes(d[off + 4:off + 8], "little")
            if cid == b"LIST" and d[off + 8:off + 12] == name:
                found = (off + 12, sz - 4)
                break
            if cid == name:
                found = (off + 8, sz)
                break
            off += 8 + sz + (sz % 2)
        if found is None:
            return None
        result = found
        off, end = found[0], found[0] + found[1]
    return result


def header(d, clip):
    if d[0:4] != b"RIFF" or d[8:12] != b"AVI ":
        fail(clip + ": not RIFF AVI")
    avih = riff_find(d, [b"hdrl", b"avih"])
    strf = riff_find(d, [b"hdrl", b"strl", b"strf"])
    strh = riff_find(d, [b"hdrl", b"strl", b"strh"])
    indx = riff_find(d, [b"hdrl", b"strl", b"indx"])
    if not (avih and strf and strh and indx):
        fail(clip + ": missing avih/strf/strh/indx")
    aw, ah = struct.unpack_from("<II", d, avih[0] + 32)
    if d[strh[0]:strh[0] + 4] != b"vids":
        fail(clip + ": stream is not video")
    p = strf[0]
    bisize, bw, bh, planes, bits, comp = struct.unpack_from("<IiiHHI", d, p)
    if (bw, bh, planes, bits, comp, aw, ah) != (W, H, 1, 8, 0, W, H):
        fail(clip + ": geometry/format %r" % ((bw, bh, planes, bits, comp, aw, ah),))
    pal = d[p + bisize:p + strf[1]]
    if len(pal) != 1024 or any(pal[4 * i:4 * i + 3] != bytes([i]) * 3 for i in range(256)):
        fail(clip + ": palette is not the identity grey ramp")
    q = indx[0]
    longs, sub, itype, n = struct.unpack_from("<HBBI", d, q)
    if longs != 4 or itype != 0 or d[q + 8:q + 12] != b"00db":
        fail(clip + ": indx not a 00db super-index")
    segs = [struct.unpack_from("<QII", d, q + 24 + 16 * i) for i in range(n)]
    return segs


def ix_entries(blob, frames, clip):
    if blob[0:4] != b"ix00":
        fail(clip + ": ix chunk id")
    longs, sub, itype, n = struct.unpack_from("<HBBI", blob, 8)
    if longs != 2 or itype != 1 or blob[16:20] != b"00db" or n != frames:
        fail(clip + ": ix00 header %r" % ((longs, itype, n, frames),))
    base = struct.unpack_from("<Q", blob, 20)[0]
    return base, [struct.unpack_from("<II", blob, 32 + 8 * i) for i in range(n)]


def probes(cdir, clip):
    d = open(os.path.join(cdir, "hdr.bin"), "rb").read()
    segs = header(d, clip)
    total = sum(s[2] for s in segs)
    bounds = []
    acc = 0
    for s in segs:
        bounds.append((acc, acc + s[2]))
        acc += s[2]
    loaded = {}

    def entry(fi):
        for si, (a, b) in enumerate(bounds):
            if a <= fi < b:
                if si not in loaded:
                    blob = open(os.path.join(cdir, "ix", "ix_%03d.bin" % si), "rb").read()
                    if len(blob) != segs[si][1] + 8:
                        fail(clip + ": ix_%03d size" % si)
                    loaded[si] = ix_entries(blob, segs[si][2], clip)
                base, ents = loaded[si]
                k = fi - a
                return base + ents[k][0], ents[k][1], (base + ents[k - 1][0]) if k else None
        fail(clip + ": frame %d outside index" % fi)

    out, used = [], set()
    for p in range(NPROBE):
        fi = (2 * p + 1) * total // (2 * NPROBE)
        while True:
            if fi >= total:
                fail(clip + ": probe %d ran past the end" % p)
            pos, size, prev = entry(fi)
            if size == FRAME and pos != prev and pos not in used:
                break
            fi += 1
        used.add(pos)
        out.append((p, fi, pos))
    return out, total


def main():
    recipe, root = sys.argv[1], sys.argv[2]
    man = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest series")
    ser = series[0]
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    sel = open(os.path.join(recipe, "scripts", "selection.tsv"), encoding="utf-8").read().splitlines()
    cols = sel[0].split("\t")
    expected = {}
    for ln in sel[1:]:
        r = dict(zip(cols, ln.split("\t")))
        cdir = os.path.join(dl, r["clip_id"])
        pr, total = probes(cdir, r["clip_id"])
        passing = []
        for p, fi, pos in pr:
            ch = open(os.path.join(cdir, "fr", "f%07d.chunk" % fi), "rb").read()
            if len(ch) != FRAME + 8 or ch[:4] != b"00db" or int.from_bytes(ch[4:8], "little") != FRAME:
                fail("%s frame %d: bad chunk" % (r["clip_id"], fi))
            freq = struct.unpack_from("<Q", ch, 8 + CROPPED)[0]
            if not 1.49e9 <= freq <= 1.50e9:
                fail("%s frame %d: acquisition record word0 %d" % (r["clip_id"], fi, freq))
            px = ch[8:8 + CROPPED]
            hist = [0] * 256
            for v in range(256):
                hist[v] = px.count(v)
            bright = sum(hist[LEVEL:])
            if bright >= MIN_BRIGHT:
                reg = region_max(px)
                if reg <= BLOB_MAX:
                    nparts = sum(1 for n in component_sizes(px, LEVEL) if n >= PARTICLE_PX)
                    if nparts >= MIN_PARTICLES:
                        passing.append((p, fi, px, hist, reg, nparts))
        kept = passing if len(passing) <= CAP else [passing[0], passing[-1]]
        for p, fi, px, hist, reg, nparts in kept:
            name = "%s_%s_%s_f%07d.bin" % (r["campaign"], r["run"], r["clip_id"], fi)
            expected[os.path.join("samples", DATASET_ID, SERIES_ID, name)] = (r, p, fi, px, hist, reg, nparts)
    rows = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    paths = [r["sample_path"] for r in rows]
    if len(set(paths)) != len(paths):
        fail("duplicate index rows")
    if set(paths) != set(expected):
        fail("index/sample set differs from re-derived selection (%d vs %d)" % (len(paths), len(expected)))
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, f) for f in os.listdir(sdir)}
    if on_disk != set(expected):
        fail("stray or missing sample files")
    shas = set()
    subs = []
    total_bytes = 0
    for row in rows:
        r, p, fi, px, hist, reg, nparts = expected[row["sample_path"]]
        data = open(os.path.join(root, row["sample_path"]), "rb").read()
        if data != px:
            fail(row["sample_path"] + ": bytes differ from the source chunk")
        distinct = sum(1 for c in hist if c)
        lo = min(v for v in range(256) if hist[v])
        hi = max(v for v in range(256) if hist[v])
        if lo == hi or distinct < MIN_DISTINCT or max(hist) == CROPPED:
            fail(row["sample_path"] + ": degenerate frame")
        sha = hashlib.sha256(data).hexdigest()
        if sha in shas:
            fail(row["sample_path"] + ": duplicate frame")
        shas.add(sha)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": CROPPED,
                "value_count": CROPPED, "width": W, "height": HC, "largest_region_ge_128": reg,
                "particle_regions_ge_40": nparts, "frame_index": fi, "probe": p, "clip_id": r["clip_id"],
                "pixels_ge_40": sum(hist[LEVEL:]), "distinct_values": distinct, "min": lo, "max": hi,
                "sha256": sha, "source_key": r["key"], "source_etag": r["etag"]}
        for k, v in want.items():
            if row.get(k) != v:
                fail("%s: index %s=%r, want %r" % (row["sample_path"], k, row.get(k), v))
        total_bytes += len(data)
        subs.append((row["sample_path"], data[::SUB_STEP]))
    closest = None
    for i in range(len(subs)):
        for j in range(i + 1, len(subs)):
            d = 0
            for x, y in zip(subs[i][1], subs[j][1]):
                d += x - y if x > y else y - x
            mad = d / len(subs[i][1])
            if closest is None or mad < closest[0]:
                closest = (mad, subs[i][0], subs[j][0])
    if closest and closest[0] < NEAR_DUP_MAD:
        fail("near-duplicate frames %s / %s (MAD %.3f)" % (closest[1], closest[2], closest[0]))
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d, realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(rows), total_bytes))
    camps = sorted({r["campaign"] for r in rows})
    clips = len({r["clip_id"] for r in rows})
    print("verify ok: samples=%d bytes=%d clips=%d campaigns=%s closest_pair_mad=%.4f" % (
        len(rows), total_bytes, clips, ",".join(camps), closest[0] if closest else -1))


if __name__ == "__main__":
    main()
