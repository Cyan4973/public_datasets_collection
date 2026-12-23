#!/usr/bin/env python3
"""MegaGlest map files (.gbm/.mgm) -> raw uint8 per-cell layer samples.

Sub-commands:
  build   parse every pinned map, write one sample per map and series, the
          sample index and filtered/<id>/ingest_stats.json
  verify  re-derive every sample independently (layers sliced from the file
          tail, header read field by field) and check index, manifest totals,
          floors and degeneracy

Map file layout (megaglest-source shared_lib/sources/map/map_preview.cpp,
MapPreview::loadFromFile / saveToFile; all little-endian):
  header (536 bytes): int32 version, maxFactions, width, height, heightFactor,
    waterLevel; char title[128]; char author[128]; description union[256]
    (v1: char description[256]; v2: char short_desc[128] + magic, cliffLevel,
    cameraHeight + padding).
  maxFactions x (int32 x, int32 y) start locations
  width*height float32 heights   (j = 0..h-1 outer, i = 0..w-1 inner)
  width*height int8 surfaces     (same order)
  width*height int8 objects      (same order)
  and nothing after.

Series (one sample per map; the cell order is the stored order, row j outer,
column i inner):
  object_resource_codes_u8  object layer, 0 = empty, 1..10 = editor object
                            class, 11..15 = resource (resource index + 10)
  surface_class_codes_u8    surface layer, 1..5 = tileset surface slot
"""
import argparse
import collections
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib

DATASET_ID = "megaglest_data_rts_map_object_resource_surface_codes_u8"
RESOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources.tsv")
HEADER_SIZE = 536
SERIES = {
    "object_resource_codes_u8": (0, 15),
    "surface_class_codes_u8": (1, 5),
}
FLOOR_VALUES = 10_000
FLOOR_MEDIAN = 1_000
NEAR_DUP_THRESHOLD = 0.95  # equal-cell fraction at or above which a layer is a duplicate


def equal_cell_fraction(x, y):
    """Fraction of positions where two equal-length byte layers agree (XOR of
    big integers, then count the zero bytes)."""
    n = len(x)
    if n != len(y) or n == 0:
        raise ValueError("layers of different length")
    d = (int.from_bytes(x, "little") ^ int.from_bytes(y, "little")).to_bytes(n, "little")
    return d.count(0) / n


def load_resources(kind="map"):
    rows = []
    with open(RESOURCES, encoding="utf-8") as fh:
        for line in fh.read().splitlines()[1:]:
            if not line.strip():
                continue
            k, name, repo_path, size, sha = line.split("\t")
            if k == kind:
                rows.append(dict(name=name, repo_path=repo_path, size=int(size), sha1=sha))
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


