#!/usr/bin/env python3
"""BUT CGM (PhysioNet but-cgm 1.0.0) Dexcom G7 glucose -> uint8 tenths of mmol/L.

Subcommands:
  check-download  semantic validation of the fetched metadata and CGM CSVs
  build           emit one uint8 sample per measurement period + samples.jsonl
  verify          independent re-derivation and consistency checks
  selftest        parser self-test on synthetic inputs (no data needed)

Pure standard library. Only local files under $DATA_DIR are read.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "physionet_but_cgm_dexcom_g7_glucose_mmol_tenths_u8"
SERIES_ID = "dexcom_g7_glucose_mmol_tenths_u8"
NATURAL_RECORD_KIND = "but_cgm_participant_measurement_period_dexcom_g7_glucose_csv"
SOURCE_FIELD = "Glycemia"
HEADER = "Timestamp;Glycemia"
CODE_MIN, CODE_MAX = 22, 222  # Dexcom G7 reporting range 2.2..22.2 mmol/L
EXPECTED_FOLDERS = 65
EXPECTED_CGM_FILES = 63
EXPECTED_NO_CGM = {"150001", "158001"}
EXPECTED_TOTAL_VALUES = 176_539
META_SHA256 = {
    "SHA256SUMS.txt": "e340391f80a2aa336e4d3b242eae14a997aed7b914ff35e104b16283a79a86c1",
    "LICENSE.txt": "9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2",
    "data_completness.csv": "fc7e5af5930ba97756347e74aa3a2abc672abe66f660f4c9d95f99803d5ce14f",
}
TS_RE = re.compile(r"^(21\d\d)-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)$")
VALUE_RE = re.compile(r"^(\d{1,2})\.(\d)$")


class RecipeError(Exception):
    pass


def fail(message: str) -> None:
    raise RecipeError(message)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["measurement_id", "filename", "size_bytes", "sha256", "data_rows", "url"]:
        fail(f"unexpected sources.tsv header {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        row = dict(zip(header, parts))
        row["size_bytes"] = int(row["size_bytes"])
        row["data_rows"] = int(row["data_rows"])
        rows.append(row)
    if len(rows) != EXPECTED_CGM_FILES:
        fail(f"sources.tsv lists {len(rows)} files, expected {EXPECTED_CGM_FILES}")
    return rows


# --------------------------------------------------------------------------
# build-side parser: line oriented
# --------------------------------------------------------------------------

def parse_cgm_csv(raw: bytes, label: str) -> tuple[list[int], list[dt.datetime], dict]:
    """Return (codes, timestamps, stats). Any irregularity is fatal; non-numeric
    glucose tokens (Low/High/blank/etc.) are counted then reported as fatal."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        fail(f"{label}: not UTF-8: {exc}")
    lines = text.splitlines()
    while lines and lines[-1] == "":
        lines.pop()
    if not lines or lines[0] != HEADER:
        fail(f"{label}: header {lines[0] if lines else None!r} != {HEADER!r}")
    problems: collections.Counter = collections.Counter()
    records: list[tuple[dt.datetime, int]] = []
    for number, line in enumerate(lines[1:], 2):
        fields = line.split(";")
        if len(fields) != 2:
            problems["wrong_field_count"] += 1
            continue
        ts_text, value_text = fields[0].strip(), fields[1].strip()
        m = TS_RE.match(ts_text)
        if not m:
            problems["bad_timestamp"] += 1
            continue
        try:
            ts = dt.datetime(*(int(g) for g in m.groups()))
        except ValueError:
            problems["bad_timestamp"] += 1
            continue
        vm = VALUE_RE.match(value_text)
        if not vm:
            key = "empty_value" if value_text == "" else f"non_numeric_value:{value_text[:16]}"
            problems[key] += 1
            continue
        code = int(vm.group(1)) * 10 + int(vm.group(2))  # exact integer arithmetic on the text
        if not CODE_MIN <= code <= CODE_MAX:
            problems["out_of_range_value"] += 1
            continue
        records.append((ts, code))
    if problems:
        fail(f"{label}: irregular rows {dict(problems)}")
    source_sorted = all(records[i][0] < records[i + 1][0] for i in range(len(records) - 1))
    records.sort(key=lambda r: r[0])  # stable; no-op for the pinned release
    duplicates = sum(1 for i in range(len(records) - 1) if records[i][0] == records[i + 1][0])
    if duplicates:
        fail(f"{label}: {duplicates} duplicate timestamps")
    codes = [c for _, c in records]
    stamps = [t for t, _ in records]
    intervals = collections.Counter()
    for a, b in zip(stamps, stamps[1:]):
        s = (b - a).total_seconds()
        intervals["lt_270s" if s < 270 else ("270_330s" if s <= 330 else "gt_330s")] += 1
    stats = {
        "rows": len(codes),
        "source_sorted_strictly": source_sorted,
        "duplicates": duplicates,
        "intervals": dict(intervals),
        "first_timestamp": stamps[0].isoformat(sep=" ") if stamps else None,
        "last_timestamp": stamps[-1].isoformat(sep=" ") if stamps else None,
        "had_bom": raw.startswith(b"\xef\xbb\xbf"),
        "crlf": b"\r\n" in raw,
    }
    return codes, stamps, stats


