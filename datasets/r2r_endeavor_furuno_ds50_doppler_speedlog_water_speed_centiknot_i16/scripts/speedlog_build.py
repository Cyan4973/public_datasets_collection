#!/usr/bin/env python3
"""Build R/V Endeavor Furuno DS-50 longitudinal water-speed samples from the
pinned R2R speed-log bags.

For every pinned NOAA SCS log member data/SpeedLog-Furuno-VBW_<stamp>.Raw
(read by streaming the bag with tarfile 'r|gz'; nothing is extracted):

* each non-empty line (CRLF tolerated) must look like
  'MM/DD/YYYY,hh:mm:ss.sss,$VDVBW,<f1>,<f2>,<A|V>,<f4>,<f5>,<s6>,<f7>,<s8>,<f9>,<s10>*hh';
* the NMEA XOR checksum over the characters between '$' and '*' must equal
  the two hex digits after '*';
* the sentence must have exactly 10 data fields; field 1 (longitudinal speed
  through the water, knots) must be an optional '-', 1-3 digits, '.', exactly
  two digits (e.g. '011.62', '-00.07', '000.00'); field 3 (water-speed status)
  must be 'A' or 'V';
* only status 'A' (valid) rows are kept; 'V' rows are dropped and counted
  (they are not rejections);
* the value is converted from the decimal text with integer arithmetic only:
  sign * (int(whole) * 100 + int(two_decimals)) centi-knots; '-00.00' -> 0;
  a value outside int16 is rejected (out_of_range).

Values are written as little-endian int16 in file order (duplicate and
backward timestamps kept as recorded, counted). Whole files are dropped
(never clipped) when they have more than 1% rejected non-empty lines (status
'V' rows do not count as rejected), fewer than 1,000 kept values, or a
constant value.

Overlap rule: members that share a file date (YYYYMMDD in the member name)
across or within bags form a group (adjacent cruises share turnaround days,
four members are byte-identical copies, loggers restart within a day). Within
a group, members that pass the per-file rules are considered by descending
kept-value count (ties: earlier bag, then member name). A member is dropped
as overlapping when any of its kept-line timestamps (date + clock) already
belongs to a kept member of the group; otherwise it is kept. So no
timestamped reading is emitted twice.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

DATASET_ID = "r2r_endeavor_furuno_ds50_doppler_speedlog_water_speed_centiknot_i16"
PRIMARY = "longitudinal_water_speed_centiknot_i16"
MEMBER_PREFIX = "data/SpeedLog-Furuno-VBW_"
MIN_RECORDS = 1000
MAX_REJECT_FRACTION = 0.01
LINE_RE = re.compile(
    rb"(\d\d)/(\d\d)/(\d{4}),(\d\d:\d\d:\d\d\.\d+),\$([^*]*)\*([0-9A-Fa-f]{2})", re.ASCII)
SPEED_RE = re.compile(rb"(-?)(\d{1,3})\.(\d\d)", re.ASCII)
CATEGORIES = ("malformed", "other_sentence", "bad_checksum", "bad_field_count",
              "bad_speed_text", "bad_status", "out_of_range")


def nmea_checksum(payload: bytes) -> int:
    x = 0
    for c in payload:
        x ^= c
    return x


def centiknots(text: bytes) -> int | None:
    """Exact decimal text -> integer centi-knots, or None when malformed."""
    m = SPEED_RE.fullmatch(text)
    if not m:
        return None
    sign, whole, frac = m.groups()
    v = int(whole) * 100 + int(frac)
    return -v if sign else v


def parse_member(raw: bytes, file_date: bytes, want_stamps: bool) -> dict:
    vals = array.array("h")
    stamps: list[bytes] | None = [] if want_stamps else None
    rej = dict.fromkeys(CATEGORIES, 0)
    ck_cache: dict[bytes, int] = {}
    lines = status_v = backwards = dup_times = off_date = negatives = 0
    first_time = last_time = b""
    last_key = b""
    for line in raw.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line:
            continue
        lines += 1
        m = LINE_RE.fullmatch(line)
        if not m:
            rej["malformed"] += 1
            continue
        mm, dd, yyyy, clock, payload, ck = m.groups()
        if not payload.startswith(b"VDVBW,"):
            rej["other_sentence"] += 1
            continue
        want = ck_cache.get(payload)
        if want is None:
            want = ck_cache[payload] = nmea_checksum(payload)
        if want != int(ck, 16):
            rej["bad_checksum"] += 1
            continue
        fields = payload.split(b",")
        if len(fields) != 11:
            rej["bad_field_count"] += 1
            continue
        v = centiknots(fields[1])
        if v is None:
            rej["bad_speed_text"] += 1
            continue
        status = fields[3]
        if status == b"V":
            status_v += 1
            continue
        if status != b"A":
            rej["bad_status"] += 1
            continue
        if not -32768 <= v <= 32767:
            rej["out_of_range"] += 1
            continue
        vals.append(v)
        if v < 0:
            negatives += 1
        key = yyyy + mm + dd + clock
        if stamps is not None:
            stamps.append(key)
        if yyyy + mm + dd != file_date:
            off_date += 1
        stamp = yyyy + b"-" + mm + b"-" + dd + b"T" + clock + b"Z"
        if not first_time:
            first_time = stamp
        if last_key:
            if key < last_key:
                backwards += 1
            elif key == last_key:
                dup_times += 1
        last_key = key
        last_time = stamp
    return dict(vals=vals, stamps=stamps, lines=lines, rejected=rej, status_v=status_v,
                backwards=backwards, dup_times=dup_times, off_date=off_date,
                negatives=negatives, first_time=first_time.decode(),
                last_time=last_time.decode())


def drop_reason(p: dict) -> str:
    n_rej = sum(p["rejected"].values())
    if p["lines"] and n_rej > MAX_REJECT_FRACTION * p["lines"]:
        return f"rejected_fraction:{n_rej}/{p['lines']}"
    if len(p["vals"]) < MIN_RECORDS:
        return f"fewer_than_{MIN_RECORDS}_values:{len(p['vals'])}"
    if min(p["vals"]) == max(p["vals"]):
        return "constant_value"
    return ""


def le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def load_tsv(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def member_date(rel: str) -> str:
    return rel[len(MEMBER_PREFIX):len(MEMBER_PREFIX) + 8]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    sources = load_tsv(a.recipe_dir / "sources.tsv")
    bag_order = {s["cruise_id"]: i for i, s in enumerate(sources)}
    pinned: dict[tuple[str, str], dict[str, tuple[int, str]]] = {}
    date_members: dict[str, list[tuple[str, str]]] = {}
    for r in load_tsv(a.recipe_dir / "files.tsv"):
        pinned.setdefault((r["cruise_id"], r["fileset_id"]), {})[r["member"]] = (
            int(r["size_bytes"]), r["md5"])
        date_members.setdefault(member_date(r["member"]), []).append((r["cruise_id"], r["member"]))
    grouped = {m for ms in date_members.values() if len(ms) > 1 for m in ms}

    bag_dir = root / "downloads" / DATASET_ID / "bags"
    sample_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (sample_root, index_dir, filtered):
        if d.exists():
            shutil.rmtree(d)
    (sample_root / PRIMARY).mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered.mkdir(parents=True)

    parsed: dict[tuple[str, str], dict] = {}   # (cruise, member) -> parse + meta
    order: list[tuple[str, str]] = []
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        want = pinned[(cruise, fileset)]
        bag = bag_dir / r2r_bag.bag_name(cruise, fileset)
        prefix = f"{cruise}/{fileset}/"
        seen = set()
        with tarfile.open(bag, mode="r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                rel = m.name[len(prefix):] if m.name.startswith(prefix) else m.name
                if rel == "bag-info.txt":
                    info = r2r_bag.parse_bag_info(tf.extractfile(m).read().decode("utf-8"))
                    problems = r2r_bag.check_bag_info(info, cruise, fileset)
                    if problems or info["R2R-License"] != src["license"]:
                        raise SystemExit(f"{bag.name}: {problems or 'license changed'}")
                    continue
                if not rel.startswith("data/"):
                    continue
                if rel not in want or not r2r_bag.DATA_MEMBER_RE.fullmatch(rel):
                    raise SystemExit(f"{bag.name}: unpinned member {rel}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != want[rel]:
                    raise SystemExit(f"{bag.name}: {rel} size/md5 mismatch")
                seen.add(rel)
                key = (cruise, rel)
                p = parse_member(raw, member_date(rel).encode(), key in grouped)
                p.update(fileset=fileset, md5=want[rel][1], reason=drop_reason(p))
                if not p["reason"]:
                    p["stamp_set"] = set(p["stamps"]) if p["stamps"] is not None else None
                p["stamps"] = None
                parsed[key] = p
                order.append(key)
        if seen != set(want):
            raise SystemExit(f"{bag.name}: missing members {sorted(set(want) - seen)[:3]}")
        print(f"bag {cruise}/{fileset} members={len(seen)}", flush=True)

    # Overlap rule inside same-date groups.
    overlap_drops = 0
    for date, members in sorted(date_members.items()):
        if len(members) < 2:
            continue
        cands = [k for k in members if not parsed[k]["reason"]]
        cands.sort(key=lambda k: (-len(parsed[k]["vals"]), bag_order[k[0]], k[1]))
        kept_stamps: set[bytes] = set()
        kept_names: list[str] = []
        for k in cands:
            s = parsed[k]["stamp_set"]
            if s & kept_stamps:
                parsed[k]["reason"] = "overlaps_kept_member:" + ",".join(kept_names)
                overlap_drops += 1
            else:
                kept_stamps |= s
                kept_names.append(f"{k[0]}/{k[1]}")
        for k in members:
            parsed[k].pop("stamp_set", None)

    index_rows, file_rows, dropped = [], [], []
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, lines=0,
                  status_v_dropped=0, backwards_steps=0, duplicate_timestamps=0,
                  off_date_values=0, negative_values=0, overlap_drops=overlap_drops,
                  **{f"rejected_{c}": 0 for c in CATEGORIES})
    for key in order:
        cruise, rel = key
        p = parsed[key]
        n = len(p["vals"])
        reason = p["reason"]
        file_rows.append((cruise, p["fileset"], rel, p["lines"], n, p["status_v"],
                          *[p["rejected"][c] for c in CATEGORIES],
                          p["backwards"], p["dup_times"], p["off_date"], reason or "kept"))
        totals["lines"] += p["lines"]
        totals["status_v_dropped"] += p["status_v"]
        for c in CATEGORIES:
            totals[f"rejected_{c}"] += p["rejected"][c]
        if reason:
            dropped.append((cruise, p["fileset"], rel, reason))
            continue
        stamp = rel[len(MEMBER_PREFIX):-len(".Raw")]
        pbytes = le_bytes(p["vals"])
        ppath = sample_root / PRIMARY / f"{cruise}_{stamp}.i16"
        ppath.write_bytes(pbytes)
        stored = array.array("h")
        stored.frombytes(pbytes)
        if sys.byteorder != "little":
            stored.byteswap()
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=PRIMARY,
            sample_path=str(ppath.relative_to(root)), role="primary",
            numeric_kind="int", bit_width=16, endianness="little",
            element_size_bytes=2, sample_size_bytes=len(pbytes), value_count=n,
            min=min(stored), max=max(stored),
            sha256=hashlib.sha256(pbytes).hexdigest(),
            cruise_id=cruise, fileset_id=p["fileset"], source_member=rel,
            source_md5=p["md5"], first_time=p["first_time"], last_time=p["last_time"]))
        totals["primary_samples"] += 1
        totals["primary_values"] += n
        totals["primary_bytes"] += len(pbytes)
        totals["backwards_steps"] += p["backwards"]
        totals["duplicate_timestamps"] += p["dup_times"]
        totals["off_date_values"] += p["off_date"]
        totals["negative_values"] += p["negatives"]

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tnonempty_lines\tkept_values\tstatus_v_dropped\t"
                 + "\t".join(f"rejected_{c}" for c in CATEGORIES)
                 + "\tbackwards_time_steps\tduplicate_timestamps\toff_date_values\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with (filtered / "dropped_files.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\treason\n")
        for r in dropped:
            fh.write("\t".join(r) + "\n")
    vals = sorted(r["value_count"] for r in index_rows)
    totals.update(source_members=len(file_rows), dropped_members=len(dropped),
                  median_primary_values=vals[len(vals) // 2] if vals else 0,
                  global_min=min((r["min"] for r in index_rows), default=None),
                  global_max=max((r["max"] for r in index_rows), default=None))
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
