#!/usr/bin/env python3
"""Red Eclipse 2 map octree cube-edge codes -> raw uint8 samples.

Sub-commands:
  build   parse every pinned .mpz, write one sample per map and series, the
          sample index and filtered/<id>/ingest_stats.json
  verify  re-derive every sample independently and check index, manifest,
          floors and degeneracy

Series (one sample per map, cubes in stored depth-first octree order):
  octree_cube_edges_u8   the native uchar edges[12] of each OCTSAV_NORMAL cube,
                         unchanged: edges[0..3] x-parallel, [4..7] y-parallel,
                         [8..11] z-parallel (vertical).  Per-axis statistics
                         are reported in ingest_stats.json only.
"""
import argparse
import hashlib
import json
import os
import statistics
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import re_octree as R  # noqa: E402

DATASET_ID = "github_redeclipse_maps_octree_cube_edge_codes_u8"
SERIES_ID = "octree_cube_edges_u8"
RESOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources.tsv")
VALID = frozenset(v for v in range(256) if (v & 15) <= (v >> 4) <= 8)


def load_resources():
    rows = []
    with open(RESOURCES, encoding="utf-8") as fh:
        for line in fh.read().splitlines()[1:]:
            if not line.strip():
                continue
            kind, name, url, size, sha, ver = line.split("\t")
            rows.append(dict(kind=kind, name=name, url=url, size=int(size), sha1=sha, version=ver))
    return rows


def read_pinned(downloads, row):
    path = os.path.join(downloads, "maps", row["name"])
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) != row["size"]:
        raise SystemExit(f"FATAL: {row['name']} size {len(raw)} != pinned {row['size']}")
    if hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() != row["sha1"]:
        raise SystemExit(f"FATAL: {row['name']} git blob SHA-1 mismatch")
    return raw


def share(hist, n):
    return round(hist[0x80] / n, 6) if n else 0.0


