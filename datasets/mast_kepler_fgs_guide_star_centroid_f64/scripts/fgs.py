#!/usr/bin/env python3
"""Kepler FGS flux-and-centroid (FLC) quarterly tarballs -> per-guide-star f64 centroid samples.

Subcommands:
  check-archive  stream one quarterly kplr-flc-qNN-xx.txt.tar.gz and validate its structure
  build          emit one little-endian float64 [CENTCOL, CENTROW] interleaved sample per
                 (quarter, FGS module, guide star) plus samples.jsonl and ingest stats
  verify         independently re-derive every sample with a separate tar/gzip/line parser
                 and compare bytes, index rows, stats and manifest totals

Pure standard library. Parsed values are float(text) of the archive's 14-significant-digit
decimal renderings; nothing is rounded or rescaled.
"""
from __future__ import annotations

import argparse
import array
import datetime as dt
import gzip
import hashlib
import json
import math
import re
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "mast_kepler_fgs_guide_star_centroid_f64"
SERIES_ID = "kepler_fgs_guide_star_centroid_colrow_f64"
TITLE_LINE = "# Kepler Fine Guidance Sensor Flux and Centroid Data"
MODULES = ("01", "05", "21", "25")
STARS = tuple(f"{i:02d}" for i in range(1, 11))
N_COLUMNS = 31
MIN_PAIRS = 10_000              # fatal below this many kept (col,row) pairs per sample
MAX_PARTIAL_FRACTION = 0.01     # fatal if half-present pairs exceed 1% of kept pairs
MIN_DISTINCT = 100              # per coordinate, per sample
GAP_SECONDS = 3600.0            # reported gap threshold (downlinks, safe modes)
BURST_SECONDS = 1.0             # reported high-rate diagnostic steps
MAX_POI_BLOCK = 16.0            # KSCI-19112 Table 1 note: only 8x8 and 16x16 POI blocks were ever used
MAX_ZERO_FRACTION = 0.02        # fatal if (0,0) "no centroid" sentinels exceed 2% of kept pairs
MAX_OUTBLOCK_FRACTION = 0.01    # fatal if pairs beyond the 16-px block exceed 1% of kept pairs


