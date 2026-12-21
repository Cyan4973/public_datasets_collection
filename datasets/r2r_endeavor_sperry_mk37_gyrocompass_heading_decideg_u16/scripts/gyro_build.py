#!/usr/bin/env python3
"""Build R/V Endeavor Sperry MK-37 (Gyro1) heading samples from the R2R bags.

For every pinned NOAA SCS log member data/Gyro1-HDT_<YYYYMMDD-hhmmss>.Raw
(read by streaming the bag with tarfile 'r|gz'; nothing is extracted):

* each non-empty line (CRLF tolerated) must look like
  'MM/DD/YYYY,hh:mm:ss.sss,$HEHDT,157.9,T*25';
* the NMEA XOR checksum over the characters between '$' and '*' must equal
  the two hex digits after '*';
* the heading field must be 1-3 digits, '.', exactly one digit, followed by
  the 'T' (true) flag;
* heading x 10 is an exact integer code; 3600 (a printed '360.0') is the same
  direction as 0 and is stored as 0 (counted); codes above 3600 are rejected.

Codes are written as little-endian uint16 in file order (duplicate and
backward timestamps kept as recorded, counted). Rejected lines are counted per
category. Whole files are dropped (never clipped) when they have fewer than
1,000 valid values, more than 1% rejected non-empty lines, or a constant
heading.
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

DATASET_ID = "r2r_endeavor_sperry_mk37_gyrocompass_heading_decideg_u16"
PRIMARY = "gyro1_true_heading_decideg_u16"
MIN_RECORDS = 1000
MAX_REJECT_FRACTION = 0.01
LINE_RE = re.compile(
    rb"(\d\d)/(\d\d)/(\d{4}),(\d\d:\d\d:\d\d\.\d+),\$([^*]*)\*([0-9A-Fa-f]{2})", re.ASCII)
FIELD_RE = re.compile(rb"HEHDT,(\d{1,3})\.(\d),T", re.ASCII)
LOOSE_HDT_RE = re.compile(rb"HEHDT,\d*(?:\.\d*)?,T", re.ASCII)
CATEGORIES = ("malformed", "other_sentence", "bad_checksum", "bad_decimals", "bad_field",
              "out_of_range")


def nmea_checksum(payload: bytes) -> int:
    x = 0
    for c in payload:
        x ^= c
    return x


def parse_member(raw: bytes, file_date: bytes) -> dict:
    codes = array.array("H")
    rej = dict.fromkeys(CATEGORIES, 0)
    ck_cache: dict[bytes, int] = {}
    lines = wraps = backwards = dup_times = off_date = 0
    first_time = last_key = b""
    last_time = b""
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
        if not payload.startswith(b"HEHDT,"):
            rej["other_sentence"] += 1
            continue
        want = ck_cache.get(payload)
        if want is None:
            want = ck_cache[payload] = nmea_checksum(payload)
        if want != int(ck, 16):
            rej["bad_checksum"] += 1
            continue
        f = FIELD_RE.fullmatch(payload)
        if not f:
            rej["bad_decimals" if LOOSE_HDT_RE.fullmatch(payload) else "bad_field"] += 1
            continue
        code = int(f.group(1)) * 10 + int(f.group(2))
        if code > 3600:
            rej["out_of_range"] += 1
            continue
        if code == 3600:
            code = 0
            wraps += 1
        codes.append(code)
        key = yyyy + mm + dd + clock
        stamp = yyyy + b"-" + mm + b"-" + dd + b"T" + clock + b"Z"
        if yyyy + mm + dd != file_date:
            off_date += 1
        if not first_time:
            first_time = stamp
        if last_key:
            if key < last_key:
                backwards += 1
            elif key == last_key:
                dup_times += 1
        last_key = key
        last_time = stamp
    return dict(codes=codes, lines=lines, rejected=rej, wraps=wraps, backwards=backwards,
                dup_times=dup_times, off_date=off_date,
                first_time=first_time.decode(), last_time=last_time.decode())


def drop_reason(p: dict) -> str:
    n_rej = sum(p["rejected"].values())
    if p["lines"] and n_rej > MAX_REJECT_FRACTION * p["lines"]:
        return f"rejected_fraction:{n_rej}/{p['lines']}"
    if len(p["codes"]) < MIN_RECORDS:
        return f"fewer_than_{MIN_RECORDS}_values:{len(p['codes'])}"
    if min(p["codes"]) == max(p["codes"]):
        return "constant_heading"
    return ""


def le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def load_tsv(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    sources = load_tsv(a.recipe_dir / "sources.tsv")
    pinned: dict[tuple[str, str], dict[str, tuple[int, str]]] = {}
    for r in load_tsv(a.recipe_dir / "files.tsv"):
        pinned.setdefault((r["cruise_id"], r["fileset_id"]), {})[r["member"]] = (
            int(r["size_bytes"]), r["md5"])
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

    index_rows = []
    file_rows = []
    dropped = []
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, lines=0,
                  wraps_3600_to_0=0, backwards_steps=0, duplicate_timestamps=0,
                  off_date_lines=0, **{f"rejected_{c}": 0 for c in CATEGORIES})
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
                stamp = rel[len("data/Gyro1-HDT_"):-len(".Raw")]
                p = parse_member(raw, stamp[:8].encode())
                reason = drop_reason(p)
                n = len(p["codes"])
                file_rows.append((cruise, fileset, rel, p["lines"], n,
                                  *[p["rejected"][c] for c in CATEGORIES],
                                  p["wraps"], p["backwards"], p["dup_times"], p["off_date"],
                                  reason or "kept"))
                totals["lines"] += p["lines"]
                for c in CATEGORIES:
                    totals[f"rejected_{c}"] += p["rejected"][c]
                if reason:
                    dropped.append((cruise, fileset, rel, reason))
                    continue
                name = f"{cruise}_{stamp}"
                pbytes = le_bytes(p["codes"])
                ppath = sample_root / PRIMARY / f"{name}.u16"
                ppath.write_bytes(pbytes)
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=PRIMARY,
                    sample_path=str(ppath.relative_to(root)), role="primary",
                    numeric_kind="uint", bit_width=16, endianness="little",
                    element_size_bytes=2, sample_size_bytes=len(pbytes), value_count=n,
                    min=min(p["codes"]), max=max(p["codes"]),
                    sha256=hashlib.sha256(pbytes).hexdigest(),
                    cruise_id=cruise, fileset_id=fileset, source_member=rel,
                    source_md5=want[rel][1], first_time=p["first_time"],
                    last_time=p["last_time"]))
                totals["primary_samples"] += 1
                totals["primary_values"] += n
                totals["primary_bytes"] += len(pbytes)
                totals["wraps_3600_to_0"] += p["wraps"]
                totals["backwards_steps"] += p["backwards"]
                totals["duplicate_timestamps"] += p["dup_times"]
                totals["off_date_lines"] += p["off_date"]
        if seen != set(want):
            raise SystemExit(f"{bag.name}: missing members {sorted(set(want) - seen)[:3]}")
        print(f"bag {cruise}/{fileset} members={len(seen)} kept_total={totals['primary_samples']}",
              flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tnonempty_lines\tvalid_values\t"
                 + "\t".join(f"rejected_{c}" for c in CATEGORIES)
                 + "\twraps_3600_to_0\tbackwards_time_steps\tduplicate_timestamps\t"
                 "off_date_lines\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with (filtered / "dropped_files.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\treason\n")
        for r in dropped:
            fh.write("\t".join(r) + "\n")
    vals = sorted(r["value_count"] for r in index_rows)
    totals.update(source_members=len(file_rows), dropped_members=len(dropped),
                  median_primary_values=vals[len(vals) // 2] if vals else 0)
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
