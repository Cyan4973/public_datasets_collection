#!/usr/bin/env python3
"""TAIFEX daily options per-trade CSV -> TXO trade premiums in deci-points (uint16).

Subcommands:
  parse-listing     extract OptionsDaily_YYYY_MM_DD dates from the 30-day listing page
  check-download    validate every downloaded zip, write downloads/<id>/sources.tsv
  build             emit one uint16 sample per trading-day file
  verify            independent re-derivation (csv module) plus output checks
  selftest          synthetic-input test of the build and verify parse paths

Source CSV (one member OptionsDaily_YYYY_MM_DD.csv per zip, cp950/Big5 header,
a dashed separator line, then ASCII rows padded with spaces), 9 columns:
  0 成交日期 (calendar date of the print, YYYYMMDD)  1 商品代號 (product)
  2 履約價格 (strike)  3 到期月份(週別) (expiry: YYYYMM monthly, YYYYMMWn /
  YYYYMMFn weekly)  4 買賣權別 (C/P)  5 成交時間 (HHMMSS)  6 成交價格 (premium,
  decimal text such as '.3', '12.5', '20920')  7 成交數量(B or S)
  8 開盤集合競價 ('*' for opening-auction prints)

Policy (identical in build and verify, implemented twice with separate code):
  * keep rows with product.strip() == 'TXO'. Rows whose expiry contains '/'
    (calendar-spread / combination prints) are dropped and counted (none seen
    in probe files). Any other expiry not matching ^\\d{6}([WF]\\d)?$ is fatal.
  * call/put must be C or P, strike a plain number, quantity a positive integer,
    auction flag '' or '*'; otherwise fatal.
  * every kept print must lie in the after-hours session (15:00:00-23:59:59
    dated D0 < trading day, 00:00:00-05:00:00 dated D0+1) or the regular
    session (08:45:00-13:45:00 dated the trading day); otherwise fatal.
  * premium parsed exactly (Decimal in build, integer string split in verify),
    multiplied by 10; must be an integer >= 1 on the TXO tick schedule
    (0.1 pt below 10, 0.5 pt 10-<50, 1 pt 50-<500, 5 pt 500-<1000,
    10 pt >= 1000); off-lattice values are fatal (never rounded).
  * the file lists every execution once per side (成交數量(B or S)): the
    per-session TXO quantity total is exactly 2x the official TXO volume.
    Each maximal run of consecutive TXO rows sharing (expiry, strike, C/P,
    date, time, scaled price) is collapsed to ONE value (quantity and auction
    flag are not part of the key); the run's quantity sum must be even, else
    fatal. One emitted value = one per-second execution print of one series.
    contracts = sum(qty) / 2 per session is recorded.
  * premiums above 6553.5 points (> 65535 deci-points) are dropped per run and
    counted as runs and rows (never clipped).
  * native file order is kept: no sorting. Series contiguity and
    within-series time order are measured (row level) and recorded only.
  * written as uint16 little-endian, one sample per trading-day file.
"""
import argparse
import array
import collections
import csv
import datetime
import hashlib
import io
import itertools
import json
import re
import sys
import tomllib
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "taifex_txo_option_trade_premium_decipoints_u16"
SERIES_ID = "txo_option_trade_premium_decipoints_u16"
PRODUCT = "TXO"
U16_MAX = 65535
MIN_VALUES = 1000
MIN_FILES = 15
HEADER = ["成交日期", "商品代號", "履約價格", "到期月份(週別)", "買賣權別", "成交時間", "成交價格", "成交數量(B or S)", "開盤集合競價"]
HEADER_FIRST = {"成交日期", "交易日期"}
ZIP_RE = re.compile(r"https://www\.taifex\.com\.tw/file/taifex/Dailydownload/OptionsDailydownloadCSV/OptionsDaily_(\d{4})_(\d{2})_(\d{2})\.zip")
NAME_RE = re.compile(r"^OptionsDaily_(\d{4})_(\d{2})_(\d{2})\.zip$")
EXPIRY_RE = re.compile(r"^\d{6}([WF]\d)?$")
STRIKE_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")
PRICE_RE = re.compile(r"^[0-9]*\.?[0-9]+$")
SEPARATOR_RE = re.compile(r"^[-\s]+$")
SOURCES_COLUMNS = ["trading_date", "filename", "size_bytes", "sha256", "last_modified", "member", "member_size", "member_crc32"]


