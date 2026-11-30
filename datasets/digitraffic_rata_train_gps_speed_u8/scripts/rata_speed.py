#!/usr/bin/env python3
"""Digitraffic rail train-location dumps -> per-run uint8 GPS speed profiles.

Pure standard library. Subcommands:

  check-download  validate every pinned daily zip (size, S3 ETag recomputed
                  locally, single deflate JSON member, CRC, JSON prefix)
  build           stream-parse each daily JSON member, group fixes by train
                  run (trainNumber within one departureDate dump), apply the
                  run policy, and emit one raw uint8 speed file per kept run
  verify          independently re-derive every kept run with a separate
                  parse path (json.JSONDecoder.raw_decode on every record,
                  datetime.fromisoformat timestamps, dict-based dedupe) and
                  compare against the index and the sample files byte for byte

Run policy (identical in build and verify):
  * the dump for departure date D must only contain departureDate == D
    (this is the upstream partition; runs crossing UTC midnight are complete
    inside one dump) and must be grouped by trainNumber; otherwise fatal
  * fixes are sorted by timestamp; records with an identical timestamp and
    identical speed are collapsed to one; identical timestamps with different
    speeds exclude the run
  * a run is excluded when any fix has a speed that is null, missing,
    non-integer, negative or greater than 255 (no clamping, no filling)
  * a run is kept only with >= 1000 distinct-timestamp fixes
  * a run is excluded when the median positive interval between consecutive
    fixes is outside 4..6 s (anomalous cadence)
  * a run whose kept speeds are all equal is excluded (degenerate)
"""
from __future__ import annotations

import argparse
import codecs
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "digitraffic_rata_train_gps_speed_u8"
SERIES_ID = "rata_train_gps_speed_u8"
MIN_FIXES = 1000
CADENCE_MIN_MS = 4000
CADENCE_MAX_MS = 6000
PART_SIZE = 8 * 1024 * 1024  # S3 multipart part size used by the uploader
READ_CHUNK = 4 << 20
MAX_RECORD_CHARS = 1 << 16

REC = re.compile(
    r'\{"trainNumber": (\d+), "departureDate": "(\d{4}-\d\d-\d\d)", '
    r'"timestamp": "(\d{4}-\d\d-\d\d)T(\d\d):(\d\d):(\d\d)\.(\d{3})Z", '
    r'"location": \{"type": "Point", "coordinates": \[-?[0-9.eE+-]+, -?[0-9.eE+-]+\]\}, '
    r'"speed": (\d+|null), "accuracy": (-?\d+|null)\}'
)
WS = " \t\r\n"


