#!/usr/bin/env python3
"""Build R/V Endeavor Knudsen 320B/R singlebeam water-depth samples (uint16
centimetres) from the pinned R2R singlebeam bags.

For every pinned NOAA SCS log member data/SingleBeam-Knudsen-PKEL99_<stamp>.Raw
(read by streaming the bag with tarfile 'r|gz'; nothing is extracted):

* each non-empty line (CRLF tolerated) must have the SCS date,time prefix and
  the 12-field NOAA SCS format-100171 sentence
  '$PKEL99,<HF label>,<HF depth>,<HF flag>,<HF draft>,<LF label>,<LF depth>,<LF flag>,<LF draft>,<sound speed>'.
  The HF slot is either empty or carries another channel ('3.5kHz',
  '50.0kHz'); it is never emitted. Anything else is 'malformed'.
* the 12 kHz (LF) slot is the recipe's quantity. A line whose sound speed is
  not '1500', or whose LF slot is in use with a label other than '12.0kHz' or
  a draft other than '5.00', is a 'config_mismatch'. One such line drops the
  whole file: the recipe never mixes echosounder configurations.
* a line with an empty LF slot and an HF channel in use ('lf_off': the 12 kHz
  channel was not pinging) is skipped and counted, like a no-detect gap.
* the LF depth text must be empty or digits '.' exactly two digits; anything
  else (e.g. one or three decimals) is 'bad_depth_text'. The LF flag must be
  '0' or '1' ('bad_flag' otherwise).
* kept rows: LF flag '0' and a non-empty LF depth other than 0.00. Rows with
  flag '1' (no bottom detect), an empty depth, or depth 0.00 are skipped and
  counted (not rejections, not filled).
* the value is converted from the decimal text with integer arithmetic only:
  int(whole) * 100 + int(two_decimals) centimetres.

Whole files are dropped (never clipped, never thinned) when: any
config_mismatch line; more than 1% rejected non-empty lines (malformed,
bad_depth_text, bad_flag); any kept depth above 65535 cm (uint16 overflow:
deep-water and spurious deep detects); fewer than 1,000 kept values; a
constant value; or one value holding at least 80% of the kept values (berth
days).

Overlap rule (as in the accepted Endeavor speed-log recipe): members that
share a file date (YYYYMMDD in the member name) form a group. Within a group,
members passing the per-file rules are considered by descending kept-value
count (ties: earlier bag, then member name); a member is dropped when any of
its kept-line timestamps already belongs to a kept member of the group.
"""
from __future__ import annotations

import argparse
import array
import collections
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

DATASET_ID = "r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16"
PRIMARY = "water_depth_below_transducer_cm_u16"
MEMBER_PREFIX = "data/SingleBeam-Knudsen-PKEL99_"
MIN_RECORDS = 1000
MAX_REJECT_FRACTION = 0.01
MAX_MODE_FRACTION = 0.80
U16_MAX = 65535
LINE_RE = re.compile(
    rb"(\d\d)/(\d\d)/(\d{4}),(\d\d:\d\d:\d\d\.\d+),\$PKEL99,"
    rb"(?:,,,|(\d+\.\d+kHz),([^,]*),([^,]*),([^,]*)),"  # HF slot: empty or another channel
    rb"([^,]*),([^,]*),([^,]*),([^,]*),([^,]*)",          # LF slot + sound speed
    re.ASCII)
DEPTH_RE = re.compile(rb"(\d+)\.(\d\d)", re.ASCII)
CATEGORIES = ("malformed", "config_mismatch", "bad_depth_text", "bad_flag")


def parse_member(raw: bytes, file_date: bytes, want_stamps: bool) -> dict:
    vals = array.array("l")
    stamps: list[bytes] | None = [] if want_stamps else None
    rej = dict.fromkeys(CATEGORIES, 0)
    lines = no_detect = empty_depth = zero_depth = backwards = dup_times = off_date = 0
    lf_off = dual = 0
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
        mm, dd, yyyy, clock, hf, _hd, _hf, _hdr, chan, depth, flag, draft, sspeed = m.groups()
        if sspeed != b"1500":
            rej["config_mismatch"] += 1
            continue
        if chan == depth == flag == draft == b"":
            if hf is None:
                rej["malformed"] += 1
            else:
                lf_off += 1
            continue
        if chan != b"12.0kHz" or draft != b"5.00":
            rej["config_mismatch"] += 1
            continue
        if hf is not None:
            dual += 1
        if flag not in (b"0", b"1"):
            rej["bad_flag"] += 1
            continue
        if depth == b"":
            empty_depth += 1
            continue
        dm = DEPTH_RE.fullmatch(depth)
        if not dm:
            rej["bad_depth_text"] += 1
            continue
        if flag == b"1":
            no_detect += 1
            continue
        v = int(dm.group(1)) * 100 + int(dm.group(2))
        if v == 0:
            zero_depth += 1
            continue
        vals.append(v)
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
    return dict(vals=vals, stamps=stamps, lines=lines, rejected=rej, no_detect=no_detect,
                empty_depth=empty_depth, zero_depth=zero_depth, lf_off=lf_off, dual=dual,
                backwards=backwards,
                dup_times=dup_times, off_date=off_date, first_time=first_time.decode(),
                last_time=last_time.decode())