def die(message):
    print(f"FATAL: {message}", file=sys.stderr)
    sys.exit(1)


def member_name(trading_date):
    return f"OptionsDaily_{trading_date[:4]}_{trading_date[4:6]}_{trading_date[6:]}.csv"


def read_member(zip_path, trading_date):
    """Return (raw bytes, info) of the single CSV member, validating structure."""
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        expected = member_name(trading_date)
        if len(infos) != 1 or infos[0].filename != expected:
            raise ValueError(f"{zip_path.name}: expected one member {expected}, got {[i.filename for i in infos]}")
        raw = archive.read(infos[0])  # zipfile checks the CRC-32
        return raw, infos[0]


def check_header(cells, where):
    cells = [c.strip() for c in cells]
    if len(cells) != 9 or cells[0] not in HEADER_FIRST or cells[1:] != HEADER[1:]:
        raise ValueError(f"{where}: unexpected header {cells}")


class SessionChecker:
    """Validates (date, time) of each print against the trading-day sessions."""

    def __init__(self, trading_date, where):
        self.tdate = datetime.date(int(trading_date[:4]), int(trading_date[4:6]), int(trading_date[6:]))
        self.where = where
        self.d0 = None
        self.counts = collections.Counter()
        self.max_day_time = -1

    def check(self, date, time):
        where = self.where
        if len(time) != 6 or not time.isdigit() or len(date) != 8 or not date.isdigit():
            raise ValueError(f"{where}: malformed date/time {date!r} {time!r}")
        t = int(time)
        hh, mm, ss = t // 10000, t // 100 % 100, t % 100
        if hh > 23 or mm > 59 or ss > 59:
            raise ValueError(f"{where}: invalid time {time}")
        day = datetime.date(int(date[:4]), int(date[4:6]), int(date[6:]))
        if 84500 <= t <= 134500:
            if day != self.tdate:
                raise ValueError(f"{where}: regular-session print dated {date} != trading day {self.tdate}")
            self.counts["regular"] += 1
            self.max_day_time = max(self.max_day_time, t)
            return "regular"
        elif t >= 150000:
            if self.d0 is None:
                self.d0 = day
            if day != self.d0 or not day < self.tdate:
                raise ValueError(f"{where}: after-hours print {date} {time} inconsistent (D0={self.d0})")
            self.counts["after_hours_evening"] += 1
            return "after_hours"
        elif t <= 50000:
            if self.d0 is None:
                self.d0 = day - datetime.timedelta(days=1)
            if day != self.d0 + datetime.timedelta(days=1) or not day <= self.tdate:
                raise ValueError(f"{where}: post-midnight print {date} {time} inconsistent (D0={self.d0})")
            self.counts["after_hours_post_midnight"] += 1
            return "after_hours"
        else:
            raise ValueError(f"{where}: print outside sessions {date} {time}")


def tick_build(v):
    """TXO minimum tick in deci-points for a premium of v deci-points."""
    if v < 100:
        return 1
    if v < 500:
        return 5
    if v < 5000:
        return 10
    if v < 10000:
        return 50
    return 100


# --------------------------------------------------------------------- build path

