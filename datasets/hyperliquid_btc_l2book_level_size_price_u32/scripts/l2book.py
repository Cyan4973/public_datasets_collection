#!/usr/bin/env python3
"""Hyperliquid BTC l2Book hourly files -> uint32 level-size (1e-5 BTC lots) and level-price (USD).

Subcommands
  check  <resources.tsv> <downloads_dir> <sample_id>   validate one downloaded file (download.sh)
  build  --resources ... --downloads ... --data-root ... --index ... --stats ... --manifest ...
  verify (same arguments as build)

Source record: one LZ4-frame JSON Lines file per UTC hour,
  v1.1/hyperliquid/mainnet/market_data/YYYYMMDD/H/l2Book/BTC.lz4
each line = one book snapshot:
  {"time": "<node wall clock>", "ver_num": 1,
   "raw": {"channel": "l2Book",
           "data": {"coin": "BTC", "time": <ms>,
                    "levels": [[20 bids best->worst], [20 asks best->worst]]}}}
  level = {"px": "<integer>.0", "sz": "<decimal, <= 5 fractional digits>", "n": <orders>}

Output layout per sample (both series identical): for every snapshot in file order,
the 20 bid levels best->worst followed by the 20 ask levels best->worst (native order).
"""
import argparse
import array
import decimal
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tomllib
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lz4frame  # noqa: E402

DATASET_ID = "hyperliquid_btc_l2book_level_size_price_u32"
SERIES = ("level_size_lots", "level_price_usd")
LEVELS_PER_SIDE = 20
LOTS_PER_BTC = 100000  # BTC szDecimals = 5
U32_MAX = 0xFFFFFFFF
# The snapshot floor only rejects mostly-empty hours: feed outages leave the ~540 ms cadence
# intact but drop snapshots (20251110 h07: 14 gaps of 8-135 s, 3,981 snapshots). Cadence
# regime changes are caught by the median-spacing bounds below.
MIN_SNAPSHOTS, MAX_SNAPSHOTS = 2500, 7600
MIN_MEDIAN_DT_MS, MAX_MEDIAN_DT_MS = 450, 700
HOUR_SLACK_MS = 120000
# Feed reconnects can replay one snapshot whose exchange time is slightly behind the previous
# one (seen once in 20251106 h00: -109 ms right after an 18.8 s gap). Tolerate such small
# inversions (native file order is kept; gappy hours have many reconnects); any inversion
# above 1 s, or more than 20 per file, is fatal.
MAX_TIME_INVERSIONS, MAX_INVERSION_MS = 20, 1000

PX_RE = re.compile(r"\A([1-9][0-9]*)\.0\Z")
SZ_RE = re.compile(r"\A([0-9]+)(?:\.([0-9]{1,5}))?\Z")


class Bad(ValueError):
    pass