def drop_reason(p: dict) -> str:
    if p["rejected"]["config_mismatch"]:
        return f"config_mismatch:{p['rejected']['config_mismatch']}"
    n_rej = sum(p["rejected"].values())
    if p["lines"] and n_rej > MAX_REJECT_FRACTION * p["lines"]:
        return f"rejected_fraction:{n_rej}/{p['lines']}"
    vals = p["vals"]
    if vals and max(vals) > U16_MAX:
        n_over = sum(1 for v in vals if v > U16_MAX)
        return f"over_uint16:max={max(vals)}:n_over={n_over}"
    if len(vals) < MIN_RECORDS:
        return f"fewer_than_{MIN_RECORDS}_values:{len(vals)}"
    if min(vals) == max(vals):
        return "constant_value"
    mode_v, mode_n = collections.Counter(vals).most_common(1)[0]
    if mode_n >= MAX_MODE_FRACTION * len(vals):
        return f"dominant_value:{mode_v}:{mode_n}/{len(vals)}"
    return ""


def le_u16(vals: array.array) -> bytes:
    arr = array.array("H", vals)
    if sys.byteorder != "little":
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

    parsed: dict[tuple[str, str], dict] = {}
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
    reason_counts: collections.Counter = collections.Counter()
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, lines=0,
                  no_detect_skipped=0, empty_depth_skipped=0, zero_depth_skipped=0,
                  lf_off_skipped=0, dual_channel_lines=0,
                  backwards_steps=0, duplicate_timestamps=0, off_date_values=0,
                  overlap_drops=overlap_drops,
                  **{f"rejected_{c}": 0 for c in CATEGORIES})
    for key in order:
        cruise, rel = key
        p = parsed[key]
        n = len(p["vals"])
        reason = p["reason"]
        vmax = max(p["vals"]) if n else ""
        file_rows.append((cruise, p["fileset"], rel, p["lines"], n, p["no_detect"],
                          p["empty_depth"], p["zero_depth"], p["lf_off"], p["dual"],
                          *[p["rejected"][c] for c in CATEGORIES],
                          p["backwards"], p["dup_times"], p["off_date"], vmax, reason or "kept"))
        totals["lines"] += p["lines"]
        totals["no_detect_skipped"] += p["no_detect"]
        totals["empty_depth_skipped"] += p["empty_depth"]
        totals["zero_depth_skipped"] += p["zero_depth"]
        totals["lf_off_skipped"] += p["lf_off"]
        totals["dual_channel_lines"] += p["dual"]
        for c in CATEGORIES:
            totals[f"rejected_{c}"] += p["rejected"][c]
        if reason:
            dropped.append((cruise, p["fileset"], rel, reason))
            reason_counts[reason.split(":", 1)[0]] += 1
            continue
        stamp = rel[len(MEMBER_PREFIX):-len(".Raw")]
        pbytes = le_u16(p["vals"])
        ppath = sample_root / PRIMARY / f"{cruise}_{stamp}.u16"
        ppath.write_bytes(pbytes)
        stored = array.array("H")
        stored.frombytes(pbytes)
        if sys.byteorder != "little":
            stored.byteswap()
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=PRIMARY,
            sample_path=str(ppath.relative_to(root)), role="primary",
            numeric_kind="uint", bit_width=16, endianness="little",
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

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tnonempty_lines\tkept_values\tno_detect_skipped\t"
                 "empty_depth_skipped\tzero_depth_skipped\tlf_off_skipped\tdual_channel_lines\t"
                 + "\t".join(f"rejected_{c}" for c in CATEGORIES)
                 + "\tbackwards_time_steps\tduplicate_timestamps\toff_date_values\tmax_kept_cm\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with (filtered / "dropped_files.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\treason\n")
        for r in dropped:
            fh.write("\t".join(r) + "\n")
    vals = sorted(r["value_count"] for r in index_rows)
    totals.update(source_members=len(file_rows), dropped_members=len(dropped),
                  drop_reasons=dict(sorted(reason_counts.items())),
                  cruises_kept=len({r["cruise_id"] for r in index_rows}),
                  median_primary_values=vals[len(vals) // 2] if vals else 0,
                  global_min=min((r["min"] for r in index_rows), default=None),
                  global_max=max((r["max"] for r in index_rows), default=None))
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