def extract_build(raw, trading_date, where):
    lines = raw.split(b"\n")
    check_header(lines[0].decode("cp950").split(","), where)
    sessions = SessionChecker(trading_date, where)
    values = array.array("H")
    spread_rows = 0
    txo_rows = 0
    over_rows = over_runs = 0
    over_series = collections.Counter()
    over_max = 0
    series_seen = set()
    expiries = collections.Counter()
    prev_key = None
    prev_stamp = None
    runs = reappear = inversions = repeats = auction_runs = 0
    prev_value = None
    other_products = 0
    side_runs = 0
    qty_by_session = collections.Counter()
    # current side run: consecutive TXO rows sharing (expiry, strike, C/P, date, time, value)
    run = None  # [run_key, value, qty_sum, rows, has_auction, series_key, first_lineno]

    def flush():
        nonlocal side_runs, over_rows, over_runs, over_max, repeats, prev_value, auction_runs
        if run is None:
            return
        _rk, v, qty_sum, nrows, has_auction, skey, first_lineno = run
        if qty_sum % 2:
            raise ValueError(f"{where}:{first_lineno}: side run of {nrows} rows has odd quantity sum {qty_sum} "
                             "(expected buy-side + sell-side rows of the same fills)")
        side_runs += 1
        if v > U16_MAX:
            over_runs += 1
            over_rows += nrows
            over_series["|".join(skey)] += 1
            over_max = max(over_max, v)
            return
        if has_auction:
            auction_runs += 1
        if prev_value is not None and v == prev_value:
            repeats += 1
        prev_value = v
        values.append(v)

    for lineno, bline in enumerate(lines[1:], start=2):
        line = bline.decode("ascii").rstrip("\r")
        if not line.strip():
            continue
        if lineno == 2 and SEPARATOR_RE.match(line):
            continue
        cells = line.split(",")
        if len(cells) != 9:
            raise ValueError(f"{where}:{lineno}: {len(cells)} fields")
        cells = [c.strip() for c in cells]
        if cells[1] != PRODUCT:
            other_products += 1
            continue
        date, _prod, strike, expiry, cp, time, price, qty, flag = cells
        if "/" in expiry:
            spread_rows += 1
            continue
        if not EXPIRY_RE.match(expiry):
            raise ValueError(f"{where}:{lineno}: unexpected expiry {expiry!r}")
        if cp not in ("C", "P"):
            raise ValueError(f"{where}:{lineno}: call/put {cp!r}")
        if not STRIKE_RE.match(strike):
            raise ValueError(f"{where}:{lineno}: strike {strike!r}")
        if not qty.isdigit() or int(qty) <= 0:
            raise ValueError(f"{where}:{lineno}: quantity {qty!r}")
        if flag not in ("", "*"):
            raise ValueError(f"{where}:{lineno}: auction flag {flag!r}")
        session = sessions.check(date, time)
        if not PRICE_RE.match(price):
            raise ValueError(f"{where}:{lineno}: price text {price!r}")
        try:
            scaled = Decimal(price) * 10
        except InvalidOperation:
            raise ValueError(f"{where}:{lineno}: price {price!r}")
        if scaled != scaled.to_integral_value():
            raise ValueError(f"{where}:{lineno}: price {price!r} finer than 0.1 point")
        v = int(scaled)
        if v < 1:
            raise ValueError(f"{where}:{lineno}: non-positive price {price!r}")
        if v % tick_build(v):
            raise ValueError(f"{where}:{lineno}: price {price!r} off the TXO tick lattice")
        key = (expiry, strike, cp)
        stamp = (date, time)
        if key != prev_key:
            runs += 1
            if key in series_seen:
                reappear += 1
            series_seen.add(key)
            expiries[expiry] += 0
        elif stamp < prev_stamp:
            inversions += 1
        prev_key, prev_stamp = key, stamp
        expiries[expiry] += 1
        txo_rows += 1
        q = int(qty)
        qty_by_session[session] += q
        run_key = (expiry, strike, cp, date, time, v)
        if run is not None and run[0] == run_key:
            run[2] += q
            run[3] += 1
            run[4] = run[4] or flag == "*"
        else:
            flush()
            run = [run_key, v, q, 1, flag == "*", key, lineno]
    flush()
    if not values:
        raise ValueError(f"{where}: no TXO prints")
    for name, total in qty_by_session.items():
        if total % 2:
            raise ValueError(f"{where}: odd {name} quantity total {total}")
    meta = {
        "txo_rows": txo_rows,
        "side_runs_total": side_runs,
        "emitted_values": len(values),
        "overrange_runs_dropped": over_runs,
        "overrange_rows_dropped": over_rows,
        "overrange_runs_per_series": dict(sorted(over_series.items())),
        "overrange_max_decipoints": over_max,
        "contracts_regular": qty_by_session["regular"] // 2,
        "contracts_after_hours": qty_by_session["after_hours"] // 2,
        "spread_rows_dropped": spread_rows,
        "other_product_rows": other_products,
        "series_count": len(series_seen),
        "series_runs": runs,
        "series_reappearances": reappear,
        "within_series_time_inversions": inversions,
        "expiry_prints": dict(sorted(expiries.items())),
        "opening_auction_values": auction_runs,
        "emitted_repeat_steps": repeats,
        "session_counts": dict(sessions.counts),
        "after_hours_start_date": sessions.d0.strftime("%Y%m%d") if sessions.d0 else "",
        "last_regular_session_time": sessions.max_day_time,
    }
    return values, meta


