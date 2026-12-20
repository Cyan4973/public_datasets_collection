#!/usr/bin/env python3
"""Independent verifier for ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8.

Does not import the build parser. Re-walks each source GRIB2 message with its
own section scanner, re-checks the key template fields, takes section 7 as the
uint8 codes and compares them byte-for-byte with the emitted sample. Also checks
index fields, manifest totals, the scope (every 00z/12z run of the window is
either present or logged missing), ordering, duplicates, and degeneracy
(constant fields, few distinct codes, one dominant code, codes above 200).

Usage: verify_tpg1.py <data_root> <manifest.toml>
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8"
SERIES_ID = "tpg1_0_24h_probability_codes_u8"
NPTS = 405900
MSG_LEN = 406133
FIRST_RUN = dt.datetime(2023, 1, 18, 0)
LAST_RUN = dt.datetime(2023, 6, 27, 0)
MIN_RUNS = 280
MIN_DISTINCT = 150
MAX_TOP_SHARE = 0.65


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def sections_of(buf: bytes) -> dict[int, tuple[int, int]]:
    """Return {section_number: (start, length)} for a single-field GRIB2 message."""
    if buf[:4] != b"GRIB" or buf[7] != 2 or int.from_bytes(buf[8:16], "big") != len(buf):
        fail("bad GRIB2 indicator section")
    out: dict[int, tuple[int, int]] = {}
    pos = 16
    while buf[pos:pos + 4] != b"7777":
        length = int.from_bytes(buf[pos:pos + 4], "big")
        num = buf[pos + 4]
        if num in out or length < 5:
            fail(f"bad or repeated section {num}")
        out[num] = (pos, length)
        pos += length
        if pos > len(buf) - 4:
            fail("section overrun")
    if pos != len(buf) - 4:
        fail("trailing bytes after 7777")
    return out


def signmag(raw: int, bits: int) -> int:
    top = 1 << (bits - 1)
    return -(raw - top) if raw & top else raw


def main() -> None:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    if len(manifest["series"]) != 1 or manifest["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    series = manifest["series"][0]

    dl = data_root / "downloads" / DATASET_ID
    plan = {}
    for line in (dl / "messages.tsv").read_text().splitlines()[1:]:
        run_id, offset, length, sha, url = line.split("\t")
        plan[run_id] = (int(offset), int(length), sha, url)
    missing = {}
    for line in (dl / "missing_runs.tsv").read_text().splitlines()[1:]:
        run_id, reason = line.split("\t")
        missing[run_id] = reason

    # Scope: every 00z/12z run in the window is present or explicitly logged missing.
    calendar = []
    t = FIRST_RUN
    while t <= LAST_RUN:
        calendar.append(t.strftime("%Y%m%d_%Hz"))
        t += dt.timedelta(hours=12)
    if set(plan) & set(missing):
        fail("a run is both present and missing")
    if set(plan) | set(missing) != set(calendar):
        fail(f"window not fully accounted: extra={sorted(set(plan) | set(missing) - set(calendar))} "
             f"unaccounted={sorted(set(calendar) - set(plan) - set(missing))}")
    if len(plan) < MIN_RUNS:
        fail(f"only {len(plan)} runs present (< {MIN_RUNS})")

    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    ordered = [r for r in calendar if r in plan]
    if [r["run_id"] for r in rows] != ordered:
        fail("index runs do not match the downloaded message set in (date, 00z, 12z) order")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{r}.bin" for r in plan):
        fail("sample directory contents differ from the index")

    seen = set()
    total_bytes = 0
    zero_shares, top_shares, distincts = [], [], []
    for row in rows:
        run_id = row["run_id"]
        date, hz = run_id.split("_")
        hour = int(hz[:2])
        offset, length, sha, url = plan[run_id]
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{run_id}.bin",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": NPTS, "value_count": NPTS,
            "source_message_sha256": sha, "source_byte_offset": offset, "source_byte_length": length,
        }
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{run_id}: index {k}={row.get(k)!r} expected {v!r}")

        src = (dl / "grib" / f"{run_id}.grib2").read_bytes()
        if len(src) != MSG_LEN or length != MSG_LEN or hashlib.sha256(src).hexdigest() != sha:
            fail(f"{run_id}: source message size/hash mismatch")
        if src[6] != 0:
            fail(f"{run_id}: discipline != 0")
        sec = sections_of(src)
        s1 = src[sec[1][0]:sec[1][0] + sec[1][1]]
        if int.from_bytes(s1[5:7], "big") != 98 or s1[20] != 8:
            fail(f"{run_id}: section 1 is not ECMWF / event probability")
        if f"{int.from_bytes(s1[12:14], 'big'):04d}{s1[14]:02d}{s1[15]:02d}" != date or s1[16] != hour:
            fail(f"{run_id}: section 1 reference time mismatch")
        s3 = src[sec[3][0]:sec[3][0] + sec[3][1]]
        if (int.from_bytes(s3[12:14], "big"), int.from_bytes(s3[30:34], "big"), int.from_bytes(s3[34:38], "big")) \
                != (0, 900, 451):
            fail(f"{run_id}: section 3 is not template 3.0 900x451")
        s4 = src[sec[4][0]:sec[4][0] + sec[4][1]]
        if (int.from_bytes(s4[7:9], "big"), s4[9], s4[10], s4[11], int.from_bytes(s4[18:22], "big"),
                s4[36], s4[37], int.from_bytes(s4[38:42], "big"), s4[59], int.from_bytes(s4[62:66], "big")) \
                != (9, 1, 52, 5, 0, 3, 0, 1, 1, 24):
            fail(f"{run_id}: section 4 is not template 4.9 P(tp > 1 mm) over 0-24 h")
        s5 = src[sec[5][0]:sec[5][0] + sec[5][1]]
        R = struct.unpack(">f", s5[11:15])[0]
        E = signmag(int.from_bytes(s5[15:17], "big"), 16)
        D = signmag(int.from_bytes(s5[17:19], "big"), 16)
        if (int.from_bytes(s5[5:9], "big"), int.from_bytes(s5[9:11], "big"), s5[19], R, E, D) \
                != (NPTS, 0, 8, 0.0, -1, 0):
            fail(f"{run_id}: section 5 is not template 5.0 / 8 bits / R=0 E=-1 D=0")
        s6 = src[sec[6][0]:sec[6][0] + sec[6][1]]
        if s6[5] != 255:
            fail(f"{run_id}: bitmap present")
        start7, len7 = sec[7]
        if len7 != 5 + NPTS:
            fail(f"{run_id}: section 7 length {len7}")
        payload = src[start7 + 5:start7 + len7]

        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != payload:
            fail(f"{run_id}: sample is not the section 7 payload")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sample_sha256"] or digest in seen:
            fail(f"{run_id}: sample hash mismatch or duplicate sample")
        seen.add(digest)

        counts = collections.Counter(sample)
        cmin, cmax = min(sample), max(sample)
        top_share = counts.most_common(1)[0][1] / NPTS
        if (row["code_min"], row["code_max"], row["distinct_codes"]) != (cmin, cmax, len(counts)):
            fail(f"{run_id}: code statistics mismatch")
        if cmax > 200:
            fail(f"{run_id}: code {cmax} above 200 (probability > 100 %)")
        if cmax == cmin or len(counts) < MIN_DISTINCT:
            fail(f"{run_id}: degenerate field ({len(counts)} distinct codes)")
        if top_share > MAX_TOP_SHARE:
            fail(f"{run_id}: one code covers {top_share:.1%} of the field")
        zero_shares.append(counts[0] / NPTS)
        top_shares.append(top_share)
        distincts.append(len(counts))
        total_bytes += len(sample)

    if series["sample_count"] != len(rows):
        fail(f"manifest sample_count {series['sample_count']} != realized {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != realized {total_bytes}")
    print(f"verified samples={len(rows)} bytes={total_bytes} missing_runs={len(missing)} "
          f"zero_share={min(zero_shares):.3f}..{max(zero_shares):.3f} top_share_max={max(top_shares):.3f} "
          f"distinct={min(distincts)}..{max(distincts)}")
    shown = sorted(missing)
    print(f"missing ({len(shown)}): {shown if len(shown) <= 40 else shown[:40] + ['...']}")


if __name__ == "__main__":
    main()
