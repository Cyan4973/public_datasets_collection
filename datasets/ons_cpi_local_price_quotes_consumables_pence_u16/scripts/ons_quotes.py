#!/usr/bin/env python3
"""ONS CPI/RPI local price quotes -> monthly uint16 pence samples.

Subcommands
  check-page  --page HTML --sources TSV         licence + pinned-link check
  validate    --file F --kind csv|zip|framework --sha1 HEX
  build       --data-root DIR --recipe-dir DIR

Pure standard library.  Build rules (shared with verify_ons_quotes.py):
  * item id = ITEM_ID when the file has an ITEM_ID column, else CS_ID
    (files from 2026-02 have CS_ID only);
  * keep rows whose item id starts with 21, 22, 31 or 32 (RPI sections 2
    "food and catering" and 3 "alcohol and tobacco");
  * PRICE empty -> missing (dropped, counted); PRICE == 0 -> invalid-quote
    placeholder (dropped, counted); PRICE*100 not an exact integer ->
    off-lattice (dropped, counted; fatal above 0.1% of the month's kept
    nonzero quotes, 5% in 2020-08..2021-09); PRICE < 0 or pence > 65535 -> fatal;
  * one sample per QUOTE_DATE month, rows in source file order.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import struct
import sys
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "ons_cpi_local_price_quotes_consumables_pence_u16"
SERIES_ID = "price_quote_pence_u16"
KEEP_PREFIXES = ("21", "22", "31", "32")
LICENSE_URL = "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/"
DATASET_PATH = "/economy/inflationandpriceindices/datasets/consumerpriceindicescpiandretailpricesindexrpiitemindicesandpricequotes/"
FRAMEWORK = ("cpi2024classificationframework/upload-cpiclassificationframework2024cpiclassificationframework2024.csv",
             "e5bd3ef7a773ac824f5de4c9ee6d4dad6beb4da8")
MAX_OFF_LATTICE_FRACTION = 0.001
# 2020-08 .. 2021-09: ONS files carry computed 3-decimal catering prices
# (Eat Out to Help Out discounts in 2020-08, then reduced hospitality VAT);
# these are not shelf prices and are dropped like any off-lattice value, with
# a looser cap.  Observed: 3.4% in 2020-08, 0.11%-0.71% in the other months.
OFF_LATTICE_WINDOW = ("202008", "202109")
MAX_OFF_LATTICE_FRACTION_WINDOW = 0.05
MAX_MALFORMED_FRACTION = 0.0001
MIN_MONTH_VALUES = 1000
csv.field_size_limit(1 << 24)


def die(msg: str) -> None:
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_sources(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        assert header == ["first_month", "last_month", "kind", "path", "sha1"], header
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def month_range(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[4:])
    out = []
    while "%04d%02d" % (y, m) <= last:
        out.append("%04d%02d" % (y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def looks_like_html(head: bytes) -> bool:
    low = head[:4096].lower()
    return b"<html" in low or b"<!doctype" in low or b"just a moment" in low or b"cf-chl" in low


# ---------------------------------------------------------------- download


def cmd_check_page(args) -> None:
    raw = Path(args.page).read_bytes()
    if b"cf-chl" in raw or b"Just a moment..." in raw:
        die("dataset page is a Cloudflare challenge page; not bypassing it, retry later")
    text = raw.decode("utf-8", errors="replace")
    if '"license": "%s"' % LICENSE_URL not in text and '"license":"%s"' % LICENSE_URL not in text:
        die("dataset page JSON-LD no longer declares the OGL v3.0 licence URL")
    links = set(re.findall(r'file\?uri=' + re.escape(DATASET_PATH) + r'([^"&<>\s]+)', text))
    missing = [s["path"] for s in read_sources(Path(args.sources)) if s["path"] not in links]
    if FRAMEWORK[0] not in links:
        missing.append(FRAMEWORK[0])
    if missing:
        die("pinned files no longer linked from the dataset page: %s" % ", ".join(missing[:10]))
    print("page ok: OGL v3.0 JSON-LD licence present; %d file links, all pinned paths linked" % len(links))


def cmd_validate(args) -> None:
    path = Path(args.file)
    head = path.open("rb").read(65536)
    if looks_like_html(head):
        die("%s is an HTML page (ONS 'Page not found' or Cloudflare challenge), not data" % path.name)
    if args.kind == "zip":
        if head[:4] != b"PK\x03\x04":
            die("%s is not a ZIP file" % path.name)
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad is not None:
                die("%s: corrupt member %s" % (path.name, bad))
    else:
        first = head.split(b"\n", 1)[0].lstrip(b"\xef\xbb\xbf").strip().upper()
        want = b"ITEM_ID" if args.kind == "framework" else b"QUOTE_DATE"
        if not first.startswith(want):
            die("%s: first line does not start with %s: %r" % (path.name, want.decode(), first[:80]))
    got = sha1_file(path)
    if got != args.sha1:
        die("%s: sha1 %s != pinned %s (ONS etag)" % (path.name, got, args.sha1))
    print("ok %s sha1=%s bytes=%d" % (path.name, got, path.stat().st_size))


# ---------------------------------------------------------------- parsing


def iter_csv_members(path: Path, kind: str):
    """Yield (member_label, binary file object) for every CSV in source order."""
    if kind == "csv":
        with open(path, "rb") as fh:
            yield path.name, fh
        return

    def walk(zf: zipfile.ZipFile, prefix: str):
        for name in sorted(zf.namelist()):
            if name.endswith("/"):
                continue
            low = name.lower()
            if low.endswith(".csv"):
                with zf.open(name) as fh:
                    yield prefix + name, fh
            elif low.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(zf.read(name))) as inner:
                    yield from walk(inner, prefix + name + "!")
            else:
                die("%s: unexpected archive member %s" % (path.name, prefix + name))

    with zipfile.ZipFile(path) as zf:
        yield from walk(zf, path.name + "!")


def parse_member(label: str, fh, stats: dict):
    """Yield (quote_month, prefix, price_str) for every data row; counts malformed rows."""
    text = io.TextIOWrapper(fh, encoding="latin-1", newline="")
    reader = csv.reader(text)
    header = next(reader)
    norm = [h.replace("\xef\xbb\xbf", "").strip().upper() for h in header]
    while norm and norm[-1] == "":
        norm.pop()
    col = {name: i for i, name in enumerate(norm)}
    for need in ("QUOTE_DATE", "PRICE"):
        if need not in col:
            die("%s: missing column %s (header %s)" % (label, need, norm))
    if "ITEM_ID" in col:
        id_col, id_name = col["ITEM_ID"], "ITEM_ID"
    elif "CS_ID" in col:
        id_col, id_name = col["CS_ID"], "CS_ID"
    else:
        die("%s: no ITEM_ID or CS_ID column" % label)
    stats["id_column"] = id_name
    i_date, i_price = col["QUOTE_DATE"], col["PRICE"]
    width = len(norm)
    prev_key = None
    stats["item_order_inversions"] = 0
    for row in reader:
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        stats["rows"] += 1
        if len(row) < width or any(cell.strip() for cell in row[width:]):
            stats["malformed"] += 1
            continue
        qd = row[i_date].strip()
        iid = row[id_col].strip()
        if not re.fullmatch(r"\d{6}", qd):
            stats["malformed"] += 1
            continue
        if not iid.isdigit():
            if id_name == "CS_ID":
                die("%s: non-numeric CS_ID %r in a file without ITEM_ID; cannot classify" % (label, iid))
            stats["malformed"] += 1
            continue
        key = (qd, iid)
        if prev_key is not None and key < prev_key:
            stats["item_order_inversions"] += 1
        prev_key = key
        yield qd, iid[:2], row[i_price].strip()


def price_to_pence(price: str):
    """Return (status, pence)."""
    if price == "":
        return "missing", None
    try:
        p = Decimal(price)
    except InvalidOperation:
        return "malformed", None
    if not p.is_finite():
        return "malformed", None
    if p < 0:
        return "negative", None
    if p == 0:
        return "zero", None
    c = p * 100
    if c != c.to_integral_value():
        return "off_lattice", None
    return "ok", int(c)


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    dl = data_root / "downloads" / DATASET_ID / "files"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    sources = read_sources(recipe_dir / "sources.tsv")
    expected_all: list[str] = []
    month_stats: dict[str, dict] = {}
    index_rows = []
    member_log = []

    for src in sources:
        path = dl / Path(src["path"]).name
        if not path.is_file():
            die("missing local file %s (run download.sh)" % path)
        if sha1_file(path) != src["sha1"]:
            die("%s: sha1 does not match pinned %s" % (path.name, src["sha1"]))
        expected = month_range(src["first_month"], src["last_month"])
        expected_all += expected
        values: dict[str, list[int]] = {}
        origin: dict[str, str] = {}
        counts: dict[str, dict] = {}
        for label, fh in iter_csv_members(path, src["kind"]):
            stats = {"rows": 0, "malformed": 0}
            seen_here = set()
            for qd, prefix, price in parse_member(label, fh, stats):
                if qd not in expected:
                    die("%s: QUOTE_DATE %s outside declared months %s..%s" % (label, qd, expected[0], expected[-1]))
                if qd not in seen_here:
                    if qd in origin:
                        die("month %s appears in two members: %s and %s" % (qd, origin[qd], label))
                    origin[qd] = label
                    seen_here.add(qd)
                    values[qd] = []
                    counts[qd] = {"rows": 0, "other_groups": 0, "missing": 0, "zero": 0, "off_lattice": 0,
                                  "malformed_price": 0, "kept_by_prefix": {p: 0 for p in KEEP_PREFIXES}}
                c = counts[qd]
                c["rows"] += 1
                if prefix not in KEEP_PREFIXES:
                    c["other_groups"] += 1
                    continue
                status, pence = price_to_pence(price)
                if status == "ok":
                    if pence > 65535:
                        die("%s month %s: %s pence exceeds uint16 (price %s, group %s)" % (label, qd, pence, price, prefix))
                    values[qd].append(pence)
                    c["kept_by_prefix"][prefix] += 1
                elif status == "negative":
                    die("%s month %s: negative price %s" % (label, qd, price))
                elif status == "malformed":
                    c["malformed_price"] += 1
                else:
                    c[status] += 1
            if stats["rows"] and stats["malformed"] > MAX_MALFORMED_FRACTION * stats["rows"]:
                die("%s: %d malformed rows of %d" % (label, stats["malformed"], stats["rows"]))
            member_log.append({"source": src["path"], "member": label, "id_column": stats.get("id_column"),
                               "rows": stats["rows"], "malformed_rows": stats["malformed"],
                               "item_order_inversions": stats.get("item_order_inversions", 0),
                               "months": sorted(seen_here)})
        if sorted(values) != expected:
            die("%s: realized months %s != declared %s" % (src["path"], sorted(values), expected))
        for qd in expected:
            vals = values[qd]
            c = counts[qd]
            kept_nonzero = len(vals) + c["off_lattice"]
            if c["malformed_price"] > MAX_MALFORMED_FRACTION * max(1, c["rows"]):
                die("month %s: %d malformed prices" % (qd, c["malformed_price"]))
            cap = (MAX_OFF_LATTICE_FRACTION_WINDOW if OFF_LATTICE_WINDOW[0] <= qd <= OFF_LATTICE_WINDOW[1]
                   else MAX_OFF_LATTICE_FRACTION)
            if c["off_lattice"] > cap * max(1, kept_nonzero):
                die("month %s: %d off-lattice prices of %d" % (qd, c["off_lattice"], kept_nonzero))
            if len(vals) < MIN_MONTH_VALUES:
                die("month %s: only %d kept quotes" % (qd, len(vals)))
            if len(set(vals)) < 10:
                die("month %s: degenerate (%d distinct)" % (qd, len(set(vals))))
            raw = struct.pack("<%dH" % len(vals), *vals)
            rel = Path("samples") / DATASET_ID / SERIES_ID / ("%s.bin" % qd)
            (data_root / rel).write_bytes(raw)
            month_stats[qd] = dict(c, source=src["path"], member=origin[qd], kept=len(vals))
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(rel),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "quote_month": qd,
                "source_resource": src["path"],
                "source_member": origin[qd],
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "kept_by_prefix": c["kept_by_prefix"],
                "dropped_zero": c["zero"],
                "dropped_missing": c["missing"],
                "dropped_off_lattice": c["off_lattice"],
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
        print("%s: months %s..%s kept %s" % (path.name, expected[0], expected[-1],
                                            sum(len(values[m]) for m in expected)), flush=True)

    if len(expected_all) != len(set(expected_all)):
        die("declared months overlap between sources")
    index_rows.sort(key=lambda r: r["quote_month"])
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    # Prefix -> COICOP evidence from the ONS classification framework.
    fw = data_root / "downloads" / DATASET_ID / "files" / Path(FRAMEWORK[0]).name
    coicop: dict[str, dict[str, int]] = {}
    with open(fw, encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh)
        next(reader)
        for row in reader:
            if not row or not row[0].strip():
                continue
            iid, code = row[0].strip(), row[1].strip().zfill(6)
            if iid[:2] in KEEP_PREFIXES:
                key = "%s.%s.%s" % (code[:2], code[2:4].lstrip("0") or "0", code[4:6].lstrip("0") or "0")
                coicop.setdefault(iid[:2], {})
                coicop[iid[:2]][key] = coicop[iid[:2]].get(key, 0) + 1
    for prefix, codes in coicop.items():
        bad = [k for k in codes if k[:2] not in ("01", "02", "11")]
        if bad:
            die("item prefix %s maps to unexpected COICOP divisions %s" % (prefix, bad))

    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "samples": len(index_rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "months": [r["quote_month"] for r in index_rows],
        "kept_by_prefix": {p: sum(r["kept_by_prefix"][p] for r in index_rows) for p in KEEP_PREFIXES},
        "dropped_zero": sum(m["zero"] for m in month_stats.values()),
        "dropped_missing": sum(m["missing"] for m in month_stats.values()),
        "dropped_off_lattice": sum(m["off_lattice"] for m in month_stats.values()),
        "malformed_price": sum(m["malformed_price"] for m in month_stats.values()),
        "other_group_rows": sum(m["other_groups"] for m in month_stats.values()),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "coicop_by_item_prefix_2024_framework": coicop,
    }
    (flt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    with open(flt_dir / "month_stats.jsonl", "w") as fh:
        for qd in sorted(month_stats):
            fh.write(json.dumps(dict(month_stats[qd], quote_month=qd), sort_keys=True) + "\n")
    with open(flt_dir / "members.jsonl", "w") as fh:
        for m in member_log:
            fh.write(json.dumps(m, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "months"}, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-page")
    p.add_argument("--page", required=True)
    p.add_argument("--sources", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--kind", required=True, choices=["csv", "zip", "framework"])
    p.add_argument("--sha1", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"check-page": cmd_check_page, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
