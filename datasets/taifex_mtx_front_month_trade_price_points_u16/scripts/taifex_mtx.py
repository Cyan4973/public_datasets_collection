#!/usr/bin/env python3
"""TAIFEX Daily futures per-trade CSV -> MTX front-month trade prices (uint16).

Subcommands:
  parse-listing     extract Daily_YYYY_MM_DD dates from the 30-day listing page
  check-download    validate every downloaded zip, write downloads/<id>/sources.tsv
  build             emit one uint16 sample per trading-day file
  verify            independent re-derivation (csv module) plus output checks
  selftest          synthetic-input test of the build and verify parse paths

Source CSV (one member Daily_YYYY_MM_DD.csv per zip, cp950/Big5 header,
ASCII rows padded with spaces), 9 columns:
  0 成交日期 (calendar date of the print, YYYYMMDD)   1 商品代號 (product)
  2 到期月份(週別) (expiry: YYYYMM, YYYYMMWn weekly, A/B spread)
  3 成交時間 (HHMMSS)  4 成交價格 (price)  5 成交數量(B+S)
  6 近月價格  7 遠月價格 (spread legs only, '-' otherwise)  8 開盤集合競價 ('*')

Policy (identical in build and verify):
  * keep rows with product.strip() == 'MTX' and expiry.strip() matching
    ^\\d{6}$ (monthly). Weekly (W) expiries and spread rows (A/B) are dropped;
    spread rows must carry numeric near/far leg prices, monthly rows must not.
  * front month = the monthly expiry with the most prints in the file
    (ties -> the earlier expiry). One expiry per sample, never mixed.
  * every kept front-month print must lie in the night session
    (15:00:00-23:59:59 dated D0, 00:00:00-05:00:00 dated D0+1, D0 < trading
    day) or the day session (08:45:00-13:45:00 dated the trading day);
    otherwise fatal.
  * file order is kept. (date, time) must be non-decreasing; if it were not,
    the rows would be stably sorted by (date, time) and the count recorded
    (never observed on probe files).
  * price must be a plain decimal integer in 20000..65535; anything else
    (decimal point, blank, zero, out of band) is fatal.
  * written as uint16 little-endian, one sample per trading-day file.
"""
import argparse
import array
import collections
import csv
import datetime
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "taifex_mtx_front_month_trade_price_points_u16"
SERIES_ID = "mtx_front_month_trade_price_points_u16"
PRODUCT = "MTX"
PRICE_MIN = 20000
PRICE_MAX = 65535
MIN_VALUES = 1000
MIN_FILES = 15
HEADER_TAIL = ["商品代號", "到期月份(週別)", "成交時間", "成交價格", "成交數量(B+S)", "近月價格", "遠月價格", "開盤集合競價"]
HEADER_FIRST = {"成交日期", "交易日期"}
ZIP_RE = re.compile(r"https://www\.taifex\.com\.tw/file/taifex/Dailydownload/DailydownloadCSV/Daily_(\d{4})_(\d{2})_(\d{2})\.zip")
NAME_RE = re.compile(r"^Daily_(\d{4})_(\d{2})_(\d{2})\.zip$")
MONTHLY_RE = re.compile(r"^\d{6}$")
INT_RE = re.compile(r"^[0-9]+$")
NUM_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
SOURCES_COLUMNS = ["trading_date", "filename", "size_bytes", "sha256", "last_modified", "member", "member_size", "member_crc32"]


def die(message):
    print(f"FATAL: {message}", file=sys.stderr)
    sys.exit(1)


def decode(raw):
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp950"), "cp950"


def read_member(zip_path, trading_date):
    """Return (text, encoding, info) of the single CSV member, validating structure."""
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        expected = f"Daily_{trading_date[:4]}_{trading_date[4:6]}_{trading_date[6:]}.csv"
        if len(infos) != 1 or infos[0].filename != expected:
            raise ValueError(f"{zip_path.name}: expected one member {expected}, got {[i.filename for i in infos]}")
        raw = archive.read(infos[0])  # zipfile checks the CRC-32
        text, encoding = decode(raw)
        return text, encoding, infos[0]


def check_header(cells, where):
    cells = [c.strip() for c in cells]
    if len(cells) != 9 or cells[0] not in HEADER_FIRST or cells[1:] != HEADER_TAIL:
        raise ValueError(f"{where}: unexpected header {cells}")


