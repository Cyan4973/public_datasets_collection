#!/usr/bin/env python3
"""Build R/V Sikuliaq DgS AT1M raw 'dgravity' samples from the validated R2R bags.

For every pinned daily log member data/grav_dgs_33_raw.<YYYYMMDDThhmmZ> (read
by streaming the bag with tarfile 'r|gz'; nothing is extracted to disk):

* header lines start with '#'. Every 'Serial Number:' line must read '33',
  every 'Model:' line 'AT1-M', and the parameter line must be exactly
  EXPECTED_PARAMS; all three must appear in the file. 'Cruise ID:' values are
  recorded, not asserted (logs at cruise boundaries carry the neighbouring id).
* data lines are 'grav_dgs_33_raw<TAB><ISO time>Z<TAB><serial string>'. The
  serial string has exactly 19 comma tokens:
    0  '$AT1M_<firmware>_<record counter>'   (head2 + counter; NOT emitted)
    1  dgravity   <- the emitted value
    2  dlong, 3 dcross, 4 dbeam, 5 dtemp, 6 dpressure, 7 detemp, 8 rvcc,
    9  rve, 10 ral, 11 rax, 12 status, 13 check,
    14 latitude, 15 longitude, 16 speed, 17 course, 18 datestamp
  Tokens 1-13 and 18 must be integers, 14-17 decimals, and the instrument
  checksum 'check' (token 13) must equal the sum of tokens 1-11 (verified on
  the probe data). Failing lines are malformed and dropped individually.
* a head that parses as '$AT1M_<version>_<counter>' with a version other than
  KNOWN_FIRMWARE aborts the build (fail loudly; do not guess field order).
* dgravity becomes one int32 (little-endian), in file order.

* status (token 12) is the AT1-M status word. A record is OPERATING when bits
  1 and 3 are both set ((status & 0x0A) == 0x0A; observed 330, 266, 458, 394,
  8522, 8458). Non-operating records (observed 321, 257, 385, 449: bit 0 set,
  bits 1 and 3 clear) always have rvcc == 0, dgravity frozen near -12,800
  counts and dlong stuck near -206,000: a clamped / idle sensor, not
  gravimeter output. They are never emitted and are counted separately.

File-level drops (never clipping): more than 1% malformed data lines, more
than 1% of the checksum-valid records non-operating, fewer than 1,000 valid
(operating) records, constant dgravity, or a byte-identical duplicate of an
already emitted sample. A dgravity series that increases by exactly 1 at every
step (i.e. the record counter was picked up) aborts the build.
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

DATASET_ID = "r2r_sikuliaq_dgs_at1m_raw_gravity_counts_i32"
PRIMARY = "at1m_dgravity_counts_i32"
LOG_NAME = "grav_dgs_33_raw"
EXPECTED_PARAMS = ("Log Name\tLog Time\t$head2, dgravity, dlong, dcross, dbeam, dtemp, dpressure, "
                   "detemp, rvcc, rve, ral, rax, status, check, latitude, longitude, speed, course, "
                   "datestamp")
KNOWN_FIRMWARE = {"3.64"}
N_TOKENS = 19
MIN_RECORDS = 1000
MAX_MALFORMED_FRACTION = 0.01
MAX_NON_OPERATING_FRACTION = 0.01
OPERATING_MASK = 0x0A
I32_MIN, I32_MAX = -(1 << 31), (1 << 31) - 1

TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", re.ASCII)
HEAD_RE = re.compile(r"\$AT1M_([0-9.]+)_(\d+)", re.ASCII)
INT_RE = re.compile(r"-?\d+", re.ASCII)
DEC_RE = re.compile(r"-?\d+(?:\.\d+)?", re.ASCII)


class FatalFormat(Exception):
    pass


def parse_member(text: str) -> dict:
    vals = array.array("i")
    data_lines = malformed = checksum_fail = backwards = non_operating = 0
    status_counts: dict[int, int] = {}
    last_time = first_time = ""
    serial_ok = model_ok = params_ok = False
    cruise_headers: set[str] = set()
    firmware: set[str] = set()
    for line in text.split("\n"):
        if line.endswith("\r"):
            line = line[:-1]
        if not line:
            continue
        if line.startswith("#"):
            body = line[1:].strip()
            if body.startswith("Serial Number:"):
                if body[len("Serial Number:"):].strip() != "33":
                    raise FatalFormat(f"unexpected serial header {line!r}")
                serial_ok = True
            elif body.startswith("Model:"):
                if body[len("Model:"):].strip() != "AT1-M":
                    raise FatalFormat(f"unexpected model header {line!r}")
                model_ok = True
            elif body.startswith("Cruise ID:"):
                cruise_headers.add(body[len("Cruise ID:"):].strip())
            elif body.startswith("Log Name"):
                if body != EXPECTED_PARAMS:
                    raise FatalFormat(f"unexpected parameter header {line!r}")
                params_ok = True
            continue
        data_lines += 1
        fields = line.split("\t")
        if len(fields) != 3 or fields[0] != LOG_NAME or not TIME_RE.fullmatch(fields[1]):
            malformed += 1
            continue
        tok = fields[2].split(",")
        hm = HEAD_RE.fullmatch(tok[0])
        if hm and hm.group(1) not in KNOWN_FIRMWARE:
            raise FatalFormat(f"unknown AT1M firmware head {tok[0]!r}")
        if (not hm or len(tok) != N_TOKENS
                or not all(INT_RE.fullmatch(t) for t in tok[1:14])
                or not all(DEC_RE.fullmatch(t) for t in tok[14:18])
                or not INT_RE.fullmatch(tok[18])):
            malformed += 1
            continue
        ints = [int(t) for t in tok[1:14]]
        if sum(ints[:11]) != ints[12]:
            checksum_fail += 1
            malformed += 1
            continue
        status = ints[11]
        status_counts[status] = status_counts.get(status, 0) + 1
        if (status & OPERATING_MASK) != OPERATING_MASK:
            non_operating += 1
            continue
        g = ints[0]
        if not I32_MIN <= g <= I32_MAX:
            raise FatalFormat(f"dgravity {g} outside int32")
        firmware.add(hm.group(1))
        vals.append(g)
        ts = fields[1]
        if not first_time:
            first_time = ts
        if last_time and ts < last_time:
            backwards += 1
        last_time = ts
    if not (serial_ok and model_ok and params_ok):
        raise FatalFormat("missing 'Serial Number: 33', 'Model: AT1-M' or parameter header")
    status_hist = ",".join(f"{k}:{status_counts[k]}" for k in sorted(status_counts))
    return dict(vals=vals, data_lines=data_lines, malformed=malformed, checksum_fail=checksum_fail,
                non_operating=non_operating, status_counts=status_hist,
                backwards=backwards, cruise_header=",".join(sorted(cruise_headers)),
                firmware=",".join(sorted(firmware)), first_time=first_time, last_time=last_time)


def drop_reason(p: dict) -> str:
    v = p["vals"]
    if p["data_lines"] and p["malformed"] > MAX_MALFORMED_FRACTION * p["data_lines"]:
        return f"malformed_fraction:{p['malformed']}/{p['data_lines']}"
    checksum_valid = len(v) + p["non_operating"]
    if checksum_valid and p["non_operating"] > MAX_NON_OPERATING_FRACTION * checksum_valid:
        return f"non_operating_status:{p['non_operating']}/{checksum_valid}"
    if len(v) < MIN_RECORDS:
        return f"fewer_than_{MIN_RECORDS}_records:{len(v)}"
    if min(v) == max(v):
        return "constant_dgravity"
    return ""


def is_counter_like(v: array.array) -> bool:
    return len(v) > 1 and all(v[i + 1] - v[i] == 1 for i in range(len(v) - 1))


def le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def load_tsv(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> None:
    if array.array("i").itemsize != 4:
        raise SystemExit("platform int is not 32-bit")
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
    hashes: dict[str, str] = {}
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, malformed_lines=0,
                  non_operating_records=0, non_operating_records_in_dropped_files=0,
                  checksum_failures=0, backwards_steps=0, values_outside_int16=0,
                  global_min=None, global_max=None)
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
                    if problems or info["R2R-License"] != src["license"]:
                        raise SystemExit(f"{bag.name}: bag-info {problems} license={info.get('R2R-License')!r}")
                    continue
                if not rel.startswith("data/"):
                    continue
                if rel not in want or not r2r_bag.DATA_MEMBER_RE.fullmatch(rel):
                    raise SystemExit(f"{bag.name}: unpinned member {rel}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != want[rel]:
                    raise SystemExit(f"{bag.name}: {rel} size/md5 mismatch")
                seen.add(rel)
                stamp = rel.rsplit(".", 1)[1]
                try:
                    p = parse_member(raw.decode("latin-1"))
                except FatalFormat as exc:
                    raise SystemExit(f"{bag.name}: {rel}: FATAL {exc}")
                v = p["vals"]
                if is_counter_like(v):
                    raise SystemExit(f"{bag.name}: {rel}: dgravity increases by 1 every step "
                                     "(record counter picked up instead of dgravity)")
                reason = drop_reason(p)
                pbytes = b""
                if not reason:
                    pbytes = le_bytes(v)
                    digest = hashlib.sha256(pbytes).hexdigest()
                    if digest in hashes:
                        reason = f"duplicate_of:{hashes[digest]}"
                n = len(v)
                file_rows.append((cruise, fileset, rel, p["data_lines"], n, p["malformed"],
                                  p["checksum_fail"], p["non_operating"], p["status_counts"],
                                  p["backwards"], p["cruise_header"],
                                  p["firmware"], min(v) if n else "", max(v) if n else "",
                                  reason or "kept"))
                if reason:
                    totals["non_operating_records_in_dropped_files"] += p["non_operating"]
                    dropped.append((cruise, fileset, rel, reason))
                    continue
                name = f"{cruise}_{stamp}"
                hashes[digest] = name
                ppath = sample_root / PRIMARY / f"{name}.i32"
                ppath.write_bytes(pbytes)
                vmin, vmax = min(v), max(v)
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=PRIMARY,
                    sample_path=str(ppath.relative_to(root)), role="primary",
                    numeric_kind="int", bit_width=32, endianness="little",
                    element_size_bytes=4, sample_size_bytes=len(pbytes), value_count=n,
                    min=vmin, max=vmax, sha256=digest,
                    cruise_id=cruise, fileset_id=fileset, source_member=rel,
                    source_md5=want[rel][1], first_time=p["first_time"], last_time=p["last_time"],
                    firmware=p["firmware"]))
                totals["primary_samples"] += 1
                totals["primary_values"] += n
                totals["primary_bytes"] += len(pbytes)
                totals["malformed_lines"] += p["malformed"]
                totals["checksum_failures"] += p["checksum_fail"]
                totals["non_operating_records"] += p["non_operating"]
                totals["backwards_steps"] += p["backwards"]
                totals["values_outside_int16"] += sum(1 for x in v if x < -32768 or x > 32767)
                totals["global_min"] = vmin if totals["global_min"] is None else min(totals["global_min"], vmin)
                totals["global_max"] = vmax if totals["global_max"] is None else max(totals["global_max"], vmax)
        if seen != set(want):
            raise SystemExit(f"{bag.name}: missing members {sorted(set(want) - seen)[:3]}")
        print(f"bag {cruise}/{fileset} members={len(seen)} kept_total={totals['primary_samples']}",
              flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tdata_lines\tvalid_records\tmalformed_lines\t"
                 "checksum_failures\tnon_operating_records\tstatus_counts\tbackwards_time_steps\tcruise_header\tfirmware\tmin\tmax\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with (filtered / "dropped_files.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\treason\n")
        for r in dropped:
            fh.write("\t".join(r) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    totals.update(source_members=len(file_rows), dropped_members=len(dropped),
                  median_primary_values=counts[len(counts) // 2] if counts else 0,
                  fraction_outside_int16=round(totals["values_outside_int16"] / max(1, totals["primary_values"]), 4))
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