# -------------------------------------------------------------------- verify path

def deci_verify(text):
    """Exact decimal text -> integer tenths, without Decimal; None if finer than 0.1."""
    whole, _, frac = text.partition(".")
    if (whole and not whole.isdigit()) or (frac and not frac.isdigit()) or not (whole or frac):
        raise ValueError(f"price text {text!r}")
    frac = frac.rstrip("0")
    if len(frac) > 1:
        return None
    return int(whole or "0") * 10 + int(frac or "0")


def on_lattice_verify(v):
    points = v / 10
    if points >= 1000:
        step = 10
    elif points >= 500:
        step = 5
    elif points >= 50:
        step = 1
    elif points >= 10:
        step = 0.5
    else:
        step = 0.1
    return v % round(step * 10) == 0


def extract_verify(zip_path, trading_date):
    """Independent path: csv.reader over a cp950 TextIOWrapper, separate filtering code."""
    with zipfile.ZipFile(zip_path) as archive:
        (info,) = archive.infolist()
        raw = archive.read(info)
    reader = csv.reader(io.TextIOWrapper(io.BytesIO(raw), encoding="cp950", newline=""))
    check_header(next(reader), zip_path.name)
    sessions = SessionChecker(trading_date, zip_path.name)
    counts = {"spread_rows_dropped": 0, "txo_rows": 0}

    out = []
    stats = collections.Counter()
    contracts = collections.Counter()
    for (exp, strike, cp, date, time, v), grp in itertools.groupby(txo_records(reader, sessions, zip_path.name, counts), key=lambda r: r[:6]):
        grp = list(grp)
        total = sum(g[6] for g in grp)
        if total & 1:
            raise ValueError(f"{zip_path.name}: odd quantity sum {total} over {len(grp)} rows {exp} {strike} {cp} {date} {time}")
        contracts["contracts_regular" if 84500 <= int(time) <= 134500 else "contracts_after_hours"] += total
        stats["side_runs_total"] += 1
        if v >= 65536:
            stats["overrange_runs_dropped"] += 1
            stats["overrange_rows_dropped"] += len(grp)
        else:
            out.append(v)
    result = {k: stats[k] for k in ("side_runs_total", "overrange_runs_dropped", "overrange_rows_dropped")}
    result.update(counts)
    for k in ("contracts_regular", "contracts_after_hours"):
        result[k] = contracts[k] // 2
    return out, result