def fail(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


# --------------------------------------------------------------------------- ancillary
def load_ancillary(path: Path) -> dict[tuple[str, str, str], dict]:
    out: dict[tuple[str, str, str], dict] = {}
    lines = path.read_text(encoding="ascii").splitlines()
    if not lines or lines[0].strip() != "# Kepler Ancillary FGS Reference Data":
        fail(f"{path}: unexpected ancillary header")
    cols_line = next((l for l in lines if l.startswith("# QUARTER")), None)
    if cols_line is None:
        fail(f"{path}: no column header")
    cols = [c.strip() for c in cols_line[1:].split(",")]
    want = ["QUARTER", "FGS_MODULE", "STAR_INDEX", "KEPLER_ID", "RA", "DEC", "KEPMAG",
            "APERTURE_REF_ROW", "APERTURE_REF_COLUMN", "APERTURE_SIZE"]
    if cols != want:
        fail(f"{path}: ancillary columns {cols} != {want}")
    for line in lines:
        if line.startswith("#") or not line.strip():
            continue
        f = line.split(",")
        if len(f) != len(want):
            fail(f"{path}: malformed ancillary line {line!r}")
        rec = dict(zip(want, f))
        key = (rec["QUARTER"], rec["FGS_MODULE"], rec["STAR_INDEX"])
        if key in out:
            fail(f"{path}: duplicate ancillary key {key}")
        out[key] = {
            "kepler_id": int(rec["KEPLER_ID"]),
            "ra_deg": float(rec["RA"]),
            "dec_deg": float(rec["DEC"]),
            "kepmag": float(rec["KEPMAG"]),
            "poi_ref_row": int(rec["APERTURE_REF_ROW"]),
            "poi_ref_column": int(rec["APERTURE_REF_COLUMN"]),
            "poi_size": int(rec["APERTURE_SIZE"]),
        }
    return out


# --------------------------------------------------------------------------- header
NAME_RE = re.compile(r"FGM(\d\d)(SIGMAG|CENTCOL|CENTROW)(\d\d)")


def parse_header(lines: list[str], member: str) -> tuple[str, dict[str, tuple[int, int]]]:
    """Return (module, {star: (centcol_index, centrow_index)}) from the 3 '#' header lines."""
    if len(lines) != 3 or lines[0].rstrip() != TITLE_LINE:
        fail(f"{member}: unexpected title line {lines[:1]!r}")
    if not lines[1].startswith("# "):
        fail(f"{member}: column header line missing")
    names = [n.strip() for n in lines[1][2:].rstrip("\r\n").split(",")]
    if len(names) != N_COLUMNS or names[0] != "SPACECRAFT_DATETIME":
        fail(f"{member}: expected {N_COLUMNS} columns starting with SPACECRAFT_DATETIME, got {len(names)}")
    if not lines[2].startswith("#UTC"):
        fail(f"{member}: units line {lines[2][:20]!r} does not start with #UTC")
    modules = set()
    seen = set()
    for n in names[1:]:
        m = NAME_RE.fullmatch(n)
        if not m:
            fail(f"{member}: unexpected column name {n!r}")
        modules.add(m.group(1))
        seen.add((m.group(2), m.group(3)))
    if len(modules) != 1:
        fail(f"{member}: mixed modules {sorted(modules)}")
    module = modules.pop()
    if module not in MODULES:
        fail(f"{member}: module {module} not an FGS module")
    want = {(k, s) for k in ("SIGMAG", "CENTCOL", "CENTROW") for s in STARS}
    if seen != want:
        fail(f"{member}: column set incomplete")
    idx = {s: (names.index(f"FGM{module}CENTCOL{s}"), names.index(f"FGM{module}CENTROW{s}")) for s in STARS}
    return module, idx


def parse_time(text: str) -> float:
    # MM/DD/YY HH:MM:SS.fff (UTC); returns POSIX seconds
    d, t = text.split(" ")
    mo, da, yy = d.split("/")
    hh, mi, ss = t.split(":")
    sec = float(ss)
    base = dt.datetime(2000 + int(yy), int(mo), int(da), int(hh), int(mi), tzinfo=dt.timezone.utc)
    return base.timestamp() + sec


# --------------------------------------------------------------------------- build-side parse
class StarAcc:
    __slots__ = ("vals", "partial", "zero", "outblock", "first_t", "last_t", "max_gap", "gaps", "bursts", "backsteps")

    def __init__(self) -> None:
        self.vals = array.array("d")
        self.partial = 0
        self.zero = 0
        self.outblock = 0
        self.first_t = None
        self.last_t = None
        self.max_gap = 0.0
        self.gaps = 0
        self.bursts = 0
        self.backsteps = 0

    def tick(self, t: float) -> None:
        if self.first_t is None:
            self.first_t = t
        else:
            d = t - self.last_t
            if d < 0:
                self.backsteps += 1
            if d > self.max_gap:
                self.max_gap = d
            if d > GAP_SECONDS:
                self.gaps += 1
            if 0 <= d < BURST_SECONDS:
                self.bursts += 1
        self.last_t = t


def parse_member_lines(lines_iter, member: str, poi_size: dict[str, int]) -> tuple[str, dict[str, StarAcc], dict]:
    header = []
    for raw in lines_iter:
        line = raw.decode("ascii")
        header.append(line)
        if len(header) == 3:
            break
    module, idx = parse_header(header, member)
    accs = {s: StarAcc() for s in STARS}
    counts = {"data_lines": 0, "blank_lines": 0, "lines_with_centroids": 0}
    if poi_size[module] != 8:
        fail(f"{member}: ancillary POI size {poi_size[module]} != 8")
    limit = MAX_POI_BLOCK
    for raw in lines_iter:
        line = raw.decode("ascii").rstrip("\r\n")
        if not line:
            counts["blank_lines"] += 1
            continue
        if line.startswith("#"):
            fail(f"{member}: unexpected comment line inside data")
        f = line.split(",")
        if len(f) != N_COLUMNS:
            fail(f"{member}: line {counts['data_lines'] + 4} has {len(f)} fields")
        counts["data_lines"] += 1
        t = None
        any_c = False
        for s in STARS:
            ci, ri = idx[s]
            c = f[ci]
            r = f[ri]
            if c and r:
                x = float(c)
                y = float(r)
                acc = accs[s]
                if not (math.isfinite(x) and math.isfinite(y) and x >= 0.0 and y >= 0.0):
                    fail(f"{member}: star {s} centroid ({c},{r}) negative or non-finite at {f[0]}")
                if x == 0.0 and y == 0.0:
                    acc.zero += 1          # "no centroid" sentinel (flux 0, star not tracked)
                    continue
                if x > limit or y > limit:
                    acc.outblock += 1      # beyond the largest (16x16) POI block: not a valid centroid
                    continue
                acc.vals.append(x)
                acc.vals.append(y)
                if t is None:
                    t = parse_time(f[0])
                acc.tick(t)
                any_c = True
            elif c or r:
                accs[s].partial += 1
        if any_c:
            counts["lines_with_centroids"] += 1
    return module, accs, counts


def star_stats(vals: array.array) -> dict:
    cols = vals[0::2]
    rows = vals[1::2]
    out = {}
    for name, v in (("col", cols), ("row", rows)):
        steps = [abs(v[i + 1] - v[i]) for i in range(len(v) - 1)]
        out[f"min_{name}"] = min(v)
        out[f"max_{name}"] = max(v)
        out[f"distinct_{name}"] = len(set(v))
        out[f"max_abs_step_{name}"] = max(steps) if steps else 0.0
        mean = math.fsum(v) / len(v)
        out[f"std_{name}"] = math.sqrt(math.fsum((a - mean) ** 2 for a in v) / len(v))
    return out


def check_sample(name: str, pairs: int, partial: int, st: dict, zero: int = 0, outblock: int = 0) -> None:
    if pairs < MIN_PAIRS:
        fail(f"{name}: only {pairs} centroid pairs (< {MIN_PAIRS})")
    if partial > MAX_PARTIAL_FRACTION * pairs:
        fail(f"{name}: {partial} half-present pairs exceed {MAX_PARTIAL_FRACTION:.0%} of {pairs}")
    if zero > MAX_ZERO_FRACTION * pairs:
        fail(f"{name}: {zero} (0,0) sentinel pairs exceed {MAX_ZERO_FRACTION:.0%} of {pairs}")
    if outblock > MAX_OUTBLOCK_FRACTION * pairs:
        fail(f"{name}: {outblock} out-of-block pairs exceed {MAX_OUTBLOCK_FRACTION:.0%} of {pairs}")
    for k in ("col", "row"):
        if st[f"distinct_{k}"] < MIN_DISTINCT or st[f"std_{k}"] <= 0.0:
            fail(f"{name}: degenerate {k} coordinate (distinct={st[f'distinct_{k}']}, std={st[f'std_{k}']})")


def to_le_bytes(vals: array.array) -> bytes:
    a = array.array("d", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def utc(t: float | None) -> str | None:
    if t is None:
        return None
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(timespec="milliseconds")


def cmd_check_archive(args) -> None:
    q = args.quarter
    # Members are named after the FGS module they hold: kplr-flc-qNN-{01,05,21,25}.txt.
    expected = [f"kplr-flc-q{q}-{mod}.txt" for mod in MODULES]
    names, modules = [], []
    with tarfile.open(args.archive, "r|gz") as tf:
        for m in tf:
            if not m.isfile():
                fail(f"non-regular member {m.name}")
            fh = tf.extractfile(m)
            header = [fh.readline().decode("ascii") for _ in range(3)]
            module, _ = parse_header(header, m.name)
            first = fh.readline().decode("ascii").rstrip("\r\n").split(",")
            if len(first) != N_COLUMNS:
                fail(f"{m.name}: first data line has {len(first)} fields")
            parse_time(first[0])
            if m.name != f"kplr-flc-q{q}-{module}.txt":
                fail(f"{m.name}: header module FGM{module} does not match member name")
            names.append(m.name)
            modules.append(module)
            print(f"  member {m.name} size={m.size} module=FGM{module}")
    if sorted(names) != expected:
        fail(f"members {names} != {expected}")
    if sorted(modules) != list(MODULES):
        fail(f"modules {modules} are not one each of {MODULES}")
    print(f"archive q{q} ok: {len(names)} members")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    anc = load_ancillary(Path(args.ancillary))
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows, stats = [], {"quarters": {}, "samples": {}}
    for q, archive in zip(args.quarters, args.archives):
        poi = {}
        for mod in MODULES:
            sizes = {anc[(q, mod, s)]["poi_size"] for s in STARS}
            if len(sizes) != 1:
                fail(f"q{q} FGM{mod}: mixed POI sizes {sizes}")
            poi[mod] = sizes.pop()
        qstats = {"members": []}
        with tarfile.open(archive, "r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    fail(f"{archive}: non-regular member {m.name}")
                fh = tf.extractfile(m)
                module, accs, counts = parse_member_lines(iter(fh), m.name, poi)
                if m.name != f"kplr-flc-q{q}-{module}.txt":
                    fail(f"{archive}: member {m.name} holds FGM{module}")
                qstats["members"].append({"member": m.name, "size": m.size, "module": module, **counts})
                print(f"q{q} {m.name} FGM{module}: {counts}", flush=True)
                for s in STARS:
                    acc = accs[s]
                    sid = f"q{q}_fgm{module}_star{s}"
                    pairs = len(acc.vals) // 2
                    st = star_stats(acc.vals) if pairs else {}
                    check_sample(sid, pairs, acc.partial, st, acc.zero, acc.outblock)
                    blob = to_le_bytes(acc.vals)
                    path = out_dir / f"{sid}.bin"
                    path.write_bytes(blob)
                    meta = anc[(q, module, s)]
                    row = {
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_id": sid,
                        "sample_path": str(path.relative_to(data_root)),
                        "numeric_kind": "float",
                        "bit_width": 64,
                        "endianness": "little",
                        "float_format": "ieee754",
                        "element_size_bytes": 8,
                        "sample_size_bytes": len(blob),
                        "value_count": 2 * pairs,
                        "value_layout": "interleaved [CENTCOL, CENTROW] per kept timestamp",
                        "quarter": int(q),
                        "fgs_module": int(module),
                        "star_index": int(s),
                        "source_member": m.name,
                        "source_columns": [f"FGM{module}CENTCOL{s}", f"FGM{module}CENTROW{s}"],
                        **meta,
                        "pair_count": pairs,
                        "partial_pairs_dropped": acc.partial,
                        "zero_sentinel_pairs_dropped": acc.zero,
                        "out_of_block_pairs_dropped": acc.outblock,
                        "first_utc": utc(acc.first_t),
                        "last_utc": utc(acc.last_t),
                        "max_time_gap_s": round(acc.max_gap, 3),
                        "time_gaps_over_1h": acc.gaps,
                        "subsecond_steps": acc.bursts,
                        "time_backsteps": acc.backsteps,
                        **st,
                        "sha256": hashlib.sha256(blob).hexdigest(),
                    }
                    rows.append(row)
                    stats["samples"][sid] = {k: row[k] for k in (
                        "pair_count", "partial_pairs_dropped", "zero_sentinel_pairs_dropped",
                        "out_of_block_pairs_dropped", "time_gaps_over_1h", "max_time_gap_s",
                        "subsecond_steps", "time_backsteps", "max_abs_step_col", "max_abs_step_row")}
                del accs
        mods = sorted(x["module"] for x in qstats["members"])
        if mods != list(MODULES):
            fail(f"q{q}: modules {mods}")
        stats["quarters"][q] = qstats
    idx = Path(args.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=False) + "\n")
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["partial_pairs_dropped_total"] = sum(r["partial_pairs_dropped"] for r in rows)
    stats["zero_sentinel_pairs_dropped_total"] = sum(r["zero_sentinel_pairs_dropped"] for r in rows)
    stats["out_of_block_pairs_dropped_total"] = sum(r["out_of_block_pairs_dropped"] for r in rows)
    sp = Path(args.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    print(f"samples={len(rows)} total_bytes={stats['total_size_bytes']} total_values={stats['total_values']} "
          f"median_values={sizes[len(sizes) // 2]} min_values={sizes[0]} max_values={sizes[-1]} "
          f"partial_dropped={stats['partial_pairs_dropped_total']} "
          f"zero_sentinel_dropped={stats['zero_sentinel_pairs_dropped_total']} "
          f"out_of_block_dropped={stats['out_of_block_pairs_dropped_total']}")


# --------------------------------------------------------------------------- verify-side parse
def iter_tar_members(path: Path):
    """Minimal independent ustar reader over a gzip stream: yields (name, size, line iterator)."""
    with gzip.open(path, "rb") as gz:
        zero_blocks = 0
        while True:
            hdr = gz.read(512)
            if len(hdr) < 512:
                fail(f"{path}: truncated tar stream")
            if hdr == b"\0" * 512:
                zero_blocks += 1
                if zero_blocks == 2:
                    return
                continue
            name = hdr[0:100].split(b"\0", 1)[0].decode("ascii")
            size = int(hdr[124:136].split(b"\0", 1)[0].strip() or b"0", 8)
            typeflag = hdr[156:157]
            if typeflag not in (b"0", b"\0"):
                fail(f"{path}: unexpected tar member type {typeflag!r} for {name}")
            remaining = [size]

            def lines(gz=gz, remaining=remaining):
                buf = b""
                while remaining[0] > 0:
                    chunk = gz.read(min(1 << 20, remaining[0]))
                    if not chunk:
                        fail(f"{path}: truncated member {name}")
                    remaining[0] -= len(chunk)
                    buf += chunk
                    parts = buf.split(b"\n")
                    buf = parts.pop()
                    yield from parts
                if buf:
                    yield buf

            yield name, size, lines()
            pad = (-size) % 512
            if pad:
                gz.read(pad)


def verify_member(lines, name: str, limit_by_module: dict[str, int]):
    it = iter(lines)
    head = [next(it) for _ in range(3)]
    if head[0].rstrip(b"\r") != TITLE_LINE.encode():
        fail(f"verify {name}: title")
    cols = head[1].rstrip(b"\r")[2:].split(b",")
    cols = [c.strip() for c in cols]
    if len(cols) != N_COLUMNS:
        fail(f"verify {name}: {len(cols)} columns")
    pos = {}
    module = None
    for i, c in enumerate(cols[1:], start=1):
        m = re.fullmatch(rb"FGM(\d\d)(SIGMAG|CENTCOL|CENTROW)(\d\d)", c)
        if not m:
            fail(f"verify {name}: column {c!r}")
        mod = m.group(1).decode()
        if module is None:
            module = mod
        elif module != mod:
            fail(f"verify {name}: mixed modules")
        pos[(m.group(2).decode(), m.group(3).decode())] = i
    if limit_by_module[module] != 8:
        fail(f"verify {name}: ancillary POI size != 8")
    limit = 16.0  # largest POI block ever used (8x8 or 16x16)
    cc = [pos[("CENTCOL", s)] for s in STARS]
    rr = [pos[("CENTROW", s)] for s in STARS]
    cols_out = [array.array("d") for _ in STARS]
    partial = [0] * len(STARS)
    zeros = [0] * len(STARS)
    outb = [0] * len(STARS)
    for line in it:
        line = line.rstrip(b"\r")
        if not line:
            continue
        f = line.split(b",")
        if len(f) != N_COLUMNS:
            fail(f"verify {name}: malformed line")
        for k in range(len(STARS)):
            c = f[cc[k]]
            r = f[rr[k]]
            if c != b"" and r != b"":
                x, y = float(c), float(r)
                if not (math.isfinite(x) and math.isfinite(y)) or x < 0.0 or y < 0.0:
                    fail(f"verify {name}: negative or non-finite centroid")
                if x == 0.0 and y == 0.0:
                    zeros[k] += 1
                elif x > limit or y > limit:
                    outb[k] += 1
                else:
                    cols_out[k].extend((x, y))
            elif c != b"" or r != b"":
                partial[k] += 1
    return module, cols_out, partial, zeros, outb


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    anc = load_ancillary(Path(args.ancillary))
    manifest = tomllib.loads(Path(args.manifest).read_text())
    rows = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    by_id = {r["sample_id"]: r for r in rows}
    if len(by_id) != len(rows):
        fail("duplicate sample_id in index")
    stats = json.loads(Path(args.stats).read_text())
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    seen = set()
    for q, archive in zip(args.quarters, args.archives):
        limits = {mod: anc[(q, mod, "01")]["poi_size"] for mod in MODULES}
        members = []
        for name, size, lines in iter_tar_members(Path(archive)):
            module, vals, partial, zeros, outb = verify_member(lines, name, limits)
            if name != f"kplr-flc-q{q}-{module}.txt":
                fail(f"verify q{q}: member {name} holds FGM{module}")
            members.append(name)
            for k, s in enumerate(STARS):
                sid = f"q{q}_fgm{module}_star{s}"
                row = by_id.get(sid)
                if row is None:
                    fail(f"verify: {sid} missing from index")
                for key in required:
                    if key not in row:
                        fail(f"verify: {sid} index lacks {key}")
                v = vals[k]
                expect = struct.pack(f"<{len(v)}d", *v)
                path = data_root / row["sample_path"]
                got = path.read_bytes()
                if got != expect:
                    fail(f"verify: {sid} bytes differ from independent re-derivation")
                pairs = len(v) // 2
                if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                        row["element_size_bytes"], row.get("float_format")) != (
                        DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
                    fail(f"verify: {sid} index type fields wrong")
                if row["sample_size_bytes"] != len(got) or row["value_count"] != len(v) or row["pair_count"] != pairs:
                    fail(f"verify: {sid} index sizes wrong")
                if row["partial_pairs_dropped"] != partial[k]:
                    fail(f"verify: {sid} partial count {row['partial_pairs_dropped']} != {partial[k]}")
                if row["sha256"] != hashlib.sha256(got).hexdigest():
                    fail(f"verify: {sid} sha256 mismatch")
                meta = anc[(q, module, s)]
                if row["kepler_id"] != meta["kepler_id"] or row["quarter"] != int(q) or row["fgs_module"] != int(module):
                    fail(f"verify: {sid} ancillary identity mismatch")
                cols = v[0::2]
                rws = v[1::2]
                for lab, arr in (("col", cols), ("row", rws)):
                    if len(set(arr)) < MIN_DISTINCT or min(arr) == max(arr):
                        fail(f"verify: {sid} degenerate {lab}")
                    if row[f"min_{lab}"] != min(arr) or row[f"max_{lab}"] != max(arr):
                        fail(f"verify: {sid} index min/max {lab} mismatch")
                if row["zero_sentinel_pairs_dropped"] != zeros[k] or row["out_of_block_pairs_dropped"] != outb[k]:
                    fail(f"verify: {sid} sentinel/out-of-block counts differ ({zeros[k]}, {outb[k]})")
                if max(v) > 16.0 or any(v[i] == 0.0 and v[i + 1] == 0.0 for i in range(0, len(v), 2)):
                    fail(f"verify: {sid} sample holds out-of-block or (0,0) pairs")
                if (pairs < MIN_PAIRS or partial[k] > MAX_PARTIAL_FRACTION * pairs
                        or zeros[k] > MAX_ZERO_FRACTION * pairs or outb[k] > MAX_OUTBLOCK_FRACTION * pairs):
                    fail(f"verify: {sid} fails pair-count/partial/sentinel policy")
                if stats["samples"][sid]["pair_count"] != pairs:
                    fail(f"verify: {sid} stats mismatch")
                seen.add(sid)
            del vals
            print(f"verify q{q} {name} FGM{module}: ok", flush=True)
        if sorted(members) != [f"kplr-flc-q{q}-{mod}.txt" for mod in MODULES]:
            fail(f"verify q{q}: members {members}")
    if seen != set(by_id):
        fail(f"verify: index has extra samples {sorted(set(by_id) - seen)[:5]}")
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(f"{s}.bin" for s in seen):
        fail("verify: sample directory contents differ from index")
    total = sum(r["sample_size_bytes"] for r in rows)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("verify: manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"verify: manifest sample_count/total_size_bytes ({series[0]['sample_count']}, "
             f"{series[0]['total_size_bytes']}) != realized ({len(rows)}, {total})")
    if total > 1_000_000_000:
        fail("verify: primary output exceeds 1 GB")
    sizes = sorted(r["value_count"] for r in rows)
    print(f"verify ok: samples={len(rows)} total_bytes={total} median_values={sizes[len(sizes) // 2]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-archive")
    c.add_argument("archive")
    c.add_argument("quarter")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--quarters", nargs="+", required=True)
        p.add_argument("--archives", nargs="+", required=True)
        p.add_argument("--ancillary", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--min-pairs", type=int, default=None, help="self-test override only")
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if getattr(args, "min_pairs", None) is not None:
        global MIN_PAIRS
        MIN_PAIRS = args.min_pairs
    if args.cmd != "check-archive" and len(args.quarters) != len(args.archives):
        fail("--quarters and --archives must align")
    {"check-archive": cmd_check_archive, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