def cmd_build(a):
    rows = [r for r in load_resources() if r["kind"] == "map"]
    if os.path.isdir(a.samples_dir):
        for sub in os.listdir(a.samples_dir):  # rebuild from scratch
            sp = os.path.join(a.samples_dir, sub)
            for fn in os.listdir(sp):
                os.remove(os.path.join(sp, fn))
            os.rmdir(sp)
    os.makedirs(os.path.join(a.samples_dir, SERIES_ID), exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows = []
    per_map = []
    tot_hist = {"x": [0] * 256, "y": [0] * 256, "z": [0] * 256}
    for row in rows:
        mapname = row["name"][:-4]
        raw = read_pinned(a.downloads, row)
        info, edges = R.parse_map(raw)
        if str(info["version"]) != row["version"]:
            raise SystemExit(f"FATAL: {mapname} version {info['version']} != pinned {row['version']}")
        bad = R.invalid_edge_count(edges)
        if bad:
            raise SystemExit(f"FATAL: {mapname} has {bad} edge bytes outside low<=high<=8")
        if info["cubes_normal"] == 0:
            raise SystemExit(f"FATAL: {mapname} has no deformed cubes")
        axis_stats = {}
        groups = {}
        for ax, axname in ((0, "x"), (1, "y"), (2, "z")):
            g = R.axis_group(edges, ax)
            groups[ax] = g
            h = R.histogram(g)
            for v in range(256):
                tot_hist[axname][v] += h[v]
            axis_stats[axname] = dict(values=len(g), share_0x80=share(h, len(g)),
                                      distinct_codes=sum(1 for c in h if c))
        allh = R.histogram(edges)
        entry = dict(map=mapname, resource=row["name"], size_bytes=row["size"], git_blob_sha1=row["sha1"],
                     sha256=hashlib.sha256(raw).hexdigest(), all12_share_0x80=share(allh, len(edges)),
                     axis_stats=axis_stats)
        entry.update(info)
        per_map.append(entry)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{mapname}.u8"
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(edges)
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel, numeric_kind="uint", bit_width=8,
            endianness="little", element_size_bytes=1, sample_size_bytes=len(edges), value_count=len(edges),
            map=mapname, map_version=info["version"], game_version=info["gamever"],
            worldsize=info["worldsize"], cubes_normal=info["cubes_normal"],
            share_0x80=share(allh, len(edges)), distinct_codes=sum(1 for c in allh if c),
            share_0x80_x=axis_stats["x"]["share_0x80"], share_0x80_y=axis_stats["y"]["share_0x80"],
            share_0x80_z=axis_stats["z"]["share_0x80"],
            maptitle=info["maptitle"], mapauthor=info["mapauthor"],
            source_url=row["url"], source_git_blob_sha1=row["sha1"]))
        print(f"map={mapname} v{info['version']} normal_cubes={info['cubes_normal']} "
              f"all0x80={entry['all12_share_0x80']:.3f} "
              f"x0x80={axis_stats['x']['share_0x80']:.3f} y0x80={axis_stats['y']['share_0x80']:.3f} "
              f"z0x80={axis_stats['z']['share_0x80']:.3f} octree_bytes={info['octree_bytes']}")
    with open(a.index, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    overall = {}
    for axname, h in tot_hist.items():
        n = sum(h)
        overall[axname] = dict(values=n, share_0x80=share(h, n), distinct_codes=sum(1 for c in h if c),
                               histogram={f"0x{v:02x}": c for v, c in enumerate(h) if c})
    vc = [r["value_count"] for r in index_rows]
    allhist = [tot_hist["x"][v] + tot_hist["y"][v] + tot_hist["z"][v] for v in range(256)]
    series_summary = {SERIES_ID: dict(samples=len(vc), values=sum(vc), median_values=statistics.median(vc),
                                      min_values=min(vc), max_values=max(vc),
                                      share_0x80=share(allhist, sum(allhist)),
                                      distinct_codes=sum(1 for c in allhist if c))}
    stats = dict(dataset_id=DATASET_ID, maps=len(per_map), overall_axis=overall, series=series_summary,
                 per_map=per_map)
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    for sid, st in series_summary.items():
        print(f"series={sid} samples={st['samples']} values={st['values']} median={st['median_values']} "
              f"share_0x80={st['share_0x80']} (x {overall['x']['share_0x80']}, y {overall['y']['share_0x80']}, "
              f"z {overall['z']['share_0x80']})")
    print(f"build_done maps={len(per_map)}")


def walk_iterative(data, start, worldsize):
    """Independent, stack-based walk of the octree (verify only)."""
    pos = start
    out = bytearray()
    stack = [[8, worldsize >> 1]]
    while stack:
        top = stack[-1]
        if top[0] == 0:
            stack.pop()
            continue
        top[0] -= 1
        size = top[1]
        o = data[pos]
        pos += 1
        kind = o & 7
        if kind == 0:
            if size <= 1:
                raise SystemExit("FATAL: verify walk: children below size 1")
            stack.append([8, size >> 1])
            continue
        if kind == 3:
            out += data[pos:pos + 12]
            pos += 12
        elif kind not in (1, 2):
            raise SystemExit("FATAL: verify walk: bad octsav")
        pos += 12 + (2 if o & 0x40 else 0) + (1 if o & 0x80 else 0)
        if o & 0x20:
            mask = data[pos]
            pos += 2
            for j in range(6):
                if mask & (1 << j):
                    vm, nv = data[pos], data[pos + 1] & 15
                    pos += 2
                    if not nv:
                        continue
                    xyz, nrm = bool(vm & 4), bool(vm & 0x80)
                    if nv == 4 and xyz and vm & 1:
                        pos += 8
                        xyz = False
                    if nrm and vm & 8:
                        pos += 2
                        nrm = False
                    pos += nv * (4 * xyz + 2 * nrm)
    return pos, out


def cmd_verify(a):
    manifest = tomllib.load(open(a.manifest, "rb"))
    rows = [r for r in load_resources() if r["kind"] == "map"]
    index = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_key = {(r["series_id"], r["map"]): r for r in index}
    if len(by_key) != len(index):
        raise SystemExit("FATAL: duplicate index rows")
    if len(index) != len(rows):
        raise SystemExit(f"FATAL: index has {len(index)} rows, expected {len(rows)}")
    seen_digest = {}
    nsamples = 0
    total = 0
    counts = []
    series_hist = [0] * 256
    import gzip
    for row in rows:
        mapname = row["name"][:-4]
        raw = read_pinned(a.downloads, row)
        info, edges = R.parse_map(raw)
        data = gzip.decompress(raw)
        end, edges2 = walk_iterative(data, info["octree_offset"], info["worldsize"])
        if end != info["octree_offset"] + info["octree_bytes"] or bytes(edges2) != bytes(edges):
            raise SystemExit(f"FATAL: {mapname}: independent octree walk disagrees")
        if any(b not in VALID for b in set(edges2)):
            raise SystemExit(f"FATAL: {mapname}: invalid edge code")
        m = len(edges2) // 12
        r = by_key.get((SERIES_ID, mapname))
        if r is None:
            raise SystemExit(f"FATAL: no index row for {mapname}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{mapname}.u8"
        if r["sample_path"] != rel:
            raise SystemExit(f"FATAL: {mapname} sample_path {r['sample_path']}")
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != bytes(edges2):
            raise SystemExit(f"FATAL: {mapname} sample bytes differ from re-derivation")
        n = len(got)
        for k, v in (("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1), ("sample_size_bytes", n),
                     ("value_count", n), ("dataset_id", DATASET_ID), ("cubes_normal", m),
                     ("map_version", info["version"])):
            if r.get(k) != v:
                raise SystemExit(f"FATAL: {mapname} index {k}={r.get(k)!r} expected {v!r}")
        if n != 12 * m:
            raise SystemExit(f"FATAL: {mapname} is not whole 12-byte cube records")
        h = R.histogram(got)
        distinct = sum(1 for c in h if c)
        if distinct < 2:
            raise SystemExit(f"FATAL: {mapname} is constant")
        if r.get("share_0x80") != share(h, n) or r.get("distinct_codes") != distinct:
            raise SystemExit(f"FATAL: {mapname} index statistics differ")
        dg = hashlib.sha256(got).hexdigest()
        if dg in seen_digest:
            raise SystemExit(f"FATAL: {mapname} duplicates {seen_digest[dg]}")
        seen_digest[dg] = mapname
        for v in range(256):
            series_hist[v] += h[v]
        nsamples += 1
        total += n
        counts.append(n)
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    if set(mseries) != {SERIES_ID}:
        raise SystemExit(f"FATAL: manifest series {sorted(mseries)} != [{SERIES_ID}]")
    s = mseries[SERIES_ID]
    if s.get("sample_count") != nsamples or s.get("total_size_bytes") != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {s.get('sample_count')}/"
                         f"{s.get('total_size_bytes')} != realized {nsamples}/{total}")
    if s.get("role") != "primary":
        raise SystemExit(f"FATAL: {SERIES_ID} is not primary")
    med = statistics.median(counts)
    if med < 1000 or total < 10000:
        raise SystemExit(f"FATAL: below floor (median {med}, values {total})")
    distinct = sum(1 for c in series_hist if c)
    if distinct < 20:
        raise SystemExit(f"FATAL: only {distinct} codes used")
    top = max(series_hist) / total
    print(f"series={SERIES_ID} samples={nsamples} values={total} median={med} min={min(counts)} "
          f"distinct_codes={distinct} top_code_share={top:.4f} (0x{series_hist.index(max(series_hist)):02x})")
    print("verify=ok")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        q = sub.add_parser(name)
        q.add_argument("--downloads", required=True)
        q.add_argument("--samples-dir", required=True)
        q.add_argument("--index", required=True)
        q.add_argument("--data-root", required=True)
        if name == "build":
            q.add_argument("--stats", required=True)
        else:
            q.add_argument("--manifest", required=True)
    a = p.parse_args()
    {"build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
