#!/usr/bin/env python3
"""ClimSim high-res E3SM-MMF cloud-condensate recipe helper (pure standard library).

Subcommands (network I/O is always done by curl in the shell scripts; this
helper only plans, parses and validates local files):

  selftest        synthetic CDF-5 check of the slab slicing and bit-exact byte swap
  plan            print the deterministic list of candidate repo paths
  pin             combine paths-info JSON responses into selection.tsv
  check-meta      validate the HF revision API record and README license
  check-paths     validate paths-info responses against selection.tsv
  validate-heads  parse every fetched header prefix; write the data-range plan
  validate-data   validate every fetched q0002+q0003 slab (HTTP + values)
  check-canaries  whole-file sha256 canary + range-slice equality
  build           emit little-endian float64 samples and the sample index
  verify          independently re-derive and check the emitted output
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
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf5  # noqa: E402

DATASET_ID = "leap_climsim_highres_e3sm_mmf_cloud_condensate_mixing_ratio_f64"
REPO = "LEAP/ClimSim_high-res"
REVISION = "f8dda6917eea8e8e05d7037cbc18c240aa9af2a9"
NCOL = 21600
NLEV = 60
VALUE_COUNT = NCOL * NLEV
VSIZE = VALUE_COUNT * 8
FILE_SIZE = 106619808
HEAD_BYTES = 16384

# (source variable, series id, short tag). The two variables are adjacent in
# every probed file (q0002 then q0003), so one Range GET covers both; the
# helper derives the span from each file's own header and requires that
# layout instead of assuming offsets.
VARIABLES = [
    ("state_q0002", "climsim_hr_e3sm_mmf_state_q0002_cloud_liquid_f64", "q0002"),
    ("state_q0003", "climsim_hr_e3sm_mmf_state_q0003_cloud_ice_f64", "q0003"),
]
SERIES_IDS = [v[1] for v in VARIABLES]

# Deterministic timestep rule: model years 0002..0008 (E3SM NO_LEAP calendar,
# 72 twenty-minute steps per day), one mli file every 5083 steps (70 d 14 h
# 20 min) starting at 0002-01-01-00000. 5083 mod 72 = 43 is coprime with 72,
# so consecutive picks jump ~14.3 h in local time of day and the 37 picks
# land on 37 distinct steps of the diurnal cycle; 5083 steps is not a
# multiple of a year, so the picks also drift through the seasons.
FIRST_YEAR = 2
LAST_YEAR = 8
STEPS_PER_DAY = 72
STEP_SECONDS = 1200
STRIDE_STEPS = 5083
MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
CANARY_ORDINALS = (18,)

# Decode-garbage guards for a condensate mixing ratio (kg/kg). Deliberately
# wide: they reject byte garbage read as doubles, not model physics. Tiny
# negatives (numerical undershoot) are allowed, kept unchanged and counted.
Q_MIN = -1.0e-6
Q_MAX = 0.05
Q_FIELD_MAX_FLOOR = 1.0e-5   # some cloud must exist somewhere on the globe
ZERO_SHARE_FATAL = 0.90      # degeneracy guard (probed shares are ~0.31-0.35)
DBL_MIN_NORMAL = 2.2250738585072014e-308

SELECTION_COLUMNS = ["ordinal", "path", "ymd", "tod_seconds", "size_bytes", "lfs_sha256", "xet_hash"]


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


# ---------------------------------------------------------------------------
# Selection


def planned_steps() -> list[dict]:
    rows = []
    total_steps = (LAST_YEAR - FIRST_YEAR + 1) * 365 * STEPS_PER_DAY
    for ordinal, step in enumerate(range(0, total_steps, STRIDE_STEPS)):
        day, step_of_day = divmod(step, STEPS_PER_DAY)
        year_offset, day_of_year = divmod(day, 365)
        year = FIRST_YEAR + year_offset
        month = 0
        while day_of_year >= MONTH_DAYS[month]:
            day_of_year -= MONTH_DAYS[month]
            month += 1
        month += 1
        mday = day_of_year + 1
        tod = step_of_day * STEP_SECONDS
        path = f"train/{year:04d}-{month:02d}/E3SM-MMF.mli.{year:04d}-{month:02d}-{mday:02d}-{tod:05d}.nc"
        rows.append({"ordinal": ordinal, "path": path, "ymd": year * 10000 + month * 100 + mday, "tod_seconds": tod})
    return rows


def stem_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if not re.fullmatch(r"E3SM-MMF\.mli\.\d{4}-\d{2}-\d{2}-\d{5}\.nc", name):
        fail(f"unexpected file name {name!r}")
    return name[: -len(".nc")]


def read_selection(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != SELECTION_COLUMNS:
        fail(f"{path}: bad selection header")
    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(SELECTION_COLUMNS):
            fail(f"{path}: malformed row {line!r}")
        row = dict(zip(SELECTION_COLUMNS, parts))
        for key in ("ordinal", "ymd", "tod_seconds", "size_bytes"):
            row[key] = int(row[key])
        rows.append(row)
    planned = planned_steps()
    if [(r["ordinal"], r["path"], r["ymd"], r["tod_seconds"]) for r in rows] != [
        (p["ordinal"], p["path"], p["ymd"], p["tod_seconds"]) for p in planned
    ]:
        fail(f"{path} does not match the deterministic timestep rule")
    for row in rows:
        if row["size_bytes"] != FILE_SIZE:
            fail(f"{row['path']}: pinned size {row['size_bytes']} != {FILE_SIZE}")
        if not re.fullmatch(r"[0-9a-f]{64}", row["lfs_sha256"]) or not re.fullmatch(r"[0-9a-f]{64}", row["xet_hash"]):
            fail(f"{row['path']}: malformed pinned hashes")
    return rows


def load_paths_info(files: list[Path]) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    for file in files:
        data = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            fail(f"{file}: paths-info response is not a list")
        for item in data:
            if isinstance(item, dict) and item.get("type") == "file":
                entries[str(item.get("path"))] = item
    return entries


def cmd_plan(args) -> int:
    rows = planned_steps()
    out = Path(args.output)
    out.write_text("".join(row["path"] + "\n" for row in rows), encoding="utf-8")
    print(f"planned {len(rows)} timesteps -> {out}")
    return 0


def cmd_pin(args) -> int:
    entries = load_paths_info([Path(p) for p in args.paths_info])
    planned = planned_steps()
    missing = [row["path"] for row in planned if row["path"] not in entries]
    if missing:
        fail(f"{len(missing)} planned paths absent at revision, e.g. {missing[:3]}")
    lines = ["\t".join(SELECTION_COLUMNS)]
    for row in planned:
        item = entries[row["path"]]
        lfs = item.get("lfs") or {}
        size = int(item.get("size") or 0)
        if size != FILE_SIZE or int(lfs.get("size") or 0) != FILE_SIZE:
            fail(f"{row['path']}: unexpected size {size}")
        if not item.get("xetHash"):
            fail(f"{row['path']}: no xetHash in paths-info")
        lines.append("\t".join(str(x) for x in [row["ordinal"], row["path"], row["ymd"], row["tod_seconds"], size, lfs.get("oid"), item.get("xetHash")]))
    Path(args.output).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"pinned {len(planned)} files -> {args.output}")
    return 0


# ---------------------------------------------------------------------------
# Download-time validation


def cmd_check_meta(args) -> int:
    info = json.loads(Path(args.api_info).read_text(encoding="utf-8"))
    if info.get("id") != REPO or info.get("sha") != REVISION:
        fail(f"API record identity changed: id={info.get('id')!r} sha={info.get('sha')!r}")
    if info.get("gated") not in (False, None) or info.get("private") or info.get("disabled"):
        fail(f"repository access changed: gated={info.get('gated')!r} private={info.get('private')!r} disabled={info.get('disabled')!r}")
    license_id = str((info.get("cardData") or {}).get("license") or "")
    if license_id.lower() != "cc-by-4.0":
        fail(f"cardData.license changed: {license_id!r}")
    readme = Path(args.readme).read_text(encoding="utf-8")
    front = re.match(r"^---\s*\n(.*?)\n---", readme, flags=re.S)
    if not front or not re.search(r"^license:\s*cc-by-4\.0\s*$", front.group(1), flags=re.M):
        fail("README.md front matter no longer declares license: cc-by-4.0")
    print(f"meta_validation=ok repo={REPO} sha={REVISION} license=cc-by-4.0 gated=false")
    return 0


def cmd_check_paths(args) -> int:
    rows = read_selection(Path(args.selection))
    entries = load_paths_info([Path(p) for p in args.paths_info])
    for row in rows:
        item = entries.get(row["path"])
        if item is None:
            fail(f"{row['path']}: absent from paths-info at revision {REVISION}")
        lfs = item.get("lfs") or {}
        if int(item.get("size") or 0) != row["size_bytes"] or lfs.get("oid") != row["lfs_sha256"] or item.get("xetHash") != row["xet_hash"]:
            fail(f"{row['path']}: upstream metadata differs from pinned selection")
    print(f"paths_validation=ok files={len(rows)}")
    return 0


def parse_http(path: Path) -> tuple[dict, list[dict]]:
    """Split a curl --dump-header file into response blocks; return the final
    206 block and every block (lower-cased header names)."""
    text = path.read_text(encoding="iso-8859-1")
    blocks = []
    for chunk in re.split(r"(?=^HTTP/)", text, flags=re.M):
        if not chunk.strip():
            continue
        first, *rest = chunk.strip().splitlines()
        match = re.match(r"HTTP/\S+\s+(\d+)", first)
        if not match:
            continue
        headers = {}
        for line in rest:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        blocks.append({"status": int(match.group(1)), "reason": first, "headers": headers})
    blocks = [b for b in blocks if "connection established" not in b["reason"].lower()]
    finals = [b for b in blocks if b["status"] == 206]
    if not finals:
        fail(f"{path}: no 206 Partial Content response")
    return finals[-1], blocks


def strip_etag(value: str) -> str:
    value = value.strip()
    if value.startswith("W/"):
        value = value[2:]
    return value.strip('"')


def check_range_http(http_path: Path, row: dict, start: int, end: int) -> None:
    final, blocks = parse_http(http_path)
    content_range = final["headers"].get("content-range", "")
    expected = f"bytes {start}-{end}/{row['size_bytes']}"
    if content_range != expected:
        fail(f"{http_path.name}: Content-Range {content_range!r} != {expected!r}")
    etag = strip_etag(final["headers"].get("etag", ""))
    linked = [strip_etag(b["headers"]["x-linked-etag"]) for b in blocks if "x-linked-etag" in b["headers"]]
    if etag not in (row["xet_hash"], row["lfs_sha256"]):
        fail(f"{http_path.name}: CDN ETag {etag!r} matches neither pinned xet hash nor LFS sha256")
    if row["lfs_sha256"] not in linked and etag != row["lfs_sha256"]:
        fail(f"{http_path.name}: no X-Linked-Etag equal to pinned LFS sha256 {row['lfs_sha256']}")
    for block in blocks:
        size = block["headers"].get("x-linked-size")
        if size is not None and int(size) != row["size_bytes"]:
            fail(f"{http_path.name}: X-Linked-Size {size} != {row['size_bytes']}")


def check_header_layout(header: cdf5.Header, prefix: bytes, row: dict | None, label: str,
                        file_size: int = FILE_SIZE, ncol: int = NCOL, nlev: int = NLEV) -> dict:
    """Validate dims/types/offsets; return {'start', 'end', 'begins': {var: begin}}."""
    if header.version != 5:
        fail(f"{label}: expected CDF-5, got version {header.version}")
    if header.dim("ncol").length != ncol or header.dim("lev").length != nlev:
        fail(f"{label}: unexpected dims {header.dims}")
    if header.gattrs.get("calendar") != "NO_LEAP":
        fail(f"{label}: calendar attribute changed: {header.gattrs.get('calendar')!r}")
    vsize = ncol * nlev * 8
    begins = {}
    for name, _, _ in VARIABLES:
        var = header.var(name)
        dim_names = [header.dims[d].name for d in var.dimids]
        if var.nc_type != cdf5.NC_DOUBLE or dim_names != ["lev", "ncol"] or var.is_record:
            fail(f"{label}: {name} is {var.type_name} {dim_names} record={var.is_record}")
        if var.vsize != vsize or var.begin < header.header_end or var.begin + var.vsize > file_size:
            fail(f"{label}: {name} begin={var.begin} vsize={var.vsize} outside file of {file_size} bytes")
        begins[name] = var.begin
    first, second = (begins[v[0]] for v in VARIABLES)
    if second != first + vsize:
        fail(f"{label}: {VARIABLES[0][0]} and {VARIABLES[1][0]} are not adjacent (begins {first}, {second}); layout changed")
    if row is not None:
        for scalar, expected in (("ymd", row["ymd"]), ("tod", row["tod_seconds"])):
            item = header.var(scalar)
            if item.type_name != "NC_INT" or item.shape != [] or item.begin + 4 > len(prefix):
                fail(f"{label}: scalar {scalar} not readable from the {len(prefix)}-byte prefix")
            value = struct.unpack(">i", prefix[item.begin:item.begin + 4])[0]
            if value != expected:
                fail(f"{label}: in-file {scalar}={value} disagrees with file name ({expected})")
    return {"start": first, "end": second + vsize - 1, "begins": begins}


def field_stats(values, nlev: int = NLEV, ncol: int = NCOL) -> dict:
    zeros = negzero = neg = sub = 0
    for v in values:
        if v == 0.0:
            zeros += 1
            if math.copysign(1.0, v) < 0:
                negzero += 1
        elif v < 0.0:
            neg += 1
            if v > -DBL_MIN_NORMAL:
                sub += 1
        elif v < DBL_MIN_NORMAL:
            sub += 1
    return {"zeros": zeros, "negative_zeros": negzero, "negatives": neg, "subnormals": sub,
            "zero_share": zeros / len(values)}


def decode_field(raw: bytes, label: str, nlev: int = NLEV, ncol: int = NCOL, strict: bool = True) -> tuple[tuple, dict]:
    count = nlev * ncol
    if len(raw) != count * 8:
        fail(f"{label}: {len(raw)} bytes, expected {count * 8}")
    values = struct.unpack(f">{count}d", raw)
    if not all(math.isfinite(v) for v in values):
        fail(f"{label}: non-finite mixing-ratio values")
    lo, hi = min(values), max(values)
    if lo < Q_MIN or hi > Q_MAX:
        fail(f"{label}: mixing ratio range {lo!r}..{hi!r} kg/kg outside [{Q_MIN}, {Q_MAX}]")
    if lo == hi:
        fail(f"{label}: constant field")
    stats = field_stats(values, nlev, ncol)
    if strict:
        if hi < Q_FIELD_MAX_FLOOR:
            fail(f"{label}: field maximum {hi!r} kg/kg implausibly small (no cloud anywhere)")
        if stats["zero_share"] >= ZERO_SHARE_FATAL:
            fail(f"{label}: zero share {stats['zero_share']:.3f} >= {ZERO_SHARE_FATAL}")
        # Gross vertical structure: condensate in the troposphere (levels
        # 20..59) dwarfs the trace background of the model top (levels 0..9).
        top = sum(abs(v) for v in values[: 10 * ncol]) / (10 * ncol)
        trop = sum(abs(v) for v in values[20 * ncol:]) / ((nlev - 20) * ncol)
        if not trop > 1.0e3 * top:
            fail(f"{label}: implausible vertical structure (top mean {top!r}, troposphere mean {trop!r})")
    stats["min"], stats["max"] = lo, hi
    return values, stats


def paths_for(download_dir: Path, row: dict) -> dict[str, Path]:
    stem = stem_of(row["path"])
    return {
        "head": download_dir / "heads" / f"{stem}.head",
        "head_http": download_dir / "heads" / f"{stem}.head.http",
        "data": download_dir / "slabs" / f"{stem}.q0002_q0003.be",
        "data_http": download_dir / "slabs" / f"{stem}.q0002_q0003.be.http",
    }


def read_plan(path: Path) -> dict[str, dict]:
    plan = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        ordinal, repo_path, start, end, b2, b3 = line.split("\t")
        plan[repo_path] = {"start": int(start), "end": int(end),
                           "begins": {VARIABLES[0][0]: int(b2), VARIABLES[1][0]: int(b3)}}
    return plan


def cmd_validate_heads(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    plan_lines = []
    starts = set()
    for row in rows:
        paths = paths_for(download_dir, row)
        prefix = paths["head"].read_bytes()
        if len(prefix) != HEAD_BYTES:
            fail(f"{paths['head'].name}: {len(prefix)} bytes, expected {HEAD_BYTES}")
        check_range_http(paths["head_http"], row, 0, HEAD_BYTES - 1)
        try:
            header = cdf5.parse_header(prefix)
        except cdf5.NeedMoreBytes as exc:
            fail(f"{paths['head'].name}: header longer than the {HEAD_BYTES}-byte prefix; raise HEAD_BYTES ({exc})")
        except cdf5.CDFError as exc:
            fail(f"{paths['head'].name}: header parse failed: {exc}")
        layout = check_header_layout(header, prefix, row, paths["head"].name)
        starts.add(layout["start"])
        b = layout["begins"]
        plan_lines.append(f"{row['ordinal']}\t{row['path']}\t{layout['start']}\t{layout['end']}\t{b[VARIABLES[0][0]]}\t{b[VARIABLES[1][0]]}")
    Path(args.plan).write_text("\n".join(plan_lines) + "\n", encoding="utf-8")
    print(f"head_validation=ok files={len(rows)} slab_start_offsets={sorted(starts)} plan={args.plan}")
    return 0


def split_slab(raw: bytes, layout: dict, label: str) -> dict[str, bytes]:
    if len(raw) != layout["end"] - layout["start"] + 1:
        fail(f"{label}: slab is {len(raw)} bytes, plan says {layout['end'] - layout['start'] + 1}")
    out = {}
    for name, _, _ in VARIABLES:
        off = layout["begins"][name] - layout["start"]
        out[name] = raw[off:off + VSIZE]
    return out


def cmd_validate_data(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    plan = read_plan(Path(args.plan))
    digests = {}
    totals = {name: {"zeros": 0, "negatives": 0, "subnormals": 0, "negative_zeros": 0} for name, _, _ in VARIABLES}
    for row in rows:
        paths = paths_for(download_dir, row)
        layout = plan[row["path"]]
        check_range_http(paths["data_http"], row, layout["start"], layout["end"])
        parts = split_slab(paths["data"].read_bytes(), layout, paths["data"].name)
        for name, raw in parts.items():
            _, stats = decode_field(raw, f"{paths['data'].name}:{name}")
            for key in totals[name]:
                totals[name][key] += stats[key]
            digest = hashlib.sha256(raw).hexdigest()
            if digest in digests:
                fail(f"{paths['data'].name}:{name}: identical payload to {digests[digest]}")
            digests[digest] = f"{paths['data'].name}:{name}"
    n = len(rows) * VALUE_COUNT
    for name, t in totals.items():
        print(f"{name}: zero_share={t['zeros'] / n:.4f} negatives={t['negatives']} negative_zeros={t['negative_zeros']} subnormals={t['subnormals']}")
    print(f"data_validation=ok files={len(rows)} distinct_payloads={len(digests)}")
    return 0


def cmd_check_canaries(args) -> int:
    """Whole-file canaries: sha256 equals the pinned LFS oid, and the separately
    range-fetched header prefix and q0002+q0003 slab equal the same byte
    slices of the verified whole file (proves the CDN Range semantics)."""
    rows = {row["ordinal"]: row for row in read_selection(Path(args.selection))}
    download_dir = Path(args.download_dir)
    plan = read_plan(Path(args.plan))
    for ordinal in CANARY_ORDINALS:
        row = rows[ordinal]
        whole_path = download_dir / "canary" / row["path"].rsplit("/", 1)[-1]
        h = hashlib.sha256()
        with whole_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        if whole_path.stat().st_size != row["size_bytes"] or h.hexdigest() != row["lfs_sha256"]:
            fail(f"canary {whole_path.name}: size/sha256 differ from pinned LFS object")
        paths = paths_for(download_dir, row)
        layout = plan[row["path"]]
        with whole_path.open("rb") as fh:
            head = fh.read(HEAD_BYTES)
            fh.seek(layout["start"])
            slab = fh.read(layout["end"] - layout["start"] + 1)
        if head != paths["head"].read_bytes():
            fail(f"canary {whole_path.name}: header range bytes differ from the whole file")
        if slab != paths["data"].read_bytes():
            fail(f"canary {whole_path.name}: q0002+q0003 range bytes differ from the whole file")
        header = cdf5.parse_header(head)
        last = max(v.begin + v.vsize for v in header.vars)
        if last != row["size_bytes"]:
            fail(f"canary {whole_path.name}: variables end at {last}, file is {row['size_bytes']} bytes")
    print(f"canary_validation=ok ordinals={list(CANARY_ORDINALS)} (sha256 + range-slice equality)")
    return 0


# ---------------------------------------------------------------------------
# Build and verify


def sample_relpath(row: dict, series_id: str, tag: str) -> str:
    return f"samples/{DATASET_ID}/{series_id}/{stem_of(row['path'])}.state_{tag}.f64le.bin"


def be_to_le_array(raw: bytes) -> bytes:
    """Bit-exact big-endian -> little-endian float64 via a pure byte swap."""
    arr = array("d")
    if arr.itemsize != 8:
        fail("array('d') itemsize is not 8")
    arr.frombytes(raw)
    if sys.byteorder == "little":
        arr.byteswap()
    out = arr.tobytes()
    if sys.byteorder != "little":
        fail("build host must be little-endian")
    return out


def stored_minmax(payload: bytes) -> tuple[float, float]:
    vals = struct.unpack(f"<{len(payload) // 8}d", payload)
    return min(vals), max(vals)


def derive(download_dir: Path, row: dict) -> list[tuple[str, str, bytes, dict, int]]:
    """Return [(series_id, tag, little-endian payload, stats, begin)] for one timestep."""
    paths = paths_for(download_dir, row)
    prefix = paths["head"].read_bytes()
    header = cdf5.parse_header(prefix)
    layout = check_header_layout(header, prefix, row, paths["head"].name)
    parts = split_slab(paths["data"].read_bytes(), layout, paths["data"].name)
    out = []
    for name, series_id, tag in VARIABLES:
        raw = parts[name]
        _, stats = decode_field(raw, f"{paths['data'].name}:{name}")
        payload = be_to_le_array(raw)
        lo, hi = stored_minmax(payload)
        stats["min"], stats["max"] = lo, hi
        out.append((series_id, tag, payload, stats, layout["begins"][name], name))
    return out


def index_row(row: dict, series_id: str, tag: str, payload: bytes, stats: dict, begin: int, variable: str) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": series_id,
        "sample_path": sample_relpath(row, series_id, tag),
        "numeric_kind": "float",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(payload),
        "value_count": VALUE_COUNT,
        "shape": [NLEV, NCOL],
        "axes": ["lev", "ncol"],
        "source_repo": f"https://huggingface.co/datasets/{REPO}",
        "source_revision": REVISION,
        "source_path": row["path"],
        "source_lfs_sha256": row["lfs_sha256"],
        "source_variable": variable,
        "source_byte_range": [begin, begin + VSIZE - 1],
        "model_ymd": row["ymd"],
        "model_tod_seconds": row["tod_seconds"],
        "min": stats["min"],
        "max": stats["max"],
        "zero_count": stats["zeros"],
        "negative_count": stats["negatives"],
        "negative_zero_count": stats["negative_zeros"],
        "subnormal_count": stats["subnormals"],
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def cmd_build(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    base = data_root / "samples" / DATASET_ID
    for series_id in SERIES_IDS:
        series_dir = base / series_id
        series_dir.mkdir(parents=True, exist_ok=True)
        for stale in series_dir.glob("*"):
            stale.unlink()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    out_rows = []
    agg = {s: {"samples": 0, "bytes": 0, "zeros": 0, "negatives": 0, "negative_zeros": 0, "subnormals": 0,
               "min": math.inf, "max": -math.inf, "max_zero_share": 0.0} for s in SERIES_IDS}
    for row in rows:
        for series_id, tag, payload, stats, begin, variable in derive(download_dir, row):
            target = data_root / sample_relpath(row, series_id, tag)
            tmp = target.with_suffix(target.suffix + ".part")
            tmp.write_bytes(payload)
            tmp.replace(target)
            out_rows.append(index_row(row, series_id, tag, payload, stats, begin, variable))
            a = agg[series_id]
            a["samples"] += 1
            a["bytes"] += len(payload)
            for key in ("zeros", "negatives", "negative_zeros", "subnormals"):
                a[key] += stats[key]
            a["min"], a["max"] = min(a["min"], stats["min"]), max(a["max"], stats["max"])
            a["max_zero_share"] = max(a["max_zero_share"], stats["zero_share"])
        print(f"[build] {row['ordinal']:>3} {row['path']}")
    out_rows.sort(key=lambda r: (SERIES_IDS.index(r["series_id"]), r["sample_path"]))
    index_tmp = index_path.with_suffix(".jsonl.part")
    index_tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in out_rows), encoding="utf-8")
    index_tmp.replace(index_path)
    for a in agg.values():
        a["zero_share"] = a["zeros"] / (a["samples"] * VALUE_COUNT)
    stats_out = {"dataset_id": DATASET_ID, "timesteps": len(rows), "first": rows[0]["path"], "last": rows[-1]["path"], "series": agg}
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats_out, indent=1) + "\n", encoding="utf-8")
    for series_id, a in agg.items():
        print(f"build ok series={series_id} samples={a['samples']} bytes={a['bytes']} zero_share={a['zero_share']:.4f} "
              f"max_zero_share={a['max_zero_share']:.4f} negatives={a['negatives']} negative_zeros={a['negative_zeros']} "
              f"subnormals={a['subnormals']} range={a['min']!r}..{a['max']!r}")
    return 0


def cmd_verify(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    mseries = {s.get("id"): s for s in manifest.get("series", [])}
    if sorted(k for k, s in mseries.items() if s.get("role") == "primary") != sorted(SERIES_IDS):
        fail(f"manifest primary series {sorted(mseries)} != {sorted(SERIES_IDS)}")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {}
    for entry in index_rows:
        if entry["sample_path"] in by_path:
            fail(f"duplicate index row {entry['sample_path']}")
        by_path[entry["sample_path"]] = entry
    if len(index_rows) != len(rows) * len(VARIABLES):
        fail(f"index has {len(index_rows)} rows, expected {len(rows) * len(VARIABLES)}")
    digests = set()
    per_series = {s: {"files": set(), "bytes": 0, "count": 0, "zeros": 0} for s in SERIES_IDS}
    for row in rows:
        paths = paths_for(download_dir, row)
        prefix = paths["head"].read_bytes()
        layout = check_header_layout(cdf5.parse_header(prefix), prefix, row, paths["head"].name)
        slab = paths["data"].read_bytes()
        if len(slab) != layout["end"] - layout["start"] + 1:
            fail(f"{paths['data'].name}: slab size mismatch")
        for name, series_id, tag in VARIABLES:
            rel = sample_relpath(row, series_id, tag)
            entry = by_path.get(rel)
            if entry is None:
                fail(f"index row missing for {rel}")
            off = layout["begins"][name] - layout["start"]
            source = slab[off:off + VSIZE]
            # Independent conversion path: reverse each 8-byte group (no array,
            # no float arithmetic) and compare with the stored bytes.
            swapped = b"".join(source[i:i + 8][::-1] for i in range(0, VSIZE, 8))
            on_disk = (data_root / rel).read_bytes()
            if on_disk != swapped:
                fail(f"{rel}: stored bytes differ from the byte-reversed source slab")
            _, stats = decode_field(source, f"{rel}:source")
            stored = struct.unpack(f"<{VALUE_COUNT}d", on_disk)
            lo, hi = min(stored), max(stored)
            stats["min"], stats["max"] = lo, hi
            expected = index_row(row, series_id, tag, on_disk, stats, layout["begins"][name], name)
            if entry != expected:
                diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
                fail(f"index row for {rel} differs from re-derivation in {diff}")
            distinct = len(set(on_disk[i:i + 8] for i in range(0, VSIZE, 8)))
            if distinct < VALUE_COUNT // 10:
                fail(f"{rel}: degenerate field ({distinct} distinct values)")
            if entry["sha256"] in digests:
                fail(f"{rel}: duplicate sample payload")
            digests.add(entry["sha256"])
            ps = per_series[series_id]
            ps["files"].add(Path(rel).name)
            ps["bytes"] += len(on_disk)
            ps["count"] += 1
            ps["zeros"] += stats["zeros"]
    base = data_root / "samples" / DATASET_ID
    for series_id, ps in per_series.items():
        present = {p.name for p in (base / series_id).iterdir()}
        if present != ps["files"]:
            fail(f"{series_id}: unexpected files {sorted(present - ps['files'])[:5]} missing {sorted(ps['files'] - present)[:5]}")
        m = mseries[series_id]
        if m.get("sample_count") != ps["count"] or m.get("total_size_bytes") != ps["bytes"]:
            fail(f"{series_id}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} != realized {ps['count']}/{ps['bytes']}")
        share = ps["zeros"] / (ps["count"] * VALUE_COUNT)
        if share >= 0.80:
            fail(f"{series_id}: overall zero share {share:.3f} reaches the 80% fill threshold")
        print(f"verify ok series={series_id} samples={ps['count']} bytes={ps['bytes']} zero_share={share:.4f}")
    other = sorted(p.name for p in base.iterdir() if p.name not in SERIES_IDS)
    if other:
        fail(f"unexpected entries under samples/{DATASET_ID}: {other}")
    print(f"verify ok total_samples={len(index_rows)} distinct_payloads={len(digests)}")
    return 0


# ---------------------------------------------------------------------------
# Self-test of the conversion on a synthetic CDF-5 file


def cmd_selftest(args) -> int:
    ncol, nlev = 11, 6
    count = ncol * nlev
    q2 = [0.0] * count
    q3 = [0.0] * count
    specials = [5e-324, 2.2250738585072009e-308, -1e-310, -0.0, 1.0398479881363072e-57,
                8.518210324063287e-4, -3.5e-21, 1.1382963226214293e-40]
    for i in range(count):
        q2[i] = (i * 1.234567890123e-6) if i % 3 else 0.0
        q3[i] = (i * 7.654321e-7 + 1e-40) if i % 4 else 0.0
    for j, s in enumerate(specials):
        q2[j * 5 + 1] = s
        q3[count - 1 - j * 3] = s
    pre = struct.pack(f">{count}d", *[300.0 - i for i in range(count)])
    be2 = struct.pack(f">{count}d", *q2)
    be3 = struct.pack(f">{count}d", *q3)
    blob = cdf5.write_synthetic(5, [("ncol", ncol), ("lev", nlev)], [("ne", 4, 30), ("calendar", 2, "NO_LEAP")], [
        ("ymd", [], [], 4, struct.pack(">i", 30615)),
        ("tod", [], [], 4, struct.pack(">i", 36000)),
        ("state_q0001", ["lev", "ncol"], [], 6, pre),
        ("state_q0002", ["lev", "ncol"], [], 6, be2),
        ("state_q0003", ["lev", "ncol"], [], 6, be3),
        ("state_t", ["lev", "ncol"], [], 6, pre),
    ])
    header = cdf5.parse_header(blob)
    layout = check_header_layout(header, blob, {"ymd": 30615, "tod_seconds": 36000}, "selftest",
                                 file_size=len(blob), ncol=ncol, nlev=nlev)
    slab = blob[layout["start"]:layout["end"] + 1]
    vs = count * 8
    for name, be, ref in (("state_q0002", be2, q2), ("state_q0003", be3, q3)):
        off = layout["begins"][name] - layout["start"]
        part = slab[off:off + vs]
        if part != be:
            fail(f"selftest: {name} slice mismatch")
        le = be_to_le_array(part)
        if le != struct.pack(f"<{count}d", *ref):
            fail(f"selftest: {name} byte swap is not bit-exact")
        if le != b"".join(part[i:i + 8][::-1] for i in range(0, vs, 8)):
            fail(f"selftest: {name} array swap disagrees with slice reversal")
        stats = field_stats(struct.unpack(f"<{count}d", le), nlev, ncol)
        if stats["negative_zeros"] != 1 or stats["subnormals"] != 3:
            fail(f"selftest: {name} special-value counts wrong {stats}")
        decode_field(part, f"selftest:{name}", nlev, ncol, strict=False)
    # Non-adjacent layout must be rejected.
    bad = cdf5.write_synthetic(5, [("ncol", ncol), ("lev", nlev)], [("calendar", 2, "NO_LEAP")], [
        ("state_q0002", ["lev", "ncol"], [], 6, be2),
        ("state_t", ["lev", "ncol"], [], 6, pre),
        ("state_q0003", ["lev", "ncol"], [], 6, be3),
    ])
    try:
        check_header_layout(cdf5.parse_header(bad), bad, None, "selftest-bad", file_size=len(bad), ncol=ncol, nlev=nlev)
    except SystemExit:
        pass
    else:
        fail("selftest: non-adjacent layout accepted")
    # Truncated header prefix must raise NeedMoreBytes.
    try:
        cdf5.parse_header(blob[: header.header_end - 3])
    except cdf5.NeedMoreBytes:
        pass
    else:
        fail("selftest: truncated header accepted")
    print("selftest_convert=ok (CDF-5 slab slicing, bit-exact BE->LE swap incl. -0.0/subnormals/tiny negatives, layout guard)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--output", required=True)
    p = sub.add_parser("pin")
    p.add_argument("--output", required=True)
    p.add_argument("paths_info", nargs="+")
    p = sub.add_parser("check-meta")
    p.add_argument("--api-info", required=True)
    p.add_argument("--readme", required=True)
    p = sub.add_parser("check-paths")
    p.add_argument("--selection", required=True)
    p.add_argument("paths_info", nargs="+")
    for name in ("validate-heads", "validate-data", "check-canaries"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--plan", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    handlers = {
        "selftest": cmd_selftest,
        "plan": cmd_plan,
        "pin": cmd_pin,
        "check-meta": cmd_check_meta,
        "check-paths": cmd_check_paths,
        "validate-heads": cmd_validate_heads,
        "validate-data": cmd_validate_data,
        "check-canaries": cmd_check_canaries,
        "build": cmd_build,
        "verify": cmd_verify,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
