#!/usr/bin/env python3
"""Independent verifier for opentopography_geomorpho90m_geomorphon_landform_u8.

Shares no code with geom.py. Re-streams every pinned block tar.gz, re-parses
each GeoTIFF with its own IFD reader, inflates strips with zlib.decompressobj,
builds a 256-bin histogram per tile, re-applies the documented selection rule,
and checks the emitted samples, index and manifest against the re-derivation.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tarfile
import tomllib
import zlib
from concurrent.futures import ProcessPoolExecutor

DATASET_ID = "opentopography_geomorpho90m_geomorphon_landform_u8"
SERIES_ID = "geom_3s_tile_u8"
N = 6000
TOTAL = N * N
RULE_NONZERO = 0.95
RULE_MAXCLASS = 0.60
RULE_MAXTILES = 24
RULE_MINTILES = 12
MIN_DISTINCT_CLASSES = 8


class Bad(Exception):
    pass


def ifd_tags(blob):
    """Minimal independent IFD reader -> {tag: (type, count, raw_bytes)}; little/big endian, TIFF/BigTIFF."""
    order = {b"II": "<", b"MM": ">"}.get(bytes(blob[0:2]))
    if order is None:
        raise Bad("no TIFF byte-order mark")
    version = int.from_bytes(blob[2:4], "little" if order == "<" else "big")
    if version == 42:
        head, cnt_size, ent_size, val_size, ofs_fmt = 4, 2, 12, 4, "I"
    elif version == 43:
        head, cnt_size, ent_size, val_size, ofs_fmt = 8, 8, 20, 8, "Q"
    else:
        raise Bad(f"TIFF version {version}")
    (first,) = struct.unpack(order + ofs_fmt, bytes(blob[head:head + val_size]))
    (n_ent,) = struct.unpack(order + ("H" if cnt_size == 2 else "Q"), bytes(blob[first:first + cnt_size]))
    width_of = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 12: 8, 16: 8}
    out = {}
    base = first + cnt_size
    for k in range(n_ent):
        ent = bytes(blob[base + k * ent_size: base + (k + 1) * ent_size])
        tag, typ = struct.unpack(order + "HH", ent[:4])
        (count,) = struct.unpack(order + ofs_fmt, ent[4:4 + val_size])
        if typ not in width_of:
            continue
        size = width_of[typ] * count
        field = ent[4 + val_size:]
        if size <= val_size:
            raw = field[:size]
        else:
            (at,) = struct.unpack(order + ofs_fmt, field)
            raw = bytes(blob[at:at + size])
            if len(raw) != size:
                raise Bad(f"tag {tag} truncated")
        out[tag] = (typ, count, raw, order)
    return out


def ints(t):
    typ, count, raw, order = t
    code = {1: "B", 3: "H", 4: "I", 16: "Q"}.get(typ)
    if code is None:
        raise Bad(f"non-integer type {typ}")
    return list(struct.unpack(order + code * count, raw))


def doubles(t):
    typ, count, raw, order = t
    if typ != 12:
        raise Bad("expected DOUBLE")
    return list(struct.unpack(order + "d" * count, raw))


def corner_of(fname):
    # geom_90M_n35e075.tif -> (35, 75)
    stem = fname[len("geom_90M_"):-len(".tif")]
    if not (fname.startswith("geom_90M_") and fname.endswith(".tif") and len(stem) == 7):
        raise Bad(f"tile name {fname!r}")
    if stem[0] not in "ns" or stem[3] not in "ew" or not (stem[1:3] + stem[4:7]).isdigit():
        raise Bad(f"tile name {fname!r}")
    lat = int(stem[1:3]) * (1 if stem[0] == "n" else -1)
    lon = int(stem[4:7]) * (1 if stem[3] == "e" else -1)
    return lat, lon


def raster_of(blob, fname, n=N):
    tg = ifd_tags(blob)

    def single(tag, dflt=None):
        if tag not in tg:
            if dflt is None:
                raise Bad(f"tag {tag} missing")
            return dflt
        v = ints(tg[tag])
        if len(v) != 1:
            raise Bad(f"tag {tag} multi-valued")
        return v[0]

    need = {256: n, 257: n, 258: 8, 259: 8}
    for tag, want in need.items():
        if single(tag) != want:
            raise Bad(f"tag {tag} = {single(tag)} want {want}")
    if single(277, 1) != 1 or single(339, 1) != 1 or single(317, 1) != 1:
        raise Bad("SamplesPerPixel/SampleFormat/Predictor not 1/1/1")
    if 322 in tg:
        raise Bad("tiled layout")
    nd = tg.get(42113)
    if nd is None or nd[2].split(b"\x00")[0] != b"0":
        raise Bad("GDAL_NODATA is not '0'")
    lat, lon = corner_of(fname)
    scale = doubles(tg[33550])
    tie = doubles(tg[33922])
    if abs(scale[0] * n - 5.0) > 1e-6 or abs(scale[1] * n - 5.0) > 1e-6:
        raise Bad(f"scale {scale}")
    if (tie[0], tie[1]) != (0.0, 0.0) or round(tie[3], 6) != lon or round(tie[4], 6) != lat + 5:
        raise Bad(f"tiepoint {tie} vs {fname}")
    rows_per = min(single(278, n), n)
    starts, lens = ints(tg[273]), ints(tg[279])
    if len(starts) != len(lens) or len(starts) * rows_per < n or (len(starts) - 1) * rows_per >= n:
        raise Bad("strip table inconsistent")
    buf = bytearray()
    for s, ln in zip(starts, lens):
        z = zlib.decompressobj()
        chunk = z.decompress(bytes(blob[s:s + ln])) + z.flush()
        if not z.eof:
            raise Bad("truncated deflate strip")
        buf += chunk
    if len(buf) != n * n:
        raise Bad(f"decoded {len(buf)} bytes, want {n * n}")
    return bytes(buf)


def hist256(raster):
    c = collections.Counter(raster)
    return [c.get(v, 0) for v in range(256)]


def tile_ok(h, total=TOTAL):
    return (total - h[0]) >= RULE_NONZERO * total and max(h[1:11]) <= RULE_MAXCLASS * total


def pick(tiles):
    tiles = sorted(tiles)
    if len(tiles) <= RULE_MAXTILES:
        return tiles
    step = len(tiles) / RULE_MAXTILES
    return [tiles[int(step * i + step / 2)] for i in range(RULE_MAXTILES)]


def scan(args):
    path, block = args
    blat, blon = corner_of(f"geom_90M_{block}.tif")
    res = {}
    with tarfile.open(path, mode="r:gz") as tf:
        for m in tf:
            name = m.name[2:] if m.name.startswith("./") else m.name
            if m.isdir():
                continue
            if m.islnk() and m.linkname.lstrip("./") == name and name in res:
                continue
            if not m.isreg() or "/" in name:
                raise Bad(f"{block}: unexpected member {m.name!r} type {m.type!r}")
            lat, lon = corner_of(name)
            if not (blat <= lat < blat + 30 and blon <= lon < blon + 30):
                raise Bad(f"{name} outside {block}")
            if name in res:
                raise Bad(f"duplicate {name}")
            blob = tf.extractfile(m).read()
            r = raster_of(blob, name)
            h = hist256(r)
            if any(h[11:]):
                raise Bad(f"{name}: value > 10")
            res[name] = {"block": block, "hist": h[:11], "sha256": hashlib.sha256(r).hexdigest()}
        # drain to end so gzip CRC/length trailer is checked
        tf.fileobj.read()
    return res


def file_sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(data_dir, recipe_dir):
    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    assert man["dataset_id"] == DATASET_ID
    res = {r["id"]: r for r in man["resources"]}
    blocks = []
    for rid, r in sorted(res.items()):
        if not rid.startswith("geom_tar_"):
            continue
        p = os.path.join(data_dir, r["local_path"])
        if os.path.getsize(p) != r["size_bytes"]:
            raise Bad(f"{p}: size {os.path.getsize(p)} != pinned {r['size_bytes']}")
        if r.get("sha256"):
            if file_sha256(p) != r["sha256"]:
                raise Bad(f"{p}: sha256 mismatch with manifest pin")
        blocks.append((p, rid[len("geom_tar_"):]))
    if not blocks:
        raise Bad("no geom_tar_* resources in manifest")
    with ProcessPoolExecutor(max_workers=len(blocks)) as ex:
        allt = {}
        for part in ex.map(scan, blocks):
            allt.update(part)
    good = [k[:-4] for k, v in allt.items() if tile_ok(v["hist"])]
    want = pick(good)
    print(f"re-derived: tiles={len(allt)} qualifying={len(good)} selected={len(want)}")
    if len(want) < RULE_MINTILES:
        raise Bad("too few qualifying tiles")

    idx_path = os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path)]
    got = [r["tile"] for r in rows]
    if got != want:
        raise Bad(f"index tiles {got} != re-derived selection {want}")
    sdir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    files = sorted(os.listdir(sdir))
    if files != sorted(t + ".bin" for t in want):
        raise Bad(f"sample directory content mismatch: {files}")
    total_bytes = 0
    agg = [0] * 11
    for r in rows:
        t = r["tile"]
        ref = allt[t + ".tif"]
        p = os.path.join(data_dir, r["sample_path"])
        if os.path.dirname(os.path.abspath(p)) != os.path.abspath(sdir):
            raise Bad(f"sample_path {r['sample_path']} outside series dir")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                 "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": TOTAL, "value_count": TOTAL}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise Bad(f"{t}: index {k}={r.get(k)!r} want {v!r}")
        if os.path.getsize(p) != TOTAL:
            raise Bad(f"{t}: sample size {os.path.getsize(p)}")
        sh = file_sha256(p)
        if sh != ref["sha256"] or r["sha256"] != sh:
            raise Bad(f"{t}: sample bytes differ from re-derived raster")
        h = ref["hist"]
        if r["histogram"] != h or r["nodata_cells"] != h[0]:
            raise Bad(f"{t}: histogram mismatch")
        present = [v for v in range(11) if h[v]]
        if r["min"] != present[0] or r["max"] != present[-1]:
            raise Bad(f"{t}: min/max mismatch")
        if len([v for v in present if v]) < MIN_DISTINCT_CLASSES:
            raise Bad(f"{t}: degenerate, only {len(present)} codes present")
        if max(h) >= 0.8 * TOTAL:
            raise Bad(f"{t}: one value fills >= 80%")
        if not tile_ok(h):
            raise Bad(f"{t}: violates fill rule")
        total_bytes += TOTAL
        for v in range(11):
            agg[v] += h[v]
        print(f"  ok {t} nodata={h[0] / TOTAL:.4f} max_class={max(h[1:]) / TOTAL:.4f} sha256={sh[:16]}")
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        raise Bad("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        raise Bad(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                  f"!= realized {len(rows)}/{total_bytes}")
    print("aggregate shares: " + " ".join(f"{v}:{agg[v] / total_bytes:.4f}" for v in range(11)))
    print(f"verify ok samples={len(rows)} bytes={total_bytes}")


# ---------------------------------------------------------------- self-test

def tiny_tiff(raster, n, fname, big=False, rows_per=1, wide=4):
    """Independent little writer: header, strips, arrays, then the IFD at the end (like the upstream files)."""
    lat, lon = corner_of(fname)
    body = bytearray()
    hdr_len = 16 if big else 8
    starts, lens = [], []
    for r0 in range(0, n, rows_per):
        comp = zlib.compress(raster[r0 * n:min(n, r0 + rows_per) * n], 9)
        starts.append(hdr_len + len(body)); lens.append(len(comp)); body += comp
    code = {3: "H", 4: "I", 16: "Q"}[wide]
    extern = []

    def place(payload):
        at = hdr_len + len(body)
        body.extend(payload)
        if len(body) % 2:
            body.append(0)
        return at

    entries = []
    vsz = 8 if big else 4

    def ent(tag, typ, count, payload):
        if len(payload) > vsz:
            entries.append((tag, typ, count, None, place(payload)))
        else:
            entries.append((tag, typ, count, payload.ljust(vsz, b"\0"), None))

    for tag, val in ((256, n), (257, n), (258, 8), (259, 8), (262, 1), (277, 1), (278, rows_per), (284, 2), (317, 1), (339, 1)):
        ent(tag, 3, 1, struct.pack("<H", val))
    ent(273, wide, len(starts), struct.pack("<" + code * len(starts), *starts))
    ent(279, wide, len(lens), struct.pack("<" + code * len(lens), *lens))
    ent(33550, 12, 3, struct.pack("<3d", 5.0 / n, 5.0 / n, 0.0))
    ent(33922, 12, 6, struct.pack("<6d", 0, 0, 0, lon, lat + 5, 0))
    ent(42113, 2, 2, b"0\0")
    entries.sort()
    ifd_at = hdr_len + len(body)
    ofs = "Q" if big else "I"
    ifd = struct.pack("<Q" if big else "<H", len(entries))
    for tag, typ, count, inline, at in entries:
        ifd += struct.pack("<HH" + ofs, tag, typ, count)
        ifd += inline if inline is not None else struct.pack("<" + ofs, at)
    ifd += b"\0" * vsz
    head = b"II" + (struct.pack("<HHHQ", 43, 8, 0, ifd_at) if big else struct.pack("<HI", 42, ifd_at))
    return head + bytes(body) + ifd


def selftest():
    n = 48
    raster = bytes((i * 7 + (i // n) * 3) % 11 for i in range(n * n))
    fname = "geom_90M_n45e080.tif"
    for kw in (dict(), dict(big=True, wide=16), dict(wide=3), dict(rows_per=5), dict(big=True, rows_per=48)):
        assert raster_of(tiny_tiff(raster, n, fname, **kw), fname, n) == raster, kw
    try:
        raster_of(tiny_tiff(raster, n, "geom_90M_n45e085.tif"), fname, n)
        raise AssertionError("tie point mismatch accepted")
    except Bad:
        pass
    h = hist256(raster)
    assert sum(h) == n * n and not any(h[11:])
    assert tile_ok([5, 60, 35] + [0] * 253, total=100) is True
    assert tile_ok([6, 60, 34] + [0] * 253, total=100) is False
    assert tile_ok([0, 61, 39] + [0] * 253, total=100) is False
    assert pick([f"x{i:02d}" for i in range(48)]) == [f"x{i:02d}" for i in range(1, 48, 2)]
    assert corner_of("geom_90M_s10w075.tif") == (-10, -75)
    print("verify selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    v = sp.add_parser("verify"); v.add_argument("--data-dir", required=True); v.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return
    try:
        verify(a.data_dir, a.recipe_dir)
    except Bad as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
