#!/usr/bin/env python3
"""Extract the natural gamma-ray (GR, API units) curve from KGS LAS 2.0 files.

Input: the complete flat KGS yearly LAS archives (2021-2025), processed in
year order and, within a year, in member-name order. The exact-duplicate and
near-duplicate rules run over the union of all years.

Pure standard library. One output sample per eligible LAS file (one logging
run of one well): the GR column of the ~A block, leading/trailing NULL runs
trimmed, stored as little-endian IEEE-754 float32.

Eligibility rules (all must hold; each rejection is counted by reason):
  * ~V VERS is 2.x and WRAP is NO
  * no digitized-raster marker (neuralog / digitiz / raster) in the header text
  * ~W STEP is +/-0.5 with unit F or FT, ~W NULL parses as a number
  * exactly one ~C curve whose mnemonic is exactly GR; its unit is GAPI or API
  * ~W SRVC does not name Halliburton (per-file count lattice, see README)
  * no ~W/~P DATE/DATEn/LDAT/LOGDATE field carries a year before 2000
    (retroactively digitized historic logs)
  * every ~A data row has exactly one token per ~C curve, every token parses
  * the first (depth) column advances by exactly STEP on every row
  * every non-NULL GR token is a fixed-point decimal with exactly 4 fraction
    digits (the dominant 0.0001 API lattice); files written at 2 decimals
    form a separate, coarser lattice and are excluded
  * no non-finite GR value and no foreign sentinel (<= -999 or >= 9999)
  * after trimming leading/trailing NULL runs: no interior NULL, at least
    1,000 values, not constant, and no single value covering > 50% of samples
  * the float32 array is not byte-identical to an earlier kept file (any
    earlier year, or earlier member name in the same year)
  * near-duplicate pass over the survivors of all years: if two curves share
    any run of OVERLAP_WINDOW identical consecutive float32 values
    (non-constant run), only the longer one is kept (ties: earlier year, then
    earlier member name). This removes resubmissions of the same log with a
    slightly different depth range, also across years.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "kgs_las_gamma_ray_f32"
SERIES_ID = "gr_gapi_f32"
MIN_VALUES = 1000
REQUIRED_DECIMALS = 4
MAX_DOMINANT_FRACTION = 0.5
OVERLAP_WINDOW = 64
DIGITIZED_RE = re.compile(r"neura\s*log|digiti[sz]|raster", re.IGNORECASE)
# Log/completion date fields (~W or ~P) and the earliest year accepted. Logs
# dated before 2000 that reached KGS in 2021-2025 are retroactive
# digitizations of paper logs (the 2025 batch 1055936286-369 spans 1966-1998).
DATE_MNEM_RE = re.compile(r"^(DATE\d*|LDAT|LOGDATE)$", re.IGNORECASE)
YEAR4_RE = re.compile(r"(?<!\d)(19\d\d|20\d\d)(?!\d)")
YEAR2_RE = re.compile(r"(?<!\d)\d{1,2}[/-]\d{1,2}[/-](\d{2})(?!\d)")
MIN_LOG_YEAR = 2000
# Halliburton exports GR as integer counts times a per-file calibration factor,
# so its values sit on a coarse per-file lattice (steps 0.0035-0.047 API)
# instead of the dense 0.0001 API lattice of the other companies.
EXCLUDED_SRVC_RE = re.compile(r"halliburton", re.IGNORECASE)
A_SECTION_RE = re.compile(rb"(?m)^[ \t]*~[Aa]")
FIXED_RE = re.compile(r"^-?\d+\.(\d+)$")


class Reject(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def parse_header_line(line: str):
    """Parse 'MNEM.UNIT  VALUE : DESCRIPTION' (LAS 2.0). Returns None if no dot."""
    dot = line.find(".")
    if dot < 0:
        return None
    mnem = line[:dot].strip()
    rest = line[dot + 1:]
    unit_match = re.match(r"\S*", rest)
    unit = unit_match.group(0) if unit_match else ""
    rest = rest[len(unit):]
    colon = rest.rfind(":")
    value = (rest[:colon] if colon >= 0 else rest).strip()
    desc = rest[colon + 1:].strip() if colon >= 0 else ""
    return mnem, unit, value, desc


def parse_header(text: str) -> dict:
    sections: dict[str, list] = collections.defaultdict(list)
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("~"):
            section = line[1:2].upper()
            continue
        if line.startswith("#") or section is None:
            continue
        parsed = parse_header_line(line)
        if parsed is not None:
            sections[section].append(parsed)
    return sections


def header_fields(text: str) -> dict:
    """Validate the header (text before ~A) and return the parsing plan."""
    if DIGITIZED_RE.search(text):
        raise Reject("digitized_marker")
    sections = parse_header(text)
    version: dict[str, str] = {}
    for mnem, _unit, value, _desc in sections.get("V", []):
        version.setdefault(mnem.upper(), value)
    vers = version.get("VERS", "")
    if not re.match(r"^2(\.\d*)?$", vers.split()[0] if vers else ""):
        raise Reject("not_las_2", vers)
    wrap = version.get("WRAP", "").split()
    if not wrap or wrap[0].upper() != "NO":
        raise Reject("wrap_not_no", version.get("WRAP", ""))
    well = {}
    for mnem, unit, value, desc in sections.get("W", []):
        well.setdefault(mnem.upper(), (unit, value, desc))
    if "STEP" not in well or "NULL" not in well:
        raise Reject("missing_step_or_null")
    step_unit, step_value, _ = well["STEP"]
    try:
        step = float(step_value.split()[0])
        null = float(well["NULL"][1].split()[0])
    except (ValueError, IndexError):
        raise Reject("unparsable_step_or_null", f"{step_value!r} {well['NULL'][1]!r}")
    if step_unit.upper() not in ("F", "FT"):
        raise Reject("step_unit_not_feet", step_unit)
    if abs(abs(step) - 0.5) > 1e-9:
        raise Reject("step_not_0p5_ft", repr(step))
    curves = sections.get("C", [])
    if len(curves) < 2:
        raise Reject("too_few_curves")
    gr = [i for i, (m, _u, _v, _d) in enumerate(curves) if m.upper() == "GR"]
    if len(gr) != 1:
        raise Reject("gr_curve_count_not_1", str(len(gr)))
    gr_index = gr[0]
    if gr_index == 0:
        raise Reject("gr_is_first_curve")
    gr_unit = curves[gr_index][1]
    if gr_unit.upper() not in ("GAPI", "API"):
        raise Reject("gr_unit_not_api", gr_unit)
    srvc = well.get("SRVC", ("", "", ""))[1]
    if EXCLUDED_SRVC_RE.search(srvc):
        raise Reject("service_company_halliburton", srvc)
    years = []
    for sec in ("W", "P"):
        for mnem, _unit, value, _desc in sections.get(sec, []):
            if not DATE_MNEM_RE.match(mnem):
                continue
            found = [int(y) for y in YEAR4_RE.findall(value)]
            if not found:
                found = [int(yy) + (1900 if int(yy) >= 30 else 2000) for yy in YEAR2_RE.findall(value)]
            years.extend(found)
    if years and min(years) < MIN_LOG_YEAR:
        raise Reject("log_date_before_2000", str(min(years)))
    return {
        "step": step,
        "null": null,
        "ncurves": len(curves),
        "gr_index": gr_index,
        "gr_unit": gr_unit,
        "depth_mnemonic": curves[0][0],
        "service_company": srvc,
        "start_depth": well.get("STRT", ("", "", ""))[1],
    }


def split_member(data: bytes) -> tuple[str, bytes]:
    matches = list(A_SECTION_RE.finditer(data))
    if len(matches) != 1:
        raise Reject("a_section_count_not_1", str(len(matches)))
    start = matches[0].start()
    header = data[:start].decode("latin-1")
    body_start = data.find(b"\n", start)
    body = b"" if body_start < 0 else data[body_start + 1:]
    return header, body


def extract_gr(data: bytes) -> tuple[dict, list[float]]:
    header, body = split_member(data)
    plan = header_fields(header)
    ncurves, gi, step, null = plan["ncurves"], plan["gr_index"], plan["step"], plan["null"]
    tokens: list[str] = []
    depths: list[float] = []
    for raw in body.decode("latin-1").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != ncurves:
            raise Reject("ragged_row", f"{len(parts)} != {ncurves}")
        try:
            depths.append(float(parts[0]))
        except ValueError:
            raise Reject("unparsable_depth", parts[0])
        tokens.append(parts[gi])
    if not tokens:
        raise Reject("no_data_rows")
    for i in range(1, len(depths)):
        if abs((depths[i] - depths[i - 1]) - step) > 1e-3:
            raise Reject("depth_step_irregular", f"row {i}: {depths[i - 1]} -> {depths[i]}")
    values: list[float] = []
    is_null: list[bool] = []
    decimals: collections.Counter = collections.Counter()
    for tok in tokens:
        try:
            v = float(tok)
        except ValueError:
            raise Reject("unparsable_gr_token", tok)
        if not math.isfinite(v):
            raise Reject("non_finite_gr", tok)
        n = v == null
        values.append(v)
        is_null.append(n)
        if not n:
            m = FIXED_RE.match(tok)
            decimals[len(m.group(1)) if m else -1] += 1
    plan["decimals"] = dict(decimals)
    plan["rows"] = len(tokens)
    if not decimals:
        raise Reject("all_null")
    if set(decimals) != {REQUIRED_DECIMALS}:
        lattice = "+".join(str(d) for d in sorted(decimals))
        raise Reject("gr_precision_not_4_decimals", lattice)
    first = is_null.index(False)
    last = len(is_null) - 1 - is_null[::-1].index(False)
    kept = values[first:last + 1]
    if any(is_null[first:last + 1]):
        raise Reject("interior_null", str(sum(is_null[first:last + 1])))
    if any(v <= -999.0 or v >= 9999.0 for v in kept):
        raise Reject("foreign_sentinel")
    plan["leading_null_trimmed"] = first
    plan["trailing_null_trimmed"] = len(values) - 1 - last
    plan["start_depth_ft"] = depths[first]
    plan["end_depth_ft"] = depths[last]
    return plan, kept


def to_f32_bytes(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def quality_checks(raw: bytes) -> tuple[float, float]:
    n = len(raw) // 4
    if n < MIN_VALUES:
        raise Reject("fewer_than_1000_values", str(n))
    f32 = struct.unpack(f"<{n}f", raw)
    counts = collections.Counter(raw[i:i + 4] for i in range(0, len(raw), 4))
    if len(counts) == 1:
        raise Reject("constant")
    if counts.most_common(1)[0][1] > MAX_DOMINANT_FRACTION * n:
        raise Reject("dominant_value")
    return min(f32), max(f32)


def overlap_survivors(raws: list[bytes], keys_: list[tuple]) -> tuple[set[int], dict[int, int]]:
    """Greedy near-duplicate removal: longest first (ties: smaller (year, name) key).

    Window digests are 64-bit BLAKE2b values stored as ints to keep the
    union-wide table compact (~10M windows)."""
    width = 4 * OVERLAP_WINDOW
    order = sorted(range(len(raws)), key=lambda i: (-len(raws[i]), keys_[i]))
    owner: dict[int, int] = {}
    keep: set[int] = set()
    why: dict[int, int] = {}
    for i in order:
        raw = raws[i]
        keys = []
        hit = None
        for off in range(0, len(raw) - width + 1, 4):
            win = raw[off:off + width]
            if win == raw[off:off + 4] * OVERLAP_WINDOW:
                continue  # constant run: not evidence of a shared source
            key = int.from_bytes(hashlib.blake2b(win, digest_size=8).digest(), "little")
            if key in owner:
                hit = owner[key]
                break
            keys.append(key)
        if hit is not None:
            why[i] = hit
            continue
        keep.add(i)
        for key in keys:
            owner[key] = i
    return keep, why


def read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """Read the header first; only inflate the rest when the header is eligible."""
    with zf.open(info) as fh:
        data = fh.read(65536)
        while not A_SECTION_RE.search(data):
            chunk = fh.read(262144)
            if not chunk:
                break
            data += chunk
        match = A_SECTION_RE.search(data)
        if match is None:
            raise Reject("a_section_count_not_1", "0")
        header_fields(data[:match.start()].decode("latin-1"))
        return data + fh.read()


def build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    series_dir = samples_dir / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if samples_dir.exists():
        for old in samples_dir.rglob("*.bin"):
            old.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    reasons: collections.Counter = collections.Counter()
    reasons_by_archive: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    reason_examples: dict[str, list] = collections.defaultdict(list)
    precision_by_company: collections.Counter = collections.Counter()
    precision_by_archive_company: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    kept_by_company: collections.Counter = collections.Counter()
    kept_by_archive_company: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    gr_units: collections.Counter = collections.Counter()
    members_by_archive: dict[str, int] = {}
    seen: dict[str, tuple[int, str]] = {}
    member_years: dict[str, list[int]] = collections.defaultdict(list)
    cross_archive = collections.Counter()
    candidates = []
    rows = []
    aggregate = hashlib.sha256()
    archives = sorted(parse_archive_arg(a) for a in args.archive)
    if len({y for y, _ in archives}) != len(archives):
        print("FATAL: duplicate archive year", file=sys.stderr)
        return 1
    for year, path in archives:
        yk = str(year)
        with zipfile.ZipFile(path) as zf:
            infos = sorted(zf.infolist(), key=lambda i: i.filename)
            members_by_archive[yk] = len(infos)
            for n, info in enumerate(infos, 1):
                name = info.filename
                stem = name.rsplit(".", 1)[0]
                member_years[name].append(year)
                data = b""
                try:
                    data = read_member(zf, info)
                    plan, values = extract_gr(data)
                    raw = to_f32_bytes(values)
                    lo, hi = quality_checks(raw)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest in seen:
                        if seen[digest][0] != year:
                            cross_archive["duplicate_gr_array"] += 1
                        raise Reject("duplicate_gr_array", f"{seen[digest][0]}/{seen[digest][1]}")
                except Reject as rej:
                    reasons[rej.reason] += 1
                    reasons_by_archive[yk][rej.reason] += 1
                    if len(reason_examples[rej.reason]) < 5:
                        reason_examples[rej.reason].append(f"{year}/{name}: {rej.detail}"[:160])
                    if rej.reason == "gr_precision_not_4_decimals":
                        label = f"{rej.detail} | {srvc_of(data)}"
                        precision_by_company[label] += 1
                        precision_by_archive_company[yk][label] += 1
                    continue
                seen[digest] = (year, name)
                srvc = plan["service_company"].strip().upper() or "(blank)"
                precision_by_company[f"4 | {srvc}"] += 1
                precision_by_archive_company[yk][f"4 | {srvc}"] += 1
                out = series_dir / f"{year}_{stem}.bin"
                candidates.append((raw, srvc, {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(out.resolve().relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(raw),
                    "value_count": len(values),
                    "source_archive": year,
                    "source_member": name,
                    "service_company": plan["service_company"].strip(),
                    "gr_unit": plan["gr_unit"],
                    "step_ft": plan["step"],
                    "null_value": plan["null"],
                    "start_depth_ft": plan["start_depth_ft"],
                    "end_depth_ft": plan["end_depth_ft"],
                    "leading_null_trimmed": plan["leading_null_trimmed"],
                    "trailing_null_trimmed": plan["trailing_null_trimmed"],
                    "min": lo,
                    "max": hi,
                    "sha256": digest,
                }))
                if n % 500 == 0:
                    print(f"progress archive={year} members={n}/{len(infos)} candidates={len(candidates)}", flush=True)
        print(f"archive_done year={year} members={members_by_archive[yk]} candidates_so_far={len(candidates)}", flush=True)
    keys_ = [(c[2]["source_archive"], c[2]["source_member"]) for c in candidates]
    keep, why = overlap_survivors([c[0] for c in candidates], keys_)
    for i, (raw, srvc, row) in enumerate(candidates):
        yk = str(row["source_archive"])
        if i not in keep:
            owner = candidates[why[i]][2]
            reasons["overlaps_longer_curve"] += 1
            reasons_by_archive[yk]["overlaps_longer_curve"] += 1
            if owner["source_archive"] != row["source_archive"]:
                cross_archive["overlaps_longer_curve"] += 1
            if len(reason_examples["overlaps_longer_curve"]) < 100:
                reason_examples["overlaps_longer_curve"].append(
                    f"{row['source_archive']}/{row['source_member']}: {owner['source_archive']}/{owner['source_member']}")
            continue
        kept_by_company[srvc] += 1
        kept_by_archive_company[yk][srvc] += 1
        gr_units[row["gr_unit"]] += 1
        (data_root / row["sample_path"]).write_bytes(raw)
        aggregate.update(raw)
        rows.append(row)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "archives": [y for y, _ in archives],
        "members_total": sum(members_by_archive.values()),
        "members_by_archive": members_by_archive,
        "member_names_in_more_than_one_archive": sorted(k for k, v in member_years.items() if len(v) > 1),
        "cross_archive_rejections": dict(cross_archive),
        "rejections_by_archive": {k: dict(v.most_common()) for k, v in sorted(reasons_by_archive.items())},
        "samples_by_archive": dict(sorted(collections.Counter(str(r["source_archive"]) for r in rows).items())),
        "values_by_archive": {k: sum(r["value_count"] for r in rows if str(r["source_archive"]) == k)
                              for k in sorted(members_by_archive)},
        "kept_by_archive_and_service_company": {k: dict(v.most_common()) for k, v in sorted(kept_by_archive_company.items())},
        "precision_lattice_by_archive_and_service_company": {
            k: dict(v.most_common()) for k, v in sorted(precision_by_archive_company.items())},
        "samples": len(rows),
        "values": sum(counts),
        "bytes": 4 * sum(counts),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "aggregate_sha256": aggregate.hexdigest(),
        "rejections": dict(reasons.most_common()),
        "rejection_examples": dict(reason_examples),
        "precision_lattice_by_service_company_after_curve_and_step_filters": dict(precision_by_company.most_common()),
        "kept_by_service_company": dict(kept_by_company.most_common()),
        "kept_gr_units": dict(gr_units.most_common()),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("members_total", "samples", "values", "bytes", "median_values", "aggregate_sha256")}))
    print("rejections " + json.dumps(stats["rejections"]))
    print("samples_by_archive " + json.dumps(stats["samples_by_archive"]))
    print("cross_archive_rejections " + json.dumps(stats["cross_archive_rejections"]))
    if not rows:
        print("FATAL: no samples kept", file=sys.stderr)
        return 1
    return 0


def srvc_of(data: bytes) -> str:
    try:
        header, _ = split_member(data)
        return header_fields(header)["service_company"].strip().upper() or "(blank)"
    except Exception:  # noqa: BLE001 - best-effort label for statistics only
        return "(unknown)"


def parse_archive_arg(spec: str) -> tuple[int, str]:
    year, sep, path = spec.partition("=")
    if not sep or not re.fullmatch(r"20\d\d", year):
        raise SystemExit(f"FATAL: --archive must be YEAR=PATH, got {spec!r}")
    return int(year), path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="append", required=True, help="YEAR=PATH, repeatable")
    parser.add_argument("--samples-dir", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--stats", required=True)
    parser.add_argument("--data-root", required=True)
    return build(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
