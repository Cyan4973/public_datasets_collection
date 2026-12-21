#!/usr/bin/env python3
"""Build R/V Sikuliaq BGM-3 raw-count samples from the validated R2R bags.

For every pinned daily log member data/grav_bgm3_222.<YYYYMMDDThhmmZ> (read by
streaming the bag with tarfile 'r|gz'; nothing is extracted to disk):

* header lines start with '#'; every '# Sensor:' line must read exactly
  'Gravimeter BGM-3, Serial Number: 222', every '# Cruise ID:' value is recorded
  (not asserted; logs at cruise boundaries may carry the neighbouring
  cruise id), and the parameter line must list
  'Log_Name Log_Time Interface_Counter_period:Raw_Counts Status';
* data lines must match
  'grav_bgm3_222<TAB><ISO time>Z<TAB><PP>:<CCCCCC> <SS>';
* the 6-digit raw count CCCCCC becomes one uint16 (little-endian), in file
  order; the 2-digit status SS becomes one uint8 in the auxiliary series.

File-level drops (never partial clipping): fewer than 1,000 valid records,
any Interface_Counter_period prefix other than '04', any count above 65,535,
more than 1% malformed data lines, or a constant count field. Malformed lines
inside a kept file (at most 1%) are dropped and counted.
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

DATASET_ID = "r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16"
PRIMARY = "bgm3_raw_counts_u16"
AUX = "bgm3_status_code_u8"
SENSOR = "Gravimeter BGM-3, Serial Number: 222"
PARAMS = "Log_Name\tLog_Time\tInterface_Counter_period:Raw_Counts Status"
EXPECTED_PP = "04"
MIN_RECORDS = 1000
MAX_MALFORMED_FRACTION = 0.01
LINE_RE = re.compile(
    r"grav_bgm3_222\t(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)\t(\d\d):(\d{6}) (\d\d)", re.ASCII)


def parse_member(text: str, cruise: str) -> dict:
    counts = array.array("H")
    status = array.array("B")
    malformed = 0
    data_lines = 0
    bad_pp = 0
    over = 0
    backwards = 0
    last_time = ""
    first_time = ""
    sensor_ok = params_ok = False
    cruise_headers: set[str] = set()
    for line in text.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        if not line:
            continue
        if line.startswith("#"):
            body = line[1:].strip()
            if body.startswith("Sensor:"):
                if body[len("Sensor:"):].strip() != SENSOR:
                    raise ValueError(f"unexpected sensor header {line!r}")
                sensor_ok = True
            elif body.startswith("Cruise ID:"):
                cruise_headers.add(body[len("Cruise ID:"):].strip())
            elif body.startswith("Log_Name"):
                if body != PARAMS:
                    raise ValueError(f"unexpected parameter header {line!r}")
                params_ok = True
            continue
        data_lines += 1
        m = LINE_RE.fullmatch(line)
        if not m:
            malformed += 1
            continue
        ts, pp, cnt, st = m.groups()
        if pp != EXPECTED_PP:
            bad_pp += 1
            continue
        value = int(cnt)
        if value > 65535:
            over += 1
            continue
        counts.append(value)
        status.append(int(st))
        if not first_time:
            first_time = ts
        if last_time and ts < last_time:
            backwards += 1
        last_time = ts
    if not sensor_ok or not params_ok:
        raise ValueError("missing BGM-3 S/N 222 sensor or parameter header")
    return dict(counts=counts, status=status, data_lines=data_lines, malformed=malformed,
                bad_pp=bad_pp, over=over, backwards=backwards,
                cruise_header=",".join(sorted(cruise_headers)),
                first_time=first_time, last_time=last_time)


def drop_reason(p: dict) -> str:
    if p["bad_pp"]:
        return f"counter_period_prefix_not_{EXPECTED_PP}:{p['bad_pp']}"
    if p["over"]:
        return f"count_above_65535:{p['over']}"
    if p["data_lines"] and p["malformed"] > MAX_MALFORMED_FRACTION * p["data_lines"]:
        return f"malformed_fraction:{p['malformed']}/{p['data_lines']}"
    if len(p["counts"]) < MIN_RECORDS:
        return f"fewer_than_{MIN_RECORDS}_records:{len(p['counts'])}"
    if min(p["counts"]) == max(p["counts"]):
        return "constant_counts"
    return ""


def le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little" and arr.itemsize > 1:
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
    (sample_root / AUX).mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered.mkdir(parents=True)

    index_rows = []
    file_rows = []
    dropped = []
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, malformed_lines=0,
                  backwards_steps=0, zero_counts=0, status_nonzero=0)
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        want = pinned[(cruise, fileset)]
        bag = bag_dir / f"{cruise}_{fileset}_gravimeter.tar.gz"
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
                    if problems:
                        raise SystemExit(f"{bag.name}: {problems}")
                    continue
                if not rel.startswith("data/"):
                    continue
                if rel not in want:
                    raise SystemExit(f"{bag.name}: unpinned member {rel}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != want[rel]:
                    raise SystemExit(f"{bag.name}: {rel} size/md5 mismatch")
                seen.add(rel)
                stamp = rel.rsplit(".", 1)[1]
                p = parse_member(raw.decode("latin-1"), cruise)
                reason = drop_reason(p)
                n = len(p["counts"])
                file_rows.append((cruise, fileset, rel, p["data_lines"], n, p["malformed"],
                                  p["backwards"], p["cruise_header"], reason or "kept"))
                if reason:
                    dropped.append((cruise, fileset, rel, reason))
                    continue
                name = f"{cruise}_{stamp}"
                pbytes = le_bytes(p["counts"])
                sbytes = p["status"].tobytes()
                ppath = sample_root / PRIMARY / f"{name}.u16"
                spath = sample_root / AUX / f"{name}.u8"
                ppath.write_bytes(pbytes)
                spath.write_bytes(sbytes)
                common = dict(cruise_id=cruise, fileset_id=fileset, source_member=rel,
                              source_md5=want[rel][1], first_time=p["first_time"],
                              last_time=p["last_time"], value_count=n)
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=PRIMARY,
                    sample_path=str(ppath.relative_to(root)), role="primary",
                    numeric_kind="uint", bit_width=16, endianness="little",
                    element_size_bytes=2, sample_size_bytes=len(pbytes),
                    min=min(p["counts"]), max=max(p["counts"]),
                    sha256=hashlib.sha256(pbytes).hexdigest(), **common))
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=AUX,
                    sample_path=str(spath.relative_to(root)), role="auxiliary",
                    numeric_kind="uint", bit_width=8, endianness="little",
                    element_size_bytes=1, sample_size_bytes=len(sbytes),
                    min=min(p["status"]), max=max(p["status"]),
                    sha256=hashlib.sha256(sbytes).hexdigest(), **common))
                totals["primary_samples"] += 1
                totals["primary_values"] += n
                totals["primary_bytes"] += len(pbytes)
                totals["malformed_lines"] += p["malformed"]
                totals["backwards_steps"] += p["backwards"]
                totals["zero_counts"] += p["counts"].count(0)
                totals["status_nonzero"] += n - p["status"].count(0)
        if seen != set(want):
            raise SystemExit(f"{bag.name}: missing members {sorted(set(want) - seen)[:3]}")
        print(f"bag {cruise}/{fileset} members={len(seen)} kept_total={totals['primary_samples']}",
              flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tdata_lines\tvalid_records\tmalformed_lines\t"
                 "backwards_time_steps\tcruise_header\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with (filtered / "dropped_files.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\treason\n")
        for r in dropped:
            fh.write("\t".join(r) + "\n")
    vals = sorted(r["value_count"] for r in index_rows if r["series_id"] == PRIMARY)
    totals.update(source_members=len(file_rows), dropped_members=len(dropped),
                  median_primary_values=vals[len(vals) // 2] if vals else 0,
                  aux_bytes=sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == AUX))
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
