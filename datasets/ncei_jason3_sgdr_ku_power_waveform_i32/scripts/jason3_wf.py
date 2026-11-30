#!/usr/bin/env python3
"""Jason-3 S-GDR (GDR-G) Ku-band 20 Hz power waveform extraction.

Pure standard library.  HDF5 metadata navigation (superblock, groups,
attributes, dataset messages, version-1 chunk B-tree) uses the repository's
existing reader ``datasets/cloudnet_lindenberg_chm15k_beta_raw_f32/scripts/
h5lite.py``; this module adds the deflate-only chunk reassembly for the
``/data_20/ku/power_waveform`` (n_20hz x 104, int32) variable, validation,
build and an independent verify path.

Commands:
  selftest                       synthetic tests of the tiling/B-tree code
  discover-select --lists DIR    selection rule used by discover.sh
  discover-probe ...             row count + attrs from head/tail ranges
  check-file --sources S --file F --name N   download-time validation
  build --sources S --downloads D --data-root R --manifest M
  verify --sources S --downloads D --data-root R --manifest M
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
H5LITE_DIR = REPO_ROOT / "datasets" / "cloudnet_lindenberg_chm15k_beta_raw_f32" / "scripts"
sys.path.insert(0, str(H5LITE_DIR))
import h5lite  # noqa: E402

DATASET_ID = "ncei_jason3_sgdr_ku_power_waveform_i32"
SERIES_ID = "jason3_sgdr_ku_power_waveform_i32"
GATES = 104
FILL = 2147483647
CHUNK_GATES = 35
DEFLATE_FILTERS = [(1, 1, (6,))]
# Datatype message: class 0 (fixed point) version 1, flags 0x08 (signed,
# little-endian), size 4, bit offset 0, precision 32.
INT32_LE_DATATYPE = bytes.fromhex("100800000400000000002000")
GLOBAL_PINS = {
    "mission_name": "Jason-3",
    "altimeter_sensor_name": "Poseidon-3B",
    "institution": "CNES",
    "title": "GDR - Expertise dataset",
    "source": "Processing Baseline G v1.01",
    "references": "L1 library=V6.2, L2 library=V7.3p2, Processing Pilot=7.2.0",
}
VAR_PINS = {
    "_FillValue": [FILL],
    "scale_factor": [0.001],
    "units": "count",
    "long_name": "Ku band waveform samples",
}
FILENAME_RE = re.compile(r"^JA3_GPS_2PgP(\d{3})_(\d{3})_\d{8}_\d{6}_\d{8}_\d{6}\.nc$")
N_SELECT = 24
MIN_CYCLE = 614
PASSES_PER_CYCLE = 254
# Per-sample acceptance rules (shared by build, verify and check-file).
MAX_FILL_ROW_FRACTION = 0.02
MAX_ZERO_FRACTION = 0.5
MIN_DISTINCT = 2000
MIN_UPPER_FRACTION = 0.01  # share of non-fill values > 65535
MIN_ROWS = 40000
MAX_ROWS = 80000


class RecipeError(RuntimeError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# --------------------------------------------------------------- sources.tsv
def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    want = ["cycle", "pass", "filename", "size", "etag", "last_modified", "n_rows", "sha256"]
    if header != want:
        fail(f"sources.tsv header {header} != {want}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != len(want):
            fail(f"bad sources.tsv line: {line!r}")
        row = dict(zip(want, parts))
        row["cycle"] = int(row["cycle"])
        row["pass"] = int(row["pass"])
        row["size"] = int(row["size"])
        row["n_rows"] = int(row["n_rows"])
        m = FILENAME_RE.match(row["filename"])
        if not m or int(m.group(1)) != row["cycle"] or int(m.group(2)) != row["pass"]:
            fail(f"filename {row['filename']} does not match cycle/pass or 2PgP S-GDR naming")
        if row["sha256"] == "-":
            row["sha256"] = ""
        if row["sha256"] and not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            fail(f"bad sha256 pin for {row['filename']}")
        rows.append(row)
    if len(rows) != N_SELECT:
        fail(f"sources.tsv has {len(rows)} rows, expected {N_SELECT}")
    if len({(r["cycle"], r["pass"]) for r in rows}) != len(rows):
        fail("duplicate cycle/pass in sources.tsv")
    return rows


def sample_name(row: dict) -> str:
    return f"c{row['cycle']:03d}_p{row['pass']:03d}.i32"


# ------------------------------------------------------------ discover helpers
def select_from_lists(lists: dict[int, list[str]]) -> list[tuple[int, int, str]]:
    complete = sorted(c for c, files in lists.items()
                      if c >= MIN_CYCLE and len(set(files)) == PASSES_PER_CYCLE)
    if len(complete) < N_SELECT:
        fail(f"only {len(complete)} complete cycles >= {MIN_CYCLE}")
    out = []
    for k in range(N_SELECT):
        cycle = complete[round(k * (len(complete) - 1) / (N_SELECT - 1))]
        pass_no = 1 + (53 * k) % PASSES_PER_CYCLE
        names = [f for f in set(lists[cycle]) if f.startswith(f"JA3_GPS_2PgP{cycle:03d}_{pass_no:03d}_")]
        if len(names) != 1:
            fail(f"cycle {cycle} pass {pass_no}: {len(names)} files")
        out.append((cycle, pass_no, names[0]))
    return out


def cmd_discover_select(args) -> None:
    lists = {}
    for p in sorted(Path(args.lists).glob("*.html")):
        names = re.findall(r'href="(JA3_[A-Za-z0-9_]+\.nc)"', p.read_text(errors="replace"))
        lists[int(p.stem)] = [n for n in names if FILENAME_RE.match(n)]
    for cycle, pass_no, name in select_from_lists(lists):
        print(f"{cycle}\t{pass_no}\t{name}")


def cmd_discover_probe(args) -> None:
    head = Path(args.head).read_bytes()
    tail = Path(args.tail).read_bytes()
    raw = bytearray(args.size)
    raw[:len(head)] = head
    raw[args.size - len(tail):] = tail
    f = h5lite.H5File(bytes(raw))
    attrs = f.attributes(f.root_addr)
    check_global_attrs(attrs, args.cycle, getattr(args, "pass"))
    root = f.links(f.root_addr)
    ku = f.links(f.links(root["data_20"])["ku"])
    info = f.dataset(ku["power_waveform"])
    if len(info["shape"]) != 2 or info["shape"][1] != GATES:
        fail(f"unexpected shape {info['shape']}")
    print(info["shape"][0])


# ------------------------------------------------------------------ decoding
def check_global_attrs(attrs: dict, cycle: int, pass_no: int) -> None:
    for key, want in GLOBAL_PINS.items():
        if attrs.get(key) != want:
            fail(f"global attribute {key}={attrs.get(key)!r}, expected {want!r}")
    if attrs.get("cycle_number") != [cycle] or attrs.get("pass_number") != [pass_no]:
        fail(f"cycle/pass attributes {attrs.get('cycle_number')}/{attrs.get('pass_number')} != {cycle}/{pass_no}")


def open_waveform(raw: bytes, cycle: int, pass_no: int) -> tuple[h5lite.H5File, dict, dict]:
    """Validate container + attributes; return (file, dataset info, global attrs)."""
    f = h5lite.H5File(raw)
    attrs = f.attributes(f.root_addr)
    check_global_attrs(attrs, cycle, pass_no)
    root = f.links(f.root_addr)
    data20 = f.links(root["data_20"])
    ku = f.links(data20["ku"])
    addr = ku["power_waveform"]
    info = f.dataset(addr)
    var_attrs = f.attributes(addr)
    for key, want in VAR_PINS.items():
        if var_attrs.get(key) != want:
            fail(f"power_waveform attribute {key}={var_attrs.get(key)!r}, expected {want!r}")
    if len(info["shape"]) != 2 or info["shape"][1] != GATES:
        fail(f"power_waveform shape {info['shape']}")
    if info["datatype"] != INT32_LE_DATATYPE:
        fail(f"power_waveform datatype {info['datatype'].hex()} is not int32 LE")
    if info["filters"] != DEFLATE_FILTERS:
        fail(f"filter pipeline {info['filters']} != {DEFLATE_FILTERS}")
    if info["layout_class"] != 2:
        fail("power_waveform is not chunked")
    cd = info["chunk_dims"]
    if len(cd) != 3 or cd[1] != CHUNK_GATES or cd[2] != 4 or cd[0] < 1:
        fail(f"unexpected chunk dims {cd}")
    if "c" not in data20 or "power_waveform" not in f.links(data20["c"]):
        fail("C-band group layout unexpected (sanity check that ku is distinct)")
    if data20["c"] == data20["ku"]:
        fail("ku and c groups alias")
    return f, info, attrs


def assemble(chunks: list[tuple[int, int, bytes]], n: int, g: int, rc: int, gc: int) -> array.array:
    """Chunk-driven reassembly (build path): crop padded edge tiles.

    chunks: (row offset, gate offset, inflated bytes of rc*gc int32 LE).
    """
    if sys.byteorder != "little":
        fail("big-endian host not supported")
    out = array.array("i", bytes(4 * n * g))
    covered = 0
    seen = set()
    for r0, g0, data in chunks:
        if (r0, g0) in seen or r0 % rc or g0 % gc or r0 >= n or g0 >= g:
            fail(f"bad chunk offset ({r0}, {g0})")
        seen.add((r0, g0))
        if len(data) != 4 * rc * gc:
            fail(f"chunk ({r0},{g0}) inflated to {len(data)} bytes, expected {4 * rc * gc}")
        c = array.array("i", data)
        gw = min(gc, g - g0)
        rows = min(rc, n - r0)
        for r in range(rows):
            dst = (r0 + r) * g + g0
            out[dst:dst + gw] = c[r * gc:r * gc + gw]
        covered += rows * gw
        # Padding must hold the fill value: a cheap structural sanity check.
        if gw < gc and any(c[r * gc + j] != FILL for r in range(rows) for j in range(gw, gc)):
            fail(f"chunk ({r0},{g0}) gate padding is not fill")
        if rows < rc and c[rows * gc:].count(FILL) != (rc - rows) * gc:
            fail(f"chunk ({r0},{g0}) row padding is not fill")
    if covered != n * g:
        fail(f"chunks cover {covered} of {n * g} cells")
    return out


def decode_build(raw: bytes, cycle: int, pass_no: int) -> tuple[array.array, int, dict]:
    f, info, attrs = open_waveform(raw, cycle, pass_no)
    n, g = info["shape"]
    rc, gc, _ = info["chunk_dims"]
    entries, final_key = f.chunk_index(info["chunk_btree"], 3)
    chunks = []
    for size, mask, offsets, addr in entries:
        if mask != 0:
            fail("chunk with skipped filters")
        if offsets[2] != 0:
            fail("nonzero element-dimension offset")
        if addr + size > len(raw):
            fail("chunk extends past end of file")
        data = zlib.decompress(raw[addr:addr + size])
        chunks.append((offsets[0], offsets[1], data))
    expected = math.ceil(n / rc) * math.ceil(g / gc)
    if len(chunks) != expected:
        fail(f"{len(chunks)} chunks, expected {expected}")
    return assemble(chunks, n, g, rc, gc), n, attrs


# ------------------------------------------------- independent verify decode
def parse_chunk_btree(raw: bytes, addr: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
    """Own v1 raw-data B-tree walk (iterative, level by level)."""
    leaves = []
    level_nodes = [addr]
    expected_level = None
    while level_nodes:
        next_nodes = []
        for node in level_nodes:
            if raw[node:node + 4] != b"TREE" or raw[node + 4] != 1:
                fail(f"no raw-data TREE node at {node}")
            level = raw[node + 5]
            if expected_level is not None and level != expected_level:
                fail("inconsistent B-tree levels")
            used = struct.unpack_from("<H", raw, node + 6)[0]
            key = 8 + 8 * rank
            for i in range(used):
                base = node + 24 + i * (key + 8)
                size, mask = struct.unpack_from("<II", raw, base)
                offs = struct.unpack_from(f"<{rank}Q", raw, base + 8)
                child = struct.unpack_from("<Q", raw, base + key)[0]
                if level == 0:
                    leaves.append((size, mask, offs, child))
                else:
                    next_nodes.append(child)
            expected_level = level - 1
        level_nodes = next_nodes if expected_level is not None and expected_level >= 0 else []
    return leaves


def decode_verify(raw: bytes, cycle: int, pass_no: int) -> tuple[bytes, int]:
    """Row-driven reassembly with streamed inflate and an own B-tree walk."""
    f, info, _attrs = open_waveform(raw, cycle, pass_no)
    n, g = info["shape"]
    rc, gc, _ = info["chunk_dims"]
    tiles = {}
    for size, mask, offs, addr in parse_chunk_btree(raw, info["chunk_btree"], 3):
        if mask:
            fail("filter mask set")
        d = zlib.decompressobj()
        parts = []
        view = memoryview(raw)[addr:addr + size]
        for i in range(0, size, 1 << 18):
            parts.append(d.decompress(view[i:i + (1 << 18)]))
        parts.append(d.flush())
        if not d.eof:
            fail("truncated deflate stream")
        data = b"".join(parts)
        if len(data) != rc * gc * 4:
            fail("bad inflated chunk size")
        tiles[(offs[0] // rc, offs[1] // gc)] = data
    n_tile_cols = math.ceil(g / gc)
    if len(tiles) != math.ceil(n / rc) * n_tile_cols:
        fail("tile count mismatch")
    out = bytearray()
    for r in range(n):
        tr, rr = divmod(r, rc)
        for tc in range(n_tile_cols):
            gw = min(gc, g - tc * gc)
            start = rr * gc * 4
            out += tiles[(tr, tc)][start:start + gw * 4]
    if len(out) != n * g * 4:
        fail("verify assembly size mismatch")
    return bytes(out), n


# --------------------------------------------------------------- statistics
def sample_stats(values: array.array, n: int) -> dict:
    """Statistics and acceptance checks under the shared fill policy."""
    g = GATES
    total = len(values)
    if total != n * g:
        fail(f"value count {total} != {n} x {g}")
    if not (MIN_ROWS <= n <= MAX_ROWS):
        fail(f"row count {n} outside [{MIN_ROWS}, {MAX_ROWS}]")
    fill_count = values.count(FILL)
    fill_rows = 0
    if fill_count:
        for r in range(n):
            k = values[r * g:(r + 1) * g].count(FILL)
            if k == g:
                fill_rows += 1
            elif k:
                fail(f"row {r} mixes fill and echo values")
        if fill_rows * g != fill_count:
            fail("fill accounting mismatch")
        if fill_rows > MAX_FILL_ROW_FRACTION * n:
            fail(f"{fill_rows} fill echoes exceed {MAX_FILL_ROW_FRACTION:.0%} of {n}")
        valid = array.array("i", (v for v in values if v != FILL))
    else:
        valid = values
    nv = len(valid)
    vmin, vmax = min(valid), max(valid)
    if vmin < 0:
        fail(f"negative waveform count {vmin}")
    zeros = valid.count(0)
    if zeros > MAX_ZERO_FRACTION * nv:
        fail(f"zero fraction {zeros / nv:.3f} too high")
    upper = sum(1 for v in valid if v > 65535)
    if upper < MIN_UPPER_FRACTION * nv:
        fail(f"only {upper} values above 65535")
    distinct = len(set(valid))
    if distinct < MIN_DISTINCT:
        fail(f"only {distinct} distinct values")
    s = sum(valid)
    mean = s / nv
    ss = sum(v * v for v in valid)
    var = ss / nv - mean * mean
    if var <= 0:
        fail("constant sample")
    if values[:g] == values[-g:]:
        fail("first and last echoes identical")
    return {
        "rows": n,
        "fill_count": fill_count,
        "fill_rows": fill_rows,
        "min": vmin,
        "max": vmax,
        "mean": round(mean, 3),
        "std": round(math.sqrt(var), 3),
        "zero_count": zeros,
        "upper16_count": upper,
        "distinct_values": distinct,
    }


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ commands
def cmd_check_file(args) -> None:
    rows = {r["filename"]: r for r in read_sources(Path(args.sources))}
    row = rows.get(args.name)
    if row is None:
        fail(f"{args.name} not pinned")
    path = Path(args.file)
    size = path.stat().st_size
    if size != row["size"]:
        fail(f"{args.name}: size {size} != pinned {row['size']}")
    digest = file_sha256(path)
    if row["sha256"] and digest != row["sha256"]:
        fail(f"{args.name}: sha256 {digest} != pinned {row['sha256']}")
    raw = path.read_bytes()
    values, n, _attrs = decode_build(raw, row["cycle"], row["pass"])
    if n != row["n_rows"]:
        fail(f"{args.name}: {n} rows != pinned {row['n_rows']}")
    st = sample_stats(values, n)
    print(f"ok {args.name} sha256={digest} rows={n} fill_rows={st['fill_rows']} max={st['max']}")


def load_manifest_series(manifest: Path) -> dict:
    import tomllib
    data = tomllib.loads(manifest.read_text())
    if data.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in data["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    return series[0]


def index_row(rel: str, size: int, values: int, row: dict, st: dict, sha: str) -> dict:
    out = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": size,
        "value_count": values,
        "shape": [st["rows"], GATES],
        "cycle": row["cycle"],
        "pass": row["pass"],
        "source_file": row["filename"],
        "sha256": sha,
    }
    out.update({k: v for k, v in st.items() if k != "rows"})
    return out


def cmd_build(args) -> None:
    sources = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    dl = Path(args.downloads) / "nc"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    keep = {sample_name(r) for r in sources}
    for stale in out_dir.glob("*"):
        if stale.name not in keep:
            stale.unlink()
    index = []
    digests = set()
    for row in sorted(sources, key=lambda r: (r["cycle"], r["pass"])):
        src = dl / row["filename"]
        if not src.is_file() or src.stat().st_size != row["size"]:
            fail(f"missing or wrong-size local file {src}")
        if row["sha256"] and file_sha256(src) != row["sha256"]:
            fail(f"sha256 mismatch for {src}")
        values, n, _ = decode_build(src.read_bytes(), row["cycle"], row["pass"])
        if n != row["n_rows"]:
            fail(f"{row['filename']}: {n} rows != pinned {row['n_rows']}")
        st = sample_stats(values, n)
        blob = values.tobytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha in digests:
            fail(f"duplicate sample content {row['filename']}")
        digests.add(sha)
        dst = out_dir / sample_name(row)
        tmp = dst.with_suffix(".tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, dst)
        rel = str(dst.relative_to(data_root))
        index.append(index_row(rel, len(blob), len(values), row, st, sha))
        print(f"built {rel} rows={n} fill_rows={st['fill_rows']} min={st['min']} max={st['max']} "
              f"zeros={st['zero_count']} distinct={st['distinct_values']}", flush=True)
    with (idx_dir / "samples.jsonl.tmp").open("w") as fh:
        for item in index:
            fh.write(json.dumps(item, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    total = sum(i["sample_size_bytes"] for i in index)
    values_total = sum(i["value_count"] for i in index)
    counts = sorted(i["value_count"] for i in index)
    summary = {
        "samples": len(index), "total_bytes": total, "total_values": values_total,
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "fill_rows_total": sum(i["fill_rows"] for i in index),
        "max_value": max(i["max"] for i in index),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print("summary", json.dumps(summary))
    series = load_manifest_series(Path(args.manifest))
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(index)}/{total}")


def cmd_verify(args) -> None:
    sources = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    dl = Path(args.downloads) / "nc"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_path = {i["sample_path"]: i for i in index}
    if len(by_path) != len(index) or len(index) != len(sources):
        fail(f"index has {len(index)} rows for {len(sources)} sources")
    present = sorted(p.name for p in out_dir.iterdir())
    if present != sorted(sample_name(r) for r in sources):
        fail(f"sample directory contents {present} do not match sources")
    digests = set()
    total = 0
    for row in sources:
        src = dl / row["filename"]
        if src.stat().st_size != row["size"]:
            fail(f"size mismatch {src}")
        if row["sha256"] and file_sha256(src) != row["sha256"]:
            fail(f"sha256 mismatch {src}")
        expect, n = decode_verify(src.read_bytes(), row["cycle"], row["pass"])
        if n != row["n_rows"]:
            fail("row count mismatch")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(row)}"
        got = (data_root / rel).read_bytes()
        if got != expect:
            fail(f"{rel} differs from independent decode")
        sha = hashlib.sha256(got).hexdigest()
        if sha in digests:
            fail("duplicate samples")
        digests.add(sha)
        values = array.array("i")
        values.frombytes(got)
        if sys.byteorder != "little":
            values.byteswap()
        st = sample_stats(values, n)
        want = index_row(rel, len(got), len(values), row, st, sha)
        if by_path.get(rel) != want:
            fail(f"index row mismatch for {rel}: {by_path.get(rel)} vs {want}")
        total += len(got)
        print(f"verified {rel} rows={n} fill_rows={st['fill_rows']} sha256={sha[:16]}", flush=True)
    series = load_manifest_series(Path(args.manifest))
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        fail("manifest totals do not match realized output")
    counts = sorted(i["value_count"] for i in index)
    if counts[len(counts) // 2] < 1000:
        fail("median sample below floor")
    print(f"verify ok samples={len(index)} bytes={total}")


# ------------------------------------------------------------------ selftest
def cmd_selftest(_args) -> None:
    import random
    rnd = random.Random(1234)
    for n, rc in ((50, 17), (51, 17), (34, 17), (5, 22)):
        g, gc = GATES, CHUNK_GATES
        ref = [rnd.choice((0, 0, 1023, rnd.randrange(0, 1 << 21))) for _ in range(n * g)]
        chunks = []
        btree_entries = []
        for r0 in range(0, n, rc):
            for g0 in range(0, g, gc):
                tile = array.array("i", [FILL] * (rc * gc))
                for r in range(min(rc, n - r0)):
                    for j in range(min(gc, g - g0)):
                        tile[r * gc + j] = ref[(r0 + r) * g + g0 + j]
                comp = zlib.compress(tile.tobytes(), 6)
                chunks.append((r0, g0, tile.tobytes(), comp))
        rnd.shuffle(chunks)
        got = assemble([(a, b, c) for a, b, c, _ in chunks], n, g, rc, gc)
        assert got.tolist() == ref, "assemble mismatch"
        # Synthetic raw buffer: a level-0 TREE leaf followed by the chunks,
        # then decoded through the verify path pieces.
        raw = bytearray(b"\0" * 8)
        node_at = len(raw)
        key = 8 + 8 * 3
        node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<H", len(chunks)) + b"\xff" * 16)
        payload = bytearray()
        data_start = node_at + 24 + len(chunks) * (key + 8) + key
        addrs = []
        for r0, g0, _t, comp in chunks:
            addrs.append(data_start + len(payload))
            payload += comp
        for (r0, g0, _t, comp), addr in zip(chunks, addrs):
            node += struct.pack("<II3QQ", len(comp), 0, r0, g0, 0, addr)
        node += struct.pack("<II3Q", 0, 0, n, g, 4)
        raw += node + payload
        leaves = parse_chunk_btree(bytes(raw), node_at, 3)
        assert len(leaves) == len(chunks)
        tiles = {}
        for size, mask, offs, addr in leaves:
            tiles[(offs[0], offs[1])] = zlib.decompress(bytes(raw[addr:addr + size]))
        rows_out = bytearray()
        for r in range(n):
            tr = (r // rc) * rc
            rr = r % rc
            for g0 in range(0, g, gc):
                gw = min(gc, g - g0)
                rows_out += tiles[(tr, g0)][rr * gc * 4:(rr * gc + gw) * 4]
        assert bytes(rows_out) == array.array("i", ref).tobytes(), "verify-style assembly mismatch"
    # Padding that is not fill must be rejected.
    bad = array.array("i", [7] * (17 * 35))
    try:
        assemble([(0, 70, bad.tobytes())], 10, GATES, 17, 35)
    except RecipeError:
        pass
    else:
        raise AssertionError("non-fill padding accepted")
    # Fill policy: mixed rows rejected, whole fill rows counted.
    n = MIN_ROWS
    base = array.array("i", [(i * 7919) % 3000000 for i in range(n * GATES)])
    st = sample_stats(base, n)
    assert st["fill_rows"] == 0 and st["fill_count"] == 0
    filled = array.array("i", base)
    filled[GATES * 5:GATES * 6] = array.array("i", [FILL] * GATES)
    st = sample_stats(filled, n)
    assert st["fill_rows"] == 1 and st["max"] < FILL
    mixed = array.array("i", base)
    mixed[GATES * 5] = FILL
    try:
        sample_stats(mixed, n)
    except RecipeError:
        pass
    else:
        raise AssertionError("mixed fill row accepted")
    # Selection rule on fake listings.
    lists = {c: [f"JA3_GPS_2PgP{c:03d}_{p:03d}_20260101_000000_20260101_010000.nc" for p in range(1, 255)]
             for c in range(600, 640)}
    sel = select_from_lists(lists)
    assert len(sel) == N_SELECT and sel[0][0] == MIN_CYCLE and sel[-1][0] == 639 and sel[1][1] == 54
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover-select")
    p.add_argument("--lists", required=True)
    p = sub.add_parser("discover-probe")
    for a in ("--head", "--tail"):
        p.add_argument(a, required=True)
    for a in ("--size", "--cycle", "--pass"):
        p.add_argument(a, required=True, type=int)
    p = sub.add_parser("check-file")
    for a in ("--sources", "--file", "--name"):
        p.add_argument(a, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for a in ("--sources", "--downloads", "--data-root", "--manifest"):
            p.add_argument(a, required=True)
    args = ap.parse_args()
    handler = {
        "selftest": cmd_selftest,
        "discover-select": cmd_discover_select,
        "discover-probe": cmd_discover_probe,
        "check-file": cmd_check_file,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.cmd]
    try:
        handler(args)
    except (RecipeError, h5lite.H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