def txo_records(reader, sessions, name, counts):
    """Yield (expiry, strike, cp, date, time, value, qty) of validated TXO rows (verify path)."""
    for rec in reader:
        if not rec or not "".join(rec).strip():
            continue
        if len(rec) == 1 and set(rec[0]) <= {"-", " "}:
            continue
        if len(rec) != 9:
            raise ValueError(f"{name}: bad record {rec}")
        rec = [x.replace(" ", "") for x in rec]
        if rec[1] != PRODUCT:
            continue
        if rec[3].count("/"):
            counts["spread_rows_dropped"] += 1
            continue
        exp = rec[3]
        if not (len(exp) in (6, 8) and exp[:6].isdigit() and (len(exp) == 6 or (exp[6] in "WF" and exp[7].isdigit()))):
            raise ValueError(f"{name}: expiry {exp!r}")
        if rec[4] not in {"C", "P"} or rec[8] not in {"", "*"} or not rec[7].isdigit() or rec[7].strip("0") == "":
            raise ValueError(f"{name}: bad fields {rec}")
        sessions.check(rec[0], rec[5])
        v = deci_verify(rec[6])
        if v is None or v <= 0 or not on_lattice_verify(v):
            raise ValueError(f"{name}: price {rec[6]!r} invalid or off-lattice")
        counts["txo_rows"] += 1
        yield (exp, rec[2], rec[4], rec[0], rec[5], v, int(rec[7]))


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
        die(f"listing yields only {len(dates)} OptionsDailydownloadCSV zips")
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
    for zip_path in sorted(dl.glob("OptionsDaily_*.zip")):
        m = NAME_RE.match(zip_path.name)
        if not m:
            continue
        trading_date = "".join(m.groups())
        with open(zip_path, "rb") as f:
            if f.read(4) != b"PK\x03\x04":
                remove(zip_path)
                die(f"{zip_path.name}: not a zip payload (removed)")
        try:
            raw, info = read_member(zip_path, trading_date)
            values, meta = extract_build(raw, trading_date, zip_path.name)
        except (ValueError, UnicodeDecodeError, zipfile.BadZipFile) as exc:
            remove(zip_path)
            die(f"invalid payload removed: {exc}")
        if meta["session_counts"].get("regular", 0) == 0 or meta["last_regular_session_time"] < 132500:
            # an in-progress (after-hours-only or partial) file slipped through the Last-Modified rule
            print(f"incomplete day file {zip_path.name} last_regular={meta['last_regular_session_time']}; removed and skipped")
            remove(zip_path)
            continue
        hdr = zip_path.with_suffix(".headers")
        last_modified = hdr.read_text(encoding="utf-8").strip() if hdr.exists() else ""
        out_rows.append([trading_date, zip_path.name, str(zip_path.stat().st_size), sha256_file(zip_path),
                         last_modified, info.filename, str(info.file_size), f"{info.CRC:08x}"])
        print(f"ok {zip_path.name} txo_rows={meta['txo_rows']} kept={len(values)} over={meta['overrange_rows_dropped']} "
              f"spread={meta['spread_rows_dropped']} range={min(values)}..{max(values)} series={meta['series_count']}")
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
        try:
            raw, _info = read_member(zip_path, src["trading_date"])
            values, meta = extract_build(raw, src["trading_date"], zip_path.name)
        except (ValueError, UnicodeDecodeError) as exc:
            die(str(exc))
        if len(values) < MIN_VALUES:
            die(f"{zip_path.name}: only {len(values)} values")
        if sys.byteorder != "little":
            values.byteswap()
        name = f"TXO_{src['trading_date']}.u16"
        out = p["samples"] / name
        data = values.tobytes()
        if sys.byteorder != "little":
            values.byteswap()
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
            "unit": "0.1 TAIEX index point (deci-point)",
            "trading_date": src["trading_date"],
            "source_file": src["filename"],
            "source_sha256": src["sha256"],
            "min": min(values),
            "max": max(values),
            "txo_rows": meta["txo_rows"],
            "side_runs_total": meta["side_runs_total"],
            "overrange_runs_dropped": meta["overrange_runs_dropped"],
            "overrange_rows_dropped": meta["overrange_rows_dropped"],
            "spread_rows_dropped": meta["spread_rows_dropped"],
            "contracts_regular": meta["contracts_regular"],
            "contracts_after_hours": meta["contracts_after_hours"],
            "series_count": meta["series_count"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(row)
        stats.append({"trading_date": src["trading_date"], **meta})
        print(f"{name}: rows={meta['txo_rows']} values={len(values)} ({len(values) / meta['txo_rows']:.3f}) "
              f"{row['min']}..{row['max']} series={meta['series_count']} "
              f"over_runs={meta['overrange_runs_dropped']} over_rows={meta['overrange_rows_dropped']} "
              f"spread={meta['spread_rows_dropped']} contracts={meta['contracts_regular']}+{meta['contracts_after_hours']} "
              f"reappear={meta['series_reappearances']} inversions={meta['within_series_time_inversions']} "
              f"sessions={meta['session_counts']}")
    with open(p["index"], "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    (p["filtered"] / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True), encoding="utf-8")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    tot = {k: sum(r[k] for r in index_rows) for k in ("txo_rows", "side_runs_total", "overrange_runs_dropped",
                                                        "overrange_rows_dropped", "spread_rows_dropped")}
    print(f"samples={len(index_rows)} values={total_values} bytes={total_bytes} " +
          " ".join(f"{k}={v}" for k, v in tot.items()))


