#!/usr/bin/env python3
"""Independent verifier for nz_emi_final_energy_nodal_price_cents_i32.

Re-derives every sample from the local CSVs with a separate implementation
(line splitting instead of the csv module, decimal.Decimal for the price
conversion, zoneinfo Pacific/Auckland for the per-day period count instead of
the statute table used by build), then checks byte equality with the built
sample, the index rows, the manifest totals and non-degeneracy.
"""
from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import decimal
import hashlib
import json
import struct
import sys
import tomllib
import zoneinfo
from pathlib import Path

DATASET_ID = "nz_emi_final_energy_nodal_price_cents_i32"
SERIES_ID = "final_energy_nodal_price_cents_i32"
HEADER = "TradingDate,TradingPeriod,PointOfConnection,DollarsPerMegawattHour"
NZ = zoneinfo.ZoneInfo("Pacific/Auckland")
FILL_FAIL_SHARE = 0.90
FILL_WARN_SHARE = 0.80
INDEX_REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def periods_in_day(day: dt.date) -> int:
    a = dt.datetime(day.year, day.month, day.day, tzinfo=NZ)
    n = day + dt.timedelta(days=1)
    b = dt.datetime(n.year, n.month, n.day, tzinfo=NZ)
    secs = (b.astimezone(dt.timezone.utc) - a.astimezone(dt.timezone.utc)).total_seconds()
    if secs % 1800:
        fail(f"non half-hour day length on {day}")
    return int(secs // 1800)


def cents(text: str, where: str) -> int:
    """Price text with 0..2 decimals -> exact cents via decimal.Decimal.

    Canonical form is enforced afterwards, per file, by rendering the cents
    back to text (see render_fixed2 / render_stripped)."""
    body = text[1:] if text.startswith("-") else text
    ip, _, fp = body.partition(".")
    if not ip.isdigit() or not ip.isascii() or (_ and not (fp.isdigit() and fp.isascii() and 1 <= len(fp) <= 2)):
        fail(f"{where}: price {text!r} is not a plain decimal with at most 2 fraction digits")
    d = decimal.Decimal(text)
    q = d * 100
    if q != q.to_integral_value():
        fail(f"{where}: price {text!r} not exact in cents")
    v = int(q)
    if not (-(2**31) <= v < 2**31):
        fail(f"{where}: price {text!r} outside int32 cents")
    return v


def render_fixed2(v: int) -> str:
    return ("-" if v < 0 else "") + f"{abs(v) // 100}.{abs(v) % 100:02d}"


def render_stripped(v: int) -> str:
    # Shortest exact decimal of v/100, as decimal.Decimal prints it.
    d = (decimal.Decimal(v) / 100).normalize()
    t = format(d, "f")
    return "0" if t in ("0", "-0") else t


def derive(raw: bytes, ym: str):
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    text = raw.decode("utf-8")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    n_cr = sum(1 for ln in lines if ln.endswith("\r"))
    if n_cr not in (0, len(lines)):
        fail(f"{ym}: {n_cr} of {len(lines)} lines end in CR (mixed line endings)")
    eol = "CRLF" if n_cr else "LF"
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER:
        fail(f"{ym}: header {lines[0] if lines else None!r}")
    y, m = int(ym[:4]), int(ym[4:])
    vals = []
    texts = []
    seen_keys = []  # ordered distinct (date, period)
    pocs_in_key: dict = {}
    for i, ln in enumerate(lines[1:], start=2):
        parts = ln.split(",")
        if len(parts) != 4:
            fail(f"{ym} line {i}: {len(parts)} fields")
        d, tp, poc, price = parts
        try:
            day = dt.date.fromisoformat(d)
        except ValueError:
            fail(f"{ym} line {i}: bad date {d!r}")
        if len(d) != 10 or (day.year, day.month) != (y, m):
            fail(f"{ym} line {i}: date {d!r} outside month")
        if not tp.isdigit():
            fail(f"{ym} line {i}: bad period {tp!r}")
        key = (day, int(tp))
        if not seen_keys or seen_keys[-1] != key:
            if seen_keys and key <= seen_keys[-1]:
                fail(f"{ym} line {i}: (date, period) {key} not strictly after {seen_keys[-1]}")
            seen_keys.append(key)
            pocs_in_key[key] = set()
        if not poc or poc in pocs_in_key[key]:
            fail(f"{ym} line {i}: blank or duplicate POC {poc!r} in {key}")
        pocs_in_key[key].add(poc)
        vals.append(cents(price, f"{ym} line {i}"))
        texts.append(price)
    if not vals:
        fail(f"{ym}: no rows")
    ndec = collections.Counter(len(t.partition(".")[2]) for t in texts)
    if ndec[2] == len(texts):
        fmt = "fixed2"
        for t, v in zip(texts, vals):
            if t != render_fixed2(v) and not (t == "-0.00" and v == 0):
                fail(f"{ym}: fixed2 price {t!r} is not canonical ({render_fixed2(v)!r})")
    else:
        fmt = "trailing_zeros_stripped"
        for t, v in zip(texts, vals):
            if t != render_stripped(v):
                fail(f"{ym}: price {t!r} breaks the file's trailing-zero-stripped profile ({render_stripped(v)!r})")
        if ndec[2] < 0.5 * len(texts):
            fail(f"{ym}: stripped-format file with only {ndec[2]} 2-decimal prices of {len(texts)}")
    per_day = collections.defaultdict(list)
    for day, tp in seen_keys:
        per_day[day].append(tp)
    day = dt.date(y, m, 1)
    ndays = 0
    while day.month == m:
        want = periods_in_day(day)
        if per_day.get(day) != list(range(1, want + 1)):
            got = per_day.get(day)
            fail(f"{ym}: {day} has periods {got[:3] if got else None}..(n={len(got) if got else 0}), expected 1..{want}")
        ndays += 1
        day += dt.timedelta(days=1)
    if len(per_day) != ndays:
        fail(f"{ym}: unexpected extra dates")
    return vals, {"row_count": len(vals), "trading_dates": ndays, "periods": len(seen_keys),
                  "line_terminator": eol, "price_text_format": fmt, "price_text_2dec_count": ndec[2],
                  "price_text_1dec_count": ndec[1], "price_text_int_count": ndec[0],
                  "nodes_per_period_min": min(len(s) for s in pocs_in_key.values()),
                  "nodes_per_period_max": max(len(s) for s in pocs_in_key.values())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = series[0]

    sources = []
    for ln in (recipe / "sources.tsv").read_text().splitlines()[1:]:
        f = ln.split("\t")
        sources.append({"ym": f[0], "file": f[1], "size": int(f[2]), "md5": f[3], "etag": f[4]})
    months = [s["ym"] for s in sources]
    if len(months) != 120 or months != sorted(set(months)) or any(m[4:] not in ("01", "04", "07", "10") for m in months):
        fail("sources.tsv must list 120 distinct quarterly months in order")
    if months[0] != "199701" or months[-1] != "202610":
        fail("sources.tsv must span 199701..202610")

    plan_sha = {}
    plan = root / "downloads" / DATASET_ID / "download_plan.tsv"
    if plan.is_file():
        for ln in plan.read_text().splitlines()[1:]:
            f = ln.split("\t")
            plan_sha[f[0]] = f[5]
    else:
        print(f"note: {plan} absent; skipping download-time SHA-256 cross-check")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in idx_path.read_text().splitlines() if ln.strip()]
    if len(index) != len(sources):
        fail(f"index has {len(index)} rows, sources {len(sources)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != [f"{m}.bin" for m in months]:
        fail("sample directory content does not match the 120 expected month files")

    total_values = total_bytes = 0
    gt32767 = gt65535 = negs = 0
    gmin, gmax = None, None
    sizes = []
    warnings = []
    for src, row in zip(sources, index):
        ym = src["ym"]
        for k in INDEX_REQUIRED:
            if k not in row:
                fail(f"{ym}: index row lacks {k}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{ym}.bin"
        expect_meta = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
                       "bit_width": 32, "endianness": "little", "element_size_bytes": 4, "year_month": ym}
        for k, v in expect_meta.items():
            if row.get(k) != v:
                fail(f"{ym}: index {k}={row.get(k)!r}, expected {v!r}")
        raw = (root / "downloads" / DATASET_ID / "csv" / src["file"]).read_bytes()
        if len(raw) != src["size"]:
            fail(f"{ym}: source size {len(raw)} != pinned {src['size']}")
        if src["md5"] and hashlib.md5(raw).digest() != base64.b64decode(src["md5"]):
            fail(f"{ym}: Content-MD5 mismatch")
        sha = hashlib.sha256(raw).hexdigest()
        if row.get("source_sha256") != sha:
            fail(f"{ym}: index source_sha256 mismatch")
        if ym in plan_sha and plan_sha[ym] != sha:
            fail(f"{ym}: source SHA-256 differs from download_plan.tsv")
        vals, st = derive(raw, ym)
        payload = struct.pack(f"<{len(vals)}i", *vals)
        built = (root / rel).read_bytes()
        if built != payload:
            fail(f"{ym}: built sample differs from independent re-derivation")
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(payload):
            fail(f"{ym}: index value_count/sample_size_bytes mismatch")
        for k, v in st.items():
            if row.get(k) != v:
                fail(f"{ym}: index {k}={row.get(k)!r}, re-derived {v!r}")
        lo, hi = min(vals), max(vals)
        if row.get("min") != lo or row.get("max") != hi:
            fail(f"{ym}: index min/max mismatch")
        counts = collections.Counter(vals)
        mode_share = counts.most_common(1)[0][1] / len(vals)
        if len(counts) < 100 or lo == hi:
            fail(f"{ym}: degenerate sample ({len(counts)} distinct values)")
        if mode_share >= FILL_FAIL_SHARE:
            fail(f"{ym}: one value fills {mode_share:.3f} of the sample")
        if mode_share >= FILL_WARN_SHARE:
            warnings.append(f"{ym} mode share {mode_share:.3f}")
        total_values += len(vals)
        total_bytes += len(payload)
        sizes.append(len(vals))
        gt32767 += sum(1 for v in vals if v > 32767)
        gt65535 += sum(1 for v in vals if v > 65535)
        negs += sum(1 for v in vals if v < 0)
        gmin = lo if gmin is None else min(gmin, lo)
        gmax = hi if gmax is None else max(gmax, hi)
        print(f"ok {ym} values={len(vals)} min={lo} max={hi} distinct={len(counts)} mode_share={mode_share:.3f}", flush=True)

    if series["sample_count"] != len(index):
        fail(f"manifest sample_count {series['sample_count']} != {len(index)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    median = sorted(sizes)[len(sizes) // 2]
    if total_values < 10_000 or median < 1_000:
        fail("below acceptance floor")
    if gt32767 == 0:
        fail("no value above int16 range; int32 width would be hollow")
    print(json.dumps({"samples": len(index), "total_values": total_values, "total_bytes": total_bytes,
                      "median_values": median, "min": gmin, "max": gmax,
                      "share_gt_32767": round(gt32767 / total_values, 6),
                      "share_gt_65535": round(gt65535 / total_values, 6),
                      "negative_count": negs, "fill_warnings": warnings}, sort_keys=True))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
