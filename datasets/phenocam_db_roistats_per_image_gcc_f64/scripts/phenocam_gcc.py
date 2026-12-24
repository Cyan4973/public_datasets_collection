#!/usr/bin/env python3
"""PhenoCam DB ROI per-image gcc -> float64 samples (pure standard library).

Commands:
  selftest                       synthetic round-trip of both parsers
  check-license --page P         fair-use page must grant CC BY 4.0
  check-api --api J --selection S
                                 roilists JSON must be complete (next null) and
                                 still list every pinned ROI as DB with the
                                 same roistats URL; drift of the re-derived
                                 selection is reported, not fatal
  check-csv --path F --roi R --site S --seq N
                                 header / HTML / truncation check of one
                                 downloaded roistats.csv
  build ...                      emit samples, index and ingest stats
  verify ...                     independent re-derivation and checks
  pin --index I --out P          write pinned_output.tsv from a build index

Two parsers exist on purpose: build uses the csv module and locates columns by
header name; verify uses plain str.split(',') on the raw lines and its own
lattice test. Both apply the same policy (documented in manifest.toml):
  * rows whose 'date' is after CUTOFF_DATE are not used;
  * gcc 'NA' or empty -> dropped (counted);
  * gcc token not matching ^[01]\\.[0-9]{5}$ with 0 <= v <= 1 -> dropped
    (counted as off-lattice);
  * a file is excluded whole when off-lattice tokens exceed
    MAX_OFFLATTICE_FRACTION of its non-NA tokens, when fewer than
    MIN_VALUES values remain, when fewer than MIN_DISTINCT distinct values
    remain, or when more than MAX_DUPLICATE_IMAGE_FRACTION of the used rows
    repeat an image filename already seen (the same images processed with two
    ROI masks, interleaved row by row: two series in one file);
  * stored row order is kept (no sorting, no dedupe).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "phenocam_db_roistats_per_image_gcc_f64"
SERIES_ID = "gcc_f64"
CUTOFF_DATE = "2026-11-30"
MAX_OFFLATTICE_FRACTION = 0.001
MIN_VALUES = 1000
MIN_DISTINCT = 100
MAX_DUPLICATE_IMAGE_FRACTION = 0.01
EXPECTED_SELECTION_ROWS = 131
SITE_YEARS_MIN = 5.0
EXPECTED_COLUMNS_PREFIX = [
    "date", "local_std_time", "doy", "filename", "solar_elev", "exposure",
    "awbflag", "mask_index", "gcc", "rcc",
]
LATTICE_RE = re.compile(r"^[01]\.[0-9]{5}$")
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


# ---------------------------------------------------------------- helpers

def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_selection(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != EXPECTED_SELECTION_ROWS:
        die(f"selection has {len(rows)} rows, expected {EXPECTED_SELECTION_ROWS}")
    names = [r["roi_name"] for r in rows]
    sites = [r["site"] for r in rows]
    if len(set(names)) != len(names) or len(set(sites)) != len(sites):
        die("selection must list each ROI and each site once")
    if names != sorted(names):
        die("selection must be sorted by roi_name")
    for r in rows:
        if r["roi_name"] != f"{r['site']}_DB_{int(r['sequence_number']):04d}":
            die(f"roi_name/site/sequence mismatch: {r['roi_name']}")
        want = (f"https://phenocam.nau.edu/data/archive/{r['site']}/ROI/"
                f"{r['roi_name']}_roistats.csv")
        if r["roi_stats_file"] != want:
            die(f"unexpected roistats URL for {r['roi_name']}")
    return rows


def local_csv(downloads: Path, roi: str) -> Path:
    return downloads / "roistats" / f"{roi}_roistats.csv"


def sample_rel(roi: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{roi}.bin"


def header_meta(lines: list[str]) -> dict:
    meta = {}
    for line in lines:
        if not line.startswith("#"):
            break
        body = line[1:].strip()
        if ":" in body:
            k, v = body.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta


def check_header(text_head: str, roi: str, site: str, seq: str) -> list[str]:
    """Return a list of problems with the comment header of one roistats.csv."""
    problems = []
    lines = text_head.split("\n")
    if len(lines) < 3 or lines[0].rstrip("\r") != "#" or not lines[1].startswith(
            "# ROI color statistics timeseries for "):
        problems.append("first lines are not the '#' / '# ROI color statistics timeseries for' banner")
        return problems
    if lines[1].rstrip("\r") != f"# ROI color statistics timeseries for {site}":
        problems.append(f"banner names another site: {lines[1]!r}")
    meta = header_meta(lines)
    if meta.get("Site") != site:
        problems.append(f"Site header {meta.get('Site')!r} != {site!r}")
    if meta.get("Veg Type") != "DB":
        problems.append(f"Veg Type header {meta.get('Veg Type')!r} != 'DB'")
    if meta.get("ROI ID Number") != f"{int(seq):04d}":
        problems.append(f"ROI ID Number {meta.get('ROI ID Number')!r} != {int(seq):04d}")
    if meta.get("Version") != "1":
        problems.append(f"Version {meta.get('Version')!r} != '1'")
    col_line = next((l for l in lines if l.startswith("date,")), None)
    if col_line is None:
        problems.append("no 'date,...' column header line")
    else:
        cols = col_line.rstrip("\r").split(",")
        if cols[: len(EXPECTED_COLUMNS_PREFIX)] != EXPECTED_COLUMNS_PREFIX:
            problems.append(f"unexpected leading columns {cols[:10]}")
    return problems


# ---------------------------------------------------------------- build parser (csv module)

def parse_build(text: str) -> dict:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    meta = header_meta(lines)
    body = [l for l in lines if not l.startswith("#")]
    reader = csv.reader(body)
    header = next(reader)
    ix = {name: i for i, name in enumerate(header)}
    for need in ("date", "filename", "mask_index", "gcc"):
        if need not in ix:
            raise ValueError(f"missing column {need}")
    i_date, i_gcc, i_mask, i_file = ix["date"], ix["gcc"], ix["mask_index"], ix["filename"]
    ncol = len(header)
    values: list[float] = []
    st = {
        "rows_total": 0, "rows_after_cutoff": 0, "rows_used": 0, "na_dropped": 0,
        "offlattice_dropped": 0, "offlattice_examples": [], "date_regressions": 0,
        "duplicate_filenames": 0, "mask_index_changes": 0, "mask_index_values": [],
        "first_date": None, "last_date": None, "short_rows": 0,
    }
    prev_date = None
    prev_mask = None
    seen_files = set()
    masks = []
    for row in reader:
        st["rows_total"] += 1
        if len(row) != ncol:
            raise ValueError(f"row {st['rows_total']} has {len(row)} fields, header has {ncol}")
        d = row[i_date]
        if not DATE_RE.match(d):
            raise ValueError(f"malformed date {d!r} in row {st['rows_total']}")
        if d > CUTOFF_DATE:
            st["rows_after_cutoff"] += 1
            continue
        st["rows_used"] += 1
        if prev_date is not None and d < prev_date:
            st["date_regressions"] += 1
        prev_date = d
        fn = row[i_file]
        if fn in seen_files:
            st["duplicate_filenames"] += 1
        seen_files.add(fn)
        tok = row[i_gcc]
        if tok == "NA" or tok == "":
            st["na_dropped"] += 1
            continue
        if not LATTICE_RE.match(tok) or not (0.0 <= float(tok) <= 1.0):
            st["offlattice_dropped"] += 1
            if len(st["offlattice_examples"]) < 5:
                st["offlattice_examples"].append(tok)
            continue
        v = float(tok)
        values.append(v)
        m = row[i_mask]
        if prev_mask is not None and m != prev_mask:
            st["mask_index_changes"] += 1
        if m not in masks:
            masks.append(m)
        prev_mask = m
        if st["first_date"] is None:
            st["first_date"] = d
        st["last_date"] = d
    st["mask_index_values"] = masks
    st["update_date"] = meta.get("Update Date")
    st["resize_flag"] = meta.get("Resize Flag")
    nonna = len(values) + st["offlattice_dropped"]
    reasons = []
    if nonna and st["offlattice_dropped"] > MAX_OFFLATTICE_FRACTION * nonna:
        reasons.append(f"offlattice {st['offlattice_dropped']}/{nonna} > {MAX_OFFLATTICE_FRACTION}")
    if len(values) < MIN_VALUES:
        reasons.append(f"only {len(values)} values < {MIN_VALUES}")
    distinct = len(set(values))
    if distinct < MIN_DISTINCT:
        reasons.append(f"only {distinct} distinct values < {MIN_DISTINCT}")
    if st["duplicate_filenames"] > MAX_DUPLICATE_IMAGE_FRACTION * st["rows_used"]:
        reasons.append(f"duplicate image rows {st['duplicate_filenames']}/{st['rows_used']} > "
                       f"{MAX_DUPLICATE_IMAGE_FRACTION} (interleaved multi-mask processing)")
    st["distinct_values"] = distinct
    st["exclude_reasons"] = reasons
    return {"values": values, "stats": st}


# ---------------------------------------------------------------- verify parser (plain split)

def parse_verify(text: str) -> tuple[list[float], dict]:
    """Independent re-derivation: str.split, integer lattice test."""
    raw = [l for l in text.split("\n") if l != ""]
    data = [l for l in raw if l[0] != "#"]
    cols = data[0].split(",")
    g = cols.index("gcc")
    dcol = cols.index("date")
    fcol = cols.index("filename")
    out: list[float] = []
    na = off = after = nonna = used = 0
    images: set[str] = set()
    for line in data[1:]:
        f = line.split(",")
        if len(f) != len(cols):
            raise ValueError("field count mismatch")
        if f[dcol] > CUTOFF_DATE:
            after += 1
            continue
        used += 1
        images.add(f[fcol])
        t = f[g]
        if t in ("NA", ""):
            na += 1
            continue
        nonna += 1
        ok = (len(t) == 7 and t[1] == "." and t[0] in "01" and t[2:].isdigit()
              and t.isascii())
        if ok:
            n = int(t[0]) * 100000 + int(t[2:])
            ok = n <= 100000
        if not ok:
            off += 1
            continue
        v = float(t)
        # the double must be the nearest double to n / 1e5
        if v != n / 100000.0 or "%.5f" % v != t:
            raise ValueError(f"lattice/float mismatch for {t!r}")
        out.append(v)
    excluded = ((nonna and off > MAX_OFFLATTICE_FRACTION * nonna)
                or len(out) < MIN_VALUES or len(set(out)) < MIN_DISTINCT
                or (used - len(images)) > MAX_DUPLICATE_IMAGE_FRACTION * used)
    return out, {"na": na, "off": off, "after": after, "dups": used - len(images),
                 "excluded": bool(excluded)}


# ---------------------------------------------------------------- commands

def cmd_check_license(a) -> None:
    t = Path(a.page).read_text(encoding="utf-8", errors="replace")
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))
    if "Fair Use" not in flat or "CC BY 4.0" not in flat or "without restriction" not in flat:
        die("fair-use page does not contain the expected CC BY 4.0 grant")
    print("license page OK: 'publicly available, without restriction, following the CC BY 4.0 license'")


def cmd_check_api(a) -> None:
    d = json.loads(Path(a.api).read_text(encoding="utf-8"))
    if d.get("next") is not None:
        die("roilists API page is not complete (next is not null)")
    res = d.get("results") or []
    if d.get("count") != len(res):
        die(f"roilists count {d.get('count')} != results {len(res)}")
    by_name = {r["roi_name"]: r for r in res}
    sel = read_selection(Path(a.selection))
    for s in sel:
        r = by_name.get(s["roi_name"])
        if r is None:
            die(f"pinned ROI {s['roi_name']} not listed by the API")
        if r["roitype"] != "DB" or r["site"] != s["site"] or str(r["sequence_number"]) != s["sequence_number"]:
            die(f"pinned ROI {s['roi_name']} changed type/site/sequence")
        if r["roi_stats_file"] != s["roi_stats_file"]:
            die(f"pinned ROI {s['roi_name']} roistats URL changed")
    # Re-derive the rule (informational: site_years grows, so new sites appear).
    db = [r for r in res if r["roitype"] == "DB" and r["site_years"] is not None
          and float(r["site_years"]) >= SITE_YEARS_MIN]
    best = {}
    for r in db:
        key = (-float(r["site_years"]), r["sequence_number"])
        if r["site"] not in best or key < best[r["site"]][0]:
            best[r["site"]] = (key, r["roi_name"])
    now = {v[1] for v in best.values()}
    pinned = {s["roi_name"] for s in sel}
    print(f"roilists OK: count={len(res)}, all {len(sel)} pinned DB ROIs present")
    print(f"re-derived rule today selects {len(now)} ROIs; not in pin: {sorted(now - pinned)[:20]}; "
          f"pinned but not re-selected: {sorted(pinned - now)[:20]} (informational, pin is authoritative)")


def cmd_check_csv(a) -> None:
    p = Path(a.path)
    size = p.stat().st_size
    if size < 2000:
        die(f"{p.name}: only {size} bytes")
    with open(p, "rb") as fh:
        head = fh.read(4000)
        fh.seek(size - 1)
        last = fh.read(1)
    if b"<html" in head.lower() or b"<!doctype" in head.lower():
        die(f"{p.name}: HTML body")
    try:
        head_txt = head.decode("ascii")
    except UnicodeDecodeError:
        die(f"{p.name}: non-ASCII header")
    probs = check_header(head_txt, a.roi, a.site, a.seq)
    if probs:
        die(f"{p.name}: " + "; ".join(probs))
    if last != b"\n":
        die(f"{p.name}: does not end with a newline (truncated)")
    # Light structural scan: field counts of every data row.
    ncol = None
    bad = rows = 0
    with open(p, "r", encoding="ascii", errors="replace", newline="") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            n = line.count(",") + 1
            if ncol is None:
                ncol = n
                continue
            rows += 1
            if n != ncol:
                bad += 1
    if rows == 0:
        die(f"{p.name}: no data rows")
    if bad > max(10, rows // 1000):
        die(f"{p.name}: {bad} of {rows} rows have the wrong field count")
    print(f"{p.name}: OK bytes={size} rows={rows} badrows={bad}")


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def stored_minmax(raw: bytes) -> tuple[float, float]:
    vals = struct.unpack(f"<{len(raw) // 8}d", raw)
    return min(vals), max(vals)


def f32_lossless_count(values: list[float]) -> int:
    """Count values whose float32 rounding still prints back to the same 5-decimal token."""
    n = 0
    for v in values:
        w = struct.unpack("<f", struct.pack("<f", v))[0]
        if "%.5f" % w == "%.5f" % v:
            n += 1
    return n


def cmd_build(a) -> None:
    sel = read_selection(Path(a.selection))
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows_out = []
    excluded = []
    totals = {"values": 0, "bytes": 0, "na_dropped": 0, "offlattice_dropped": 0,
              "rows_after_cutoff": 0, "mask_index_changes": 0, "files_with_mask_changes": 0,
              "date_regressions": 0, "duplicate_filenames": 0, "f32_print_lossless": 0}
    for s in sel:
        p = local_csv(downloads, s["roi_name"])
        if not p.is_file():
            die(f"missing download {p}")
        text = p.read_text(encoding="ascii")
        probs = check_header(text[:4000], s["roi_name"], s["site"], s["sequence_number"])
        if probs:
            die(f"{p.name}: " + "; ".join(probs))
        res = parse_build(text)
        st = res["stats"]
        if st["exclude_reasons"]:
            excluded.append({"roi_name": s["roi_name"], "reasons": st["exclude_reasons"],
                             "values": len(res["values"]), "offlattice": st["offlattice_dropped"]})
            print(f"EXCLUDE {s['roi_name']}: {st['exclude_reasons']}")
            continue
        vals = res["values"]
        raw = struct.pack(f"<{len(vals)}d", *vals)
        rel = sample_rel(s["roi_name"])
        write_atomic(data_root / rel, raw)
        mn, mx = stored_minmax(raw)
        f32ok = f32_lossless_count(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 8,
            "sample_size_bytes": len(raw), "value_count": len(vals),
            "roi_name": s["roi_name"], "site": s["site"],
            "sequence_number": int(s["sequence_number"]),
            "source_url": s["roi_stats_file"], "cutoff_date": CUTOFF_DATE,
            "rows_total": st["rows_total"], "rows_after_cutoff": st["rows_after_cutoff"],
            "rows_used": st["rows_used"], "na_dropped": st["na_dropped"],
            "offlattice_dropped": st["offlattice_dropped"],
            "mask_index_values": st["mask_index_values"],
            "mask_index_changes": st["mask_index_changes"],
            "date_regressions": st["date_regressions"],
            "duplicate_filenames": st["duplicate_filenames"],
            "first_date": st["first_date"], "last_date": st["last_date"],
            "update_date_header": st["update_date"], "resize_flag": st["resize_flag"],
            "distinct_values": st["distinct_values"], "min": mn, "max": mx,
            "f32_print_lossless_values": f32ok,
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rows_out.append(row)
        totals["values"] += len(vals)
        totals["bytes"] += len(raw)
        for k in ("na_dropped", "offlattice_dropped", "rows_after_cutoff", "mask_index_changes",
                  "date_regressions", "duplicate_filenames"):
            totals[k] += st[k]
        totals["files_with_mask_changes"] += 1 if st["mask_index_changes"] else 0
        totals["f32_print_lossless"] += f32ok
        print(f"{s['roi_name']}: values={len(vals)} na={st['na_dropped']} off={st['offlattice_dropped']} "
              f"after_cutoff={st['rows_after_cutoff']} masks={st['mask_index_values']} "
              f"mask_changes={st['mask_index_changes']} regress={st['date_regressions']} "
              f"dups={st['duplicate_filenames']} range={mn}..{mx}")
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(idx, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_out).encode())
    counts = sorted(r["value_count"] for r in rows_out)
    stats = {
        "dataset_id": DATASET_ID, "cutoff_date": CUTOFF_DATE,
        "selected_rois": len(sel), "emitted_samples": len(rows_out),
        "excluded": excluded, "totals": totals,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
    }
    write_atomic(Path(a.stats), (json.dumps(stats, indent=1, sort_keys=True) + "\n").encode())
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded files: {len(excluded)}")


def load_pinned(path: Path) -> dict:
    out = {}
    with open(path, encoding="utf-8") as fh:
        rd = csv.DictReader(fh, delimiter="\t")
        for r in rd:
            out[r["roi_name"]] = r
    return out


def cmd_pin(a) -> None:
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    stats = json.loads(Path(a.stats).read_text())
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("roi_name\tstatus\tvalue_count\trows_used\tna_dropped\tofflattice_dropped\tsha256\n")
        for r in rows:
            fh.write(f"{r['roi_name']}\temitted\t{r['value_count']}\t{r['rows_used']}\t{r['na_dropped']}\t"
                     f"{r['offlattice_dropped']}\t{r['sha256']}\n")
        for e in stats["excluded"]:
            fh.write(f"{e['roi_name']}\texcluded\t{e['values']}\t-\t-\t{e['offlattice']}\t-\n")
    print(f"pinned {len(rows)} emitted + {len(stats['excluded'])} excluded ROIs -> {a.out}")


def cmd_verify(a) -> None:
    import tomllib
    sel = read_selection(Path(a.selection))
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    idx_rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    by_roi = {r["roi_name"]: r for r in idx_rows}
    if len(by_roi) != len(idx_rows):
        die("duplicate roi_name in index")
    stats = json.loads(Path(a.stats).read_text())
    allow_drift = os.environ.get("PHENOCAM_ALLOW_DRIFT") == "1"
    pinned = load_pinned(Path(a.pinned)) if Path(a.pinned).is_file() else None
    if pinned is None:
        die(f"pinned output table {a.pinned} missing")
    drift = []
    emitted = []
    shas = set()
    excluded_v = []
    total_bytes = 0
    for s in sel:
        roi = s["roi_name"]
        text = local_csv(downloads, roi).read_text(encoding="ascii")
        vals, st = parse_verify(text)
        if st["excluded"]:
            excluded_v.append(roi)
            if roi in by_roi:
                die(f"{roi} should be excluded but is in the index")
            if (data_root / sample_rel(roi)).exists():
                die(f"{roi} excluded but sample file exists")
            pr = pinned.get(roi)
            if pr is None or pr["status"] != "excluded":
                drift.append(f"{roi}: excluded now, pinned {pr and pr['status']}")
            continue
        r = by_roi.get(roi)
        if r is None:
            die(f"{roi} missing from index")
        raw = struct.pack(f"<{len(vals)}d", *vals)
        path = data_root / r["sample_path"]
        got = path.read_bytes()
        if got != raw:
            die(f"{roi}: sample bytes differ from independent re-derivation")
        if r["sample_path"] != sample_rel(roi):
            die(f"{roi}: unexpected sample_path")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
               "bit_width": 64, "endianness": "little", "float_format": "ieee754",
               "element_size_bytes": 8, "sample_size_bytes": len(raw),
               "value_count": len(vals), "na_dropped": st["na"],
               "offlattice_dropped": st["off"], "rows_after_cutoff": st["after"],
               "sha256": hashlib.sha256(raw).hexdigest()}
        for k, v in exp.items():
            if r.get(k) != v:
                die(f"{roi}: index {k}={r.get(k)!r}, expected {v!r}")
        stored = struct.unpack(f"<{len(got) // 8}d", got)
        mn, mx = min(stored), max(stored)
        if r["min"] != mn or r["max"] != mx:
            die(f"{roi}: min/max mismatch")
        if not all(math.isfinite(x) for x in (mn, mx)) or mn < 0 or mx > 1:
            die(f"{roi}: values outside [0,1]")
        if mn == mx or len(set(stored)) < MIN_DISTINCT:
            die(f"{roi}: constant or degenerate series")
        if len(stored) < MIN_VALUES:
            die(f"{roi}: below {MIN_VALUES} values")
        if r["sha256"] in shas:
            die(f"{roi}: duplicate sample content")
        shas.add(r["sha256"])
        pr = pinned.get(roi)
        if pr is None or pr["status"] != "emitted":
            drift.append(f"{roi}: emitted now, pinned {pr and pr['status']}")
        elif int(pr["value_count"]) != len(vals) or pr["sha256"] != r["sha256"]:
            drift.append(f"{roi}: pinned {pr['value_count']} values sha {pr['sha256'][:12]}, "
                         f"now {len(vals)} sha {r['sha256'][:12]}")
        emitted.append(roi)
        total_bytes += len(raw)
    if set(by_roi) != set(emitted):
        die("index lists ROIs not re-derived")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(f"{x}.bin" for x in emitted):
        die("sample directory holds unexpected files")
    if stats["emitted_samples"] != len(emitted) or sorted(e["roi_name"] for e in stats["excluded"]) != sorted(excluded_v):
        die("ingest stats disagree with re-derivation")
    counts = sorted(r["value_count"] for r in idx_rows)
    median = counts[len(counts) // 2]
    if median < MIN_VALUES:
        die("median sample below floor")
    man = tomllib.loads(Path(a.manifest).read_text())
    ser = [x for x in man["series"] if x["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest must declare exactly one gcc_f64 series")
    if ser[0]["sample_count"] != len(emitted) or ser[0]["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
            f"!= realized {len(emitted)}/{total_bytes}")
    if drift:
        for d in drift:
            print(f"DRIFT {d}")
        if not allow_drift:
            die(f"{len(drift)} ROI(s) differ from pinned_output.tsv (upstream reprocessing?); "
                "set PHENOCAM_ALLOW_DRIFT=1 to accept a re-downloaded drifted copy")
        print(f"WARNING: {len(drift)} drifted ROI(s) accepted because PHENOCAM_ALLOW_DRIFT=1")
    print(f"verify OK: samples={len(emitted)} excluded={len(excluded_v)} bytes={total_bytes} "
          f"values={total_bytes // 8} median={median}")


# ---------------------------------------------------------------- selftest

def synth_csv(site: str, seq: int, rows: list[tuple]) -> str:
    hdr = ["#", f"# ROI color statistics timeseries for {site}", "#", f"# Site: {site}",
           "# Veg Type: DB", f"# ROI ID Number: {seq}", "# Lat: 1.0", "# Lon: 2.0", "# Elev: 3",
           "# UTC Offset: -5", "# Resize Flag: False", "# Version: 1",
           "# Creation Date: 2020-01-01", "# Creation Time: 00:00:00",
           "# Update Date: 2026-12-23", "# Update Time: 00:00:00", "#"]
    cols = EXPECTED_COLUMNS_PREFIX + ["r_mean"]
    out = hdr + [",".join(cols)]
    for k, (d, mask, g) in enumerate(rows):
        fn = f"{site}_{d}_{k:06d}.jpg" if mask != "dup" else f"{site}_{d}_dup.jpg"
        out.append(",".join([d, "12:00:00", "100", fn, "40.0", "NA", "NA",
                             str(mask), g, "0.30000", "90.1"]))
    return "\n".join(out) + "\n"


def cmd_selftest(_a) -> None:
    import random
    rng = random.Random(7)
    rows = []
    for i in range(3000):
        d = f"2020-{1 + (i // 300) % 12:02d}-{1 + i % 28:02d}"
        g = f"0.{rng.randint(25000, 49999):05d}"
        rows.append((d, 1 if i < 1500 else 2, g))
    rows[10] = (rows[10][0], 1, "NA")
    rows[11] = (rows[11][0], 1, "")
    rows[12] = (rows[12][0], 1, "0.4")          # off-lattice (1 of ~3000 -> 0.03%)
    rows.append(("2026-12-01", 2, "0.41111"))  # after cutoff
    rows.append(("2026-11-30", 2, "0.42222"))  # on cutoff: kept
    text = synth_csv("synth", 1000, rows)
    b = parse_build(text)
    v, st = parse_verify(text)
    assert b["values"] == v, "parsers disagree"
    assert b["stats"]["na_dropped"] == 2 == st["na"]
    assert b["stats"]["offlattice_dropped"] == 1 == st["off"]
    assert b["stats"]["rows_after_cutoff"] == 1 == st["after"]
    assert b["stats"]["mask_index_changes"] == 1
    assert b["values"][-1] == 0.42222 and not b["stats"]["exclude_reasons"] and not st["excluded"]
    assert len(b["values"]) == 3000 - 3 + 1
    for tok_v in b["values"][:200]:
        assert "%.5f" % tok_v == "%.5f" % float("%.5f" % tok_v)
    raw = struct.pack(f"<{len(v)}d", *v)
    assert struct.unpack(f"<{len(v)}d", raw) == tuple(v)
    assert raw[:8] == struct.pack("<d", v[0])
    assert not check_header(text[:4000], "synth_DB_1000", "synth", "1000")
    assert check_header(text[:4000], "synth_DB_1000", "other", "1000")
    assert check_header("<!DOCTYPE html><html>", "x", "x", "1")
    # off-lattice fraction above threshold -> excluded by both parsers
    bad = [(d, m, ("0.3" if i % 100 == 0 else g)) for i, (d, m, g) in enumerate(rows)]
    tb = synth_csv("synth", 1000, bad)
    assert parse_build(tb)["stats"]["exclude_reasons"] and parse_verify(tb)[1]["excluded"]
    # too few values -> excluded
    ts = synth_csv("synth", 1000, rows[:500])
    assert parse_build(ts)["stats"]["exclude_reasons"] and parse_verify(ts)[1]["excluded"]
    # interleaved two-mask processing (every image twice) -> excluded by both parsers
    il = []
    for i, (d, m, g) in enumerate(rows[:2000]):
        il.append((d, "dup", g))
    ti = synth_csv("synth", 1000, il)
    bi = parse_build(ti)
    assert bi["stats"]["duplicate_filenames"] > 0 and bi["stats"]["exclude_reasons"]
    assert parse_verify(ti)[1]["excluded"]
    # a handful of duplicate image rows (< 1%) is kept
    few = list(rows)
    few[100] = (few[100][0], "dup", few[100][2])
    few[101] = (few[100][0], "dup", few[101][2])
    tf = synth_csv("synth", 1000, few)
    bf = parse_build(tf)
    assert bf["stats"]["duplicate_filenames"] == 1 and not bf["stats"]["exclude_reasons"]
    assert not parse_verify(tf)[1]["excluded"] and parse_verify(tf)[1]["dups"] == 1
    # check-csv on a file round trip
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "synth_DB_1000_roistats.csv"
        p.write_text(text)
        ns = argparse.Namespace(path=str(p), roi="synth_DB_1000", site="synth", seq="1000")
        cmd_check_csv(ns)
    print("selftest OK")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-license"); p.add_argument("--page", required=True)
    p = sub.add_parser("check-api"); p.add_argument("--api", required=True); p.add_argument("--selection", required=True)
    p = sub.add_parser("check-csv")
    for k in ("--path", "--roi", "--site", "--seq"):
        p.add_argument(k, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for k in ("--selection", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
            p.add_argument(k, required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
            p.add_argument("--pinned", required=True)
    p = sub.add_parser("pin")
    for k in ("--index", "--stats", "--out"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-license": cmd_check_license, "check-api": cmd_check_api,
     "check-csv": cmd_check_csv, "build": cmd_build, "verify": cmd_verify, "pin": cmd_pin}[a.cmd](a)


if __name__ == "__main__":
    main()