def session_check(rows, trading_date, where):
    """rows: list of (date, time) strings for the front month; raise on violation."""
    tdate = datetime.date(int(trading_date[:4]), int(trading_date[4:6]), int(trading_date[6:]))
    d0 = None
    counts = collections.Counter()
    for date, time in rows:
        if len(time) != 6 or not time.isdigit() or len(date) != 8 or not date.isdigit():
            raise ValueError(f"{where}: malformed date/time {date!r} {time!r}")
        t = int(time)
        hh, mm, ss = t // 10000, t // 100 % 100, t % 100
        if hh > 23 or mm > 59 or ss > 59:
            raise ValueError(f"{where}: invalid time {time}")
        day = datetime.date(int(date[:4]), int(date[4:6]), int(date[6:]))
        if 84500 <= t <= 134500:
            if day != tdate:
                raise ValueError(f"{where}: day-session print dated {date} != trading day {trading_date}")
            counts["day"] += 1
        elif t >= 150000:
            if d0 is None:
                d0 = day
            if day != d0 or not day < tdate:
                raise ValueError(f"{where}: night print {date} {time} inconsistent (D0={d0})")
            counts["night_evening"] += 1
        elif t <= 50000:
            if d0 is None:
                d0 = day - datetime.timedelta(days=1)
            if day != d0 + datetime.timedelta(days=1) or not day <= tdate:
                raise ValueError(f"{where}: post-midnight print {date} {time} inconsistent (D0={d0})")
            counts["night_after_midnight"] += 1
        else:
            raise ValueError(f"{where}: print outside sessions {date} {time}")
    return counts, (d0.strftime("%Y%m%d") if d0 else "")


# --------------------------------------------------------------------- build path

def extract_build(text, trading_date, where):
    lines = text.splitlines()
    check_header(lines[0].split(","), where)
    per_expiry = collections.defaultdict(list)
    spread_rows = weekly_rows = 0
    for lineno, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        cells = line.split(",")
        if len(cells) != 9:
            raise ValueError(f"{where}:{lineno}: {len(cells)} fields")
        if cells[1].strip() != PRODUCT:
            continue
        expiry = cells[2].strip()
        near, far = cells[6].strip(), cells[7].strip()
        if "/" in expiry:
            if not (NUM_RE.match(near) and NUM_RE.match(far)):
                raise ValueError(f"{where}:{lineno}: spread row without leg prices")
            spread_rows += 1
            continue
        if not MONTHLY_RE.match(expiry):
            weekly_rows += 1
            continue
        if near not in ("", "-") or far not in ("", "-"):
            raise ValueError(f"{where}:{lineno}: monthly row carries leg prices {near!r} {far!r}")
        per_expiry[expiry].append((cells[0].strip(), cells[3].strip(), cells[4].strip(), cells[8].strip()))
    if not per_expiry:
        raise ValueError(f"{where}: no MTX monthly prints")
    counts = {e: len(r) for e, r in per_expiry.items()}
    front = sorted(counts, key=lambda e: (-counts[e], e))[0]
    rows = per_expiry[front]
    keys = [(r[0], r[1]) for r in rows]
    inversions = sum(1 for a, b in zip(keys, keys[1:]) if b < a)
    if inversions:
        order = sorted(range(len(rows)), key=lambda i: keys[i])  # stable
        rows = [rows[i] for i in order]
        keys = [keys[i] for i in order]
    sessions, d0 = session_check(keys, trading_date, where)
    values = array.array("H")
    for date, time, price, _auction in rows:
        if not INT_RE.match(price):
            raise ValueError(f"{where}: non-integer price {price!r} at {date} {time}")
        v = int(price)
        if not PRICE_MIN <= v <= PRICE_MAX:
            raise ValueError(f"{where}: price {v} outside {PRICE_MIN}..{PRICE_MAX}")
        values.append(v)
    meta = {
        "front_expiry": front,
        "monthly_expiry_prints": dict(sorted(counts.items())),
        "nearest_monthly_expiry": min(counts),
        "spread_rows_dropped": spread_rows,
        "weekly_rows_dropped": weekly_rows,
        "order_inversions_sorted": inversions,
        "opening_auction_prints": sum(1 for r in rows if r[3] == "*"),
        "session_counts": dict(sessions),
        "night_start_date": d0,
        "first_print": f"{keys[0][0]} {keys[0][1]}",
        "last_print": f"{keys[-1][0]} {keys[-1][1]}",
    }
    return values, meta


# -------------------------------------------------------------------- verify path

