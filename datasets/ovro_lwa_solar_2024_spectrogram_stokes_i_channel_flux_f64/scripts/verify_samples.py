#!/usr/bin/env python3
"""Independent verification of the OVRO-LWA Stokes-I channel-180 samples.

Re-derives every sample from the downloaded big-endian rows with a separate
code path (own FITS card parser, slice-based byte reversal, struct decoding),
re-applies the same missing-value/degeneracy policy as build, and checks the
index, the manifest totals and the acceptance floors.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib

DATASET_ID = "ovro_lwa_solar_2024_spectrogram_stokes_i_channel_flux_f64"
SERIES_ID = "ovro_lwa_stokes_i_32mhz_flux_density_f64"
CHANNEL = 180
MAX_FLAGGED_SHARE = 0.10
SCALE_LO, SCALE_HI = 1e-3, 1e3  # median of finite non-zero values (calibration regime)
MAX_F32_EXACT_SHARE = 0.05


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def cards_of(block: bytes) -> dict[str, str]:
    out = {}
    for i in range(0, len(block), 80):
        c = block[i:i + 80].decode("ascii")
        if c.startswith("END "):
            return out
        if "=" in c[:10]:
            out[c[:8].strip()] = c[10:].split("/")[0].strip().strip("'").strip()
    fail("header without END card")
    return out


def to_le(raw: bytes) -> bytes:
    out = bytearray(len(raw))
    for k in range(8):
        out[k::8] = raw[7 - k::8]
    return bytes(out)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe", required=True)
    a = p.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    manifest = tomllib.load(open(os.path.join(a.recipe, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]

    with open(os.path.join(a.recipe, "sources.tsv"), encoding="utf-8") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(cols, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]

    index = [json.loads(l) for l in open(os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl"))]
    by_day = {r["observing_day"]: r for r in index}
    if len(by_day) != len(index):
        fail("duplicate days in index")

    expected_kept = []
    total_vals = total_bytes = total_f32 = total_finite = 0
    for src in sources:
        day = src["day"]
        hdr = open(os.path.join(dl, "headers", f"{day}.hdr"), "rb").read()
        c = cards_of(hdr)
        n = int(c["NAXIS1"])
        if (c["BITPIX"], c["NAXIS2"], c["NAXIS3"], c["NAXIS4"]) != ("-64", "731", "1", "2"):
            fail(f"{day}: unexpected primary HDU shape")
        if not c["DATE"].startswith("2026-02") or n < 1000 or str(n) != src["naxis1"]:
            fail(f"{day}: DATE/NAXIS1 outside the pinned regime")
        if int(src["row_offset"]) != 2880 + CHANNEL * n * 8:
            fail(f"{day}: row offset is not plane 0 channel {CHANNEL}")
        sf = open(os.path.join(dl, "sfreq", f"{day}.sfreq"), "rb").read()
        sc = cards_of(sf[:2880])
        if sc.get("EXTNAME") != "SFREQ" or sc.get("TFORM1") != "E":
            fail(f"{day}: SFREQ extension header")
        freq_mhz = struct.unpack(">f", sf[2880 + 4 * CHANNEL:2884 + 4 * CHANNEL])[0] * 1e3
        if abs(freq_mhz - 32.2639) > 1e-3:
            fail(f"{day}: channel frequency {freq_mhz}")

        raw = open(os.path.join(dl, "rows", f"{day}_stokes_i_c180.f64be"), "rb").read()
        if len(raw) != n * 8:
            fail(f"{day}: row length")
        vals = struct.unpack(f">{n}d", raw)
        nan = sum(1 for v in vals if math.isnan(v))
        zero = sum(1 for v in vals if v == 0.0)
        fin = [v for v in vals if not math.isnan(v)]
        keep = bool((nan + zero) / n < MAX_FLAGGED_SHARE and fin and min(fin) != max(fin))
        if keep:
            nzv = [v for v in fin if v != 0.0]
            nzv.sort()
            keep = SCALE_LO <= nzv[len(nzv) // 2] <= SCALE_HI
        if not keep:
            if day in by_day:
                fail(f"{day}: should have been dropped by the flagged/degenerate/scale policy")
            continue
        expected_kept.append(day)
        r = by_day.get(day)
        if r is None:
            fail(f"{day}: kept by policy but missing from index")
        path = os.path.join(a.data_root, r["sample_path"])
        sample = open(path, "rb").read()
        if sample != to_le(raw):
            fail(f"{day}: sample bytes are not the byte-reversed source row")
        if (r["value_count"] != n or r["sample_size_bytes"] != len(sample)
                or r["element_size_bytes"] != 8 or r["bit_width"] != 64
                or r["numeric_kind"] != "float" or r["endianness"] != "little"
                or r["series_id"] != SERIES_ID or r["dataset_id"] != DATASET_ID):
            fail(f"{day}: index typing/size fields")
        stored = struct.unpack(f"<{n}d", sample)
        sfin = [v for v in stored if not math.isnan(v)]
        if r["min"] != min(sfin) or r["max"] != max(sfin):
            fail(f"{day}: index min/max differ from stored values")
        if r["zero_count"] != zero or r["nan_count"] != nan:
            fail(f"{day}: index zero/NaN counts")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"{day}: sample sha256")
        if len(set(sfin)) < 0.5 * len(sfin):
            fail(f"{day}: fewer than 50% distinct values; suspicious quantization")
        f32 = sum(1 for v in sfin if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        total_f32 += f32
        total_finite += len(sfin)
        total_vals += n
        total_bytes += len(sample)

    if sorted(by_day) != sorted(expected_kept):
        fail("index days differ from policy-derived kept days")
    on_disk = sorted(os.listdir(os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)))
    if on_disk != sorted(f"{d}_c180.bin" for d in expected_kept):
        fail("sample directory holds unexpected files")
    counts = [by_day[d]["value_count"] for d in expected_kept]
    med = statistics.median(counts)
    share = total_f32 / total_finite
    print(f"samples={len(expected_kept)} of {len(sources)} candidate days; values={total_vals} "
          f"bytes={total_bytes} median_values={med} f32_exact_share={share:.5f}")
    if series["sample_count"] != len(expected_kept) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(expected_kept)}/{total_bytes}")
    if len(expected_kept) < 300:
        fail("fewer than 300 kept days; scope collapsed")
    if med < 1000 or total_vals < 10000:
        fail("acceptance floor")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if share > MAX_F32_EXACT_SHARE:
        fail(f"f32-exact share {share:.4f} > {MAX_F32_EXACT_SHARE}: not a genuine f64 payload")
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
