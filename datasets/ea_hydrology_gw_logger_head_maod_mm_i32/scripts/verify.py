#!/usr/bin/env python3
"""Independent verification of the EA groundwater logger head recipe.

Re-derives every measure from the stored readings bodies with a separate
parser (line splitting, string-arithmetic decimal -> mm conversion, no csv or
Decimal), re-applies the row and measure rules and a separately implemented
copy rule (pair counting over sorted midnight keys), and checks: download
DONE records (size + sha256) for every pinned measure, the decision table,
every sample byte for byte, the index fields, degeneracy, the protocol floors
and the manifest totals.
"""
import argparse
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

DATASET_ID = "ea_hydrology_gw_logger_head_maod_mm_i32"
SERIES_ID = "gw_logged_hourly_head_maod_mm_i32"
HEADER_LINE = '"dateTime","value","quality"'
KEEP = ("Good", "Estimated", "Unchecked")
CUTOFF = "2026-12-01"
WEEK = 168


def coarse_week_exists(vals) -> bool:
    """True when some index-aligned 168-value block is entirely on a 5 mm lattice."""
    for start in range(0, len(vals) - WEEK + 1, WEEK):
        block = vals[start:start + WEEK]
        if max(v % 5 for v in block) == 0:
            return True
    return False


def seconds(t: str) -> int:
    """Epoch-ish seconds of YYYY-MM-DDTHH:MM:SS without datetime (days from civil)."""
    y, mo, d = int(t[0:4]), int(t[5:7]), int(t[8:10])
    y2 = y - (mo <= 2)
    era = y2 // 400
    yoe = y2 - era * 400
    doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
    days = era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy
    return days * 86400 + int(t[11:13]) * 3600 + int(t[14:16]) * 60 + int(t[17:19])

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL", msg, flush=True)


def to_mm(text: str):
    """Exact metres-decimal -> integer mm, or None when sub-millimetre."""
    neg = text.startswith("-")
    body = text[1:] if neg else text
    whole, _, frac = body.partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()):
        raise ValueError(f"bad decimal {text!r}")
    frac = frac.rstrip("0")
    if len(frac) > 3:
        return None
    mm = int(whole) * 1000 + int((frac + "000")[:3])
    return -mm if neg else mm