def extract_verify(zip_path, trading_date):
    """Independent path: csv.reader over a TextIOWrapper, separate filtering code."""
    with zipfile.ZipFile(zip_path) as archive:
        (info,) = archive.infolist()
        raw = archive.read(info)
    encoding = "utf-8-sig"
    try:
        raw.decode(encoding)
    except UnicodeDecodeError:
        encoding = "cp950"
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(raw), encoding=encoding, newline=""))
    header = next(reader)
    check_header(header, zip_path.name)
    tally = collections.Counter()
    kept = collections.defaultdict(list)
    for rec in reader:
        if not rec or not "".join(rec).strip():
            continue
        if len(rec) != 9:
            raise ValueError(f"{zip_path.name}: bad record {rec}")
        if rec[1].replace(" ", "") != PRODUCT:
            continue
        exp = rec[2].replace(" ", "")
        if len(exp) != 6 or not exp.isdigit():
            continue
        tally[exp] += 1
        kept[exp].append((rec[0].replace(" ", ""), rec[3].replace(" ", ""), rec[4].replace(" ", "")))
    best = max(tally.values())
    front = min(e for e, n in tally.items() if n == best)
    rows = kept[front]
    if any((b[0], b[1]) < (a[0], a[1]) for a, b in zip(rows, rows[1:])):
        rows = sorted(rows, key=lambda r: (r[0], r[1]))
    session_check([(r[0], r[1]) for r in rows], trading_date, zip_path.name)
    out = []
    for _d, _t, p in rows:
        if not p.isdigit() or p.startswith("+"):
            raise ValueError(f"{zip_path.name}: price {p!r}")
        v = int(p)
        if v < PRICE_MIN or v > PRICE_MAX:
            raise ValueError(f"{zip_path.name}: price {v} out of band")
        out.append(v)
    return out, front, min(tally)


# ------------------------------------------------------------------ helpers

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != SOURCES_COLUMNS:
            die(f"bad sources.tsv header {header}")
        for line in f:
            if line.strip():
                rows.append(dict(zip(SOURCES_COLUMNS, line.rstrip("\n").split("\t"))))
    return rows


def paths(data_root):
    root = Path(data_root)
    return {
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


# ------------------------------------------------------------------ commands

def cmd_parse_listing(args):
    text = Path(args.listing).read_text(encoding="utf-8", errors="replace")
    dates = sorted({"_".join(m.groups()) for m in ZIP_RE.finditer(text)})
    if len(dates) < MIN_FILES:
        die(f"listing yields only {len(dates)} DailydownloadCSV zips")
    for d in dates:
        datetime.date(*map(int, d.split("_")))
        print(d)


def remove(zip_path):
    zip_path.unlink(missing_ok=True)
    zip_path.with_suffix(".headers").unlink(missing_ok=True)


def cmd_check_download(args):
    p = paths(args.data_root)
    dl = p["downloads"]
    out_rows = []
    for zip_path in sorted(dl.glob("Daily_*.zip")):
        m = NAME_RE.match(zip_path.name)
        if not m:
            continue
        trading_date = "".join(m.groups())
        with open(zip_path, "rb") as f:
            if f.read(4) != b"PK\x03\x04":
                remove(zip_path)
                die(f"{zip_path.name}: not a zip payload (removed)")
        try:
            text, encoding, info = read_member(zip_path, trading_date)
            values, meta = extract_build(text, trading_date, zip_path.name)
        except (ValueError, zipfile.BadZipFile) as exc:
            remove(zip_path)
            die(f"invalid payload removed: {exc}")
        last_day = meta["last_print"].split()
        if meta["session_counts"].get("day", 0) == 0 or last_day[0] != trading_date or int(last_day[1]) < 132500:
            # an in-progress (night-only or partial day) file slipped through the Last-Modified rule
            print(f"incomplete day file {zip_path.name} last_print={meta['last_print']}; removed and skipped")
            remove(zip_path)
            continue
        hdr = zip_path.with_suffix(".headers")
        last_modified = hdr.read_text(encoding="utf-8").strip() if hdr.exists() else ""
        out_rows.append([trading_date, zip_path.name, str(zip_path.stat().st_size), sha256_file(zip_path),
                         last_modified, info.filename, str(info.file_size), f"{info.CRC:08x}"])
        print(f"ok {zip_path.name} enc={encoding} front={meta['front_expiry']} prints={len(values)} "
              f"range={min(values)}..{max(values)} {meta['first_print']} -> {meta['last_print']}")
    if len(out_rows) < MIN_FILES:
        die(f"only {len(out_rows)} valid complete trading-day files")
    tmp = dl / "sources.tsv.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\t".join(SOURCES_COLUMNS) + "\n")
        for row in out_rows:
            f.write("\t".join(row) + "\n")
    tmp.replace(dl / "sources.tsv")
    print(f"sources.tsv: {len(out_rows)} files, {sum(int(r[2]) for r in out_rows)} bytes")


