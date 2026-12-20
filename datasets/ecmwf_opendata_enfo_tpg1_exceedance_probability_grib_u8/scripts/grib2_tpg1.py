#!/usr/bin/env python3
"""Pure-stdlib GRIB2 reader for the ECMWF open-data 0p4-beta ENS probability
message tpg1 (P[24 h total precipitation > 1 mm]), window 0-24 h.

Subcommands
  pick-index <index_file> <yyyymmdd> <hh>
      Validate an ECMWF open-data JSON-lines .index file of a *-240h-enfo-ep
      file and print "<offset> <length>" for the single line with
      param=tpg1 and step="0-24".
  check <grib_file> <yyyymmdd> <hh>
      Fully parse one GRIB2 message and assert the pinned layout (used by
      download.sh to reject semantically invalid payloads).
  build <data_dir> <dataset_id>
      Emit every downloaded message's section 7 (8-bit codes) as one raw
      uint8 sample per run and write the sample index.

The parser walks sections 0-8 and asserts every structural property the recipe
depends on; any deviation is fatal.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8"
SERIES_ID = "tpg1_0_24h_probability_codes_u8"
NI, NJ = 900, 451
NPTS = NI * NJ  # 405900
MSG_LEN = 406133
BITS = 8
CODE_MAX = 200  # 100 % at 0.5 % per code


def sm16(raw: int) -> int:
    """GRIB2 sign-magnitude 16-bit integer."""
    return -(raw & 0x7FFF) if raw & 0x8000 else raw


def sm32(raw: int) -> int:
    """GRIB2 sign-magnitude 32-bit integer."""
    return -(raw & 0x7FFFFFFF) if raw & 0x80000000 else raw


class GribError(ValueError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GribError(msg)


def parse_message(buf: bytes, date: str, hour: str) -> dict:
    need(len(buf) == MSG_LEN, f"message length {len(buf)} != {MSG_LEN}")
    need(buf[:4] == b"GRIB", "missing GRIB magic")
    need(buf[-4:] == b"7777", "missing 7777 end marker")
    discipline, edition = buf[6], buf[7]
    total = struct.unpack(">Q", buf[8:16])[0]
    need(edition == 2, f"edition {edition} != 2")
    need(discipline == 0, f"discipline {discipline} != 0")
    need(total == MSG_LEN, f"section0 total length {total} != {MSG_LEN}")

    sections: dict[int, bytes] = {}
    order: list[int] = []
    pos = 16
    while pos < len(buf) - 4:
        need(pos + 5 <= len(buf) - 4, "truncated section header")
        length, num = struct.unpack(">IB", buf[pos:pos + 5])
        need(length >= 5 and pos + length <= len(buf) - 4, f"bad section {num} length {length}")
        need(num not in sections, f"repeated section {num} (multi-field message)")
        sections[num] = buf[pos:pos + length]
        order.append(num)
        pos += length
    need(pos == len(buf) - 4, "sections do not end at 7777")
    need(order in ([1, 2, 3, 4, 5, 6, 7], [1, 3, 4, 5, 6, 7]), f"unexpected section order {order}")

    # Section 1: identification.
    s1 = sections[1]
    centre = struct.unpack(">H", s1[5:7])[0]
    year = struct.unpack(">H", s1[12:14])[0]
    month, day, hh, minute, second = s1[14], s1[15], s1[16], s1[17], s1[18]
    need(centre == 98, f"originating centre {centre} != 98 (ECMWF)")
    need(s1[11] == 1, f"significance of reference time {s1[11]} != 1 (start of forecast)")
    ref = f"{year:04d}{month:02d}{day:02d}"
    need(ref == date, f"reference date {ref} != {date}")
    need((hh, minute, second) == (int(hour), 0, 0), f"reference time {hh:02d}{minute:02d}{second:02d} != {hour}0000")
    need(s1[20] == 8, f"type of data {s1[20]} != 8 (event probability)")

    # Section 3: grid, regular lat/lon 0.4 deg, 900 x 451.
    s3 = sections[3]
    need(s3[5] == 0, "grid definition source != 0")
    npts3 = struct.unpack(">I", s3[6:10])[0]
    tmpl3 = struct.unpack(">H", s3[12:14])[0]
    need(npts3 == NPTS, f"section3 points {npts3} != {NPTS}")
    need(tmpl3 == 0, f"grid template {tmpl3} != 0 (regular lat/lon)")
    need(len(s3) == 72, f"section3 length {len(s3)} != 72")
    ni, nj = struct.unpack(">II", s3[30:38])
    la1, lo1 = (sm32(v) for v in struct.unpack(">II", s3[46:54]))
    la2, lo2, di, dj = struct.unpack(">IIII", s3[55:71])
    la2, lo2 = sm32(la2), sm32(lo2)
    scan = s3[71]
    need((ni, nj) == (NI, NJ), f"grid {ni}x{nj} != {NI}x{NJ}")
    need((la1, lo1, la2, lo2) == (90000000, 180000000, -90000000, 179600000),
         f"grid corners {(la1, lo1, la2, lo2)} differ")
    need((di, dj) == (400000, 400000), f"increments {(di, dj)} != 0.4 deg")
    need(scan == 0, f"scanning mode {scan} != 0")

    # Section 4: product template 4.9 (probability forecast, statistically processed).
    s4 = sections[4]
    need(len(s4) == 71, f"section4 length {len(s4)} != 71")
    ncoord, tmpl4 = struct.unpack(">HH", s4[5:9])
    need(ncoord == 0 and tmpl4 == 9, f"product template {tmpl4} (ncoord {ncoord}) != 4.9")
    need((s4[9], s4[10]) == (1, 52), f"parameter {s4[9]}/{s4[10]} != 1/52 (total precipitation)")
    need(s4[11] == 5, f"generating process type {s4[11]} != 5 (probability forecast)")
    need(s4[17] == 1 and struct.unpack(">I", s4[18:22])[0] == 0,
         f"forecast time unit {s4[17]} value {struct.unpack('>I', s4[18:22])[0]} != 0 h")
    need(s4[22] == 1, f"first surface type {s4[22]} != 1 (ground)")
    need(s4[36] == 3, f"probability type {s4[36]} != 3 (above lower limit)")
    need(s4[37] == 0 and struct.unpack(">I", s4[38:42])[0] == 1,
         f"lower limit scale {s4[37]} value {struct.unpack('>I', s4[38:42])[0]} != 1 (1 mm)")
    end = dt.datetime(struct.unpack(">H", s4[47:49])[0], s4[49], s4[50], s4[51], s4[52], s4[53])
    start = dt.datetime(year, month, day, hh)
    need(end - start == dt.timedelta(hours=24), f"end of overall time interval {end} != reference + 24 h")
    need(s4[54] == 1, f"number of time ranges {s4[54]} != 1")
    need(s4[59] == 1, f"statistical process {s4[59]} != 1 (accumulation)")
    need(s4[61] == 1 and struct.unpack(">I", s4[62:66])[0] == 24,
         f"time range unit {s4[61]} length {struct.unpack('>I', s4[62:66])[0]} != 24 h")

    # Section 5: data representation template 5.0, simple packing, 8 bits, R=0, E=-1, D=0.
    s5 = sections[5]
    need(len(s5) == 21, f"section5 length {len(s5)} != 21")
    npts5, tmpl5 = struct.unpack(">IH", s5[5:11])
    need(npts5 == NPTS, f"section5 points {npts5} != {NPTS}")
    need(tmpl5 == 0, f"data representation template {tmpl5} != 0 (simple packing)")
    ref_value = struct.unpack(">f", s5[11:15])[0]
    bin_scale = sm16(struct.unpack(">H", s5[15:17])[0])
    dec_scale = sm16(struct.unpack(">H", s5[17:19])[0])
    nbits = s5[19]
    need(ref_value == 0.0, f"reference value R {ref_value!r} != 0.0")
    need(bin_scale == -1, f"binary scale E {bin_scale} != -1")
    need(dec_scale == 0, f"decimal scale D {dec_scale} != 0")
    need(nbits == BITS, f"bits per value {nbits} != {BITS}")
    need(s5[20] == 0, f"type of original values {s5[20]} != 0 (floating point)")

    # Section 6: no bitmap.
    s6 = sections[6]
    need(len(s6) == 6 and s6[5] == 255, f"bitmap indicator {s6[5] if len(s6) > 5 else None} != 255")

    # Section 7: one byte per grid point.
    s7 = sections[7]
    need(len(s7) == 5 + NPTS, f"section7 length {len(s7)} != {5 + NPTS}")
    codes = bytes(s7[5:])
    cmax = max(codes)
    need(cmax <= CODE_MAX, f"code_max {cmax} > {CODE_MAX} (probability above 100 %)")
    return {"codes": codes, "has_section2": 2 in sections}


def pick_index(index_file: str, date: str, hour: str) -> None:
    hits = []
    lines = 0
    for raw in Path(index_file).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        lines += 1
        rec = json.loads(raw)  # malformed JSON (e.g. an XML error page) is fatal
        need(isinstance(rec, dict) and "_offset" in rec and "_length" in rec, "index line lacks _offset/_length")
        if rec.get("param") == "tpg1" and rec.get("step") == "0-24":
            hits.append(rec)
    need(lines >= 200, f"index has only {lines} lines")
    need(len(hits) == 1, f"expected exactly one tpg1 / 0-24 line, found {len(hits)}")
    rec = hits[0]
    expect = {"domain": "g", "date": date, "time": f"{hour}00", "class": "od", "type": "ep",
              "stream": "enfo", "levtype": "sfc", "expver": "0001"}
    for key, val in expect.items():
        need(rec.get(key) == val, f"index {key}={rec.get(key)!r} != {val!r}")
    need(int(rec["_length"]) == MSG_LEN, f"index _length {rec['_length']} != {MSG_LEN}")
    print(int(rec["_offset"]), int(rec["_length"]))


def check(grib_file: str, date: str, hour: str) -> None:
    info = parse_message(Path(grib_file).read_bytes(), date, hour)
    codes = info["codes"]
    print(f"ok run={date}_{hour}z code_min={min(codes)} code_max={max(codes)}")


def build(data_dir: str, dataset_id: str) -> None:
    root = Path(data_dir)
    dl = root / "downloads" / dataset_id
    plan_path = dl / "messages.tsv"
    need(plan_path.is_file(), f"missing {plan_path}; run download.sh")
    rows = []
    for line in plan_path.read_text().splitlines()[1:]:
        run_id, offset, length, sha256, url = line.split("\t")
        rows.append((run_id, int(offset), int(length), sha256, url))
    need(rows, "messages.tsv is empty")
    need([r[0] for r in rows] == sorted(r[0] for r in rows), "messages.tsv not sorted by run")
    out_dir = root / "samples" / dataset_id / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    idx_dir = root / "index" / dataset_id
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = root / "filtered" / dataset_id
    filt_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    seen = set()
    for run_id, offset, length, sha256, url in rows:
        date, hz = run_id.split("_")
        hour = hz[:2]
        src = dl / "grib" / f"{run_id}.grib2"
        buf = src.read_bytes()
        need(hashlib.sha256(buf).hexdigest() == sha256, f"{run_id}: source sha256 mismatch")
        codes = parse_message(buf, date, hour)["codes"]
        counts = collections.Counter(codes)
        cmin, cmax = min(codes), max(codes)
        need(cmax > cmin, f"{run_id}: constant field")
        digest = hashlib.sha256(codes).hexdigest()
        need(digest not in seen, f"{run_id}: duplicate sample")
        seen.add(digest)
        rel = f"samples/{dataset_id}/{SERIES_ID}/{run_id}.bin"
        (root / rel).write_bytes(codes)
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(codes),
            "value_count": len(codes),
            "sample_shape": [NJ, NI],
            "sample_axes": ["latitude_north_to_south", "longitude_eastward_from_180"],
            "run_id": run_id,
            "run_date": date,
            "run_time_utc": f"{hour}:00",
            "accumulation_window_hours": "0-24",
            "threshold_mm": 1,
            "grib_reference_value_R": 0.0,
            "grib_binary_scale_E": -1,
            "grib_decimal_scale_D": 0,
            "grib_bits_per_value": 8,
            "physical_value_formula": "probability_percent = X * 0.5",
            "code_min": cmin,
            "code_max": cmax,
            "distinct_codes": len(counts),
            "share_code_0": round(counts[0] / len(codes), 6),
            "share_code_200": round(counts[CODE_MAX] / len(codes), 6),
            "source_url": url,
            "source_byte_offset": offset,
            "source_byte_length": length,
            "source_message_sha256": sha256,
            "sample_sha256": digest,
        })
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "run_stats.tsv", "w") as fh:
        fh.write("run_id\tcode_min\tcode_max\tdistinct_codes\tshare_code_0\tshare_code_200\n")
        for row in index_rows:
            fh.write(f"{row['run_id']}\t{row['code_min']}\t{row['code_max']}\t{row['distinct_codes']}\t"
                     f"{row['share_code_0']}\t{row['share_code_200']}\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    print(f"built samples={len(index_rows)} bytes={total} values={sum(r['value_count'] for r in index_rows)}")


def main(argv: list[str]) -> int:
    if len(argv) == 5 and argv[1] == "pick-index":
        pick_index(argv[2], argv[3], argv[4])
    elif len(argv) == 5 and argv[1] == "check":
        check(argv[2], argv[3], argv[4])
    elif len(argv) == 4 and argv[1] == "build":
        build(argv[2], argv[3])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (GribError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