def read_resources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != 8:
                raise SystemExit(f"bad resources.tsv row: {line!r}")
            sid, date, hour, key, size, etag, sha, lm = f
            rows.append(dict(sample_id=sid, date=date, hour=int(hour), key=key, size=int(size),
                             etag=etag, sha256=sha, last_modified=lm))
    ids = [r["sample_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate sample_id in resources.tsv")
    return rows


def hour_start_ms(date, hour):
    d = datetime.strptime(date, "%Y%m%d").replace(tzinfo=timezone.utc)
    return int(d.timestamp()) * 1000 + hour * 3600000


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def local_file(downloads, row):
    return os.path.join(downloads, row["sample_id"] + ".BTC.lz4")


# ---------------------------------------------------------------------------
# primary parse path (build / download check): exact string arithmetic
# ---------------------------------------------------------------------------
def parse_sz(s):
    m = SZ_RE.match(s) if isinstance(s, str) else None
    if not m:
        raise Bad(f"sz {s!r} is not a decimal with at most 5 fractional digits")
    lots = int(m.group(1)) * LOTS_PER_BTC + int((m.group(2) or "").ljust(5, "0"))
    if lots <= 0 or lots > U32_MAX:
        raise Bad(f"sz {s!r} -> {lots} lots outside (0, 2^32)")
    return lots


def parse_px(s):
    m = PX_RE.match(s) if isinstance(s, str) else None
    if not m:
        raise Bad(f"px {s!r} is not an integer price ending in '.0'")
    v = int(m.group(1))
    if v > U32_MAX:
        raise Bad(f"px {s!r} exceeds uint32")
    return v


def parse_file(raw, date, hour):
    """Return (sizes array('I'), prices array('I'), stats dict); raise Bad on any violation."""
    text = raw.decode("utf-8")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    sizes = array.array("I")
    prices = array.array("I")
    times = []
    hs = hour_start_ms(date, hour)
    lo, hi = hs - HOUR_SLACK_MS, hs + 3600000 + HOUR_SLACK_MS
    max_n = 0
    coarse = 0
    dup = 0
    inversions = 0
    prev_key = None
    for ln, line in enumerate(lines, 1):
        try:
            obj = json.loads(line)
            r = obj["raw"]
            d = r["data"]
        except (ValueError, KeyError, TypeError) as e:
            raise Bad(f"line {ln}: malformed snapshot ({e})")
        if r.get("channel") != "l2Book":
            raise Bad(f"line {ln}: channel {r.get('channel')!r} != 'l2Book'")
        if d.get("coin") != "BTC":
            raise Bad(f"line {ln}: coin {d.get('coin')!r} != 'BTC'")
        t = d.get("time")
        if not isinstance(t, int) or not (lo <= t <= hi):
            raise Bad(f"line {ln}: data.time {t!r} outside hour {date}/{hour}")
        if times and t < times[-1]:
            inversions += 1
            if times[-1] - t > MAX_INVERSION_MS or inversions > MAX_TIME_INVERSIONS:
                raise Bad(f"line {ln}: data.time decreases by {times[-1] - t} ms "
                          f"(inversion #{inversions}; limit {MAX_TIME_INVERSIONS} x <= {MAX_INVERSION_MS} ms)")
        times.append(t)
        lv = d.get("levels")
        if not (isinstance(lv, list) and len(lv) == 2 and len(lv[0]) == LEVELS_PER_SIDE
                and len(lv[1]) == LEVELS_PER_SIDE):
            raise Bad(f"line {ln}: levels are not exactly 20 bids + 20 asks")
        px = []
        for side in lv:
            for lev in side:
                n = lev.get("n")
                if not isinstance(n, int) or isinstance(n, bool) or n < 1:
                    raise Bad(f"line {ln}: bad order count n={n!r}")
                if n > max_n:
                    max_n = n
                px.append(parse_px(lev.get("px")))
                sizes.append(parse_sz(lev.get("sz")))
        b, a = px[:LEVELS_PER_SIDE], px[LEVELS_PER_SIDE:]
        for i in range(LEVELS_PER_SIDE - 1):
            if b[i] <= b[i + 1]:
                raise Bad(f"line {ln}: bid prices not strictly descending")
            if a[i] >= a[i + 1]:
                raise Bad(f"line {ln}: ask prices not strictly ascending")
        if b[0] >= a[0]:
            raise Bad(f"line {ln}: crossed or locked book (best bid {b[0]} >= best ask {a[0]})")
        if all(p % 10 == 0 for p in px):
            coarse += 1
        prices.extend(px)
        key = (tuple(px), tuple(sizes[-2 * LEVELS_PER_SIDE:]))
        if key == prev_key:
            dup += 1
        prev_key = key
    ns = len(times)
    if not (MIN_SNAPSHOTS <= ns <= MAX_SNAPSHOTS):
        raise Bad(f"{ns} snapshots outside [{MIN_SNAPSHOTS}, {MAX_SNAPSHOTS}] (cadence regime change?)")
    dts = [times[i + 1] - times[i] for i in range(ns - 1)]
    med = statistics.median(dts)
    if not (MIN_MEDIAN_DT_MS <= med <= MAX_MEDIAN_DT_MS):
        raise Bad(f"median snapshot spacing {med} ms outside [{MIN_MEDIAN_DT_MS}, {MAX_MEDIAN_DT_MS}]")
    if coarse:
        raise Bad(f"{coarse} snapshots with every price a multiple of $10 (coarsened ladder)")
    stats = dict(
        snapshots=ns, levels=len(sizes), median_dt_ms=med, max_gap_ms=max(dts), time_inversions=inversions,
        first_time_ms=times[0], last_time_ms=times[-1], identical_consecutive_snapshots=dup,
        max_order_count_n=max_n, price_min=min(prices), price_max=max(prices),
        size_lots_min=min(sizes), size_lots_max=max(sizes),
        size_lots_median=sorted(sizes)[len(sizes) // 2],
        size_frac_above_u16=round(sum(1 for s in sizes if s > 65535) / len(sizes), 4),
    )
    return sizes, prices, stats


def load_checked(downloads, row):
    path = local_file(downloads, row)
    if not os.path.isfile(path):
        raise SystemExit(f"missing download {path}; run download.sh")
    if os.path.getsize(path) != row["size"]:
        raise SystemExit(f"{path}: size differs from pinned {row['size']}")
    if sha256_file(path) != row["sha256"]:
        raise SystemExit(f"{path}: sha256 differs from pinned {row['sha256']}")
    with open(path, "rb") as fh:
        return lz4frame.decompress(fh.read())


def cmd_check(args):
    rows = {r["sample_id"]: r for r in read_resources(args.resources)}
    row = rows[args.sample_id]
    raw = load_checked(args.downloads, row)
    try:
        _, _, st = parse_file(raw, row["date"], row["hour"])
    except Bad as e:
        raise SystemExit(f"check {row['sample_id']}: INVALID: {e}")
    print(f"check {row['sample_id']}: ok snapshots={st['snapshots']} median_dt_ms={st['median_dt_ms']} "
          f"px={st['price_min']}..{st['price_max']} lots_max={st['size_lots_max']}")


def to_le_bytes(arr):
    if sys.byteorder != "little":
        arr = array.array("I", arr)
        arr.byteswap()
    return arr.tobytes()


def manifest_series(manifest_path):
    with open(manifest_path, "rb") as fh:
        m = tomllib.load(fh)
    return m, {s["id"]: s for s in m.get("series", [])}


def cmd_build(args):
    if array.array("I").itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    rows = read_resources(args.resources)
    samples_root = os.path.join(args.data_root, "samples", DATASET_ID)
    for s in SERIES:
        shutil.rmtree(os.path.join(samples_root, s), ignore_errors=True)
        os.makedirs(os.path.join(samples_root, s))
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows = []
    per_file = {}
    totals = {s: [0, 0] for s in SERIES}
    for k, row in enumerate(rows, 1):
        raw = load_checked(args.downloads, row)
        try:
            sizes, prices, st = parse_file(raw, row["date"], row["hour"])
        except Bad as e:
            raise SystemExit(f"build {row['sample_id']}: INVALID: {e}")
        st["decompressed_bytes"] = len(raw)
        st["decompressed_sha256"] = hashlib.sha256(raw).hexdigest()
        per_file[row["sample_id"]] = st
        for sid, arr in (("level_size_lots", sizes), ("level_price_usd", prices)):
            data = to_le_bytes(arr)
            rel = f"samples/{DATASET_ID}/{sid}/{row['sample_id']}.bin"
            with open(os.path.join(args.data_root, rel), "wb") as fh:
                fh.write(data)
            index_rows.append(dict(
                dataset_id=DATASET_ID, series_id=sid, sample_path=rel, numeric_kind="uint",
                bit_width=32, endianness="little", element_size_bytes=4,
                sample_size_bytes=len(data), value_count=len(arr),
                sample_id=row["sample_id"], source_key=row["key"], source_sha256=row["sha256"],
                snapshot_count=st["snapshots"], levels_per_snapshot=2 * LEVELS_PER_SIDE,
                layout="per snapshot: 20 bids best->worst, then 20 asks best->worst",
                min=min(arr), max=max(arr), sha256=hashlib.sha256(data).hexdigest(),
            ))
            totals[sid][0] += 1
            totals[sid][1] += len(data)
        print(f"[{k}/{len(rows)}] {row['sample_id']} snapshots={st['snapshots']} "
              f"px={st['price_min']}..{st['price_max']} lots_max={st['size_lots_max']}", flush=True)
    with open(args.index, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    agg = dict(
        files=len(rows),
        snapshots=sum(s["snapshots"] for s in per_file.values()),
        identical_consecutive_snapshots=sum(s["identical_consecutive_snapshots"] for s in per_file.values()),
        price_min=min(s["price_min"] for s in per_file.values()),
        price_max=max(s["price_max"] for s in per_file.values()),
        size_lots_max=max(s["size_lots_max"] for s in per_file.values()),
        max_order_count_n=max(s["max_order_count_n"] for s in per_file.values()),
        series_totals={s: dict(sample_count=c, total_size_bytes=b) for s, (c, b) in totals.items()},
    )
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(dict(aggregate=agg, per_file=per_file), fh, indent=1, sort_keys=True)
    print("aggregate " + json.dumps(agg, sort_keys=True))
    _, ms = manifest_series(args.manifest)
    for s, (c, b) in totals.items():
        m = ms.get(s, {})
        if m.get("sample_count") != c or m.get("total_size_bytes") != b:
            print(f"WARNING: manifest {s} sample_count/total_size_bytes = "
                  f"{m.get('sample_count')}/{m.get('total_size_bytes')} but realized {c}/{b}")


# ---------------------------------------------------------------------------
# independent verify path: Decimal arithmetic, struct unpacking, optional lz4 CLI
# ---------------------------------------------------------------------------
D_LOT = decimal.Decimal(LOTS_PER_BTC)


def verify_values(raw):
    """Re-derive (sizes, prices, snapshots) with decimal.Decimal, independently of parse_file."""
    sizes, prices = [], []
    ns = 0
    for line in raw.decode("utf-8").splitlines():
        if not line:
            continue
        lv = json.loads(line, parse_float=decimal.Decimal)["raw"]["data"]["levels"]
        assert len(lv) == 2
        bids, asks = lv
        assert len(bids) == LEVELS_PER_SIDE and len(asks) == LEVELS_PER_SIDE
        for lev in list(bids) + list(asks):
            q = decimal.Decimal(lev["sz"]) * D_LOT
            p = decimal.Decimal(lev["px"])
            if q != q.to_integral_value() or p != p.to_integral_value() or not lev["px"].endswith(".0"):
                raise SystemExit(f"verify: non-lattice level {lev}")
            if decimal.Decimal(lev["sz"]).as_tuple().exponent < -5:
                raise SystemExit(f"verify: more than 5 size decimals {lev['sz']!r}")
            sizes.append(int(q))
            prices.append(int(p))
        ns += 1
    return sizes, prices, ns


def cmd_verify(args):
    import struct
    rows = read_resources(args.resources)
    manifest, ms = manifest_series(args.manifest)
    if manifest.get("dataset_id") != DATASET_ID:
        raise SystemExit("manifest dataset_id mismatch")
    with open(args.index, encoding="utf-8") as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    by_key = {(r["series_id"], r["sample_id"]): r for r in idx}
    if len(by_key) != len(idx) or len(idx) != len(SERIES) * len(rows):
        raise SystemExit(f"index has {len(idx)} rows, expected {len(SERIES) * len(rows)} unique")
    lz4_cli = shutil.which("lz4")
    totals = {s: [0, 0, []] for s in SERIES}
    for k, row in enumerate(rows, 1):
        raw = load_checked(args.downloads, row)
        if lz4_cli:
            ref = subprocess.run([lz4_cli, "-d", "-c", local_file(args.downloads, row)],
                                 check=True, capture_output=True).stdout
            if ref != raw:
                raise SystemExit(f"verify {row['sample_id']}: pure-python LZ4 output differs from lz4 CLI")
        sizes, prices, ns = verify_values(raw)
        nlev = 2 * LEVELS_PER_SIDE
        for j in range(ns):
            p = prices[j * nlev:(j + 1) * nlev]
            b, a = p[:LEVELS_PER_SIDE], p[LEVELS_PER_SIDE:]
            if b != sorted(set(b), reverse=True) or a != sorted(set(a)) or b[0] >= a[0]:
                raise SystemExit(f"verify {row['sample_id']}: snapshot {j} ladder layout broken")
        if min(sizes) <= 0:
            raise SystemExit(f"verify {row['sample_id']}: zero-size level")
        for sid, vals in (("level_size_lots", sizes), ("level_price_usd", prices)):
            r = by_key.get((sid, row["sample_id"]))
            if r is None:
                raise SystemExit(f"verify: index row missing for {sid}/{row['sample_id']}")
            path = os.path.join(args.data_root, r["sample_path"])
            with open(path, "rb") as fh:
                data = fh.read()
            got = list(struct.unpack(f"<{len(data) // 4}I", data))
            if got != vals:
                raise SystemExit(f"verify: {r['sample_path']} differs from independent re-derivation")
            expect = dict(dataset_id=DATASET_ID, numeric_kind="uint", bit_width=32, endianness="little",
                          element_size_bytes=4, sample_size_bytes=len(data), value_count=len(vals),
                          snapshot_count=ns, min=min(vals), max=max(vals),
                          sha256=hashlib.sha256(data).hexdigest(), source_sha256=row["sha256"],
                          sample_path=f"samples/{DATASET_ID}/{sid}/{row['sample_id']}.bin")
            for f, v in expect.items():
                if r.get(f) != v:
                    raise SystemExit(f"verify: index {sid}/{row['sample_id']} field {f}={r.get(f)!r} != {v!r}")
            distinct = len(set(vals))
            floor = 100 if sid == "level_size_lots" else 40
            if distinct < floor or min(vals) == max(vals):
                raise SystemExit(f"verify: {sid}/{row['sample_id']} degenerate ({distinct} distinct values)")
            top = max(collections_counter(vals).values()) / len(vals)
            if top >= 0.8:
                raise SystemExit(f"verify: {sid}/{row['sample_id']} one value fills {top:.0%}")
            totals[sid][0] += 1
            totals[sid][1] += len(data)
            totals[sid][2].append(len(vals))
        print(f"[{k}/{len(rows)}] {row['sample_id']} ok snapshots={ns}"
              f"{' lz4cli=match' if lz4_cli else ''}", flush=True)
    grand_vals = 0
    grand_bytes = 0
    for sid, (c, b, counts) in totals.items():
        m = ms.get(sid)
        if m is None:
            raise SystemExit(f"verify: manifest lacks series {sid}")
        if m.get("role") != "primary":
            raise SystemExit(f"verify: manifest series {sid} is not primary")
        if m.get("sample_count") != c or m.get("total_size_bytes") != b:
            raise SystemExit(f"verify: manifest {sid} sample_count/total_size_bytes "
                             f"{m.get('sample_count')}/{m.get('total_size_bytes')} != realized {c}/{b}")
        med = statistics.median(counts)
        if med < 1000:
            raise SystemExit(f"verify: {sid} median sample size {med} < 1000 values")
        grand_vals += sum(counts)
        grand_bytes += b
        print(f"series {sid}: samples={c} bytes={b} values={sum(counts)} median_values={med}")
    if grand_vals < 10000 and grand_bytes < 100000:
        raise SystemExit("verify: below primary floor")
    if grand_bytes > 1_000_000_000:
        raise SystemExit("verify: primary output exceeds 1,000,000,000 bytes")
    print(f"verify ok primary_values={grand_vals} primary_bytes={grand_bytes}")


def collections_counter(vals):
    import collections
    return collections.Counter(vals)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("resources")
    c.add_argument("downloads")
    c.add_argument("sample_id")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for a in ("--resources", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(a, required=True)
    args = ap.parse_args()
    {"check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
