#!/usr/bin/env python3
"""DWD Lindenberg Vaisala FD12P 1-minute MOR (Cloudnet raw PWyymmdd.DAT) -> uint16.

Subcommands:
  selftest                       synthetic parser tests (both decoders)
  check-listing --listing F      pinned rows must be present and unchanged
  check-all --downloads D        size + md5 + decode of every pinned file
  build / verify                 see build.sh / verify.sh

Two independent decoders implement the same rules:
  decode_tokens (build)  whitespace tokens, field located by the 'FD' tag
  decode_regex  (verify) one anchored regular expression per line

A line contributes a value only if ALL hold:
  * every byte is printable ASCII (0x20..0x7e; a trailing CR is stripped)
  * token 0 is the file's date as dd.mm.yyyy, token 1 a valid HH:MM or
    HH:MM:SS time, token 2 is exactly 'FD'
  * status token (after FD) is '100' or '102' (both carry valid MOR; '101'
    lines carry '/////' and anything else is a corrupted line)
  * the 1-minute MOR token (2nd after FD) is 1-5 decimal digits with value
    0..50000; the 10-minute mean token (3rd after FD) is 1-5 digits or a run
    of '/', and at least one further token follows (structure check only;
    the 10-minute mean is never emitted)
  * its minute of day (HH*60+MM, seconds ignored) is strictly greater than
    the minute of the last kept line (keeps the first of duplicated minutes
    and the time order)
Everything else is dropped (counted, never clipped or repaired).

A day becomes a sample only if it keeps >= 1000 values and its most frequent
value has a share < 0.80 (excludes days saturated at the 50,000 m cap) and
it has >= 50 distinct values.  Cross-day copy rule (applied to the days that
pass the per-day rules): the source holds re-dated copies of readings (May
2011: PW110508 == PW110509 in MOR content, PW110511 == PW110523, and
PW110508/09 also repeat long runs of PW110507 and PW110510).  Every day that
shares any run of 60 consecutive kept values holding >= 10 distinct values
with another day is excluded, all members of the group (which copy is the
original cannot be told from the files).
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import random
import re
import sys
from pathlib import Path

DATASET_ID = "cloudnet_lindenberg_fd12p_visibility_mor_u16"
SERIES_ID = "lindenberg_fd12p_mor_1min_u16"
SOURCES_SHA256 = "d533dc4fed2b0963b9cd03eb092dda5d8b7b983bb2411ba059de74da578ec15d"
N_SOURCES = 3904
INSTRUMENT_UUID = "fcb1c89a-b443-4692-a1c9-7e17c168629d"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.fcb1c89ab4434692"
SITE = "lindenberg"
CAP = 50000
STATUS_OK = (b"100", b"102")
MIN_VALUES = 1000
MAX_MODE_SHARE = 0.80
MIN_DISTINCT = 50
COPY_WINDOW = 60          # cross-day copy rule: run length in values
COPY_MIN_DISTINCT = 10    # ... counted only if the run has >= 10 distinct values

PRINTABLE = bytes(range(0x20, 0x7F))
DROP_KEYS = ("nonascii", "short", "date", "time", "tag", "status", "missing",
             "badvalue", "range", "mor10", "order")


def fail(msg: str) -> None:
    print("FATAL: " + msg, file=sys.stderr)
    raise SystemExit(1)


def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_pin and hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        fail(f"{path} sha256 does not match the pin {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != ["date", "uuid", "filename", "size", "md5"]:
        fail("bad sources.tsv header")
    rows = []
    for ln in lines[1:]:
        d, u, f, s, m = ln.split("\t")
        rows.append({"date": d, "uuid": u, "filename": f, "size": int(s), "md5": m})
    if check_pin and len(rows) != N_SOURCES:
        fail(f"sources.tsv has {len(rows)} rows, expected {N_SOURCES}")
    return rows


def dmy(date: str) -> bytes:
    y, m, d = date.split("-")
    return f"{d}.{m}.{y}".encode()


# ---------------------------------------------------------------- build decoder
def parse_time(tok: bytes) -> int | None:
    parts = tok.split(b":")
    if len(parts) not in (2, 3) or any(len(p) != 2 or not p.isdigit() for p in parts):
        return None
    hh, mm = int(parts[0]), int(parts[1])
    if hh > 23 or mm > 59 or (len(parts) == 3 and int(parts[2]) > 59):
        return None
    return hh * 60 + mm


def is_slashes(tok: bytes) -> bool:
    return len(tok) > 0 and tok.strip(b"/") == b""


def decode_tokens(raw: bytes, date: str):
    want = dmy(date)
    vals = array.array("H")
    drops = collections.Counter()
    status = collections.Counter()
    last = -1
    for line in raw.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip(b" "):
            continue
        if line.translate(None, PRINTABLE):
            drops["nonascii"] += 1
            continue
        tok = line.split()
        if b"FD" not in tok or len(tok) < 7:
            drops["short" if b"FD" in tok else "tag"] += 1
            continue
        i = tok.index(b"FD")
        if i != 2:
            drops["tag"] += 1
            continue
        if tok[0] != want:
            drops["date"] += 1
            continue
        minute = parse_time(tok[1])
        if minute is None:
            drops["time"] += 1
            continue
        if len(tok) < i + 5:
            drops["short"] += 1
            continue
        st, mor, mor10 = tok[i + 1], tok[i + 2], tok[i + 3]
        if mor10 == b"G":  # PW070101.DAT layout: fields separated by 'G' tokens
            if len(tok) < i + 6:
                drops["short"] += 1
                continue
            mor10 = tok[i + 4]
        status[st.decode("ascii")] += 1
        if st not in STATUS_OK:
            drops["status"] += 1
            continue
        if is_slashes(mor):
            drops["missing"] += 1
            continue
        if not (mor.isdigit() and len(mor) <= 5):
            drops["badvalue"] += 1
            continue
        v = int(mor)
        if v > CAP:
            drops["range"] += 1
            continue
        if not ((mor10.isdigit() and len(mor10) <= 5) or is_slashes(mor10)):
            drops["mor10"] += 1
            continue
        if minute <= last:
            drops["order"] += 1
            continue
        last = minute
        vals.append(v)
    return vals, drops, status


# ---------------------------------------------------------------- verify decoder
LINE_RX = re.compile(
    rb"(\d\d)\.(\d\d)\.(\d{4}) +([01]\d|2[0-3]):([0-5]\d)(?::[0-5]\d)? +FD +(\S+) +(\S+) +(?:G +)?(\S+) +\S.*")


def decode_regex(raw: bytes, date: str):
    y, m, d = (int(x) for x in date.split("-"))
    text_lines = raw.split(b"\n")
    out = []
    last = -1
    for line in text_lines:
        line = line[:-1] if line[-1:] == b"\r" else line
        if re.fullmatch(rb" *", line):
            continue
        if re.search(rb"[^\x20-\x7e]", line):
            continue
        mt = LINE_RX.fullmatch(line.lstrip(b" ").rstrip(b" "))
        if not mt:
            continue
        if (int(mt.group(1)), int(mt.group(2)), int(mt.group(3))) != (d, m, y):
            continue
        if mt.group(6) not in STATUS_OK:
            continue
        if not re.fullmatch(rb"[0-9]{1,5}", mt.group(7)):
            continue
        if not re.fullmatch(rb"[0-9]{1,5}|/+", mt.group(8)):
            continue
        v = int(mt.group(7))
        if not 0 <= v <= CAP:
            continue
        minute = int(mt.group(4)) * 60 + int(mt.group(5))
        if minute <= last:
            continue
        last = minute
        out.append(v)
    return out


# ---------------------------------------------------------------- statistics
def sample_stats(vals) -> dict:
    n = len(vals)
    if n == 0:
        return {"value_count": 0}
    c = collections.Counter(vals)
    mode_v, mode_n = max(c.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct": len(c),
        "mode_value": mode_v,
        "mode_share": round(mode_n / n, 6),
        "cap_share": round(c.get(CAP, 0) / n, 6),
    }


def eligibility(st: dict) -> str | None:
    if st["value_count"] < MIN_VALUES:
        return f"value_count {st['value_count']} < {MIN_VALUES}"
    if st["mode_share"] >= MAX_MODE_SHARE:
        return f"mode {st['mode_value']} share {st['mode_share']} >= {MAX_MODE_SHARE}"
    if st["distinct"] < MIN_DISTINCT:
        return f"distinct {st['distinct']} < {MIN_DISTINCT}"
    return None


def copied_days_tokens(days) -> dict:
    """Build-side copy rule: hash(window bytes) -> first (date, values, i);
    a collision counts only if the two windows are equal value by value."""
    owner: dict[int, tuple] = {}
    hits: dict[str, set] = collections.defaultdict(set)
    for date, vals in days:
        a = array.array("H", vals)
        for i in range(len(a) - COPY_WINDOW + 1):
            w = a[i:i + COPY_WINDOW]
            if len(set(w)) < COPY_MIN_DISTINCT:
                continue
            o = owner.setdefault(hash(w.tobytes()), (date, a, i))
            if o[0] != date and o[1][o[2]:o[2] + COPY_WINDOW] == w:
                hits[date].add(o[0])
                hits[o[0]].add(date)
    return dict(hits)


def copied_days_verify(days) -> set:
    """Verify-side copy rule (independent): blake2b digest of the window as
    text -> first (date, start); a hit with another date is confirmed by list
    comparison (equal windows are transitive, so first owner suffices)."""
    seen: dict[bytes, tuple] = {}
    vals_of = {}
    out = set()
    for date, vals in days:
        vals_of[date] = vals
        for i in range(0, len(vals) - COPY_WINDOW + 1):
            w = vals[i:i + COPY_WINDOW]
            if len(frozenset(w)) < COPY_MIN_DISTINCT:
                continue
            k = hashlib.blake2b(",".join(map(str, w)).encode(), digest_size=12).digest()
            d2, j = seen.setdefault(k, (date, i))
            if d2 != date and vals_of[d2][j:j + COPY_WINDOW] == w:
                out.add(d2)
                out.add(date)
    return out


def to_le(vals) -> bytes:
    a = array.array("H", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def from_le(b: bytes) -> array.array:
    a = array.array("H")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    return a


# ---------------------------------------------------------------- selftest
def run_selftest() -> None:
    date = "2005-07-01"
    good = [
        b"01.07.2005   00:00:22   FD   100   48981   49903   R-   61   61   0   0.05   99.40   94   ",
        b"01.07.2005   00:01:22   FD   102   50000   50000   L-   51   51   0   0.00   99.40   94   ",
        b"01.07.2005   00:02   FD   100   0   G   19137   G   C   G   0",
        b"01.07.2005   00:03   FD   100   7   /////   C   0   0   0   0.00   66.15   29\r",
    ]
    bad = [
        b"01.07.2005   00:03   FD   100   123   456   C   0",          # duplicate minute
        b"01.07.2005   00:02   FD   100   124   456   C   0",          # backwards
        b"01.07.2005   00:04   FD   101   /////   /////   ///   //",   # status 101
        b"01.07.2005   00:05   FD   100   /////   1234   C   0",        # missing MOR
        b"01.07.2005   00:06   FD   100   50001   1234   C   0",        # out of range
        b"01.07.2005   00:07   FD   100   -5   1234   C   0",            # negative
        b"01.07.2005   00:08   FD   100   12a4   1234   C   0",          # non-integer
        b"01.07.2005   00:09   FD   1?0   1234   1234   C   0",          # corrupted status
        b"01.07.2005   00:10   FD?   100   1234   1234   C   0",         # corrupted tag
        b"02.07.2005   00:11   FD   100   1234   1234   C   0",          # wrong date
        b"01.07.2005   24:12   FD   100   1234   1234   C   0",          # bad time
        b"01.07.2005   00:13   FD   100   1234   12?4   C   0",          # bad 10-min token
        b"01.07.2005   00:14   FD   100   1234   1234",                  # truncated
        b"01.07.2005   00:15   FD   100   12\xff34   1234   C   0",      # non-ASCII
        b"01.07.2005   00:16   XX   100   1234   1234   C   0",          # no tag
        b"01.07.2005   00:17   FD   100   123456   1234   C   0",        # 6 digits
        b"01.07.2005   FD   100   1234   1234   C   0   0",              # missing time
        b"01.07.2005   00:18   FD   100   1234   G   1234",              # G layout, truncated
        b"01.07.2005   00:19   FD   100   1234   G   G   C",             # G layout, bad 10-min
    ]
    tail = [b"01.07.2005   00:20:59   FD   100   777   1234   C   0",
            b"01.07.2005   00:20:01   FD   100   778   1234   C   0",    # same minute
            b"01.07.2005   23:59:30   FD   102   31   1234   C   0", b""]
    raw = b"\n".join(good + bad + tail)
    expect = [48981, 50000, 0, 7, 777, 31]
    v1, drops, _ = decode_tokens(raw, date)
    v2 = decode_regex(raw, date)
    if list(v1) != expect:
        fail(f"selftest decode_tokens {list(v1)} != {expect}")
    if v2 != expect:
        fail(f"selftest decode_regex {v2} != {expect}")
    if sum(drops.values()) != len(bad) + 1:
        fail(f"selftest drop count {dict(drops)}")
    # each bad line alone after a good line must be dropped by both decoders
    for b in bad:
        r = good[3] + b"\n" + b
        if list(decode_tokens(r, date)[0]) != [7] or decode_regex(r, date) != [7]:
            fail(f"selftest: line not dropped: {b!r}")
    # eligibility rules
    st = sample_stats([CAP] * 800 + list(range(200)))
    if eligibility(st) is None:
        fail("selftest: saturated day accepted")
    st = sample_stats([CAP] * 799 + list(range(1, 202)))
    if eligibility(st) is not None:
        fail("selftest: 79.9% day rejected")
    if eligibility(sample_stats(list(range(999)))) is None:
        fail("selftest: short day accepted")
    if from_le(to_le([1, 65535, 50000])).tolist() != [1, 65535, 50000]:
        fail("selftest: LE round trip")
    if to_le([0x0102]) != b"\x02\x01":
        fail("selftest: byte order")
    # cross-day copy rule, both implementations
    rng = random.Random(12345)
    base = [rng.randrange(30000) for _ in range(1440)]
    d_a = base[:]
    d_b = [v + 1 for v in base]
    d_b[500:560] = d_a[100:160]                     # 60-value copied run
    d_c = [v + 2 for v in base]
    d_c[700:759] = d_a[300:359]                     # 59 values: below window
    d_d = [v + 3 for v in base]
    d_d[0:60] = [CAP] * 52 + list(range(8))         # 9-distinct run ...
    d_e = [v + 4 for v in base]
    d_e[0:60] = d_d[0:60]                           # ... shared, not counted
    days = [("A", d_a), ("B", d_b), ("C", d_c), ("D", d_d), ("E", d_e)]
    t = copied_days_tokens(days)
    if set(t) != {"A", "B"} or t["A"] != {"B"}:
        fail(f"selftest copy rule (tokens): {t}")
    if copied_days_verify(days) != {"A", "B"}:
        fail(f"selftest copy rule (verify): {copied_days_verify(days)}")
    print("selftest ok")


# ---------------------------------------------------------------- download checks
def cmd_check_listing(args) -> None:
    rows = load_sources(Path(args.sources))
    listing = json.loads(Path(args.listing).read_bytes())
    by_uuid = {r["uuid"]: r for r in listing}
    for s in rows:
        r = by_uuid.get(s["uuid"])
        if r is None:
            fail(f"pinned uuid {s['uuid']} ({s['filename']}) missing from listing")
        got = (r["filename"], r["measurementDate"], int(r["size"]), r["checksum"])
        want = (s["filename"], s["date"], s["size"], s["md5"])
        if got != want:
            fail(f"listing row for {s['uuid']} changed: {got} != {want}")
        ins = r["instrument"]
        if (ins["uuid"], ins["pid"], ins["instrumentId"], r["site"]["id"]) != (
                INSTRUMENT_UUID, INSTRUMENT_PID, "fd12", SITE):
            fail(f"instrument/site mismatch for {s['filename']}")
        if r["downloadUrl"] != f"https://cloudnet.fmi.fi/api/download/raw/{s['uuid']}/{s['filename']}":
            fail(f"unexpected downloadUrl for {s['filename']}: {r['downloadUrl']}")
    print(f"listing ok: {len(rows)} pinned records present and unchanged "
          f"({len(listing)} records in listing)")


def check_file(s: dict, path: Path) -> bytes:
    raw = path.read_bytes()
    if len(raw) != s["size"]:
        fail(f"{path.name}: size {len(raw)} != {s['size']}")
    if hashlib.md5(raw).hexdigest() != s["md5"]:
        fail(f"{path.name}: md5 mismatch")
    return raw


def cmd_check_all(args) -> None:
    rows = load_sources(Path(args.sources))
    dl = Path(args.downloads) / "dat"
    fd_lines = 0
    for s in rows:
        raw = check_file(s, dl / s["filename"])
        vals, drops, status = decode_tokens(raw, s["date"])
        n_fd = sum(status.values())
        if n_fd == 0:
            fail(f"{s['filename']}: no '<date> <time> FD' lines - not an FD12P PW file")
        fd_lines += n_fd
    print(f"check-all ok: {len(rows)} files, {fd_lines} FD lines")


# ---------------------------------------------------------------- build / verify
def sample_rel(s: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{s['date']}.u16"


def read_manifest_totals(path: Path) -> tuple[int, int]:
    text = path.read_text()
    sc = re.search(r"^sample_count\s*=\s*(\d+)", text, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", text, re.M)
    return int(sc.group(1)), int(tb.group(1))


def cmd_build(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    dl = Path(args.downloads) / "dat"
    root = Path(args.data_root)
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u16"):
        old.unlink()
    index, excluded, cands = [], [], []
    tot_drops, tot_status = collections.Counter(), collections.Counter()
    for s in rows:
        raw = check_file(s, dl / s["filename"])
        vals, drops, status = decode_tokens(raw, s["date"])
        tot_drops.update(drops)
        tot_status.update(status)
        st = sample_stats(vals)
        why = eligibility(st) if vals else "no valid values"
        if why:
            excluded.append({"date": s["date"], "filename": s["filename"], "reason": why})
            continue
        cands.append((s, vals, drops, st))
    copied = copied_days_tokens([(c[0]["date"], c[1]) for c in cands])
    for s, vals, drops, st in cands:
        if s["date"] in copied:
            excluded.append({"date": s["date"], "filename": s["filename"],
                             "reason": "copied_run shared with " + ",".join(sorted(copied[s["date"]]))})
            continue
        payload = to_le(vals)
        rel = sample_rel(s)
        (root / rel).write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(vals), "date": s["date"],
            "source_filename": s["filename"], "source_uuid": s["uuid"],
        }
        row.update({k: st[k] for k in ("min", "max", "distinct", "mode_value", "mode_share", "cap_share")})
        row["dropped_lines"] = {k: drops[k] for k in DROP_KEYS if drops[k]}
        row["sample_sha256"] = hashlib.sha256(payload).hexdigest()
        index.append(row)
    idir = root / "index" / DATASET_ID
    idir.mkdir(parents=True, exist_ok=True)
    with open(idir / "samples.jsonl", "w") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(index)
    summary["excluded_days"] = excluded
    summary["dropped_lines_total"] = dict(tot_drops)
    summary["status_tokens_total"] = dict(tot_status)
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "excluded_days"}, sort_keys=True))
    reasons = collections.Counter(e["reason"].split()[0] for e in excluded)
    print(f"excluded {len(excluded)} days: {dict(reasons)}")
    msc, mtb = read_manifest_totals(Path(args.manifest))
    if (msc, mtb) != (summary["sample_count"], summary["total_size_bytes"]):
        print(f"WARNING: manifest totals {msc}/{mtb} differ from realized "
              f"{summary['sample_count']}/{summary['total_size_bytes']}")


def summarize(index: list[dict]) -> dict:
    counts = sorted(r["value_count"] for r in index)
    n = len(counts)
    tot_v = sum(counts)
    return {
        "sample_count": n,
        "total_values": tot_v,
        "total_size_bytes": 2 * tot_v,
        "median_value_count": (counts[(n - 1) // 2] + counts[n // 2]) / 2 if n else 0,
        "min_value_count": counts[0] if n else 0,
        "first_date": index[0]["date"] if n else None,
        "last_date": index[-1]["date"] if n else None,
        "cap_share_overall": round(sum(r["cap_share"] * r["value_count"] for r in index) / tot_v, 6) if tot_v else 0,
        "max_mode_share": max((r["mode_share"] for r in index), default=0),
        "years": dict(sorted(collections.Counter(r["date"][:4] for r in index).items())),
    }


def cmd_verify(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    dl = Path(args.downloads) / "dat"
    root = Path(args.data_root)
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    expected_paths = []
    hashes = set()
    passing = []
    for s in rows:
        raw = (dl / s["filename"]).read_bytes()
        if len(raw) != s["size"] or hashlib.md5(raw).hexdigest() != s["md5"]:
            fail(f"{s['filename']}: size/md5 mismatch")
        vals = decode_regex(raw, s["date"])
        # independent re-implementation of the per-day rules
        n = len(vals)
        if n < MIN_VALUES:
            continue
        c = collections.Counter(vals)
        top = c.most_common(1)[0]
        if top[1] / n >= MAX_MODE_SHARE or len(c) < MIN_DISTINCT:
            continue
        passing.append((s, vals, c, top))
    copied = copied_days_verify([(p[0]["date"], p[1]) for p in passing])
    print(f"copy rule excludes {len(copied)} days: {sorted(copied)}")
    for s, vals, c, top in passing:
        if s["date"] in copied:
            continue
        n = len(vals)
        rel = sample_rel(s)
        expected_paths.append(rel)
        r = by_path.get(rel)
        if r is None:
            fail(f"{rel} expected but missing from index")
        p = root / rel
        if not p.is_file():
            fail(f"{rel} missing")
        b = p.read_bytes()
        got = from_le(b).tolist()
        if got != vals:
            fail(f"{rel}: bytes differ from independent decode")
        if max(vals) == min(vals):
            fail(f"{rel}: constant sample")
        sha = hashlib.sha256(b).hexdigest()
        if sha in hashes:
            fail(f"{rel}: duplicate of another sample")
        hashes.add(sha)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(b), "value_count": n, "date": s["date"],
            "source_filename": s["filename"], "source_uuid": s["uuid"],
            "min": min(vals), "max": max(vals), "distinct": len(c),
            "mode_share": round(top[1] / n, 6), "cap_share": round(c.get(CAP, 0) / n, 6),
            "sample_sha256": sha,
        }
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index field {k}={r.get(k)!r}, expected {v!r}")
    if sorted(expected_paths) != sorted(by_path):
        fail(f"index has {len(by_path)} rows, independent derivation {len(expected_paths)}")
    on_disk = sorted(str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail("sample directory holds files not derived from the sources")
    summary = summarize(index)
    msc, mtb = read_manifest_totals(Path(args.manifest))
    if (msc, mtb) != (summary["sample_count"], summary["total_size_bytes"]):
        fail(f"manifest totals {msc}/{mtb} != realized {summary['sample_count']}/{summary['total_size_bytes']}")
    if summary["total_values"] < 10000 or summary["median_value_count"] < 1000:
        fail("acceptance floor not met")
    print(json.dumps(summary, sort_keys=True))
    print(f"verify ok: {summary['sample_count']} samples re-derived byte-exact")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-listing")
    p.add_argument("--sources", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("check-all")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"selftest": lambda a: run_selftest(), "check-listing": cmd_check_listing,
     "check-all": cmd_check_all, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
