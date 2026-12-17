#!/usr/bin/env python3
"""3DBAG v2025.09.03 CityJSON tile vertex extraction (pure standard library).

Subcommands
  select      parse tile_index.fgb and print the deterministic tile selection
  check-index re-derive the selection from the local tile_index.fgb and compare
              it (ids and sha256) with sources.tsv
  validate    gzip/JSON/semantic validation of downloaded tiles
  build       emit int32 vertex Z and X samples plus samples.jsonl
  verify      independently re-decode every tile and check every sample
"""
import argparse
import array
import gzip
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "tudelft_3dbag_v20250903_cityjson_vertex_mm_i32"
RELEASE = "v20250903"
CJ_VERSION_META = "v2025.09.03"
URL_BASE = "https://3dbag.fsn1.your-objectstorage.com/" + RELEASE + "/tiles/"
SELECT_N = 640
SCALE = [0.001, 0.001, 0.001]
CRS = "https://www.opengis.net/def/crs/EPSG/0/7415"
I32_MIN, I32_MAX = -(2 ** 31), 2 ** 31 - 1
# series id -> vertex component index; Y (component 1) is intentionally omitted
SERIES = [("vertex_z_mm_i32", 2), ("vertex_x_mm_i32", 0)]


# --------------------------------------------------------------------------
# Minimal FlatGeobuf reader (header columns, packed R-tree leaves, properties)
# --------------------------------------------------------------------------
def _table(buf, pos):
    vt = pos - struct.unpack_from("<i", buf, pos)[0]
    vtlen = struct.unpack_from("<H", buf, vt)[0]

    def off(i):
        if 4 + 2 * i >= vtlen:
            return 0
        return struct.unpack_from("<H", buf, vt + 4 + 2 * i)[0]

    return off


def _deref(buf, pos):
    return pos + struct.unpack_from("<I", buf, pos)[0]


def _string(buf, pos):
    n = struct.unpack_from("<I", buf, pos)[0]
    return buf[pos + 4:pos + 4 + n].decode("utf-8")


def read_fgb(path):
    """Return tile rows in R-tree leaf (Hilbert) order:
    (tile_id, cj_sha256, cj_download, minx, miny, maxx, maxy)."""
    b = open(path, "rb").read()
    if b[:3] != b"fgb" or b[4:7] != b"fgb":
        raise SystemExit("tile index is not a FlatGeobuf file")
    hl = struct.unpack_from("<I", b, 8)[0]
    h = b[12:12 + hl]
    root = struct.unpack_from("<I", h, 0)[0]
    off = _table(h, root)
    fc = struct.unpack_from("<Q", h, root + off(8))[0] if off(8) else 0
    ns = struct.unpack_from("<H", h, root + off(9))[0] if off(9) else 16
    if fc <= 0 or ns < 2:
        raise SystemExit("tile index without features or spatial index")
    # columns
    cols = []
    vpos = _deref(h, root + off(7))
    for i in range(struct.unpack_from("<I", h, vpos)[0]):
        cpos = _deref(h, vpos + 4 + 4 * i)
        coff = _table(h, cpos)
        name = _string(h, _deref(h, cpos + coff(0)))
        ctype = h[cpos + coff(1)] if coff(1) else 0
        cols.append((name, ctype))
    names = [c[0] for c in cols]
    for need in ("tile_id", "cj_sha256", "cj_download"):
        if need not in names:
            raise SystemExit("tile index lacks column %s (has %s)" % (need, names))
    # packed hilbert R-tree size
    n, num = fc, fc
    while n != 1:
        n = (n + ns - 1) // ns
        num += n
    idx_start = 12 + hl
    feat_start = idx_start + 40 * num
    leaf_start = idx_start + 40 * (num - fc)
    rows = []
    for k in range(fc):
        minx, miny, maxx, maxy, foff = struct.unpack_from("<ddddQ", b, leaf_start + 40 * k)
        fs = feat_start + foff
        size = struct.unpack_from("<I", b, fs)[0]
        fb = b[fs + 4:fs + 4 + size]
        froot = struct.unpack_from("<I", fb, 0)[0]
        foffs = _table(fb, froot)
        if not foffs(1):
            raise SystemExit("feature without properties")
        ppos = _deref(fb, froot + foffs(1))
        plen = struct.unpack_from("<I", fb, ppos)[0]
        p = fb[ppos + 4:ppos + 4 + plen]
        props, i = {}, 0
        while i < len(p):
            ci = struct.unpack_from("<H", p, i)[0]
            i += 2
            name, ctype = cols[ci]
            if ctype != 11:  # String
                raise SystemExit("unexpected column type %d for %s" % (ctype, name))
            sl = struct.unpack_from("<I", p, i)[0]
            props[name] = p[i + 4:i + 4 + sl].decode("utf-8")
            i += 4 + sl
        rows.append((props["tile_id"], props["cj_sha256"], props["cj_download"],
                     minx, miny, maxx, maxy))
    return rows