def cmd_build(args):
    p = paths(args.data_root)
    sources = read_sources(p["downloads"] / "sources.tsv")
    if len(sources) < MIN_FILES:
        die(f"only {len(sources)} sources")
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.u16"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    index_rows, stats = [], []
    for src in sources:
        zip_path = p["downloads"] / src["filename"]
        if sha256_file(zip_path) != src["sha256"] or str(zip_path.stat().st_size) != src["size_bytes"]:
            die(f"{zip_path.name}: checksum/size differs from sources.tsv")
        text, _encoding, _info = read_member(zip_path, src["trading_date"])
        try:
            values, meta = extract_build(text, src["trading_date"], zip_path.name)
        except ValueError as exc:
            die(str(exc))
        if len(values) < MIN_VALUES:
            die(f"{zip_path.name}: only {len(values)} values")
        if sys.byteorder != "little":
            values.byteswap()
        name = f"MTX_{src['trading_date']}_{meta['front_expiry']}.u16"
        out = p["samples"] / name
        data = values.tobytes()
        out.write_bytes(data)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(Path(args.data_root))),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(values),
            "trading_date": src["trading_date"],
            "front_expiry": meta["front_expiry"],
            "source_file": src["filename"],
            "source_sha256": src["sha256"],
            "min": min(values),
            "max": max(values),
            "first_print": meta["first_print"],
            "last_print": meta["last_print"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(row)
        stats.append({"trading_date": src["trading_date"], "values": len(values), **meta})
        print(f"{name}: {len(values)} prints {row['min']}..{row['max']} expiries={meta['monthly_expiry_prints']} "
              f"inversions={meta['order_inversions_sorted']} sessions={meta['session_counts']}")
    with open(p["index"], "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    (p["filtered"] / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    print("front-month picks: " + ", ".join(f"{s['trading_date']}={s['front_expiry']}" for s in stats))


def cmd_verify(args):
    p = paths(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    sources = {s["trading_date"]: s for s in read_sources(p["downloads"] / "sources.tsv")}
    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources):
        die(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    listed = {r["sample_path"] for r in rows}
    on_disk = {str(x.relative_to(Path(args.data_root))) for x in p["samples"].glob("*")}
    if listed != on_disk:
        die(f"sample files and index disagree: {sorted(listed ^ on_disk)[:5]}")
    hashes, sizes, disagreements = set(), [], []
    total_bytes = total_values = 0
    for r in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(key) != want:
                die(f"{r['sample_path']}: {key}={r.get(key)!r}")
        src = sources[r["trading_date"]]
        zip_path = p["downloads"] / src["filename"]
        if sha256_file(zip_path) != src["sha256"] or r["source_sha256"] != src["sha256"]:
            die(f"{zip_path.name}: checksum mismatch")
        expected, front, nearest = extract_verify(zip_path, r["trading_date"])
        if front != r["front_expiry"]:
            die(f"{zip_path.name}: front expiry {front} != index {r['front_expiry']}")
        if front != nearest:
            disagreements.append((r["trading_date"], front, nearest))
        data = (Path(args.data_root) / r["sample_path"]).read_bytes()
        got = array.array("H")
        got.frombytes(data)
        if sys.byteorder != "little":
            got.byteswap()
        if list(got) != expected:
            die(f"{r['sample_path']}: values differ from independent re-derivation")
        n = len(got)
        if n != r["value_count"] or len(data) != r["sample_size_bytes"] or len(data) != 2 * n:
            die(f"{r['sample_path']}: size fields wrong")
        if min(got) != r["min"] or max(got) != r["max"]:
            die(f"{r['sample_path']}: min/max mismatch")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            die(f"{r['sample_path']}: sha256 mismatch")
        if n < MIN_VALUES:
            die(f"{r['sample_path']}: {n} values < {MIN_VALUES}")
        distinct = len(set(got))
        mode_share = collections.Counter(got).most_common(1)[0][1] / n
        zero_steps = sum(1 for a, b in zip(got, got[1:]) if a == b) / (n - 1)
        if distinct < 100 or mode_share > 0.2 or zero_steps > 0.8:
            die(f"{r['sample_path']}: degenerate (distinct={distinct}, mode={mode_share:.3f}, zero_steps={zero_steps:.3f})")
        digest = hashlib.sha256(data).hexdigest()
        if digest in hashes:
            die(f"{r['sample_path']}: duplicate sample")
        hashes.add(digest)
        sizes.append(n)
        total_bytes += len(data)
        total_values += n
        print(f"ok {r['sample_path']} n={n} distinct={distinct} zero_steps={zero_steps:.3f} mode={mode_share:.4f}")
    if len(hashes) != len(rows):
        die("duplicate samples")
    if len(rows) < MIN_FILES:
        die(f"only {len(rows)} samples")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if not (total_values >= 10000 or total_bytes >= 100_000) or median < 1000:
        die("below repository floors")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        die(f"manifest scope {s['sample_count']} samples / {s['total_size_bytes']} bytes != realized {len(rows)} / {total_bytes}")
    for key, want in (("role", "primary"), ("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little")):
        if s.get(key) != want:
            die(f"manifest {key}={s.get(key)!r}")
    print(f"front != nearest monthly expiry on {len(disagreements)} days: {disagreements}")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median={median}")


# ------------------------------------------------------------------ selftest

def synthetic_zip(path, trading_date, body_rows):
    header = ",".join(["成交日期"] + HEADER_TAIL) + " "
    text = header + "\r\n" + "".join(r + "\r\n" for r in body_rows)
    name = f"Daily_{trading_date[:4]}_{trading_date[4:6]}_{trading_date[6:]}.csv"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, text.encode("cp950"))


def cmd_selftest(_args):
    import tempfile
    td = "20261221"
    rows = [
        "20261218,TX     ,202701     ,150000,38700,2,-,-,*",
        "20261218,MTX    ,202701     ,150000,38652,10,-,-,*",
        "20261218,MTX    ,202612W4   ,150001,38600,2,-,-, ",
        "20261218,MTX    ,202701/202702,150002,120,4,38650,38770, ",
        "20261218,MTX    ,202702     ,150003,38770,2,-,-, ",
        "20261218,MTX    ,202701     ,235959,38653,2,-,-, ",
        "20261219,MTX    ,202701     ,000000,38653,2,-,-, ",
        "20261219,MTX    ,202701     ,045959,38660,2,-,-, ",
        "20261221,MTX    ,202701     ,084500,38700,4,-,-,*",
        "20261221,MTX    ,202702     ,090000,38800,2,-,-, ",
        "20261221,MTX    ,202701     ,134500,39888,2,-,-, ",
    ]
    want = [38652, 38653, 38653, 38660, 38700, 39888]
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "Daily_2026_12_21.zip"
        synthetic_zip(z, td, rows)
        text, enc, _ = read_member(z, td)
        values, meta = extract_build(text, td, z.name)
        assert enc == "cp950" and list(values) == want, (enc, list(values))
        assert meta["front_expiry"] == "202701" and meta["spread_rows_dropped"] == 1 and meta["weekly_rows_dropped"] == 1
        assert meta["session_counts"] == {"night_evening": 2, "night_after_midnight": 2, "day": 2}, meta
        got, front, nearest = extract_verify(z, td)
        assert got == want and front == "202701" and nearest == "202701"
        # out-of-order rows get stably sorted by both paths
        z2 = Path(tmp) / "b" / "Daily_2026_12_21.zip"
        z2.parent.mkdir()
        synthetic_zip(z2, td, [rows[1], rows[8], rows[5], rows[10]])
        text, _, _ = read_member(z2, td)
        values, meta = extract_build(text, td, z2.name)
        assert list(values) == [38652, 38653, 38700, 39888] and meta["order_inversions_sorted"] == 1
        assert extract_verify(z2, td)[0] == list(values)
        # fatal cases
        for bad in ("20261221,MTX    ,202701     ,090000,38700.5,2,-,-, ",
                    "20261221,MTX    ,202701     ,090000,0,2,-,-, ",
                    "20261221,MTX    ,202701     ,140000,38700,2,-,-, ",
                    "20261220,MTX    ,202701     ,090000,38700,2,-,-, ",
                    "20261221,MTX    ,202701     ,090000,38700,2,38700,38800, ",
                    "20261221,MTX    ,202701/202702,090000,100,4,-,-, "):
            z3 = Path(tmp) / "c" / "Daily_2026_12_21.zip"
            z3.parent.mkdir(exist_ok=True)
            synthetic_zip(z3, td, rows[:3] + [bad] * 3)
            text, _, _ = read_member(z3, td)
            try:
                extract_build(text, td, z3.name)
            except ValueError:
                pass
            else:
                raise AssertionError(f"accepted bad row {bad}")
    print("selftest ok")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("parse-listing")
    s.add_argument("--listing", required=True)
    for name in ("check-download", "build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--data-root", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    {"parse-listing": cmd_parse_listing, "check-download": cmd_check_download, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
