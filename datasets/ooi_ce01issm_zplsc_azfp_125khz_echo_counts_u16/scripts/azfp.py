#!/usr/bin/env python3
"""ASL AZFP (OOI ZPLSC-C) hourly .01A parser, validator and sample builder.

Record layout (ASL AZFP data file, as parsed by the OOI mi-dataset zplsc_c
parser and echopype's convert/parse_azfp.py): a 124-byte big-endian header
  '>HHHHIHHHHHHH4H4H4H4HHHHHHH4BHBBB4BB4H4H4HH5H2H'
  0 profile_flag (0xFD02)  1 profile_number  2 serial_number  3 ping_status
  4 burst_int  5..11 year month day hour minute second hundredths
  12..15 dig_rate[4]  16..19 lockout_index[4]  20..23 num_bins[4]
  24..27 range_samples_per_bin[4]  28 ping_per_profile  29 avg_pings
  30 num_acq_pings  31 ping_period  32 first_ping  33 last_ping
  34..37 data_type[4] (0 = raw uint16 counts)  38 data_error  39 phase
  40 overrun  41 num_chan  42..45 gain[4]  46 spare_chan
  47..50 pulse_length[4] (us)  51..54 board_num[4]  55..58 frequency[4] (kHz)
  59 sensor_flag  60..64 ancillary[5]  65..66 ad[2]
followed, for raw data_type 0, by num_chan blocks of num_bins big-endian
uint16 counts, channel (board) order.

The recipe keeps channel index 1 (board 1, frequency 125 kHz) of every
record and writes it little-endian, records in file order.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
from array import array

HDR = struct.Struct(">HHHHIHHHHHHH4H4H4H4HHHHHHH4BHBBB4BB4H4H4HH5H2H")
assert HDR.size == 124
FLAG = 0xFD02
NBINS = 2650
NCHAN = 4
REC = 124 + NCHAN * NBINS * 2  # 21,324
NREC = 240
FILE_SIZE = NREC * REC  # 5,117,760
CH = 1  # 125 kHz
# Pinned setting key (every record of every selected file must match):
EXPECT = {
    "profile_flag": (0, FLAG),
    "burst_int": (4, 900),
    "dig_rate": (slice(12, 16), (64000,) * 4),
    "lockout_index": (slice(16, 20), (0,) * 4),
    "num_bins": (slice(20, 24), (NBINS,) * 4),
    "range_samples_per_bin": (slice(24, 28), (1,) * 4),
    "ping_per_profile": (28, 60),
    "avg_pings": (29, 0),
    "ping_period": (31, 3),
    "data_type": (slice(34, 38), (0,) * 4),
    "num_chan": (41, NCHAN),
    "pulse_length": (slice(47, 51), (1000,) * 4),
    "board_num": (slice(51, 55), (0, 1, 2, 3)),
    "frequency": (slice(55, 59), (38, 125, 200, 455)),
}
# Quality rule (applied identically by verify_azfp.py):
MAX_SAT_FRACTION = 0.30   # share of 65535 (log-amp saturation)
MIN_MEDIAN = 16000        # in-air / noise-only files sit at ~9,000-9,500
DATASET_ID = "ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16"
SERIES_ID = "azfp_125khz_echo_counts_u16"


def check_header(v, serial, ymdh, idx):
    for name, (key, want) in EXPECT.items():
        got = v[key]
        if got != want:
            raise ValueError(f"record {idx}: {name}={got} expected {want}")
    if v[2] != serial:
        raise ValueError(f"record {idx}: serial {v[2]} expected {serial}")
    if v[5:8] != ymdh[:3]:
        raise ValueError(f"record {idx}: date {v[5:8]} not file date {ymdh[:3]}")
    if not (v[8] == ymdh[3] or (idx > 0 and v[8] == (ymdh[3] + 1) % 24 and v[9] < 10)):
        raise ValueError(f"record {idx}: hour {v[8]} not file hour {ymdh[3]}")
    if not (0 <= v[9] < 60 and 0 <= v[10] < 60 and 0 <= v[11] < 100):
        raise ValueError(f"record {idx}: bad time {v[8:12]}")


def parse_name(filename):
    if len(filename) != 12 or not filename.endswith(".01A") or not filename[:8].isdigit():
        raise ValueError(f"bad file name {filename}")
    yy, mm, dd, hh = (int(filename[i:i + 2]) for i in (0, 2, 4, 6))
    return (2000 + yy, mm, dd, hh)


def decode(data, serial, filename):
    """Validate a whole file; return the 125 kHz channel as array('H') (native order)."""
    if len(data) != FILE_SIZE:
        raise ValueError(f"size {len(data)} != {FILE_SIZE}")
    ymdh = parse_name(filename)
    out = array("H")
    last_t = None
    for i in range(NREC):
        off = i * REC
        v = HDR.unpack_from(data, off)
        check_header(v, serial, ymdh, i)
        t = (v[8] - ymdh[3]) % 24 * 360000 + v[9] * 6000 + v[10] * 100 + v[11]
        if last_t is not None and t < last_t:
            raise ValueError(f"record {i}: time goes backwards")
        last_t = t
        start = off + 124 + CH * NBINS * 2
        block = array("H")
        block.frombytes(data[start:start + NBINS * 2])
        if sys.byteorder == "little":
            block.byteswap()
        out.extend(block)
    return out


def stats(values):
    n = len(values)
    s = sorted(values)
    return {
        "value_count": n,
        "min": s[0],
        "max": s[-1],
        "median": s[n // 2],
        "p01": s[n // 100],
        "p99": s[(99 * n) // 100],
        "sat_fraction": s.count(65535) / n if s[-1] == 65535 else 0.0,
        "distinct": len(set(s)),
    }


def quality_ok(st):
    return st["sat_fraction"] <= MAX_SAT_FRACTION and st["median"] >= MIN_MEDIAN and st["distinct"] >= 1000


def read_sources(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sample_name(row):
    return f"{row['deployment']}_{row['filename'][:8]}.bin"


def cmd_check_file(a):
    data = open(a.file, "rb").read()
    vals = decode(data, int(a.serial), os.path.basename(a.file))
    st = stats(vals)
    print(f"ok file={os.path.basename(a.file)} median={st['median']} sat={st['sat_fraction']:.4f} distinct={st['distinct']}")


def cmd_build(a):
    data_root = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    plan = {r["filename"] + "@" + r["deployment"]: r for r in read_sources(os.path.join(dl, "download_plan.tsv"))}
    rows = read_sources(a.sources)
    index_rows, per_file, excluded = [], [], []
    total_bytes = 0
    for row in rows:
        key = row["filename"] + "@" + row["deployment"]
        if key not in plan:
            raise SystemExit(f"{key} missing from download_plan.tsv")
        path = os.path.join(dl, row["deployment"], row["filename"])
        data = open(path, "rb").read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != plan[key]["sha256"]:
            raise SystemExit(f"sha256 mismatch {path}")
        if row.get("sha256") and digest != row["sha256"]:
            raise SystemExit(f"pinned sources.tsv sha256 mismatch {path}")
        vals = decode(data, int(row["serial"]), row["filename"])
        st = stats(vals)
        rec = {"deployment": row["deployment"], "filename": row["filename"], **st}
        if not quality_ok(st):
            rec["excluded"] = True
            excluded.append(rec)
            print(f"exclude {key} median={st['median']} sat={st['sat_fraction']:.4f} distinct={st['distinct']}")
            per_file.append(rec)
            continue
        if sys.byteorder != "little":
            vals.byteswap()
        payload = vals.tobytes()
        name = sample_name(row)
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(payload)
        total_bytes += len(payload)
        per_file.append(rec)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "shape": [NREC, NBINS],
            "axes": ["ping", "range_bin"],
            "deployment": row["deployment"],
            "serial": int(row["serial"]),
            "source_file": row["filename"],
            "source_url": row["url"],
            "source_sha256": plan[key]["sha256"],
            "min": st["min"],
            "max": st["max"],
            "median": st["median"],
            "sat_fraction": round(st["sat_fraction"], 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        print(f"sample {name} median={st['median']} sat={st['sat_fraction']:.4f} distinct={st['distinct']}")
    if len(index_rows) < 100:
        raise SystemExit(f"only {len(index_rows)} samples pass the quality rule")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sats = [r["sat_fraction"] for r in per_file if not r.get("excluded")]
    summary = {
        "files": len(rows),
        "samples": len(index_rows),
        "excluded": [(r["deployment"], r["filename"]) for r in excluded],
        "total_size_bytes": total_bytes,
        "sat_fraction_mean": sum(sats) / len(sats),
        "sat_fraction_max": max(sats),
        "per_file": per_file,
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print(f"samples={len(index_rows)} excluded={len(excluded)} total_size_bytes={total_bytes} "
          f"sat_mean={summary['sat_fraction_mean']:.4f} sat_max={summary['sat_fraction_max']:.4f}")


def synth_file(serial, ymdh, seed):
    """Build a synthetic valid .01A file; returns (bytes, expected 125 kHz values)."""
    y, mo, d, h = ymdh
    buf = bytearray()
    exp = []
    x = seed
    for i in range(NREC):
        sec = 5 * 60 + i * 3
        v = [FLAG, 1, serial, 0, 900, y, mo, d, h, sec // 60, sec % 60, 0]
        v += [64000] * 4 + [0] * 4 + [NBINS] * 4 + [1] * 4
        v += [60, 0, i % 60 + 1, 3, i, i]
        v += [0, 0, 0, 0, 0, 0, 0, NCHAN, 0, 0, 0, 0, 0]
        v += [1000] * 4 + [0, 1, 2, 3] + [38, 125, 200, 455] + [0] + [0] * 5 + [0] * 2
        buf += HDR.pack(*v)
        for ch in range(NCHAN):
            vals = []
            for _ in range(NBINS):
                x = (x * 1103515245 + 12345) & 0x7FFFFFFF
                vals.append((x >> 8) & 0xFFFF)
            if ch == CH:
                exp.extend(vals)
            buf += struct.pack(">%dH" % NBINS, *vals)
    return bytes(buf), exp


def cmd_selftest(_a):
    data, exp = synth_file(55078, (2018, 10, 1, 5), 7)
    got = decode(data, 55078, "18100105.01A")
    assert list(got) == exp, "channel extraction mismatch"
    le = got.tobytes() if sys.byteorder == "little" else None
    if le is not None:
        assert struct.unpack("<4H", le[:8]) == tuple(exp[:4])
    # Big-endian byte order check on a known value.
    assert struct.unpack_from(">H", data, 124 + NBINS * 2)[0] == exp[0]
    for bad, msg in (
        (data[:-2], "size"),
        (data[:0] + struct.pack(">H", 0xFD03) + data[2:], "flag"),
        # num_bins[2] of record 1 sits at byte REC + 46
        (data[:REC + 46] + struct.pack(">H", 250) + data[REC + 48:], "num_bins"),
        # data_type[0] of the last record (byte 70 of the header) set to averaged
        (data[:(NREC - 1) * REC + 70] + b"\x01" + data[(NREC - 1) * REC + 71:], "data_type"),
    ):
        try:
            decode(bad, 55078, "18100105.01A")
        except ValueError:
            pass
        else:
            raise AssertionError(f"corrupt {msg} not rejected")
    try:
        decode(data, 55079, "18100105.01A")
    except ValueError:
        pass
    else:
        raise AssertionError("serial mismatch not rejected")
    try:
        decode(data, 55078, "18100106.01A")
    except ValueError:
        pass
    else:
        raise AssertionError("hour mismatch not rejected")
    print("selftest ok")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest")
    s.set_defaults(fn=cmd_selftest)
    s = sub.add_parser("check-file")
    s.add_argument("--file", required=True)
    s.add_argument("--serial", required=True)
    s.set_defaults(fn=cmd_check_file)
    s = sub.add_parser("build")
    s.add_argument("--repo-root", required=True)
    s.add_argument("--data-dir", required=True)
    s.add_argument("--sources", required=True)
    s.set_defaults(fn=cmd_build)
    a = p.parse_args()
    try:
        a.fn(a)
    except ValueError as e:
        print(f"invalid: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
