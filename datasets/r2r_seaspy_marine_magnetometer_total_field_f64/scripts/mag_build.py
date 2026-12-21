#!/usr/bin/env python3
"""Build SeaSPY total-field samples from the validated R2R bags.

For every pinned daily raw log member (read by streaming the bag with
tarfile 'r|gz'; nothing is extracted to disk), every complete SeaSPY
transceiver reading matching r2r_bag.RECORD_RE

    *YY.DDD/hh:mm:ss.s F:FFFFFF.FFF S:SSS D:+DDD.Dm  L0 MMMMms Q:QQ

is considered, in file order. A reading is kept iff its signal quality is
exactly Q:99 (the transceiver's maximum) and 15,000.000 <= F <= 75,000.000
nT. Everything else is dropped: lock failures (F:000000.000), truncated
records ('F:060 X:...', 'F:000'), serial-noise-corrupted records, startup
self-test lines, readings with Q < 99. Gradiometer 'F['/'R[' records never
match (none occur in the pinned bags; occurrences are counted).

Kept F strings become IEEE-754 float64 (correctly rounded decimal parse),
little-endian, one sample file per daily log. Whole files are dropped when
they keep fewer than 1,000 readings or a constant field. Values are never
clipped, resampled, de-duplicated or gap-filled.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import shutil
import statistics
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

DATASET_ID = "r2r_seaspy_marine_magnetometer_total_field_f64"
PRIMARY = "seaspy_total_field_nt_f64"
MIN_VALUES = 1000
F_MIN, F_MAX = 15000.0, 75000.0
SUFFIXES = (".raw", ".Raw")


def parse_member(raw: bytes) -> dict:
    values = array.array("d")
    n_rec = q_bad = out_of_range = 0
    times = []
    meas_ms: dict[int, int] = {}
    for m in r2r_bag.RECORD_RE.finditer(raw):
        n_rec += 1
        yy, ddd, hh, mi, ss, ds, f, _s, _d, _l, ms, q = m.groups()
        times.append(int(ddd) * 86400 + int(hh) * 3600 + int(mi) * 60 + int(ss) + int(ds) / 10)
        if q != b"99":
            q_bad += 1
            continue
        v = float(f)
        if not (F_MIN <= v <= F_MAX):
            out_of_range += 1
            continue
        values.append(v)
        meas_ms[int(ms)] = meas_ms.get(int(ms), 0) + 1
    deltas = [round(b - a, 1) for a, b in zip(times, times[1:]) if b > a]
    cadence = statistics.median(deltas) if deltas else 0.0
    return dict(values=values, f_occurrences=raw.count(b" F:"), complete_records=n_rec,
                q_below_99=q_bad, out_of_range=out_of_range,
                gradiometer_markers=raw.count(b"F[") + raw.count(b"R["),
                cadence_s=cadence,
                measurement_ms_mode=max(meas_ms, key=meas_ms.get) if meas_ms else 0)


def drop_reason(p: dict) -> str:
    if len(p["values"]) < MIN_VALUES:
        return f"fewer_than_{MIN_VALUES}_valid:{len(p['values'])}"
    if min(p["values"]) == max(p["values"]):
        return "constant_field"
    return ""


def le_bytes(arr: array.array) -> bytes:
    if sys.byteorder != "little":
        arr = array.array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def load_tsv(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def sample_name(cruise: str, rel: str) -> str:
    base = rel.split("/", 1)[1]
    for suf in SUFFIXES:
        if base.endswith(suf):
            base = base[: -len(suf)]
    return f"{cruise}_{base}"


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
    totals = dict(primary_samples=0, primary_values=0, primary_bytes=0, complete_records=0,
                  q_below_99=0, out_of_range=0, gradiometer_markers=0)
    for src in sources:
        cruise, fileset, fmt = src["cruise_id"], src["fileset_id"], src["format_id"]
        want = pinned[(cruise, fileset)]
        bag = bag_dir / f"{cruise}_{fileset}_magnetometer.tar.gz"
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
                if rel not in want:
                    raise SystemExit(f"{bag.name}: unpinned member {rel}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != want[rel]:
                    raise SystemExit(f"{bag.name}: {rel} size/md5 mismatch")
                seen.add(rel)
                p = parse_member(raw)
                reason = drop_reason(p)
                n = len(p["values"])
                file_rows.append((cruise, fileset, fmt, rel, len(raw), p["f_occurrences"],
                                  p["complete_records"], p["q_below_99"], p["out_of_range"], n,
                                  p["gradiometer_markers"], p["cadence_s"], reason or "kept"))
                totals["complete_records"] += p["complete_records"]
                totals["q_below_99"] += p["q_below_99"]
                totals["out_of_range"] += p["out_of_range"]
                totals["gradiometer_markers"] += p["gradiometer_markers"]
                if reason:
                    continue
                pbytes = le_bytes(p["values"])
                ppath = sample_root / PRIMARY / f"{sample_name(cruise, rel)}.f64"
                ppath.write_bytes(pbytes)
                stored = p["values"]  # the float64 values exactly as written
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=PRIMARY,
                    sample_path=str(ppath.relative_to(root)), role="primary",
                    numeric_kind="float", bit_width=64, float_format="ieee754", endianness="little",
                    element_size_bytes=8, sample_size_bytes=len(pbytes), value_count=n,
                    min=min(stored), max=max(stored),
                    sha256=hashlib.sha256(pbytes).hexdigest(),
                    cruise_id=cruise, fileset_id=fileset, r2r_format_id=fmt,
                    device_model=src["device_model"], source_member=rel,
                    source_md5=want[rel][1], complete_records=p["complete_records"],
                    cadence_s_median=p["cadence_s"], measurement_ms_mode=p["measurement_ms_mode"]))
                totals["primary_samples"] += 1
                totals["primary_values"] += n
                totals["primary_bytes"] += len(pbytes)
        if seen != set(want):
            raise SystemExit(f"{bag.name}: missing members {sorted(set(want) - seen)[:3]}")
        print(f"bag {cruise}/{fileset} members={len(seen)} kept_total={totals['primary_samples']}",
              flush=True)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered / "file_decisions.tsv").open("w") as fh:
        fh.write("cruise_id\tfileset_id\tformat_id\tmember\tsize_bytes\tf_occurrences\tcomplete_records\t"
                 "q_below_99\tout_of_range\tkept_values\tgradiometer_markers\tcadence_s_median\tdecision\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    vals = sorted(r["value_count"] for r in index_rows)
    totals.update(source_members=len(file_rows),
                  dropped_members=sum(1 for r in file_rows if r[-1] != "kept"),
                  median_primary_values=vals[len(vals) // 2] if vals else 0,
                  min_primary_values=vals[0] if vals else 0,
                  max_primary_values=vals[-1] if vals else 0)
    (filtered / "build_stats.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n")
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