def derive(notation: str, mdir: Path, windows: list[dict]) -> dict:
    vals, times = [], []
    nrows = 0
    sub_mm = False
    for w in windows:
        raw = (mdir / w["file"]).read_bytes()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        lines = [l for l in raw.decode("utf-8").splitlines() if l]
        if not lines:
            continue
        if lines[0] != HEADER_LINE:
            raise SystemExit(f"{notation}/{w['file']}: header {lines[0]!r}")
        for line in lines[1:]:
            nrows += 1
            if not (line.startswith('"') and line.endswith('"')):
                raise SystemExit(f"{notation}: unquoted line {line[:120]!r}")
            f = line[1:-1].split('","')
            if len(f) != 3:
                raise SystemExit(f"{notation}: malformed line {line[:160]!r}")
            t, v, q = f
            if t[:10] >= w["hi"] or (w["lo"] and t[:10] < w["lo"]) or t[:10] >= CUTOFF:
                raise SystemExit(f"{notation}: reading {t} outside window {w['lo']}..{w['hi']}")
            if v == "" or q not in KEEP or t[13:] != ":00:00":
                continue
            mm = to_mm(v)
            if mm is None:
                sub_mm = True
                continue
            vals.append(mm)
            times.append(t)
    if sub_mm:
        return {"status": "rejected", "reason": "sub_mm_value", "rows": nrows}
    if not vals:
        return {"status": "rejected", "reason": "no_kept_values", "rows": nrows}
    for a, b in zip(times, times[1:]):
        if b <= a:
            return {"status": "rejected", "reason": "duplicate_or_unordered_datetime", "rows": nrows}
    counts = Counter(vals)
    top = max(counts.values())
    if len(vals) < 10_000:
        reason = "too_few_values"
    elif min(vals) < 65_536:
        reason = "min_below_65536"
    elif max(vals) > 2**31 - 1:
        reason = "max_above_int32"
    elif len(counts) < 100:
        reason = "too_few_distinct"
    elif top * 2 > len(vals):
        reason = "mode_share"
    elif coarse_week_exists(vals):
        reason = "coarse_lattice_segment"
    else:
        secs = [seconds(t) for t in times]
        hourly = sum(1 for a, b in zip(secs, secs[1:]) if b - a == 3600)
        reason = "non_hourly_cadence" if hourly / (len(vals) - 1) < 0.5 else ""
    out = {"rows": nrows, "vals": vals, "first": times[0], "last": times[-1],
           "mid": sorted((t[:10], v) for t, v in zip(times, vals) if t.endswith("T00:00:00"))}
    out["status"] = "rejected" if reason else "candidate"
    out["reason"] = reason
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    dl = data / "downloads" / DATASET_ID / "readings"
    lines = (recipe / "measures.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    measures = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l]

    derived = {}
    for i, m in enumerate(measures):
        n = m["notation"]
        mdir = dl / n
        if not (mdir / "DONE.json").exists():
            fail(f"missing download {n}")
            continue
        info = json.loads((mdir / "DONE.json").read_text(encoding="utf-8"))
        windows = sorted(info["windows"], key=lambda w: w["lo"])
        chain_ok = bool(windows) and windows[0]["lo"] in ("", "1900-01-01") and windows[-1]["hi"] == CUTOFF \
            and all(x["hi"] == y["lo"] for x, y in zip(windows, windows[1:]))
        if not chain_ok:
            fail(f"{n}: download windows do not chain from the start of history to {CUTOFF}")
        for w in windows:
            raw = (mdir / w["file"]).read_bytes()
            if len(raw) != w["bytes"] or hashlib.sha256(raw).hexdigest() != w["sha256"]:
                fail(f"download window does not match its DONE record: {n}/{w['file']}")
        derived[n] = derive(n, mdir, windows)
        if derived[n]["rows"] != info["rows"]:
            fail(f"{n}: row count {derived[n]['rows']} != DONE {info['rows']}")
        if (i + 1) % 50 == 0:
            print(f"  derived {i + 1}/{len(measures)}", flush=True)

    # Copy rule, separate implementation: exact pair counts over shared midnight keys.
    cands = [n for n in derived if derived[n]["status"] == "candidate"]
    owners = defaultdict(list)
    for n in cands:
        for key in derived[n]["mid"]:
            owners[key].append(n)
    pair = Counter()
    for ns in owners.values():
        if len(ns) > 1:
            for a in ns:
                for b in ns:
                    if a != b:
                        pair[(a, b)] += 1
    order = sorted(cands, key=lambda n: (-len(derived[n]["vals"]), n))
    kept_set = set()
    for n in order:
        nm = len(derived[n]["mid"])
        if nm and any(pair[(n, k)] * 2 >= nm for k in kept_set):
            derived[n]["status"], derived[n]["reason"] = "rejected", "copy_of"
        else:
            kept_set.add(n)
            derived[n]["status"] = "kept"

    # Decision table.
    dec_path = data / "filtered" / DATASET_ID / "measure_decisions.tsv"
    table = {}
    for l in dec_path.read_text(encoding="utf-8").splitlines()[1:]:
        f = l.split("\t")
        table[f[0]] = (f[1], f[2].split(":")[0])
    for n, d in derived.items():
        want = (d["status"], d["reason"].split(":")[0]) if d["status"] != "kept" else ("kept", "")
        if table.get(n) != want:
            fail(f"decision mismatch {n}: table={table.get(n)} verify={want}")

    # Samples and index.
    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_measure = {r["measure"]: r for r in rows}
    if set(by_measure) != kept_set or len(rows) != len(kept_set):
        fail(f"index measures ({len(rows)}) != verified kept set ({len(kept_set)})")
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_files = set()
    total_bytes = total_values = 0
    sizes = []
    for m in measures:
        n = m["notation"]
        if n not in kept_set:
            continue
        r = by_measure.get(n)
        if r is None:
            continue
        d = derived[n]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{m['sample_name']}.bin"
        expected_files.add(f"{m['sample_name']}.bin")
        payload = struct.pack(f"<{len(d['vals'])}i", *d["vals"])
        actual = (data / rel).read_bytes() if (data / rel).exists() else b""
        if actual != payload:
            fail(f"sample bytes differ: {rel}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(d["vals"]),
            "sha256": hashlib.sha256(payload).hexdigest(), "min": min(d["vals"]), "max": max(d["vals"]),
            "distinct_values": len(set(d["vals"])), "first_datetime": d["first"], "last_datetime": d["last"],
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"index {n} field {k}: {r.get(k)!r} != {v!r}")
        if len(set(d["vals"])) < 100 or min(d["vals"]) == max(d["vals"]):
            fail(f"degenerate sample {rel}")
        # Lattice checks on the emitted bytes themselves.
        emitted = list(struct.unpack(f"<{len(actual) // 4}i", actual)) if len(actual) % 4 == 0 else []
        if coarse_week_exists(emitted):
            fail(f"coarse (5/10 mm) week block in emitted sample {rel}")
        g = 0
        for a, b in zip(emitted, emitted[1:]):
            if b != a:
                g = math.gcd(g, b - a)
        if g != 1:
            fail(f"gcd of nonzero first differences is {g} in {rel}")
        n10 = sum(1 for v in emitted if v % 10 == 0) / max(1, len(emitted))
        n5 = sum(1 for v in emitted if v % 5 == 0) / max(1, len(emitted))
        if abs(r.get("multiple_of_10_share", -1) - n10) > 1e-6 or abs(r.get("multiple_of_5_share", -1) - n5) > 1e-6:
            fail(f"index {n} multiple_of_10/5 share mismatch")
        total_bytes += len(payload)
        total_values += len(d["vals"])
        sizes.append(len(d["vals"]))
    if on_disk != expected_files:
        fail(f"unexpected/missing sample files: extra={sorted(on_disk - expected_files)[:5]} missing={sorted(expected_files - on_disk)[:5]}")

    # Floors and manifest totals.
    sizes.sort()
    if not sizes:
        fail("no samples")
    else:
        median = sizes[len(sizes) // 2]
        if total_values < 10_000 and total_bytes < 100_000:
            fail("below collection floor")
        if median < 1000:
            fail(f"median sample size {median} < 1000 values")
        print(f"samples={len(sizes)} values={total_values} bytes={total_bytes} median_values={median}")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    else:
        s = series[0]
        if s["sample_count"] != len(sizes) or s["total_size_bytes"] != total_bytes:
            fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
                 f"!= realized {len(sizes)} / {total_bytes}")
    if failures:
        print(f"verify FAILED: {len(failures)} problem(s)")
        sys.exit(1)
    print("verify OK")


if __name__ == "__main__":
    main()
