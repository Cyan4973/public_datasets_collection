#!/usr/bin/env python3
"""Independent verification of the Wind/WAVES TNR L2 PSD_V2 float64 samples.

Re-derives every sample from the local daily CDFs with a separate code path
(own identity checks, per-record struct unpacking, explicit math.isfinite /
range tests, own day gates, struct-packed little-endian output) and checks:
same missing-value policy and day skips as build, byte equality with the
emitted files, every index field and statistic (min/max from the stored
float64 values), non-degeneracy (constant samples, constant channels, a value
holding >= 80 % or even > 5 % of a sample, repeated consecutive spectra, low
diversity, narrow dynamic range), the float32 x 1e-12 width disclosure
(float32_exact_values / float32_x_1e12_exact_values recounted over every
value, share of the latter >= 99.9 % per sample), the pinned frequency grid, year spread and
the manifest sample_count / total_size_bytes. Only the low-level CDF
container walk (cdf3.py, self-tested) is shared with build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "spdf_wind_waves_tnr_l2_psd_f64"
SERIES = "tnr_psd_v2_f64"
NCH = 96
N_SOURCES = 33
SOURCES_SHA256 = "351aa2b1f907ff1cf32f6ee5160981e59695450002fae8fe135e71daefcf2470"
FREQ_SHA256 = "e4d49d14d3f9e0359a327aa40f7af7ad8365303662be7d19e731adaf5b4c6d58"
FILL = -1e31
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}
MIN_SAMPLES = 25
MIN_YEARS = 20
MIN_F32_SCALED_SHARE = 0.999


class VerifyError(RuntimeError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def rederive_day(raw: bytes, date: str, version: str, freq_sha: str = FREQ_SHA256) -> dict:
    cdf = cdf3.CDF(raw)
    need(cdf.encoding == 6, f"{date}: encoding {cdf.encoding}")
    ga = cdf.global_attributes
    need(ga.get("Logical_file_id") == [f"wi_l2_wav_tnr_{date}_{version}"], f"{date}: Logical_file_id")
    need(ga.get("Logical_source") == ["WI_L2_WAV_TNR"], f"{date}: Logical_source")
    need(ga.get("Data_version") == [version[1:]], f"{date}: Data_version")
    need(len(ga.get("MODS", [])) == 2 and ga["MODS"][0].startswith("2025-09-09: Coded by Vratislav Krupar")
         and ga["MODS"][1].startswith("2025-11-14: Updated for ISTP"), f"{date}: MODS")
    var = cdf.variables["PSD_V2"]
    need(var.data_type == 45 and var.dims == [NCH], f"{date}: PSD_V2 layout")
    need(var.attributes.get("UNITS") == "V^2/Hz" and var.attributes.get("FILLVAL") == FILL
         and var.attributes.get("VALIDMAX") == 1.0, f"{date}: PSD_V2 attributes")
    n = cdf.variables["Epoch"].max_rec + 1
    need(var.max_rec + 1 == n, f"{date}: PSD_V2 records vs Epoch")
    freq_raw, _ = cdf.read_records("FREQUENCY")
    need(hashlib.sha256(freq_raw).hexdigest() == freq_sha, f"{date}: frequency grid")
    ep_raw, _ = cdf.read_records("Epoch")
    ep = struct.unpack(f"<{n}q", ep_raw)
    rec_raw, _ = cdf.read_records("PSD_V2")
    need(len(rec_raw) == n * NCH * 8, f"{date}: PSD_V2 length")
    codes = {}
    for name in ("MODE", "ANT_A", "ANT_B"):
        r, _ = cdf.read_records(name)
        need(len(r) == 2 * n, f"{date}: {name} length")
        codes[name] = struct.unpack(f"<{n}h", r)
    spectra = [struct.unpack_from(f"<{NCH}d", rec_raw, 8 * NCH * r) for r in range(n)]
    good = [all(math.isfinite(x) and 0.0 < x <= 1.0 for x in s) for s in spectra]
    kept = sum(good)
    steps = [b - a for a, b in zip(ep, ep[1:])]
    on_cadence = sum(1 for d in steps if 4.405e9 <= d <= 4.425e9)
    skip = (any(m != 2 for m in codes["MODE"]) or any(a != 1 for a in codes["ANT_A"])
            or any(d <= 0 for d in steps) or on_cadence < 0.95 * len(steps) or kept < 0.95 * n)
    out = {"records": n, "kept_records": kept, "skipped_day": skip,
           "fill_values": sum(1 for s in spectra for x in s if x == FILL),
           "ant_b": {str(k): codes["ANT_B"].count(k) for k in sorted(set(codes["ANT_B"]))}, "data": b""}
    if not skip:
        out["data"] = b"".join(struct.pack(f"<{NCH}d", *s) for s, g in zip(spectra, good) if g)
    return out


def check_sample(data: bytes, row: dict) -> dict:
    n = len(data) // 8
    need(n % NCH == 0, f"{row['sample_path']}: not whole spectra")
    vals = struct.unpack(f"<{n}d", data)
    need(all(0.0 < v <= 1.0 for v in vals), f"{row['sample_path']}: value outside (0, 1]")
    vmin, vmax = min(vals), max(vals)
    need(vmin < vmax, f"{row['sample_path']}: constant sample")
    need(row["min"] == vmin and row["max"] == vmax, f"{row['sample_path']}: index min/max")
    counts: dict[float, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    distinct = len(counts)
    top = max(counts.values()) / n
    need(row["distinct_values"] == distinct, f"{row['sample_path']}: distinct count")
    need(abs(row["top_value_fraction"] - top) < 1e-6, f"{row['sample_path']}: top fraction")
    need(top < 0.80, f"{row['sample_path']}: fill-like value holds {top:.3f}")
    need(top <= 0.05, f"{row['sample_path']}: one value holds {top:.3f} of the sample")
    need(distinct >= 5000, f"{row['sample_path']}: only {distinct} distinct values")
    need(vmax / vmin >= 1e3, f"{row['sample_path']}: dynamic range {vmax / vmin:.3g} too small")
    recs = n // NCH
    need(all(len(set(vals[c::NCH])) > 1 for c in range(NCH)), f"{row['sample_path']}: constant channel")
    dup = sum(1 for r in range(1, recs) if vals[r * NCH:(r + 1) * NCH] == vals[(r - 1) * NCH:r * NCH])
    need(dup < 0.01 * recs, f"{row['sample_path']}: {dup} repeated consecutive spectra")
    # Width disclosure, over EVERY value, one value at a time (build uses a bulk path).
    f4 = struct.Struct("<f")
    f32_exact = f32_scaled = 0
    for v in vals:
        if f4.unpack(f4.pack(v))[0] == v:
            f32_exact += 1
        if f4.unpack(f4.pack(v * 1e12))[0] * 1e-12 == v:  # v <= 1: no float32 overflow
            f32_scaled += 1
    need(row.get("float32_exact_values") == f32_exact,
         f"{row['sample_path']}: float32_exact_values {row.get('float32_exact_values')} != {f32_exact}")
    need(row.get("float32_x_1e12_exact_values") == f32_scaled,
         f"{row['sample_path']}: float32_x_1e12_exact_values {row.get('float32_x_1e12_exact_values')} != {f32_scaled}")
    need(f32_scaled >= MIN_F32_SCALED_SHARE * n,
         f"{row['sample_path']}: only {f32_scaled}/{n} values equal fl(float32(x*1e12)*1e-12); "
         f"the float32 x 1e-12 width disclosure no longer holds")
    return {"top": top, "distinct": distinct, "dup": dup, "decades": math.log10(vmax / vmin),
            "f32_exact": f32_exact, "f32_scaled": f32_scaled, "n": n}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    downloads, recipe, root = Path(a.downloads), Path(a.recipe_dir), Path(a.data_root)
    try:
        src_path = recipe / "sources.tsv"
        need(hashlib.sha256(src_path.read_bytes()).hexdigest() == SOURCES_SHA256, "sources.tsv SHA-256")
        lines = src_path.read_text().splitlines()
        src = [dict(zip(lines[0].split("\t"), ln.split("\t"))) for ln in lines[1:]]
        need(len(src) == N_SOURCES, "sources.tsv rows")
        index_path = root / "index" / DATASET_ID / "samples.jsonl"
        rows = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
        by_date = {r["date"]: r for r in rows}
        need(len(by_date) == len(rows), "duplicate index rows")
        for r in rows:
            missing = REQUIRED - set(r)
            need(not missing, f"index row lacks {missing}")
            need(r["dataset_id"] == DATASET_ID and r["series_id"] == SERIES and r["numeric_kind"] == "float"
                 and r["bit_width"] == 64 and r["endianness"] == "little" and r["element_size_bytes"] == 8
                 and r["float_format"] == "ieee754", f"index type fields {r['sample_path']}")
            need(r["sample_size_bytes"] == 8 * r["value_count"], f"size/value count {r['sample_path']}")
            need(r["sample_path"] == f"samples/{DATASET_ID}/{SERIES}/{r['date']}.f64",
                 f"sample path {r['sample_path']}")
        on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
        need(on_disk == {r["sample_path"] for r in rows}, "sample files on disk differ from the index")
        stats, skipped = [], []
        fill_total = 0
        for s in src:
            path = downloads / "days" / s["key"].rsplit("/", 1)[1]
            need(path.is_file() and path.stat().st_size == int(s["size_bytes"]), f"local file {path}")
            res = rederive_day(path.read_bytes(), s["date"], s["version"])
            if res["skipped_day"]:
                skipped.append(s["date"])
                need(s["date"] not in by_date, f"{s['date']} should be skipped")
                continue
            row = by_date.get(s["date"])
            need(row is not None, f"missing sample {s['date']}")
            data = (root / row["sample_path"]).read_bytes()
            need(data == res["data"], f"{row['sample_path']}: bytes differ from re-derivation")
            need(row["sha256"] == hashlib.sha256(data).hexdigest(), f"{row['sample_path']}: sha256")
            need(row["kept_records"] == res["kept_records"] and row["source_records"] == res["records"],
                 f"{row['sample_path']}: record counts")
            need(row["sample_shape"] == [res["kept_records"], NCH], f"{row['sample_path']}: shape")
            need(row["ant_b_counts"] == res["ant_b"], f"{row['sample_path']}: ANT_B counts")
            st = check_sample(data, row)
            st.update(date=s["date"], kept=res["kept_records"], records=res["records"])
            fill_total += res["fill_values"]
            stats.append(st)
        need(len(stats) == len(rows), "index has rows that re-derivation does not produce")
        need(len(rows) >= MIN_SAMPLES, f"only {len(rows)} samples")
        years = {r["date"][:4] for r in rows}
        need(len(years) >= MIN_YEARS, f"only {len(years)} distinct years")
        hashes = [r["sha256"] for r in rows]
        need(len(set(hashes)) == len(hashes), "duplicate samples")
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        for ser in manifest["series"]:
            got = [r for r in rows if r["series_id"] == ser["id"]]
            need(ser["sample_count"] == len(got), f"manifest {ser['id']} sample_count {ser['sample_count']} != {len(got)}")
            tot = sum(r["sample_size_bytes"] for r in got)
            need(ser["total_size_bytes"] == tot, f"manifest {ser['id']} total_size_bytes {ser['total_size_bytes']} != {tot}")
        values = sum(r["value_count"] for r in rows)
        sizes = sorted(r["value_count"] for r in rows)
        need(values >= 10000 and sizes[len(sizes) // 2] >= 1000, "acceptance floor")
        print(f"verified {len(rows)} samples over {len(years)} years ({min(years)}..{max(years)}), {values} values, "
              f"{sum(r['sample_size_bytes'] for r in rows)} bytes; skipped days {skipped}; records kept "
              f"{sum(st['kept'] for st in stats)}/{sum(st['records'] for st in stats)}; fill values on emitted "
              f"days {fill_total}")
        print(f"top-value fraction max {max(st['top'] for st in stats):.5f}; distinct values per sample "
              f"{min(st['distinct'] for st in stats)}..{max(st['distinct'] for st in stats)}; decades "
              f"{min(st['decades'] for st in stats):.2f}..{max(st['decades'] for st in stats):.2f}; "
              f"max repeated consecutive spectra {max(st['dup'] for st in stats)}")
        n_all = sum(st["n"] for st in stats)
        print(f"width: float32-exact values {sum(st['f32_exact'] for st in stats)}/{n_all}; "
              f"fl(float32(x*1e12)*1e-12) == x for {sum(st['f32_scaled'] for st in stats)}/{n_all} "
              f"(min per-sample share {min(st['f32_scaled'] / st['n'] for st in stats):.6f}, "
              f"required >= {MIN_F32_SCALED_SHARE})")
        ing = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        need(ing.get("emitted_values") == n_all
             and ing.get("float32_exact_values") == sum(st["f32_exact"] for st in stats)
             and ing.get("float32_x_1e12_exact_values") == sum(st["f32_scaled"] for st in stats),
             "ingest_stats.json width totals")
    except (VerifyError, cdf3.CDFError, KeyError, ValueError, OSError) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