class Fatal(Exception):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def load_sources(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    dates = [r["date"] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise Fatal("sources.tsv dates must be unique and sorted")
    return rows


def s3_etag(path: Path, expected: str) -> str:
    """Recompute an S3 ETag: plain MD5, or MD5-of-part-MD5s for multipart."""
    multipart = "-" in expected
    whole = hashlib.md5()
    parts = []
    with open(path, "rb") as f:
        while True:
            block = f.read(PART_SIZE)
            if not block:
                break
            whole.update(block)
            parts.append(hashlib.md5(block).digest())
    if multipart:
        return hashlib.md5(b"".join(parts)).hexdigest() + "-%d" % len(parts)
    return whole.hexdigest()


def member_name(date: str) -> str:
    return f"train-locations-{date}.json"


def open_member(zip_path: Path, date: str):
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    if len(infos) != 1 or infos[0].filename != member_name(date):
        raise Fatal(f"{zip_path.name}: expected single member {member_name(date)}, got {[i.filename for i in infos]}")
    if infos[0].compress_type != zipfile.ZIP_DEFLATED:
        raise Fatal(f"{zip_path.name}: member is not deflate-compressed")
    return zf, infos[0]


# --------------------------------------------------------------------------
# streaming record parser


def iter_records(stream, mode: str):
    """Yield (train_number, departure_date, t_ms, speed_or_None).

    mode == "fast": anchored regex per record with raw_decode fallback.
    mode == "json": json.JSONDecoder.raw_decode on every record.
    The array structure ('[', records separated by ',', ']') is enforced; any
    unparseable record or trailing garbage is fatal, so no record is skipped.
    """
    dec = codecs.getincrementaldecoder("utf-8")()
    jd = json.JSONDecoder()
    buf = ""
    pos = 0
    eof = False
    day_cache: dict[str, int] = {}

    def fill() -> None:
        nonlocal buf, pos, eof
        while not eof and len(buf) - pos < MAX_RECORD_CHARS:
            chunk = stream.read(READ_CHUNK)
            if chunk:
                buf = buf[pos:] + dec.decode(chunk)
            else:
                buf = buf[pos:] + dec.decode(b"", final=True)
                eof = True
            pos = 0

    def skip_ws() -> None:
        nonlocal pos
        while True:
            n = len(buf)
            while pos < n and buf[pos] in WS:
                pos += 1
            if pos < n or eof:
                return
            fill()

    def day_ms(date: str) -> int:
        v = day_cache.get(date)
        if v is None:
            v = dt.date.fromisoformat(date).toordinal() * 86400000
            day_cache[date] = v
        return v

    fill()
    skip_ws()
    if pos >= len(buf) or buf[pos] != "[":
        raise Fatal("JSON member does not start with '['")
    pos += 1
    fill()
    skip_ws()
    if pos < len(buf) and buf[pos] == "]":
        pos += 1
        expect_end = True
    else:
        expect_end = False
    while not expect_end:
        fill()
        skip_ws()
        m = REC.match(buf, pos) if mode == "fast" else None
        if m is not None:
            g = m.groups()
            t_ms = (
                day_ms(g[2])
                + int(g[3]) * 3600000
                + int(g[4]) * 60000
                + int(g[5]) * 1000
                + int(g[6])
            )
            speed = None if g[7] == "null" else int(g[7])
            yield int(g[0]), g[1], t_ms, speed
            pos = m.end()
        else:
            try:
                obj, end = jd.raw_decode(buf, pos)
            except json.JSONDecodeError as exc:
                raise Fatal(f"unparseable record near char {pos}: {buf[pos:pos + 160]!r}") from exc
            if not isinstance(obj, dict):
                raise Fatal(f"array element is not an object: {buf[pos:pos + 160]!r}")
            tn = obj.get("trainNumber")
            dd = obj.get("departureDate")
            ts = obj.get("timestamp")
            if type(tn) is not int or not isinstance(dd, str) or not isinstance(ts, str):
                raise Fatal(f"record lacks trainNumber/departureDate/timestamp: {buf[pos:pos + 160]!r}")
            stamp = dt.datetime.fromisoformat(ts)
            if stamp.tzinfo is None or stamp.utcoffset() != dt.timedelta(0):
                raise Fatal(f"timestamp is not UTC: {ts!r}")
            t_ms = (
                stamp.date().toordinal() * 86400000
                + stamp.hour * 3600000
                + stamp.minute * 60000
                + stamp.second * 1000
                + stamp.microsecond // 1000
            )
            sp = obj.get("speed")
            speed = sp if type(sp) is int else None
            yield tn, dd, t_ms, speed
            pos = end
        skip_ws()
        if pos >= len(buf):
            raise Fatal("JSON array truncated")
        c = buf[pos]
        pos += 1
        if c == "]":
            expect_end = True
        elif c != ",":
            raise Fatal(f"unexpected separator {c!r} near char {pos}")
    fill()
    skip_ws()
    if pos != len(buf) or not eof:
        raise Fatal("trailing data after JSON array")


def iter_runs(zip_path: Path, date: str, mode: str, counters: dict):
    """Group consecutive records by trainNumber; yield (train, fixes)."""
    zf, info = open_member(zip_path, date)
    seen: set[int] = set()
    cur = None
    fixes: list = []
    with zf, zf.open(info) as stream:
        for tn, dd, t_ms, speed in iter_records(stream, mode):
            counters["records"] += 1
            if dd != date:
                raise Fatal(f"{zip_path.name}: record with departureDate {dd} (partition invariant broken)")
            if tn != cur:
                if cur is not None:
                    yield cur, fixes
                if tn in seen:
                    raise Fatal(f"{zip_path.name}: trainNumber {tn} not contiguous (grouping invariant broken)")
                seen.add(tn)
                cur = tn
                fixes = []
            fixes.append((t_ms, speed))
        if cur is not None:
            yield cur, fixes


# --------------------------------------------------------------------------
# run policy: build implementation


def finalize_build(fixes: list):
    for _, s in fixes:
        if s is None or s < 0 or s > 255:
            return "invalid_speed", None
    fixes.sort()
    ts: list[int] = []
    sp: list[int] = []
    dups = 0
    for t, s in fixes:
        if ts and t == ts[-1]:
            if s != sp[-1]:
                return "conflicting_duplicate", None
            dups += 1
            continue
        ts.append(t)
        sp.append(s)
    if len(sp) < MIN_FIXES:
        return "short", None
    diffs = sorted(b - a for a, b in zip(ts, ts[1:]))
    median = diffs[(len(diffs) - 1) // 2]
    if not CADENCE_MIN_MS <= median <= CADENCE_MAX_MS:
        return "cadence", None
    if min(sp) == max(sp):
        return "constant", None
    return "kept", {"speeds": bytes(sp), "t_first": ts[0], "t_last": ts[-1], "dups": dups, "median_ms": median}


# --------------------------------------------------------------------------
# run policy: verify implementation (independent code path)


def finalize_verify(fixes: list):
    by_t: dict[int, int] = {}
    conflict = False
    bad = False
    for t, s in fixes:
        if not (isinstance(s, int) and 0 <= s <= 255):
            bad = True
            break
        prev = by_t.setdefault(t, s)
        if prev != s:
            conflict = True
    if bad:
        return "invalid_speed", None
    if conflict:
        return "conflicting_duplicate", None
    order = sorted(by_t)
    if len(order) < MIN_FIXES:
        return "short", None
    gaps = sorted(order[i + 1] - order[i] for i in range(len(order) - 1))
    mid = gaps[(len(gaps) - 1) // 2]
    if mid < CADENCE_MIN_MS or mid > CADENCE_MAX_MS:
        return "cadence", None
    payload = bytes(by_t[t] for t in order)
    if len(set(payload)) == 1:
        return "constant", None
    return "kept", payload


def ms_to_iso(t_ms: int) -> str:
    days, rem = divmod(t_ms, 86400000)
    d = dt.date.fromordinal(days)
    s, ms = divmod(rem, 1000)
    return f"{d.isoformat()}T{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}.{ms:03d}Z"


def rel_sample_path(date: str, train: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{date}/{date}_train{train:05d}.u8"


# --------------------------------------------------------------------------
# commands


def cmd_check_download(args) -> None:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    sources = load_sources(Path(args.sources))
    total = 0
    bad = []
    for row in sources:
        path = dl / row["filename"]
        try:
            if not path.is_file():
                raise Fatal(f"{row['filename']}: missing")
            size = path.stat().st_size
            if size != int(row["size_bytes"]):
                raise Fatal(f"{row['filename']}: size {size} != {row['size_bytes']}")
            etag = s3_etag(path, row["s3_etag"])
            if etag != row["s3_etag"]:
                raise Fatal(f"{row['filename']}: ETag {etag} != {row['s3_etag']}")
            try:
                zf, info = open_member(path, row["date"])
                with zf, zf.open(info) as f:
                    head = f.read(64)
                    if not head.startswith(b'[{"trainNumber": '):
                        raise Fatal(f"{row['filename']}: member does not look like a train-locations JSON array: {head!r}")
                    n = len(head)
                    while True:  # read to EOF so zipfile checks the CRC-32
                        block = f.read(READ_CHUNK)
                        if not block:
                            break
                        n += len(block)
            except (zipfile.BadZipFile, OSError, EOFError) as exc:
                raise Fatal(f"{row['filename']}: invalid zip: {exc}") from exc
            if n != info.file_size:
                raise Fatal(f"{row['filename']}: inflated {n} != {info.file_size}")
        except Fatal as exc:
            log(f"BAD {exc}")
            bad.append(row["filename"])
            if args.delete_bad and path.is_file():
                path.unlink()
                log(f"deleted {row['filename']} so a re-run fetches it again")
            continue
        total += size
        log(f"ok {row['date']} zip_bytes={size} etag={etag} json_bytes={n}")
    if bad:
        raise Fatal(f"{len(bad)} invalid download(s): {', '.join(bad)}")
    log(f"check-download ok files={len(sources)} bytes={total}")


def clean_outputs(root: Path) -> None:
    for sub in ("samples", "index", "filtered"):
        p = root / sub / DATASET_ID
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True)


def cmd_build(args) -> None:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    sources = load_sources(Path(args.sources))
    clean_outputs(root)
    rows = []
    per_day = []
    hist = [0] * 256
    reasons_total: dict[str, int] = {}
    cadence_hist: dict[int, int] = {}
    dups_total = 0
    cross_utc_midnight = 0
    for row in sources:
        date = row["date"]
        counters = {"records": 0}
        reasons: dict[str, int] = {}
        runs = 0
        kept_values = 0
        for train, fixes in iter_runs(dl / row["filename"], date, "fast", counters):
            runs += 1
            status, res = finalize_build(fixes)
            reasons[status] = reasons.get(status, 0) + 1
            if status != "kept":
                continue
            payload = res["speeds"]
            rel = rel_sample_path(date, train)
            out = root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            with open(out, "wb") as f:
                f.write(payload)
            for b in payload:
                hist[b] += 1
            dups_total += res["dups"]
            cadence_hist[res["median_ms"]] = cadence_hist.get(res["median_ms"], 0) + 1
            first, last = ms_to_iso(res["t_first"]), ms_to_iso(res["t_last"])
            if first[:10] != last[:10]:
                cross_utc_midnight += 1
            kept_values += len(payload)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(payload),
                    "value_count": len(payload),
                    "departure_date": date,
                    "train_number": train,
                    "first_timestamp": first,
                    "last_timestamp": last,
                    "duplicate_fixes_collapsed": res["dups"],
                    "median_interval_ms": res["median_ms"],
                    "min": min(payload),
                    "max": max(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "source_file": row["filename"],
                }
            )
        for k, v in reasons.items():
            reasons_total[k] = reasons_total.get(k, 0) + v
        per_day.append({"date": date, "records": counters["records"], "runs": runs, "kept_values": kept_values, **reasons})
        log(f"day {date} records={counters['records']} runs={runs} " + " ".join(f"{k}={v}" for k, v in sorted(reasons.items())) + f" kept_values={kept_values}")
    if not rows:
        raise Fatal("no runs kept")
    rows.sort(key=lambda r: (r["departure_date"], r["train_number"]))
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    with open(idx, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(hist)
    sizes = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "days": len(sources),
        "records": sum(d["records"] for d in per_day),
        "runs": sum(d["runs"] for d in per_day),
        "run_outcomes": reasons_total,
        "sample_count": len(rows),
        "total_values": total,
        "median_sample_values": sizes[(len(sizes) - 1) // 2],
        "min_sample_values": sizes[0],
        "max_sample_values": sizes[-1],
        "zero_speed_share": hist[0] / total,
        "distinct_speed_values": sum(1 for c in hist if c),
        "max_speed": max(i for i, c in enumerate(hist) if c),
        "duplicate_fixes_collapsed": dups_total,
        "kept_runs_spanning_utc_midnight": cross_utc_midnight,
        "kept_median_interval_ms_hist": {str(k): v for k, v in sorted(cadence_hist.items())},
        "speed_histogram": hist,
        "per_day": per_day,
    }
    with open(root / "filtered" / DATASET_ID / "build_stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    log(
        f"build ok samples={len(rows)} values={total} median={stats['median_sample_values']} "
        f"zero_share={stats['zero_speed_share']:.4f} distinct={stats['distinct_speed_values']} "
        f"max_speed={stats['max_speed']} outcomes={reasons_total}"
    )


def cmd_verify(args) -> None:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    sources = load_sources(Path(args.sources))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in open(idx_path, encoding="utf-8") if line.strip()]
    by_path = {}
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in rows:
        for k in required:
            if k not in r:
                raise Fatal(f"index row lacks {k}: {r}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
            DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            raise Fatal(f"index row has wrong type fields: {r['sample_path']}")
        if r["sample_size_bytes"] != r["value_count"]:
            raise Fatal(f"size/value mismatch: {r['sample_path']}")
        if r["sample_path"] in by_path:
            raise Fatal(f"duplicate index row: {r['sample_path']}")
        by_path[r["sample_path"]] = r

    # every sample file on disk must be indexed, and vice versa
    sample_root = root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(root)) for p in sample_root.rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        raise Fatal(f"index/disk mismatch: {len(on_disk - set(by_path))} unindexed, {len(set(by_path) - on_disk)} missing")

    # independent re-derivation from the downloaded dumps
    expected: dict[str, str] = {}
    hist = [0] * 256
    outcomes: dict[str, int] = {}
    for row in sources:
        date = row["date"]
        counters = {"records": 0}
        kept = 0
        for train, fixes in iter_runs(dl / row["filename"], date, "json", counters):
            status, payload = finalize_verify(fixes)
            outcomes[status] = outcomes.get(status, 0) + 1
            if status != "kept":
                continue
            kept += 1
            expected[rel_sample_path(date, train)] = hashlib.sha256(payload).hexdigest()
            for b in payload:
                hist[b] += 1
        log(f"verify day {date} records={counters['records']} kept={kept}")
    if set(expected) != set(by_path):
        raise Fatal(f"re-derived run set differs: {len(set(expected) - set(by_path))} missing from build, {len(set(by_path) - set(expected))} unexpected")

    total = 0
    sizes = []
    for rel, r in by_path.items():
        data = (root / rel).read_bytes()
        if len(data) != r["sample_size_bytes"]:
            raise Fatal(f"{rel}: file size {len(data)} != index {r['sample_size_bytes']}")
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected[rel] or digest != r.get("sha256"):
            raise Fatal(f"{rel}: content differs from independent re-derivation")
        if len(data) < MIN_FIXES:
            raise Fatal(f"{rel}: below {MIN_FIXES} fixes")
        if min(data) == max(data):
            raise Fatal(f"{rel}: constant sample")
        if r.get("min") != min(data) or r.get("max") != max(data):
            raise Fatal(f"{rel}: index min/max mismatch")
        total += len(data)
        sizes.append(len(data))
    sizes.sort()
    median = sizes[(len(sizes) - 1) // 2]
    distinct = sum(1 for c in hist if c)
    zero_share = hist[0] / sum(hist)
    if total < 10000 or median < 1000:
        raise Fatal(f"below floor: total={total} median={median}")
    if distinct < 100:
        raise Fatal(f"degenerate value alphabet: {distinct} distinct speeds")
    if zero_share > 0.5:
        raise Fatal(f"zero-speed share too high: {zero_share:.3f}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise Fatal("manifest series missing")
    if series[0]["sample_count"] != len(sizes) or series[0]["total_size_bytes"] != total:
        raise Fatal(
            f"manifest scope mismatch: manifest sample_count={series[0]['sample_count']} total_size_bytes={series[0]['total_size_bytes']} "
            f"realized sample_count={len(sizes)} total_size_bytes={total}"
        )
    log(f"verify ok samples={len(sizes)} values={total} median={median} distinct={distinct} zero_share={zero_share:.4f} outcomes={outcomes}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check-download", "build", "verify"])
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest")
    ap.add_argument("--delete-bad", action="store_true")
    args = ap.parse_args()
    try:
        {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[args.command](args)
    except Fatal as exc:
        print(f"FATAL: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