def cmd_verify(args):
    p = paths(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    sources = {s["trading_date"]: s for s in read_sources(p["downloads"] / "sources.tsv")}
    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources) or {r["trading_date"] for r in rows} != set(sources):
        die(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    listed = {r["sample_path"] for r in rows}
    on_disk = {str(x.relative_to(Path(args.data_root))) for x in p["samples"].glob("*")}
    if listed != on_disk:
        die(f"sample files and index disagree: {sorted(listed ^ on_disk)[:5]}")
    hashes, sizes = set(), []
    total_bytes = total_values = total_over = 0
    for r in rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(key) != want:
                die(f"{r['sample_path']}: {key}={r.get(key)!r}")
        src = sources[r["trading_date"]]
        zip_path = p["downloads"] / src["filename"]
        if sha256_file(zip_path) != src["sha256"] or r["source_sha256"] != src["sha256"]:
            die(f"{zip_path.name}: checksum mismatch")
        try:
            expected, vstats = extract_verify(zip_path, r["trading_date"])
        except ValueError as exc:
            die(str(exc))
        for key, val in vstats.items():
            if r.get(key) != val:
                die(f"{zip_path.name}: {key} differs (verify {val}, index {r.get(key)})")
        if vstats["side_runs_total"] - vstats["overrange_runs_dropped"] != len(expected):
            die(f"{zip_path.name}: run accounting inconsistent")
        dropped = vstats["overrange_rows_dropped"]
        data = (Path(args.data_root) / r["sample_path"]).read_bytes()
        got = array.array("H")
        got.frombytes(data)
        if sys.byteorder != "little":
            got.byteswap()
        if got.tolist() != expected:
            die(f"{r['sample_path']}: values differ from independent re-derivation")
        n = len(got)
        if n != r["value_count"] or len(data) != r["sample_size_bytes"] or len(data) != 2 * n:
            die(f"{r['sample_path']}: size fields wrong")
        if min(got) != r["min"] or max(got) != r["max"] or min(got) < 1:
            die(f"{r['sample_path']}: min/max mismatch")
        digest = hashlib.sha256(data).hexdigest()
        if digest != r["sha256"]:
            die(f"{r['sample_path']}: sha256 mismatch")
        if n < MIN_VALUES:
            die(f"{r['sample_path']}: {n} values < {MIN_VALUES}")
        distinct = len(set(got))
        mode_share = collections.Counter(got).most_common(1)[0][1] / n
        zero_steps = sum(1 for a, b in zip(got, got[1:]) if a == b) / (n - 1)
        if distinct < 100 or mode_share > 0.2 or zero_steps > 0.5:
            die(f"{r['sample_path']}: degenerate (distinct={distinct}, mode={mode_share:.3f}, zero_steps={zero_steps:.3f})")
        if digest in hashes:
            die(f"{r['sample_path']}: duplicate sample")
        hashes.add(digest)
        sizes.append(n)
        total_bytes += len(data)
        total_values += n
        total_over += dropped
        print(f"ok {r['sample_path']} n={n} distinct={distinct} zero_steps={zero_steps:.3f} "
              f"mode={mode_share:.4f} rows={vstats['txo_rows']} runs={vstats['side_runs_total']} "
              f"over_runs={vstats['overrange_runs_dropped']} over_rows={dropped} spread_dropped={vstats['spread_rows_dropped']} "
              f"contracts={vstats['contracts_regular']}+{vstats['contracts_after_hours']}")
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
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
          f"overrange_rows_dropped={total_over}")