# --------------------------------------------------------------------------
# metadata cross-checks (shared by check-download, build and verify)
# --------------------------------------------------------------------------

def check_metadata(download_dir: Path, sources: list[dict]) -> dict:
    meta = download_dir / "meta"
    for name, digest in META_SHA256.items():
        path = meta / name
        if not path.is_file():
            fail(f"missing metadata file {path}")
        if sha256_file(path) != digest:
            fail(f"sha256 mismatch for {name}")
    license_text = (meta / "LICENSE.txt").read_text(encoding="utf-8")
    if not license_text.startswith("Creative Commons Attribution 4.0 International Public License"):
        fail("LICENSE.txt is not CC BY 4.0")
    listing = (meta / "root_listing.html").read_text(encoding="utf-8", errors="replace")
    listed_folders = sorted(set(re.findall(r'href="(\d{6})/"', listing)))
    if len(listed_folders) != EXPECTED_FOLDERS:
        fail(f"root listing has {len(listed_folders)} measurement folders, expected {EXPECTED_FOLDERS}")
    sums_folders: set[str] = set()
    sums_cgm: dict[str, str] = {}
    for line in (meta / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        digest, rel = parts
        m = re.match(r"^(\d{6})/(.+)$", rel)
        if not m:
            continue
        sums_folders.add(m.group(1))
        if m.group(2) == f"{m.group(1)}_CGM.csv":
            sums_cgm[m.group(1)] = digest
    if sorted(sums_folders) != listed_folders:
        fail("folder set in SHA256SUMS.txt differs from the root directory listing")
    completeness: dict[str, str] = {}
    comp_lines = (meta / "data_completness.csv").read_text(encoding="utf-8-sig").splitlines()
    comp_header = comp_lines[0].split(";")
    cgm_col = comp_header.index("CGM")
    for line in comp_lines[1:]:
        if line.strip():
            fields = line.split(";")
            completeness[fields[0]] = fields[cgm_col]
    if sorted(completeness) != listed_folders:
        fail("data_completness.csv IDs differ from the root directory listing")
    with_cgm = sorted(k for k, v in completeness.items() if v == "1")
    without_cgm = sorted(k for k, v in completeness.items() if v != "1")
    if set(without_cgm) != EXPECTED_NO_CGM:
        fail(f"folders without CGM {without_cgm} != expected {sorted(EXPECTED_NO_CGM)}")
    if sorted(sums_cgm) != with_cgm:
        fail("CGM files in SHA256SUMS.txt disagree with data_completness.csv CGM flags")
    pinned = {row["measurement_id"]: row["sha256"] for row in sources}
    if pinned != sums_cgm:
        fail("sources.tsv disagrees with upstream SHA256SUMS.txt for CGM files")
    return {
        "listed_folders": len(listed_folders),
        "cgm_folders": len(with_cgm),
        "folders_without_cgm": without_cgm,
    }


def check_source_files(download_dir: Path, sources: list[dict]) -> None:
    for row in sources:
        path = download_dir / "cgm" / row["filename"]
        if not path.is_file():
            fail(f"missing {path}")
        if path.stat().st_size != row["size_bytes"]:
            fail(f"size mismatch {row['filename']}")
        if sha256_file(path) != row["sha256"]:
            fail(f"sha256 mismatch {row['filename']}")


def paths(args) -> dict:
    root = Path(args.repo_root) / args.data_dir
    return {
        "root": root,
        "download": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def sample_name(mid: str, count: int) -> str:
    return f"but_cgm_{mid}_dexcom_g7_glucose_tenths_n{count:05d}.bin"


def cmd_check_download(args) -> None:
    p = paths(args)
    sources = read_sources(Path(args.sources))
    meta = check_metadata(p["download"], sources)
    check_source_files(p["download"], sources)
    total = 0
    for row in sources:
        raw = (p["download"] / "cgm" / row["filename"]).read_bytes()
        codes, _, _ = parse_cgm_csv(raw, row["filename"])
        if len(codes) != row["data_rows"]:
            fail(f"{row['filename']}: {len(codes)} readings != pinned {row['data_rows']}")
        total += len(codes)
    if total != EXPECTED_TOTAL_VALUES:
        fail(f"total readings {total} != {EXPECTED_TOTAL_VALUES}")
    print(f"check-download ok folders={meta['listed_folders']} cgm_files={len(sources)} readings={total}")


def cmd_build(args) -> None:
    p = paths(args)
    sources = read_sources(Path(args.sources))
    meta = check_metadata(p["download"], sources)
    check_source_files(p["download"], sources)
    p["samples"].mkdir(parents=True, exist_ok=True)
    for stale in p["samples"].glob("*.bin"):
        stale.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    rows_out = []
    per_file = {}
    histogram: collections.Counter = collections.Counter()
    for row in sources:
        raw = (p["download"] / "cgm" / row["filename"]).read_bytes()
        codes, _, stats = parse_cgm_csv(raw, row["filename"])
        if len(codes) != row["data_rows"]:
            fail(f"{row['filename']}: {len(codes)} readings != pinned {row['data_rows']}")
        if len(set(codes)) < 2:
            fail(f"{row['filename']}: constant series")
        payload = bytes(codes)
        name = sample_name(row["measurement_id"], len(codes))
        out = p["samples"] / name
        out.write_bytes(payload)
        histogram.update(codes)
        per_file[row["measurement_id"]] = stats
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": str(out.relative_to(p["root"])),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(codes),
            "sample_rank": 1,
            "sample_shape": [len(codes)],
            "sample_axes": ["reading_time_order"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_field": SOURCE_FIELD,
            "unit": "0.1 mmol/L",
            "measurement_id": row["measurement_id"],
            "subject_id": row["measurement_id"][:3],
            "period_number": int(row["measurement_id"][3:]),
            "source_url": row["url"],
            "source_sha256": row["sha256"],
            "first_timestamp_shifted": stats["first_timestamp"],
            "last_timestamp_shifted": stats["last_timestamp"],
            "intervals_gt_330s": stats["intervals"].get("gt_330s", 0),
            "min": min(codes),
            "max": max(codes),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    total = sum(r["value_count"] for r in rows_out)
    if total != EXPECTED_TOTAL_VALUES:
        fail(f"total readings {total} != {EXPECTED_TOTAL_VALUES}")
    with p["index"].open("w", encoding="utf-8") as handle:
        for r in rows_out:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "metadata": meta,
        "samples": len(rows_out),
        "values": total,
        "bytes": total,
        "code_min": min(histogram),
        "code_max": max(histogram),
        "code_histogram": {str(k): histogram[k] for k in sorted(histogram)},
        "non_numeric_tokens": 0,
        "per_measurement": per_file,
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build ok samples={len(rows_out)} values={total} bytes={total} code_range={min(histogram)}..{max(histogram)}")


# --------------------------------------------------------------------------
# verify-side parser: whole-file regex, independent of parse_cgm_csv
# --------------------------------------------------------------------------

ROW_RE = re.compile(rb"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d);(\d+)\.(\d)\r?$", re.MULTILINE)


def rederive(raw: bytes) -> bytes:
    body = raw[3:] if raw.startswith(b"\xef\xbb\xbf") else raw
    first_nl = body.index(b"\n")
    if body[:first_nl].rstrip(b"\r") != HEADER.encode():
        fail("verify: header mismatch")
    rest = body[first_nl + 1:]
    nonblank = [ln for ln in rest.split(b"\n") if ln.strip(b"\r")]
    matches = ROW_RE.findall(rest)
    if len(matches) != len(nonblank):
        fail(f"verify: {len(nonblank) - len(matches)} rows are not 'timestamp;d.d'")
    pairs = sorted((m[0], int(m[1] + m[2])) for m in matches)
    stamps = [s for s, _ in pairs]
    if len(set(stamps)) != len(stamps):
        fail("verify: duplicate timestamps")
    out = bytearray()
    for _, code in pairs:
        if code < CODE_MIN or code > CODE_MAX:
            fail(f"verify: code {code} outside {CODE_MIN}..{CODE_MAX}")
        out.append(code)
    return bytes(out)


def cmd_verify(args) -> None:
    p = paths(args)
    sources = read_sources(Path(args.sources))
    check_metadata(p["download"], sources)
    check_source_files(p["download"], sources)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]
    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources):
        fail(f"index rows {len(rows)} != sources {len(sources)}")
    by_mid = {r["measurement_id"]: r for r in rows}
    if sorted(by_mid) != sorted(s["measurement_id"] for s in sources):
        fail("index measurement IDs differ from sources.tsv")
    on_disk = sorted(x.name for x in p["samples"].glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contains files not in the index (or misses some)")
    total_values = total_bytes = 0
    digests = set()
    counts = []
    for src in sources:
        r = by_mid[src["measurement_id"]]
        expected = rederive((p["download"] / "cgm" / src["filename"]).read_bytes())
        sample = (p["root"] / r["sample_path"]).read_bytes()
        if sample != expected:
            fail(f"{src['filename']}: sample bytes differ from independent re-derivation")
        if len(sample) != src["data_rows"]:
            fail(f"{src['filename']}: length {len(sample)} != pinned rows {src['data_rows']}")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                          ("sample_size_bytes", len(sample)), ("value_count", len(sample)),
                          ("min", min(sample)), ("max", max(sample)),
                          ("sha256", hashlib.sha256(sample).hexdigest())):
            if r.get(key) != want:
                fail(f"{src['filename']}: index field {key}={r.get(key)!r} expected {want!r}")
        distinct = len(set(sample))
        if distinct < 10:
            fail(f"{src['filename']}: degenerate ({distinct} distinct values)")
        top_share = collections.Counter(sample).most_common(1)[0][1] / len(sample)
        if top_share >= 0.8:
            fail(f"{src['filename']}: one value fills {top_share:.0%}")
        if r["sha256"] in digests:
            fail(f"{src['filename']}: duplicate sample content")
        digests.add(r["sha256"])
        counts.append(len(sample))
        total_values += len(sample)
        total_bytes += len(sample)
    if total_values != EXPECTED_TOTAL_VALUES:
        fail(f"total values {total_values} != {EXPECTED_TOTAL_VALUES}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if not (total_values >= 10_000 or total_bytes >= 100_000) or median < 1_000:
        fail(f"below floor values={total_values} bytes={total_bytes} median={median}")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median} min_len={counts[0]} max_len={counts[-1]}")


# --------------------------------------------------------------------------
# self-test on synthetic inputs
# --------------------------------------------------------------------------

def cmd_selftest(_args) -> None:
    good = "\ufeffTimestamp;Glycemia\r\n2150-01-01 00:05:00;2.2\r\n2150-01-01 00:00:00;22.2\r\n2150-01-01 00:10:00;10.9\r\n"
    codes, _, stats = parse_cgm_csv(good.encode("utf-8"), "synthetic")
    assert codes == [222, 22, 109], codes
    assert not stats["source_sorted_strictly"]
    assert rederive(good.encode("utf-8")) == bytes([222, 22, 109])
    lf = "Timestamp;Glycemia\n2150-01-01 00:00:00;5.0\n2150-01-01 00:05:00;5.1\n"
    assert parse_cgm_csv(lf.encode(), "lf")[0] == [50, 51]
    assert rederive(lf.encode()) == bytes([50, 51])
    bad_cases = {
        "low_marker": "Timestamp;Glycemia\n2150-01-01 00:00:00;Low\n",
        "high_marker": "Timestamp;Glycemia\n2150-01-01 00:00:00;High\n",
        "empty": "Timestamp;Glycemia\n2150-01-01 00:00:00;\n",
        "two_decimals": "Timestamp;Glycemia\n2150-01-01 00:00:00;5.25\n",
        "no_decimal": "Timestamp;Glycemia\n2150-01-01 00:00:00;5\n",
        "below_range": "Timestamp;Glycemia\n2150-01-01 00:00:00;2.1\n",
        "above_range": "Timestamp;Glycemia\n2150-01-01 00:00:00;22.3\n",
        "duplicate_ts": "Timestamp;Glycemia\n2150-01-01 00:00:00;5.0\n2150-01-01 00:00:00;5.1\n",
        "bad_header": "Time;Glucose\n2150-01-01 00:00:00;5.0\n",
        "comma_decimal": "Timestamp;Glycemia\n2150-01-01 00:00:00;5,0\n",
    }
    for name, text in bad_cases.items():
        for func in (lambda t: parse_cgm_csv(t.encode(), name), lambda t: rederive(t.encode())):
            try:
                func(text)
            except RecipeError:
                continue
            raise AssertionError(f"self-test case {name} was not rejected")
    print("selftest ok")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check-download", "build", "verify", "selftest"])
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--data-dir", default=".data")
    parser.add_argument("--sources", default="")
    parser.add_argument("--manifest", default="")
    args = parser.parse_args()
    try:
        {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.command](args)
    except RecipeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
