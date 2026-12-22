#!/usr/bin/env python3
"""Geobasis NRW LoD2 CityGML tiles -> per-tile float64 vertex-easting samples.

Pure standard library. Subcommands:

  select       derive the pinned tile selection from a local index.json
  check-live   compare the pinned sources.tsv against a freshly fetched index.json
  check-tile   validate one downloaded file is a CityGML CityModel (download.sh)
  build        parse every pinned tile with xml.etree iterparse, emit samples + index
  verify       independently re-derive every sample with a regex scanner and compare

Kept geometry: every gml:posList / gml:pos whose parent is gml:LinearRing inside
gml:Polygon (exterior or interior) inside bldg:lod2MultiSurface of a
bldg:WallSurface, bldg:RoofSurface or bldg:GroundSurface that is a direct
bldg:boundedBy child of a bldg:Building or bldg:BuildingPart.

Known excluded geometry (counted, not emitted): bldg:ClosureSurface rings
(virtual surfaces) and bldg:lod2TerrainIntersection LineStrings. Any other
coordinate-bearing element (posList, pos, coordinates, coord) anywhere in the
tile is a fatal error, as is any inline geometry under bldg:lod2Solid.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "geobasis_nrw_lod2_citygml_building_vertex_easting_f64"
SERIES_ID = "vertex_easting_f64"
BASE_URL = "https://www.opengeodata.nrw.de/produkte/geobasis/3dg/lod2_gml/lod2_gml/"
INDEX_DATASET_NAME = "3d-gm_lod2_kacheln"
EXPECTED_SRS = "urn:adv:crs:ETRS89_UTM32*DE_DHHN2016_NH"
MIN_TILE_BYTES = 1_000_000
STRIDE = 100
EXPECTED_TILES = 214
EASTING_MIN = 250_000.0
EASTING_MAX = 600_000.0
MIN_VALUES_PER_TILE = 1_000

GML = "http://www.opengis.net/gml"
BLDG = "http://www.opengis.net/citygml/building/1.0"
CORE = "http://www.opengis.net/citygml/1.0"
XLINK = "http://www.w3.org/1999/xlink"
ROOT_TAG = f"{{{CORE}}}CityModel"

KEPT_SURFACES = {"WallSurface", "RoofSurface", "GroundSurface"}
EXCLUDED_SURFACES = {"ClosureSurface"}
COORD_TAGS = {f"{{{GML}}}posList", f"{{{GML}}}pos", f"{{{GML}}}coordinates", f"{{{GML}}}coord"}
TOKEN_RE = re.compile(r"-?\d+(?:\.\d+)?\Z")
SOURCES_HEADER = ["name", "size_bytes", "timestamp", "etag", "sha256", "url"]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- sources

def load_index(path: Path) -> list[dict]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    sets = [d for d in doc.get("datasets", []) if d.get("name") == INDEX_DATASET_NAME]
    if len(sets) != 1:
        die(f"index.json: expected one dataset named {INDEX_DATASET_NAME}, got {len(sets)}")
    files = sets[0]["files"]
    if len(files) < 30_000:
        die(f"index.json lists only {len(files)} files; expected about 35,000")
    for f in files:
        if not re.fullmatch(r"LoD2_32_\d{3}_\d{4}_1_NW\.gml", f["name"]):
            die(f"index.json: unexpected file name {f['name']!r}")
        f["size"] = int(f["size"])
    return files


def derive_selection(files: list[dict]) -> list[dict]:
    big = sorted((f for f in files if f["size"] >= MIN_TILE_BYTES), key=lambda f: f["name"])
    return big[::STRIDE]


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != SOURCES_HEADER:
        die(f"{path}: bad header {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        vals = line.split("\t")
        if len(vals) != len(header):
            die(f"{path}: bad row {line!r}")
        row = dict(zip(header, vals))
        row["size_bytes"] = int(row["size_bytes"])
        if row["url"] != BASE_URL + row["name"]:
            die(f"{path}: url mismatch for {row['name']}")
        rows.append(row)
    names = [r["name"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        die(f"{path}: names not strictly sorted")
    if len(rows) != EXPECTED_TILES:
        die(f"{path}: expected {EXPECTED_TILES} tiles, got {len(rows)}")
    return rows


def cmd_select(args) -> None:
    files = load_index(Path(args.index))
    sel = derive_selection(files)
    etags = {}
    if args.etags:
        for line in Path(args.etags).read_text().splitlines():
            if line.strip():
                name, etag = line.split("\t")
                etags[name] = etag
    sha = {}
    if args.sources_old and Path(args.sources_old).exists():
        for r in load_sources(Path(args.sources_old)):
            sha[r["name"]] = r["sha256"]
    out = ["\t".join(SOURCES_HEADER)]
    for f in sel:
        out.append("\t".join([f["name"], str(f["size"]), f["timestamp"], etags.get(f["name"], ""),
                              sha.get(f["name"], ""), BASE_URL + f["name"]]))
    Path(args.out).write_text("\n".join(out) + "\n", encoding="utf-8")
    total = sum(f["size"] for f in sel)
    print(f"index_files={len(files)} ge_1MB={sum(1 for f in files if f['size'] >= MIN_TILE_BYTES)} "
          f"selected={len(sel)} selected_bytes={total} max_bytes={max(f['size'] for f in sel)}")


def cmd_check_live(args) -> None:
    files = load_index(Path(args.index))
    live = {f["name"]: f for f in files}
    rows = load_sources(Path(args.sources))
    problems = []
    for r in rows:
        f = live.get(r["name"])
        if f is None:
            problems.append(f"{r['name']}: no longer listed")
        elif f["size"] != r["size_bytes"] or f["timestamp"] != r["timestamp"]:
            problems.append(f"{r['name']}: pinned size={r['size_bytes']} ts={r['timestamp']} "
                            f"live size={f['size']} ts={f['timestamp']}")
    if problems:
        for p in problems[:30]:
            print("REPUBLISHED " + p, file=sys.stderr)
        die(f"{len(problems)} pinned tiles differ from the live Geobasis NRW index.json: the provider "
            "republished the LoD2 tiles. Re-run discover.sh to re-pin sources.tsv (sizes, timestamps, "
            "ETags) and clear the sha256 column, then rebuild.")
    rederived = [f["name"] for f in derive_selection(files)]
    same = rederived == [r["name"] for r in rows]
    print(f"live_index_files={len(files)} pinned_tiles_ok={len(rows)} rederived_selection_matches={same}")


def cmd_check_tile(args) -> None:
    path = Path(args.file)
    with path.open("rb") as fh:
        head = fh.read(4096)
        fh.seek(max(0, path.stat().st_size - 256))
        tail = fh.read()
    if not head.startswith(b"<?xml"):
        die(f"{path.name}: not an XML document")
    m = re.search(rb"<([A-Za-z0-9_]+:)?CityModel\b", head)
    if not m or CORE.encode() not in head:
        die(f"{path.name}: root element is not a CityGML 1.0 CityModel")
    if not re.search(rb"</([A-Za-z0-9_]+:)?CityModel>\s*\Z", tail):
        die(f"{path.name}: truncated (no closing CityModel tag)")
    if EXPECTED_SRS.encode() not in head:
        die(f"{path.name}: envelope srsName {EXPECTED_SRS} not found in header")


# ---------------------------------------------------------------- build parser (iterparse)

def local(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, name = tag[1:].split("}", 1)
        return ns, name
    return "", tag


def parse_tokens(text: str, where: str) -> list[str]:
    toks = text.split()
    if not toks or len(toks) % 3:
        die(f"{where}: coordinate token count {len(toks)} is not a positive multiple of 3")
    return toks


def extract_iterparse(path: Path) -> tuple[list[float], dict]:
    """Return kept eastings in file order and tile statistics."""
    stats = {"kept_rings": 0, "kept_vertices": 0, "closure_rings": 0, "terrain_curves": 0,
             "interior_rings": 0, "open_rings": 0, "pos_elements": 0, "surfaces": {},
             "buildings": 0, "building_parts": 0, "max_decimals": 0}
    east: list[float] = []
    stack: list[tuple[str, str]] = []
    root_seen = False
    pos_ring: list[str] | None = None  # tokens of a gml:pos based LinearRing
    for ev, el in ET.iterparse(path, events=("start", "end")):
        if ev == "start":
            ns, name = local(el.tag)
            if not root_seen:
                if el.tag != ROOT_TAG:
                    die(f"{path.name}: root is {el.tag}, expected {ROOT_TAG}")
                root_seen = True
            srs = el.get("srsName")
            if srs is not None and srs != EXPECTED_SRS:
                die(f"{path.name}: srsName {srs!r} != {EXPECTED_SRS!r}")
            if ns == GML and name == "LinearRing":
                pos_ring = []
            stack.append((ns, name))
            continue
        ns, name = stack.pop()
        if el.tag in COORD_TAGS:
            dim = el.get("srsDimension")
            parent = stack[-1] if stack else ("", "")
            where = f"{path.name}:{'/'.join(n for _, n in stack[-8:])}/{name}"
            if name in ("coordinates", "coord"):
                die(f"{where}: unsupported legacy gml:{name} geometry")
            if name == "posList" and dim != "3":
                die(f"{where}: srsDimension={dim!r}, expected '3'")
            if name == "pos" and dim not in (None, "3"):
                die(f"{where}: srsDimension={dim!r}, expected '3'")
            kind = classify_path(stack, parent)
            if kind is None:
                die(f"{where}: coordinate element in an unexpected context")
            if kind == "terrain":
                if name != "posList":
                    die(f"{where}: unexpected gml:pos in terrain intersection")
                stats["terrain_curves"] += 1
            elif kind in ("kept", "closure"):
                toks = parse_tokens(el.text or "", where)
                if name == "pos":
                    if len(toks) != 3:
                        die(f"{where}: gml:pos must hold exactly one 3-D vertex")
                    stats["pos_elements"] += 1
                    pos_ring.extend(toks)
                elif pos_ring:
                    die(f"{where}: LinearRing mixes gml:pos and gml:posList")
                else:
                    finish_ring(toks, kind, stack, east, stats, where)
                    pos_ring = None
            el.clear()
        elif ns == GML and name == "LinearRing":
            if pos_ring:  # ring made of gml:pos children
                kind = classify_path(stack + [(GML, "LinearRing")], (GML, "LinearRing"))
                finish_ring(pos_ring, kind, stack + [(GML, "LinearRing")], east, stats,
                            f"{path.name}:LinearRing(pos)")
            pos_ring = None
        elif ns == BLDG and name in ("WallSurface", "RoofSurface", "GroundSurface", "ClosureSurface"):
            stats["surfaces"][name] = stats["surfaces"].get(name, 0) + 1
        elif ns == BLDG and name == "Building":
            stats["buildings"] += 1
        elif ns == BLDG and name == "BuildingPart":
            stats["building_parts"] += 1
        elif ns == CORE and name == "cityObjectMember":
            el.clear()
    if not root_seen:
        die(f"{path.name}: empty document")
    return east, stats


def classify_path(stack: list[tuple[str, str]], parent: tuple[str, str]) -> str | None:
    names = [n for _, n in stack]
    if "lod2Solid" in names:
        return None  # inline solid geometry would duplicate boundedBy rings
    if parent == (GML, "LineString"):
        if len(stack) >= 4 and stack[-4] == (BLDG, "lod2TerrainIntersection") \
                and stack[-3] == (GML, "MultiCurve") and stack[-2] == (GML, "curveMember"):
            return "terrain"
        return None
    if parent != (GML, "LinearRing"):
        return None
    # .../(Building|BuildingPart)/boundedBy/<Surface>/lod2MultiSurface/MultiSurface/
    #     surfaceMember/Polygon/(exterior|interior)/LinearRing
    # stack[-1] is the LinearRing (parent); index ancestors from the right
    if len(stack) < 9:
        return None
    owner, bb, surf, lms, ms, sm, poly, ext = stack[-9], stack[-8], stack[-7], stack[-6], \
        stack[-5], stack[-4], stack[-3], stack[-2]
    if owner not in ((BLDG, "Building"), (BLDG, "BuildingPart")):
        return None
    if bb != (BLDG, "boundedBy") or lms != (BLDG, "lod2MultiSurface") or ms != (GML, "MultiSurface") \
            or sm != (GML, "surfaceMember") or poly != (GML, "Polygon") \
            or ext not in ((GML, "exterior"), (GML, "interior")):
        return None
    if surf[0] != BLDG:
        return None
    if surf[1] in KEPT_SURFACES:
        return "kept"
    if surf[1] in EXCLUDED_SURFACES:
        return "closure"
    return None


def finish_ring(toks: list[str], kind: str, stack, east: list[float], stats: dict, where: str) -> None:
    if kind == "closure":
        stats["closure_rings"] += 1
        return
    if len(toks) < 12:
        die(f"{where}: ring has fewer than 4 vertices")
    for t in toks:
        if not TOKEN_RE.match(t):
            die(f"{where}: malformed decimal token {t!r}")
    if toks[:3] != toks[-3:]:
        stats["open_rings"] += 1
    if stack[-2] == (GML, "interior"):
        stats["interior_rings"] += 1
    for t in toks[0::3]:
        d = len(t) - t.index(".") - 1 if "." in t else 0
        if d > stats["max_decimals"]:
            stats["max_decimals"] = d
        v = float(t)
        if not (EASTING_MIN <= v <= EASTING_MAX) or not math.isfinite(v):
            die(f"{where}: easting {t} outside the NRW UTM32 range")
        east.append(v)
    stats["kept_rings"] += 1
    stats["kept_vertices"] += len(toks) // 3


# ---------------------------------------------------------------- verify parser (regex)

SCAN_RE = re.compile(
    r"<(/?)bldg:(WallSurface|RoofSurface|GroundSurface|ClosureSurface|lod2TerrainIntersection|lod2Solid)\b[^>]*>"
    r"|<gml:posList\b([^>]*)>([^<]*)</gml:posList>"
    r"|<gml:pos\b(?!List)([^>]*)>([^<]*)</gml:pos>"
    r"|</gml:LinearRing>"
    r"|<gml:(coordinates|coord)\b"
)
SRS_RE = re.compile(r'srsName="([^"]*)"')


def extract_regex(path: Path) -> tuple[list[float], dict]:
    text = path.read_text(encoding="utf-8")
    head = text[:4096]
    if f'xmlns:gml="{GML}"' not in head or f'xmlns:bldg="{BLDG}"' not in head \
            or f'xmlns:core="{CORE}"' not in head or "<core:CityModel" not in head:
        die(f"{path.name}: namespace prefixes differ from the gml/bldg/core convention")
    for srs in set(SRS_RE.findall(text)):
        if srs != EXPECTED_SRS:
            die(f"{path.name}: srsName {srs!r}")
    east: list[float] = []
    surf: str | None = None
    terrain = solid = 0
    counts = {"kept_rings": 0, "closure_rings": 0, "terrain_curves": 0}
    pos_buf: list[str] = []
    for m in SCAN_RE.finditer(text):
        g = m.groups()
        if g[1]:
            closing = g[0] == "/"
            tag = g[1]
            if tag == "lod2TerrainIntersection":
                terrain += -1 if closing else 1
            elif tag == "lod2Solid":
                solid += -1 if closing else 1
            else:
                if m.group(0).endswith("/>"):
                    continue
                surf = None if closing else tag
            continue
        if g[6]:
            die(f"{path.name}: legacy gml:{g[6]}")
        if m.group(0) == "</gml:LinearRing>":
            if pos_buf:
                emit_regex(pos_buf, surf, east, counts, path)
                pos_buf = []
            continue
        if g[2] is not None and m.group(0).startswith("<gml:posList"):
            attrs, body = g[2], g[3]
            if 'srsDimension="3"' not in attrs:
                die(f"{path.name}: posList without srsDimension=3")
            if solid:
                die(f"{path.name}: inline posList inside lod2Solid")
            if terrain:
                counts["terrain_curves"] += 1
                continue
            if surf is None:
                die(f"{path.name}: posList outside a boundary surface")
            emit_regex(body.split(), surf, east, counts, path)
            continue
        if g[4] is not None:
            if solid or terrain or surf is None:
                die(f"{path.name}: gml:pos outside a boundary-surface ring")
            pos_buf.extend(g[5].split())
    return east, counts


def emit_regex(toks: list[str], surf: str, east: list[float], counts: dict, path: Path) -> None:
    if not toks or len(toks) % 3:
        die(f"{path.name}: ring token count {len(toks)}")
    if surf == "ClosureSurface":
        counts["closure_rings"] += 1
        return
    counts["kept_rings"] += 1
    east.extend(float(t) for t in toks[0::3])


# ---------------------------------------------------------------- build / verify

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_source(row: dict, tile: Path, ledger: dict) -> str:
    if not tile.exists():
        die(f"missing download {tile}")
    if tile.stat().st_size != row["size_bytes"]:
        die(f"{tile.name}: size {tile.stat().st_size} != pinned {row['size_bytes']}")
    digest = sha256_file(tile)
    want = row["sha256"] or ledger.get(row["name"], "")
    if want and digest != want:
        die(f"{tile.name}: sha256 {digest} != pinned {want}")
    return digest


def load_ledger(path: Path) -> dict:
    out = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                name, digest = line.split("\t")[:2]
                out[name] = digest
    return out


def paths(args):
    data = Path(args.data_dir)
    dl = data / "downloads" / DATASET_ID
    return data, dl / "tiles", data / "samples" / DATASET_ID / SERIES_ID, \
        data / "index" / DATASET_ID, data / "filtered" / DATASET_ID, dl / "tile_sha256.tsv"


def pack(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def cmd_build(args) -> None:
    data, tiles, out_dir, index_dir, filt_dir, ledger_path = paths(args)
    rows = load_sources(Path(args.sources))
    ledger = load_ledger(ledger_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows, tile_stats = [], []
    totals = {"values": 0, "bytes": 0, "closure_rings": 0, "terrain_curves": 0, "open_rings": 0,
              "interior_rings": 0, "pos_elements": 0, "integer_metre": 0, "f32_exact": 0}
    for i, row in enumerate(rows):
        tile = tiles / row["name"]
        digest = check_source(row, tile, ledger)
        east, st = extract_iterparse(tile)
        if len(east) < MIN_VALUES_PER_TILE:
            die(f"{row['name']}: only {len(east)} kept vertices")
        raw = pack(east)
        stored = struct.unpack(f"<{len(east)}d", raw)
        lo, hi = min(stored), max(stored)
        if lo == hi:
            die(f"{row['name']}: constant easting series")
        stem = row["name"][:-4]
        out = out_dir / f"{stem}.bin"
        out.write_bytes(raw)
        integer_m = sum(1 for v in stored if v == int(v))
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        rel = out.relative_to(data).as_posix()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(raw),
            "value_count": len(east), "min": lo, "max": hi,
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
            "source_file": row["name"], "source_size_bytes": row["size_bytes"],
            "source_sha256": digest, "source_timestamp": row["timestamp"],
            "kept_rings": st["kept_rings"],
        })
        st.update({"name": row["name"], "values": len(east), "distinct": len(set(stored)),
                   "integer_metre": integer_m, "f32_exact": f32_exact, "min": lo, "max": hi})
        tile_stats.append(st)
        totals["values"] += len(east)
        totals["bytes"] += len(raw)
        for k in ("closure_rings", "terrain_curves", "open_rings", "interior_rings", "pos_elements"):
            totals[k] += st[k]
        totals["integer_metre"] += integer_m
        totals["f32_exact"] += f32_exact
        print(f"[{i + 1}/{len(rows)}] {row['name']} rings={st['kept_rings']} values={len(east)} "
              f"closure={st['closure_rings']} terrain={st['terrain_curves']} min={lo} max={hi}", flush=True)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    totals.update({"samples": len(index_rows), "median_values": counts[len(counts) // 2],
                   "min_values": counts[0], "max_values": counts[-1]})
    (filt_dir / "tile_stats.json").write_text(json.dumps({"totals": totals, "tiles": tile_stats},
                                                         indent=1, sort_keys=True))
    print("totals " + json.dumps(totals, sort_keys=True))


def cmd_verify(args) -> None:
    data, tiles, out_dir, index_dir, filt_dir, ledger_path = paths(args)
    rows = load_sources(Path(args.sources))
    ledger = load_ledger(ledger_path)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    idx = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(idx) != len(rows):
        die(f"index rows {len(idx)} != pinned tiles {len(rows)}")
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    expected = sorted(r["name"][:-4] + ".bin" for r in rows)
    if on_disk != expected:
        die("sample directory content differs from the pinned tile list")
    total_values = total_bytes = 0
    hashes = set()
    for row, ir in zip(rows, idx):
        tile = tiles / row["name"]
        check_source(row, tile, ledger)
        east, counts = extract_regex(tile)
        raw = pack(east)
        sample = data / ir["sample_path"]
        got = sample.read_bytes()
        if ir["source_file"] != row["name"] or ir["dataset_id"] != DATASET_ID or ir["series_id"] != SERIES_ID:
            die(f"{row['name']}: index identity mismatch")
        if got != raw:
            die(f"{row['name']}: sample bytes differ from the independent regex re-derivation "
                f"(sample {len(got) // 8} values, re-derived {len(east)})")
        if counts["kept_rings"] != ir["kept_rings"]:
            die(f"{row['name']}: ring count mismatch {counts['kept_rings']} vs {ir['kept_rings']}")
        stored = struct.unpack(f"<{len(got) // 8}d", got)
        if len(stored) < MIN_VALUES_PER_TILE or min(stored) == max(stored):
            die(f"{row['name']}: degenerate sample")
        if any(not math.isfinite(v) or not (EASTING_MIN <= v <= EASTING_MAX) for v in stored):
            die(f"{row['name']}: non-finite or out-of-range easting")
        if len(set(stored)) < 100:
            die(f"{row['name']}: fewer than 100 distinct eastings")
        for k, v in (("numeric_kind", "float"), ("bit_width", 64), ("endianness", "little"),
                     ("element_size_bytes", 8), ("float_format", "ieee754"),
                     ("sample_size_bytes", len(got)), ("value_count", len(stored)),
                     ("min", min(stored)), ("max", max(stored)),
                     ("sample_sha256", hashlib.sha256(got).hexdigest())):
            if ir.get(k) != v:
                die(f"{row['name']}: index field {k}={ir.get(k)!r} != {v!r}")
        if ir["sample_sha256"] in hashes:
            die(f"{row['name']}: duplicate sample content")
        hashes.add(ir["sample_sha256"])
        total_values += len(stored)
        total_bytes += len(got)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        die("manifest must declare exactly one vertex_easting_f64 series")
    s = series[0]
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(idx)}/{total_bytes}")
    counts_sorted = sorted(r["value_count"] for r in idx)
    median = counts_sorted[len(counts_sorted) // 2]
    if total_values < 10_000 or median < 1_000 or total_bytes > 1_000_000_000:
        die("acceptance floor/cap violated")
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select"); p.add_argument("--index", required=True); p.add_argument("--out", required=True)
    p.add_argument("--etags"); p.add_argument("--sources-old")
    p = sub.add_parser("check-live"); p.add_argument("--index", required=True); p.add_argument("--sources", required=True)
    p = sub.add_parser("check-tile"); p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("extract"); p.add_argument("--file", required=True); p.add_argument("--parser", default="both")
    args = ap.parse_args()
    if args.cmd == "extract":
        a, st = extract_iterparse(Path(args.file))
        b, cnt = extract_regex(Path(args.file))
        print(json.dumps({"iterparse_values": len(a), "regex_values": len(b), "equal": pack(a) == pack(b),
                          "stats": st, "regex_counts": cnt}, sort_keys=True))
        return
    {"select": cmd_select, "check-live": cmd_check_live, "check-tile": cmd_check_tile,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