# ------------------------------------------------------------------ selftest

def synthetic_zip(path, trading_date, body_rows):
    header = " " + ",".join(f"{h}   " for h in HEADER)
    sep = "---------- ---- ------- ---- ---------- "
    text = header + "\r\n" + sep + "\r\n" + "".join(r + "\r\n" for r in body_rows)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(member_name(trading_date), text.encode("cp950"))


def row(date, prod, strike, expiry, cp, time, price, qty="1", flag=""):
    return (f"{date}   ,    {prod} ,    {strike}                    ,    {expiry}  ,    {cp}     ,"
            f"    {time}  ,    {price}    ,    {qty},     {flag}")


def cmd_selftest(_args):
    import tempfile
    td = "20261221"
    T = "TXO"
    rows = [
        row("20261221", "CAO", "215", "202612W4", "C", "114916", "2.75"),
        # over-range run mixing '*' and '' at the same second and price -> one run, dropped (2 rows)
        row("20261218", T, "28800", "202703", "C", "150000", "10320", "1", "*"),
        row("20261218", T, "28800", "202703", "C", "150000", "10320", "1", ""),
        row("20261218", T, "28800", "202703", "C", "235959", "10320"),
        row("20261218", T, "28800", "202703", "C", "235959", "10320"),
        row("20261219", T, "28800", "202703", "C", "045959", "10390"),
        row("20261219", T, "28800", "202703", "C", "045959", "10390"),
        # 6550 pt = 65500 deci-points, the largest on-lattice u16 value; identical B/S pair -> one value
        row("20261221", T, "28800", "202703", "C", "084500", "6550"),
        row("20261221", T, "28800", "202703", "C", "084500", "6550"),
        # [2 | 1,1] split of one fill -> one value
        row("20261218", T, "38000", "202612F4", "P", "160000", ".3", "2"),
        row("20261218", T, "38000", "202612F4", "P", "160000", ".3", "1"),
        row("20261218", T, "38000", "202612F4", "P", "160000", ".3", "1"),
        # same price one second later -> a second value
        row("20261218", T, "38000", "202612F4", "P", "160001", ".3"),
        row("20261218", T, "38000", "202612F4", "P", "160001", ".3"),
        row("20261221", T, "38000", "202612F4", "P", "090000", "12.5"),
        row("20261221", T, "38000", "202612F4", "P", "090000", "12.5"),
        row("20261221", T, "38000", "202612F4", "P", "090001", "49.5", "3"),
        row("20261221", T, "38000", "202612F4", "P", "090001", "49.5", "3"),
        row("20261221", T, "38000", "202612F4", "P", "090002", "50"),
        row("20261221", T, "38000", "202612F4", "P", "090002", "50"),
        row("20261221", T, "38000", "202612F4", "P", "090003", "505"),
        row("20261221", T, "38000", "202612F4", "P", "090003", "505"),
        row("20261221", T, "38000", "202612F4", "P", "090004", "1010"),
        row("20261221", T, "38000", "202612F4", "P", "090004", "1010"),
        row("20261221", T, "38000", "202612/202701", "P", "090005", "12"),
        # '20920' and '20920.0' are the same value -> one over-range run (2 rows)
        row("20261221", T, "59800", "202701W1", "P", "134500", "20920"),
        row("20261221", T, "59800", "202701W1", "P", "134500", "20920.0"),
    ]
    want = [65500, 3, 3, 125, 495, 500, 5050, 10100]
    want_stats = {"txo_rows": 25, "side_runs_total": 12, "overrange_runs_dropped": 4, "overrange_rows_dropped": 8,
                  "spread_rows_dropped": 1, "contracts_regular": 9, "contracts_after_hours": 6}
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "OptionsDaily_2026_12_21.zip"
        synthetic_zip(z, td, rows)
        raw, _ = read_member(z, td)
        values, meta = extract_build(raw, td, z.name)
        assert values.tolist() == want, values.tolist()
        assert {k: meta[k] for k in want_stats} == want_stats, meta
        assert meta["emitted_values"] == len(want) and meta["emitted_repeat_steps"] == 1, meta
        assert meta["series_count"] == 3 and meta["series_reappearances"] == 0, meta
        assert meta["session_counts"] == {"after_hours_evening": 9, "after_hours_post_midnight": 2, "regular": 14}, meta
        assert meta["last_regular_session_time"] == 134500 and meta["opening_auction_values"] == 0, meta
        got, vstats = extract_verify(z, td)
        assert got == want and vstats == want_stats, (got, vstats)
        # native order kept: an out-of-order pair stays as is (counted at row level, not sorted)
        z2 = Path(tmp) / "b" / z.name
        z2.parent.mkdir()
        synthetic_zip(z2, td, rows[16:18] + rows[14:16] + rows[18:20])
        raw, _ = read_member(z2, td)
        values, meta = extract_build(raw, td, z2.name)
        assert values.tolist() == [495, 125, 500] and meta["within_series_time_inversions"] == 1, meta
        assert extract_verify(z2, td)[0] == [495, 125, 500]
        # positive control for the fatal cases below: a valid even-quantity row is accepted
        ok = row("20261221", T, "38000", "202612F4", "P", "090000", "5", "2")
        synthetic_zip(z2, td, rows[:3] + [ok])
        raw, _ = read_member(z2, td)
        assert extract_build(raw, td, z2.name)[0].tolist() == [50]
        assert extract_verify(z2, td)[0] == [50]
        # fatal cases: off-lattice, finer than 0.1, zero, outside sessions, bad date label, bad expiry, bad C/P,
        # zero quantity, odd-quantity side runs (single row, [2 | 1])
        bads = [[row("20261221", T, "38000", "202612F4", "P", "090000", p, "2")]
                for p in ("12.3", "50.5", "502", "1005", "0.25", "0")]
        bads += [[row("20261221", T, "38000", "202612F4", "P", "140000", "5", "2")],
                 [row("20261220", T, "38000", "202612F4", "P", "090000", "5", "2")],
                 [row("20261221", T, "38000", "202612X4", "P", "090000", "5", "2")],
                 [row("20261221", T, "38000", "202612F4", "X", "090000", "5", "2")],
                 [row("20261221", T, "38000", "202612F4", "P", "090000", "5", "0")],
                 [row("20261221", T, "38000", "202612F4", "P", "090000", "5", "1")],
                 [row("20261221", T, "38000", "202612F4", "P", "090000", "5", "2"),
                  row("20261221", T, "38000", "202612F4", "P", "090000", "5", "1")]]
        for bad in bads:
            z3 = Path(tmp) / "c" / z.name
            z3.parent.mkdir(exist_ok=True)
            synthetic_zip(z3, td, rows[:3] + bad)
            raw, _ = read_member(z3, td)
            for fn in (lambda: extract_build(raw, td, z3.name), lambda: extract_verify(z3, td)):
                try:
                    fn()
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"accepted bad rows {bad}")
    # lattice functions agree on the whole u16 range
    for v in range(1, U16_MAX + 1):
        assert (v % tick_build(v) == 0) == on_lattice_verify(v), v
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