def tile_url(tile_id):
    l, x, y = tile_id.split("/")
    return "%s%s/%s/%s/%s-%s-%s.city.json.gz" % (URL_BASE, l, x, y, l, x, y)


def tile_file(tile_id):
    return tile_id.replace("/", "-") + ".city.json.gz"


def select(rows, n=SELECT_N):
    f = len(rows)
    return [rows[(2 * i + 1) * f // (2 * n)] for i in range(n)]


def read_sources(path):
    out = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            out.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return out


# --------------------------------------------------------------------------
# Tile decoding
# --------------------------------------------------------------------------
def load_tile(path):
    raw = open(path, "rb").read()
    if raw[:2] != b"\x1f\x8b":
        raise ValueError("%s: not a gzip payload" % path)
    d = json.loads(gzip.decompress(raw))
    if d.get("type") != "CityJSON" or d.get("version") != "2.0":
        raise ValueError("%s: not CityJSON 2.0" % path)
    tr = d.get("transform") or {}
    if tr.get("scale") != SCALE:
        raise ValueError("%s: unexpected transform.scale %r" % (path, tr.get("scale")))
    t = tr.get("translate")
    if not (isinstance(t, list) and len(t) == 3 and all(isinstance(v, (int, float)) for v in t)):
        raise ValueError("%s: bad transform.translate" % path)
    md = d.get("metadata") or {}
    if md.get("version") != CJ_VERSION_META or md.get("referenceSystem") != CRS:
        raise ValueError("%s: unexpected metadata version/CRS" % path)
    v = d.get("vertices")
    if not isinstance(v, list) or not v:
        raise ValueError("%s: empty vertex list" % path)
    if not isinstance(d.get("CityObjects"), dict) or not d["CityObjects"]:
        raise ValueError("%s: no CityObjects" % path)
    return d


def components(path, d):
    v = d["vertices"]
    cols = {0: array.array("i"), 2: array.array("i")}
    for vert in v:
        if type(vert) is not list or len(vert) != 3:
            raise ValueError("%s: malformed vertex %r" % (path, vert))
        for c in (0, 1, 2):
            val = vert[c]
            if type(val) is not int or val < I32_MIN or val > I32_MAX:
                raise ValueError("%s: non-int32 vertex component %r" % (path, vert))
        cols[0].append(vert[0])
        cols[2].append(vert[2])
    if sys.byteorder != "little":
        for a in cols.values():
            a.byteswap()
    return cols


def n_buildings(d):
    return sum(1 for o in d["CityObjects"].values() if o.get("type") == "Building")


# --------------------------------------------------------------------------
def cmd_select(a):
    rows = read_fgb(a.fgb)
    sys.stdout.write("tile_id\tlevel\tcj_sha256\turl\n")
    for r in select(rows):
        if r[2] != tile_url(r[0]):
            raise SystemExit("index URL mismatch for %s: %s" % (r[0], r[2]))
        sys.stdout.write("%s\t%s\t%s\t%s\n" % (r[0], r[0].split("/")[0], r[1], r[2]))


def cmd_check_index(a):
    rows = read_fgb(a.fgb)
    ids = [r[0] for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate tile ids in index")
    sel = select(rows)
    src = read_sources(a.sources)
    if len(src) != len(sel):
        raise SystemExit("sources.tsv has %d rows, selection %d" % (len(src), len(sel)))
    for s, r in zip(src, sel):
        if s["tile_id"] != r[0] or s["sha256"] != r[1] or s["url"] != r[2]:
            raise SystemExit("sources.tsv deviates from index selection at %s" % s["tile_id"])
    print("index_ok tiles_in_index=%d selected=%d" % (len(rows), len(sel)))


def cmd_validate(a):
    src = read_sources(a.sources)
    for s in src:
        p = os.path.join(a.download_dir, "tiles", tile_file(s["tile_id"]))
        d = load_tile(p)
        components(p, d)
    print("validated %d tiles" % len(src))


def paths(a):
    root = os.path.join(a.repo_root, a.data_dir)
    return {
        "root": root,
        "dl": os.path.join(root, "downloads", DATASET_ID, "tiles"),
        "samples": os.path.join(root, "samples", DATASET_ID),
        "index": os.path.join(root, "index", DATASET_ID, "samples.jsonl"),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def cmd_build(a):
    P = paths(a)
    src = read_sources(a.sources)
    for sid, _ in SERIES:
        d = os.path.join(P["samples"], sid)
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            if f.endswith(".bin"):
                os.remove(os.path.join(d, f))
    os.makedirs(os.path.dirname(P["index"]), exist_ok=True)
    os.makedirs(P["filtered"], exist_ok=True)
    index_rows, stats = [], []
    for n, s in enumerate(src):
        tid = s["tile_id"]
        p = os.path.join(P["dl"], tile_file(tid))
        d = load_tile(p)
        cols = components(p, d)
        nv = len(d["vertices"])
        st = {"tile_id": tid, "vertices": nv, "buildings": n_buildings(d),
              "translate": d["transform"]["translate"]}
        for sid, c in SERIES:
            arr = cols[c]
            if min(arr) == max(arr):
                raise SystemExit("constant %s in tile %s" % (sid, tid))
            rel = os.path.join("samples", DATASET_ID, sid, tid.replace("/", "-") + ".bin")
            data = arr.tobytes()
            with open(os.path.join(P["root"], rel), "wb") as fh:
                fh.write(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data),
                "value_count": len(arr), "min": min(arr), "max": max(arr),
                "sha256": hashlib.sha256(data).hexdigest(),
                "tile_id": tid, "source_file": tile_file(tid),
                "source_sha256": s["sha256"],
                "transform_scale": SCALE,
                "transform_translate": d["transform"]["translate"],
                "buildings": st["buildings"],
            })
            st[sid] = [min(arr), max(arr)]
        stats.append(st)
        if (n + 1) % 50 == 0:
            print("built %d/%d tiles" % (n + 1, len(src)), flush=True)
    with open(P["index"], "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(index_rows, stats)
    with open(os.path.join(P["filtered"], "tile_stats.json"), "w") as fh:
        json.dump({"summary": summary, "tiles": stats}, fh, indent=1)
    print(json.dumps(summary, indent=1))


def summarize(index_rows, stats):
    out = {"tiles": len(stats)}
    for sid, _ in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        counts = sorted(r["value_count"] for r in rows)
        m = len(counts)
        med = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
        spans = [max(abs(r["min"]), abs(r["max"])) for r in rows]
        out[sid] = {
            "samples": m, "values": sum(counts),
            "bytes": sum(r["sample_size_bytes"] for r in rows),
            "min_values": counts[0], "median_values": med, "max_values": counts[-1],
            "global_min": min(r["min"] for r in rows),
            "global_max": max(r["max"] for r in rows),
            "tiles_fitting_int16": sum(1 for x in spans if x <= 32767),
            "tiles_fitting_int24": sum(1 for x in spans if x <= 8388607),
            "max_abs": max(spans),
            "median_tile_max_abs": sorted(spans)[m // 2],
        }
    return out


def cmd_verify(a):
    P = paths(a)
    src = read_sources(a.sources)
    rows = [json.loads(l) for l in open(P["index"]) if l.strip()]
    expect_keys = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                   "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}
    by = {(r["series_id"], r["tile_id"]): r for r in rows}
    if len(rows) != len(src) * len(SERIES) or len(by) != len(rows):
        raise SystemExit("index has %d rows, expected %d" % (len(rows), len(src) * len(SERIES)))
    listed = set(r["sample_path"] for r in rows)
    for sid, _ in SERIES:
        d = os.path.join(P["samples"], sid)
        on_disk = set(os.path.join("samples", DATASET_ID, sid, f) for f in os.listdir(d))
        if on_disk != set(x for x in listed if "/%s/" % sid in x):
            raise SystemExit("stray or missing sample files in %s" % sid)
    seen_hash = {}
    stats = []
    for n, s in enumerate(src):
        tid = s["tile_id"]
        p = os.path.join(P["dl"], tile_file(tid))
        raw = open(p, "rb").read()
        if hashlib.sha256(raw).hexdigest() != s["sha256"]:
            raise SystemExit("source sha256 mismatch %s" % tid)
        # independent decode path: parse with json, walk vertices with struct packing
        d = json.loads(gzip.decompress(raw).decode("utf-8"))
        assert d["type"] == "CityJSON" and d["version"] == "2.0", tid
        assert d["transform"]["scale"] == SCALE, tid
        verts = d["vertices"]
        ext = d["metadata"]["geographicalExtent"]
        tr = d["transform"]["translate"]
        st = {"tile_id": tid}
        for sid, c in SERIES:
            r = by[(sid, tid)]
            if not expect_keys <= set(r):
                raise SystemExit("index row missing keys %s" % tid)
            if (r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "int" or r["bit_width"] != 32
                    or r["endianness"] != "little" or r["element_size_bytes"] != 4):
                raise SystemExit("bad index metadata %s %s" % (sid, tid))
            vals = [v[c] for v in verts]
            if any(type(x) is not int for x in vals):
                raise SystemExit("non-integer vertex component %s" % tid)
            expect = struct.pack("<%di" % len(vals), *vals)
            got = open(os.path.join(P["root"], r["sample_path"]), "rb").read()
            if got != expect:
                raise SystemExit("sample bytes differ from source %s %s" % (sid, tid))
            if (r["value_count"] != len(vals) or r["sample_size_bytes"] != len(got)
                    or r["min"] != min(vals) or r["max"] != max(vals)
                    or r["sha256"] != hashlib.sha256(got).hexdigest()
                    or r["transform_translate"] != tr):
                raise SystemExit("index row inconsistent %s %s" % (sid, tid))
            if min(vals) == max(vals):
                raise SystemExit("constant sample %s %s" % (sid, tid))
            # dequantized coordinates must sit inside the tile's declared extent
            lo, hi = ext[c] , ext[c + 3]
            tol = 0.01
            if min(vals) * 0.001 + tr[c] < lo - tol or max(vals) * 0.001 + tr[c] > hi + tol:
                raise SystemExit("dequantized %s outside geographicalExtent in %s" % (sid, tid))
            h = r["sha256"]
            if h in seen_hash:
                raise SystemExit("duplicate sample %s == %s" % (r["sample_path"], seen_hash[h]))
            seen_hash[h] = r["sample_path"]
            st[sid] = len(set(vals))
        stats.append(st)
        if (n + 1) % 100 == 0:
            print("verified %d/%d tiles" % (n + 1, len(src)), flush=True)
    for sid, _ in SERIES:
        distinct = sorted(st[sid] for st in stats)
        print("series=%s median_distinct_per_tile=%d min_distinct=%d"
              % (sid, distinct[len(distinct) // 2], distinct[0]))
    if a.manifest:
        check_manifest(a.manifest, rows)
    summary = summarize(rows, [{}] * len(src))
    print(json.dumps(summary, indent=1))
    for sid, _ in SERIES:
        if summary[sid]["median_values"] < 1000:
            raise SystemExit("median sample below floor for %s" % sid)


def check_manifest(path, rows):
    import tomllib
    m = tomllib.load(open(path, "rb"))
    for ser in m["series"]:
        rs = [r for r in rows if r["series_id"] == ser["id"]]
        if ser["sample_count"] != len(rs):
            raise SystemExit("manifest sample_count mismatch for %s: %d vs %d"
                             % (ser["id"], ser["sample_count"], len(rs)))
        tot = sum(r["sample_size_bytes"] for r in rs)
        if ser["total_size_bytes"] != tot:
            raise SystemExit("manifest total_size_bytes mismatch for %s: %d vs %d"
                             % (ser["id"], ser["total_size_bytes"], tot))
    print("manifest_ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select"); s.add_argument("--fgb", required=True)
    s = sub.add_parser("check-index"); s.add_argument("--fgb", required=True); s.add_argument("--sources", required=True)
    s = sub.add_parser("validate"); s.add_argument("--download-dir", required=True); s.add_argument("--sources", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        s.add_argument("--manifest")
    a = ap.parse_args()
    {"select": cmd_select, "check-index": cmd_check_index, "validate": cmd_validate,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
