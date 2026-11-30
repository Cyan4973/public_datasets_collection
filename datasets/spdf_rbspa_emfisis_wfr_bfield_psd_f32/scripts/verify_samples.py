#!/usr/bin/env python3
"""Independent verification of the EMFISIS WFR magnetic PSD samples.

Re-derives every sample from the local daily CDFs with a separate code path
(struct-unpacked big-endian floats, explicit per-value checks, struct-packed
little-endian output) and checks: same missing-value policy and day drops as
build, byte equality with the emitted files, index fields and statistics,
three axes aligned per day, non-degeneracy, single frequency grid, and
manifest sample_count / total_size_bytes. Only the low-level CDF container
walk (cdf3.py, self-tested) is shared with build.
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

DATASET_ID = "spdf_rbspa_emfisis_wfr_bfield_psd_f32"
AXES = {"BuBu": "bubu_f32", "BvBv": "bvbv_f32", "BwBw": "bwbw_f32"}
NB = 65
LO = struct.unpack(">f", struct.pack(">f", 1e-30))[0]
HI = struct.unpack(">f", struct.pack(">f", 1e31))[0]
FILL = struct.unpack(">f", struct.pack(">f", -1e31))[0]
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


class VerifyError(RuntimeError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def rederive_day(raw: bytes, date: str) -> dict:
    cdf = cdf3.CDF(raw)
    need(cdf.encoding == 1, f"{date}: encoding {cdf.encoding}")
    need(cdf.global_attributes.get("Data_version") == ["1.6.4"], f"{date}: Data_version")
    lfid = cdf.global_attributes.get("Logical_file_id", [""])[0].lower()
    need(lfid == f"rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_{date}_v1.6.4.cdf", f"{date}: Logical_file_id")
    n_rec = cdf.variables["Epoch"].max_rec + 1
    rows = {}
    for name in AXES:
        var = cdf.variables[name]
        need(var.data_type == 21 and var.dims == [NB], f"{date}: {name} layout")
        need(var.attributes.get("UNITS") == "nT^2/Hz", f"{date}: {name} UNITS")
        need(var.attributes.get("FILLVAL") == FILL and var.attributes.get("VALIDMIN") == LO,
             f"{date}: {name} FILLVAL/VALIDMIN")
        rec, _ = cdf.read_records(name)
        need(len(rec) == n_rec * NB * 4, f"{date}: {name} length")
        vals = struct.unpack(f">{n_rec * NB}f", rec)
        rows[name] = [vals[r * NB:(r + 1) * NB] for r in range(n_rec)]
    good = []
    fill = 0
    for r in range(n_rec):
        ok = True
        for name in AXES:
            for x in rows[name][r]:
                if x == FILL:
                    fill += 1
                if math.isnan(x) or math.isinf(x) or x < LO or x > HI:
                    ok = False
        good.append(ok)
    kept = sum(good)
    out = {"records": n_rec, "kept_records": kept, "fill_values": fill,
           "dropped_day": 2 * kept < n_rec, "axes": {}}
    freq_raw, _ = cdf.read_records("WFR_frequencies")
    out["freq_sha256"] = hashlib.sha256(freq_raw).hexdigest()
    if out["dropped_day"]:
        return out
    for name in AXES:
        out["axes"][name] = b"".join(struct.pack(f"<{NB}f", *rows[name][r]) for r in range(n_rec) if good[r])
    return out


def check_sample(data: bytes, row: dict) -> dict:
    n = len(data) // 4
    vals = struct.unpack(f"<{n}f", data)
    need(all(LO <= v <= HI for v in vals), f"{row['sample_path']}: value outside valid range")
    vmin, vmax = min(vals), max(vals)
    need(vmin < vmax, f"{row['sample_path']}: constant sample")
    need(row["min"] == vmin and row["max"] == vmax, f"{row['sample_path']}: index min/max")
    counts: dict[float, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    distinct = len(counts)
    top = max(counts.values()) / n
    need(row["distinct_values"] == distinct, f"{row['sample_path']}: distinct count")
    need(distinct >= 5000, f"{row['sample_path']}: only {distinct} distinct values")
    need(top <= 0.05, f"{row['sample_path']}: one value holds {top:.3f} of the sample")
    need(vmax / vmin >= 1e4, f"{row['sample_path']}: dynamic range {vmax / vmin:.3g} too small")
    recs = n // NB
    varying_bins = sum(1 for b in range(NB) if len(set(vals[b::NB])) > 1)
    need(varying_bins == NB, f"{row['sample_path']}: {NB - varying_bins} constant frequency bins")
    # consecutive spectra must not be all identical (stuck / duplicated output)
    dup = sum(1 for r in range(1, recs) if vals[r * NB:(r + 1) * NB] == vals[(r - 1) * NB:r * NB])
    need(dup < 0.01 * recs, f"{row['sample_path']}: {dup} repeated consecutive spectra")
    return {"top": top, "distinct": distinct, "dup": dup, "decades": math.log10(vmax / vmin)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    downloads, recipe, root = Path(a.downloads), Path(a.recipe_dir), Path(a.data_root)
    try:
        lines = (recipe / "sources.tsv").read_text().splitlines()
        src = [dict(zip(lines[0].split("\t"), ln.split("\t"))) for ln in lines[1:]]
        need(len(src) == 40, "sources.tsv rows")
        index_path = root / "index" / DATASET_ID / "samples.jsonl"
        rows = [json.loads(ln) for ln in index_path.read_text().splitlines() if ln.strip()]
        by_key = {(r["series_id"], r["date"]): r for r in rows}
        need(len(by_key) == len(rows), "duplicate index rows")
        for r in rows:
            missing = REQUIRED - set(r)
            need(not missing, f"index row lacks {missing}")
            need(r["dataset_id"] == DATASET_ID and r["numeric_kind"] == "float" and r["bit_width"] == 32
                 and r["endianness"] == "little" and r["element_size_bytes"] == 4
                 and r["float_format"] == "ieee754", f"index type fields {r['sample_path']}")
            need(r["sample_size_bytes"] == 4 * r["value_count"], f"size/value count {r['sample_path']}")
            need(re.fullmatch(rf"samples/{DATASET_ID}/(bubu|bvbv|bwbw)_f32/\d{{8}}\.f32", r["sample_path"]),
                 f"sample path {r['sample_path']}")
        on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
        need(on_disk == {r["sample_path"] for r in rows}, "sample files on disk differ from the index")
        grids = set()
        expected = 0
        stats = []
        dropped = []
        for s in src:
            path = downloads / "days" / s["key"].rsplit("/", 1)[1]
            need(path.is_file() and path.stat().st_size == int(s["size_bytes"]), f"local file {path}")
            res = rederive_day(path.read_bytes(), s["date"])
            grids.add(res["freq_sha256"])
            if res["dropped_day"]:
                dropped.append(s["date"])
                for series in AXES.values():
                    need((series, s["date"]) not in by_key, f"{s['date']} should be dropped")
                continue
            for name, series in AXES.items():
                row = by_key.get((series, s["date"]))
                need(row is not None, f"missing sample {series} {s['date']}")
                data = (root / row["sample_path"]).read_bytes()
                need(data == res["axes"][name], f"{row['sample_path']}: bytes differ from re-derivation")
                need(row["sha256"] == hashlib.sha256(data).hexdigest(), f"{row['sample_path']}: sha256")
                need(row["kept_records"] == res["kept_records"] and row["source_records"] == res["records"],
                     f"{row['sample_path']}: record counts")
                need(row["sample_shape"] == [res["kept_records"], NB], f"{row['sample_path']}: shape")
                st = check_sample(data, row)
                st.update(date=s["date"], series=series, kept=res["kept_records"], records=res["records"],
                          fill=res["fill_values"])
                stats.append(st)
                expected += 1
        need(expected == len(rows), "index has rows that re-derivation does not produce")
        need(len(grids) == 1, f"{len(grids)} distinct WFR_frequencies grids")
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        for ser in manifest["series"]:
            sid = ser["id"]
            got = [r for r in rows if r["series_id"] == sid]
            need(ser["sample_count"] == len(got), f"manifest {sid} sample_count {ser['sample_count']} != {len(got)}")
            tot = sum(r["sample_size_bytes"] for r in got)
            need(ser["total_size_bytes"] == tot, f"manifest {sid} total_size_bytes {ser['total_size_bytes']} != {tot}")
        values = sum(r["value_count"] for r in rows)
        sizes = sorted(r["value_count"] for r in rows)
        need(values >= 10000 and sizes[len(sizes) // 2] >= 1000, "acceptance floor")
        kept = sum(st["kept"] for st in stats) // 3
        total = sum(st["records"] for st in stats) // 3
        print(f"verified {len(rows)} samples ({len(rows) // 3} days x 3 axes), {values} values, "
              f"{sum(r['sample_size_bytes'] for r in rows)} bytes; dropped days {dropped}; "
              f"records kept {kept}/{total}; fill values on emitted days {sum(st['fill'] for st in stats) // 3}")
        print(f"top-value fraction max {max(st['top'] for st in stats):.5f}; distinct values per sample "
              f"{min(st['distinct'] for st in stats)}..{max(st['distinct'] for st in stats)}; decades "
              f"{min(st['decades'] for st in stats):.2f}..{max(st['decades'] for st in stats):.2f}; "
              f"max repeated consecutive spectra {max(st['dup'] for st in stats)}")
    except (VerifyError, cdf3.CDFError, KeyError, ValueError, OSError) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