def cstr(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace").strip()


class MapError(ValueError):
    pass


def parse_map(data):
    """Sequential parse following MapPreview::loadFromFile. Raises MapError."""
    if len(data) < HEADER_SIZE:
        raise MapError(f"file shorter than the {HEADER_SIZE}-byte header")
    version, max_factions, w, h, height_factor, water_level = struct.unpack_from("<6i", data, 0)
    if version not in (1, 2):
        raise MapError(f"version {version} not in (1, 2)")
    if not (1 <= max_factions <= 8):
        raise MapError(f"maxFactions {max_factions} not in 1..8")
    if not (1 <= w <= 4096 and 1 <= h <= 4096):
        raise MapError(f"bad dimensions {w}x{h}")
    n = w * h
    expected = HEADER_SIZE + 8 * max_factions + 6 * n
    if len(data) != expected:
        raise MapError(f"size {len(data)} != 536 + 8*{max_factions} + 6*{w}*{h} = {expected}")
    pos = HEADER_SIZE
    starts = list(struct.unpack_from("<%di" % (2 * max_factions), data, pos))
    pos += 8 * max_factions
    heights = struct.unpack_from("<%df" % n, data, pos)
    pos += 4 * n
    if not all(math.isfinite(x) for x in heights):
        raise MapError("non-finite height value (layer misalignment)")
    surfaces = data[pos:pos + n]
    pos += n
    objects = data[pos:pos + n]
    pos += n
    if pos != len(data):
        raise MapError("trailing bytes")
    for name, layer in (("object_resource_codes_u8", objects), ("surface_class_codes_u8", surfaces)):
        lo, hi = SERIES[name]
        bad = sum(1 for v in layer if v < lo or v > hi)  # bytes: int8 < 0 shows as >= 128
        if bad:
            raise MapError(f"{name}: {bad} cells outside {lo}..{hi} (negative int8 counts as out of range)")
    return dict(
        version=version, max_factions=max_factions, width=w, height=h,
        height_factor=height_factor, water_level=water_level,
        title=cstr(data[24:152]), author=cstr(data[152:280]),
        start_locations=[starts[i:i + 2] for i in range(0, len(starts), 2)],
        height_min=min(heights), height_max=max(heights),
        layers={"object_resource_codes_u8": bytes(objects), "surface_class_codes_u8": bytes(surfaces)},
    )


def layer_stats(layer):
    hist = collections.Counter(layer)
    mode_v, mode_c = hist.most_common(1)[0]
    return dict(
        min=min(layer), max=max(layer), distinct_values=len(hist),
        zero_fraction=round(hist.get(0, 0) / len(layer), 6),
        mode_value=mode_v, mode_fraction=round(mode_c / len(layer), 6),
        histogram={str(k): hist[k] for k in sorted(hist)},
    )


def cmd_build(a):
    rows = load_resources("map")
    if len(rows) != 84:
        raise SystemExit(f"FATAL: expected 84 pinned maps, resources.tsv has {len(rows)}")
    for sid in SERIES:
        sp = os.path.join(a.samples_dir, sid)
        if os.path.isdir(sp):  # rebuild from scratch
            for fn in os.listdir(sp):
                os.remove(os.path.join(sp, fn))
        os.makedirs(sp, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows, per_map = [], []
    totals = {sid: collections.Counter() for sid in SERIES}
    # near-duplicate rule: per series, emitted layers grouped by (h, w), in
    # resources.tsv order; a layer agreeing with an emitted one on
    # >= NEAR_DUP_THRESHOLD of its cells (stored orientation) is skipped
    kept = {sid: collections.defaultdict(list) for sid in SERIES}  # (h, w) -> [(map_file, layer)]
    skipped = {sid: [] for sid in SERIES}
    emitted = {sid: 0 for sid in SERIES}
    for row in rows:
        raw = read_pinned(a.downloads, row)
        stem = os.path.splitext(row["name"])[0]
        try:
            m = parse_map(raw)
        except MapError as e:
            raise SystemExit(f"FATAL: {row['name']}: {e}")
        entry = dict(map_file=row["name"], map_name=stem, version=m["version"],
                     max_factions=m["max_factions"], width=m["width"], height=m["height"],
                     title=m["title"], author_field=m["author"],
                     file_sha256=hashlib.sha256(raw).hexdigest(), series={})
        shape = (m["height"], m["width"])
        for sid in SERIES:
            layer = m["layers"][sid]
            st = layer_stats(layer)
            digest = hashlib.sha256(layer).hexdigest()
            best = None
            for other_name, other in kept[sid][shape]:
                f = equal_cell_fraction(layer, other)
                if best is None or f > best[1]:
                    best = (other_name, f)
            st["max_equal_cell_fraction_vs_emitted"] = round(best[1], 6) if best else None
            if best is not None and best[1] >= NEAR_DUP_THRESHOLD:
                # (near-)identical to a layer already emitted from an earlier
                # map (derived map variant): not emitted again, recorded here
                st["emitted"] = False
                st["duplicate_of"] = best[0]
                entry["series"][sid] = st
                skipped[sid].append(dict(map_file=row["name"], duplicate_of=best[0],
                                         equal_cell_fraction=round(best[1], 6)))
                print(f"  skip {sid}/{row['name']}: {best[1]:.6f} of cells equal to {best[0]}")
                continue
            kept[sid][shape].append((row["name"], layer))
            st["emitted"] = True
            emitted[sid] += 1
            rel = os.path.join("samples", DATASET_ID, sid, stem + ".u8")
            with open(os.path.join(a.data_root, rel), "wb") as fh:
                fh.write(layer)
            totals[sid].update(layer)
            entry["series"][sid] = st
            index_rows.append(dict(
                dataset_id=DATASET_ID, series_id=sid, sample_path=rel,
                numeric_kind="uint", bit_width=8, endianness="little",
                element_size_bytes=1, sample_size_bytes=len(layer), value_count=len(layer),
                sample_shape=[m["height"], m["width"]], sample_axes=["row_j", "column_i"],
                map_file=row["name"], map_version=m["version"], max_factions=m["max_factions"],
                map_title=m["title"], map_author_field=m["author"],
                min=st["min"], max=st["max"], distinct_values=st["distinct_values"],
                zero_fraction=st["zero_fraction"], mode_fraction=st["mode_fraction"],
                sha256=digest,
            ))
        per_map.append(entry)
        print(f"{row['name']}: v{m['version']} {m['width']}x{m['height']} factions={m['max_factions']} "
              f"obj_zero={entry['series']['object_resource_codes_u8']['zero_fraction']:.3f} "
              f"surf_mode={entry['series']['surface_class_codes_u8']['mode_fraction']:.3f}")
    with open(a.index, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = {}
    for sid, hist in totals.items():
        n = sum(hist.values())
        summary[sid] = dict(
            sample_count=emitted[sid], total_values=n,
            skipped_duplicate_layers=skipped[sid],
            histogram={str(k): hist[k] for k in sorted(hist)},
            zero_fraction=round(hist.get(0, 0) / n, 6),
            mode_fraction=round(hist.most_common(1)[0][1] / n, 6),
        )
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(dict(dataset_id=DATASET_ID, series=summary, maps=per_map), fh, indent=1, ensure_ascii=False)
    for sid, s in summary.items():
        print(f"series {sid}: samples={s['sample_count']} values={s['total_values']} "
              f"zero_fraction={s['zero_fraction']} mode_fraction={s['mode_fraction']} hist={s['histogram']}")
    print(f"build ok: {len(index_rows)} samples")


def independent_layers(raw):
    """Second, independent extraction: header fields by explicit offset, layers
    sliced from the end of the file (objects = last w*h bytes)."""
    version = int.from_bytes(raw[0:4], "little", signed=True)
    factions = int.from_bytes(raw[4:8], "little", signed=True)
    w = int.from_bytes(raw[8:12], "little", signed=True)
    h = int.from_bytes(raw[12:16], "little", signed=True)
    n = w * h
    if version not in (1, 2) or len(raw) - HEADER_SIZE - 8 * factions != 6 * n:
        raise SystemExit("FATAL: independent header check failed")
    objects = raw[len(raw) - n:]
    surfaces = raw[len(raw) - 2 * n:len(raw) - n]
    return version, factions, w, h, {"object_resource_codes_u8": objects, "surface_class_codes_u8": surfaces}


def cmd_verify(a):
    manifest = tomllib.load(open(a.manifest, "rb"))
    if manifest.get("dataset_id") != DATASET_ID:
        raise SystemExit("FATAL: manifest dataset_id mismatch")
    mseries = {s["id"]: s for s in manifest["series"]}
    rows = load_resources("map")
    index = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_key = {(r["series_id"], r["map_file"]): r for r in index}
    if len(by_key) != len(index):
        raise SystemExit("FATAL: duplicate index rows")
    if set(r["series_id"] for r in index) != set(SERIES):
        raise SystemExit("FATAL: index series set mismatch")
    if set(mseries) != set(SERIES):
        raise SystemExit("FATAL: manifest series set mismatch")
    agg = {sid: dict(count=0, bytes=0, values=[], hashes=set(), hist=collections.Counter()) for sid in SERIES}
    # independent re-derivation of the near-duplicate skip set: same 0.95 rule,
    # computed by a plain per-cell comparison on the tail-sliced layers
    kept = {sid: collections.defaultdict(list) for sid in SERIES}  # (h, w) -> [(map_file, layer)]
    n_skipped = 0
    for row in rows:
        raw = read_pinned(a.downloads, row)
        version, factions, w, h, layers = independent_layers(raw)
        for sid, (lo, hi) in SERIES.items():
            r = by_key.get((sid, row["name"]))
            lay = bytes(layers[sid])
            dup = None
            for other_name, other in kept[sid][(h, w)]:
                frac = sum(1 for p, q in zip(lay, other) if p == q) / len(lay)
                if frac >= NEAR_DUP_THRESHOLD and (dup is None or frac > dup[1]):
                    dup = (other_name, frac)
            if dup is not None:
                # (near-)identical to an emitted earlier layer: must not be emitted
                if r is not None:
                    raise SystemExit(f"FATAL: {sid}/{row['name']} agrees with {dup[0]} on {dup[1]:.6f} "
                                     f"of cells but is indexed")
                stem = os.path.splitext(row["name"])[0]
                if os.path.exists(os.path.join(a.samples_dir, sid, stem + ".u8")):
                    raise SystemExit(f"FATAL: stale duplicate sample file {sid}/{stem}.u8")
                print(f"  expected skip {sid}/{row['name']} ({dup[1]:.6f} of cells equal to {dup[0]})")
                n_skipped += 1
                continue
            kept[sid][(h, w)].append((row["name"], lay))
            if r is None:
                raise SystemExit(f"FATAL: no index row for {sid}/{row['name']}")
            path = os.path.join(a.data_root, r["sample_path"])
            data = open(path, "rb").read()
            exp = layers[sid]
            if data != exp:
                raise SystemExit(f"FATAL: {r['sample_path']} differs from independent re-derivation")
            if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{sid}/"):
                raise SystemExit(f"FATAL: bad sample_path {r['sample_path']}")
            checks = dict(dataset_id=DATASET_ID, numeric_kind="uint", bit_width=8, endianness="little",
                          element_size_bytes=1, sample_size_bytes=len(data), value_count=w * h,
                          sample_shape=[h, w], map_version=version, max_factions=factions,
                          sha256=hashlib.sha256(data).hexdigest())
            for k, v in checks.items():
                if r.get(k) != v:
                    raise SystemExit(f"FATAL: index {k}={r.get(k)!r} != {v!r} for {r['sample_path']}")
            hist = collections.Counter(data)
            mn, mx = min(hist), max(hist)
            if mn < lo or mx > hi:
                raise SystemExit(f"FATAL: {r['sample_path']} value range {mn}..{mx} outside {lo}..{hi}")
            if r["min"] != mn or r["max"] != mx or r["distinct_values"] != len(hist):
                raise SystemExit(f"FATAL: index statistics mismatch for {r['sample_path']}")
            if abs(r["zero_fraction"] - hist.get(0, 0) / len(data)) > 1e-6:
                raise SystemExit(f"FATAL: zero_fraction mismatch for {r['sample_path']}")
            if len(hist) < 2:
                raise SystemExit(f"FATAL: constant sample {r['sample_path']}")
            if r["sha256"] in agg[sid]["hashes"]:
                raise SystemExit(f"FATAL: duplicate sample content {r['sample_path']}")
            ag = agg[sid]
            ag["hashes"].add(r["sha256"])
            ag["count"] += 1
            ag["bytes"] += len(data)
            ag["values"].append(len(data))
            ag["hist"].update(hist)
    if len(index) != len(rows) * len(SERIES) - n_skipped:
        raise SystemExit(f"FATAL: index has {len(index)} rows, expected {len(rows) * len(SERIES) - n_skipped}")
    # no two emitted samples of one series and shape may agree on >= 0.95 of cells
    by_shape = {sid: collections.defaultdict(list) for sid in SERIES}
    for r in index:
        data = open(os.path.join(a.data_root, r["sample_path"]), "rb").read()
        by_shape[r["series_id"]][tuple(r["sample_shape"])].append((r["map_file"], data))
    worst = {}
    for sid, groups in by_shape.items():
        best = (None, None, 0.0)
        for shape, items in groups.items():
            for i in range(len(items)):
                for k in range(i + 1, len(items)):
                    x, y = items[i][1], items[k][1]
                    frac = sum(1 for p, q in zip(x, y) if p == q) / len(x)
                    if frac >= NEAR_DUP_THRESHOLD:
                        raise SystemExit(f"FATAL: emitted {sid} samples {items[i][0]} and {items[k][0]} "
                                         f"agree on {frac:.6f} of cells")
                    if frac > best[2]:
                        best = (items[i][0], items[k][0], frac)
        worst[sid] = best
        print(f"series {sid}: highest pairwise equal-cell fraction among emitted samples "
              f"{best[2]:.6f} ({best[0]} vs {best[1]})")
    for sid in SERIES:
        on_disk = sorted(os.listdir(os.path.join(a.samples_dir, sid)))
        if len(on_disk) != agg[sid]["count"]:
            raise SystemExit(f"FATAL: {sid} has {len(on_disk)} files on disk, {agg[sid]['count']} indexed")
    total_bytes = 0
    all_sizes = []
    for sid, ag in agg.items():
        ms = mseries[sid]
        if ms.get("role") != "primary":
            raise SystemExit(f"FATAL: {sid} must be role=primary")
        if ms["sample_count"] != ag["count"] or ms["total_size_bytes"] != ag["bytes"]:
            raise SystemExit(f"FATAL: manifest {sid} sample_count/total_size_bytes {ms['sample_count']}/"
                             f"{ms['total_size_bytes']} != realized {ag['count']}/{ag['bytes']}")
        if len(ag["hist"]) < 3:
            raise SystemExit(f"FATAL: {sid} degenerate alphabet {dict(ag['hist'])}")
        total_bytes += ag["bytes"]
        all_sizes += ag["values"]
        print(f"series {sid}: samples={ag['count']} bytes={ag['bytes']} median={statistics.median(ag['values'])} "
              f"hist={dict(sorted(ag['hist'].items()))}")
    med = statistics.median(all_sizes)
    if total_bytes < FLOOR_VALUES or med < FLOOR_MEDIAN:
        raise SystemExit(f"FATAL: below floor (values {total_bytes}, median {med})")
    print(f"verify ok: {len(index)} samples, {total_bytes} primary bytes, median {med} values")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    (cmd_build if a.cmd == "build" else cmd_verify)(a)


if __name__ == "__main__":
    main()
