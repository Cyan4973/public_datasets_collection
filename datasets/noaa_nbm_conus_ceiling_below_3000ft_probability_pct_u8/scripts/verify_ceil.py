#!/usr/bin/env python3
"""Independent verifier for noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8.

Re-derives every sample from the downloaded GRIB2 message with its own section walker,
a per-value bit-accumulator reader (no big-integer chunking) and a direct index mapping
for the boustrophedon rows, then requires byte equality with the built sample. Also
checks the index rows, manifest totals, the date grid / NBM v4.2 window, value domain
0..100, fill (< 80% for any single code), distinct codes, duplicates, and that the row
orientation is right (vertical neighbours in the output must be far closer than in the
un-reordered alternative).

Usage: verify_ceil.py <data_root> <manifest.toml> <plan.tsv>
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8"
SERIES_ID = "ceiling_below_914m_probability_pct_u8"
NX, NY = 2345, 1597
N = NX * NY


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def expected_dates() -> list[str]:
    # independent recomputation: Thursdays from 2024-05-16 through 2025-05-08
    d, end, out = dt.date(2024, 5, 16), dt.date(2025, 5, 8), []
    while d <= end:
        out.append(d.strftime("%Y%m%d"))
        d += dt.timedelta(weeks=1)
    if len(out) != 52 or not all("20240515" < x < "20250520" for x in out):
        fail("date grid is not 52 days inside the NBM v4.2 window")
    return out


def sections(buf: bytes) -> dict[int, bytes]:
    if buf[:4] != b"GRIB" or buf[-4:] != b"7777" or buf[7] != 2:
        fail("not a single GRIB2 message")
    if int.from_bytes(buf[8:16], "big") != len(buf):
        fail("section 0 length mismatch")
    out, pos = {}, 16
    while pos < len(buf) - 4:
        ln = int.from_bytes(buf[pos:pos + 4], "big")
        num = buf[pos + 4]
        if num in out or ln < 5:
            fail(f"bad section {num}")
        out[num] = buf[pos:pos + ln]
        pos += ln
    if pos != len(buf) - 4 or sorted(out) != [1, 3, 4, 5, 6, 7]:
        fail("section structure")
    return out


def decode(buf: bytes, date: str) -> bytes:
    s = sections(buf)
    s1, s3, s4, s5, s6, s7 = (s[k] for k in (1, 3, 4, 5, 6, 7))
    if (int.from_bytes(s1[5:7], "big"), int.from_bytes(s1[7:9], "big")) != (7, 14):
        fail(f"{date}: centre")
    if "%04d%02d%02d%02d" % (int.from_bytes(s1[12:14], "big"), s1[14], s1[15], s1[16]) != date + "12":
        fail(f"{date}: reference time")
    if s1[19] != 0:
        fail(f"{date}: production status not operational")
    if int.from_bytes(s3[12:14], "big") != 30 or (int.from_bytes(s3[30:34], "big"), int.from_bytes(s3[34:38], "big")) != (NX, NY):
        fail(f"{date}: grid")
    if s3[64] != 0x50:
        fail(f"{date}: scan mode {s3[64]:#x}")
    if int.from_bytes(s4[7:9], "big") != 5 or (s4[9], s4[10]) != (6, 13) or s4[22] != 215:
        fail(f"{date}: product is not ceiling probability (template 4.5, 6/13, surface 215)")
    if int.from_bytes(s4[18:22], "big") != 1 or s4[17] != 1:
        fail(f"{date}: forecast hour")
    if (s4[34], s4[35], s4[36], s4[37], int.from_bytes(s4[38:42], "big")) != (5, 7, 0, 2, 91450):
        fail(f"{date}: probability definition is not 5/7, P(ceiling < 914.50 m)")
    if int.from_bytes(s5[9:11], "big") != 0:
        fail(f"{date}: data template is not 5.0")
    R = struct.unpack(">f", s5[11:15])[0]
    if R != 0.0 or s5[15:19] != b"\x00\x00\x00\x00":
        fail(f"{date}: R/E/D not 0/0/0")
    nb = s5[19]
    if not 1 <= nb <= 7 or int.from_bytes(s5[5:9], "big") != N:
        fail(f"{date}: nbits {nb} / npts")
    if s6[5] != 255:
        fail(f"{date}: bitmap present")
    data = s7[5:]
    if len(data) != (N * nb + 7) // 8:
        fail(f"{date}: section 7 length")
    out = bytearray(N)
    acc = 0
    have = 0
    mask = (1 << nb) - 1
    bi = 0
    for k in range(N):
        while have < nb:
            acc = ((acc << 8) | data[bi]) & 0xFFFF
            bi += 1
            have += 8
        have -= nb
        v = (acc >> have) & mask
        r, c = divmod(k, NX)
        out[r * NX + (c if r % 2 == 0 else NX - 1 - c)] = v
    return bytes(out)


def main() -> None:
    root, manifest_path, plan_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series")
    ser = series[0]
    if (ser["role"], ser["numeric_kind"], ser["bit_width"]) != ("primary", "uint", 8):
        fail("manifest series type")

    plan = {}
    plan_dates = []
    for line in plan_path.read_text().splitlines():
        if not line.strip() or line.startswith("date\t"):
            continue
        f = line.split("\t")
        plan_dates.append(f[0])
        if f[1] != "missing":
            plan[f[0]] = f
    if plan_dates != expected_dates():
        fail("plan dates differ from the independently recomputed grid")

    idx_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if [r["sample_path"].rsplit("/", 1)[1][:-4] for r in idx_rows] != sorted(plan):
        fail("index rows do not match the present plan days in order")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != [d + ".bin" for d in sorted(plan)]:
        fail("sample directory contents differ from plan")

    seen = set()
    total = 0
    worst_top = 0.0
    for row in idx_rows:
        date = row["sample_path"].rsplit("/", 1)[1][:-4]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{date}.bin"}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{date}: index field {k}={row.get(k)!r} != {v!r}")
        msg = (root / "downloads" / DATASET_ID / "grib" / f"{date}.grib2").read_bytes()
        pf = plan[date]
        if len(msg) != int(pf[2]):
            fail(f"{date}: message length differs from plan")
        msha = hashlib.sha256(msg).hexdigest()
        if pf[5] != "-" and msha != pf[5]:
            fail(f"{date}: message sha256 differs from plan")
        if row["source_message_sha256"] != msha:
            fail(f"{date}: index message sha256")
        ref = decode(msg, date)
        sample = (root / row["sample_path"]).read_bytes()
        if sample != ref:
            fail(f"{date}: sample bytes differ from independent decode")
        if hashlib.sha256(sample).hexdigest() != row["sample_sha256"] or sample in seen:
            fail(f"{date}: sample sha / duplicate")
        seen.add(sample)
        hist = [sample.count(bytes([i])) for i in range(256)]
        present = [i for i in range(256) if hist[i]]
        if present[-1] > 100:
            fail(f"{date}: code above 100")
        if len(present) < 50:
            fail(f"{date}: only {len(present)} distinct codes")
        top = max(hist) / N
        if top >= 0.80:
            fail(f"{date}: one code covers {top:.3f}")
        if row["min"] != present[0] or row["max"] != present[-1] or row["distinct_codes"] != len(present):
            fail(f"{date}: index min/max/distinct")
        worst_top = max(worst_top, top)
        # orientation sanity on a row subsample: output rows vs the un-reordered alternative
        good = bad = 0
        for r in range(0, NY - 1, 11):
            a = sample[r * NX:(r + 1) * NX]
            b = sample[(r + 1) * NX:(r + 2) * NX]
            good += sum(abs(a[j] - b[j]) for j in range(0, NX, 5))
            bad += sum(abs(a[j] - b[NX - 1 - j]) for j in range(0, NX, 5))
        if not good * 5 < bad:
            fail(f"{date}: row orientation looks wrong (vertical diff {good} vs flipped {bad})")
        total += len(sample)
        print(f"ok {date} distinct={len(present)} zero={hist[0] / N:.4f} top={top:.4f} vdiff={good} flipped={bad}")

    if ser["sample_count"] != len(idx_rows) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(idx_rows)}/{total}")
    if len(idx_rows) < 40:
        fail("fewer than 40 samples")
    print(f"verify ok: {len(idx_rows)} samples, {total} bytes, worst single-code share {worst_top:.4f}")


if __name__ == "__main__":
    main()
