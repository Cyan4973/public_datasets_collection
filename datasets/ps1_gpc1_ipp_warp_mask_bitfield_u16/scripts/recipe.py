#!/usr/bin/env python3
"""Build and verify the PS1 r-band warp-mask uint16 samples from local files.

    recipe.py build  --recipe-dir D --data-root R
    recipe.py verify --recipe-dir D --data-root R

``build`` decodes each pinned warp-mask FITS with the slicing decoder and
writes one row-major little-endian uint16 sample per file. ``verify``
re-decodes every source with the independent arithmetic decoder, compares
byte-for-byte, and re-checks the index, the pinned decoded hashes, the fill
limits, and the manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ps1mask  # noqa: E402

DATASET_ID = "ps1_gpc1_ipp_warp_mask_bitfield_u16"
SERIES_ID = "ps1_warp_mask_r_u16"
MAX_SINGLE_VALUE_FRACTION = 0.75
MIN_DISTINCT = 32
PRIMARY_CAP = 1_000_000_000


def load_sources(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sources.tsv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit("sources.tsv is empty")
    return rows


def local_name(row: dict) -> str:
    return row["url"].rsplit("/", 1)[1]


def sample_name(row: dict) -> str:
    stem = local_name(row)[: -len(".mask.fits")]
    # rings.v3.skycell.PPPP.SSS.wrp.r.MJDI_MJDF -> skycell_PPPP_SSS_r_MJDI_MJDF
    parts = stem.split(".")
    return f"skycell_{parts[3]}_{parts[4]}_{parts[6]}_{parts[7]}.bin"


def file_stats(data: bytes) -> dict:
    counts = collections.Counter(memoryview(data).cast("H"))
    n = len(data) // 2
    bits = [0] * 16
    for value, cnt in counts.items():
        for b in range(16):
            if value >> b & 1:
                bits[b] += cnt
    return {
        "value_count": n,
        "distinct": len(counts),
        "min": min(counts),
        "max": max(counts),
        "frac_zero": counts.get(0, 0) / n,
        "frac_conv_bad_only": counts.get(8192, 0) / n,
        "max_single_value_fraction": max(counts.values()) / n,
        "bit_fractions": {str(1 << b): round(bits[b] / n, 6) for b in range(16)},
    }


def check_stats(name: str, st: dict, row: dict) -> None:
    if st["distinct"] < MIN_DISTINCT:
        raise SystemExit(f"{name}: degenerate ({st['distinct']} distinct codes)")
    if st["max_single_value_fraction"] >= MAX_SINGLE_VALUE_FRACTION:
        raise SystemExit(f"{name}: one value covers {st['max_single_value_fraction']:.3f} >= 0.75")
    for key, col in (("frac_zero", "frac_zero"), ("frac_conv_bad_only", "frac_conv_bad")):
        if abs(st[key] - float(row[col])) > 5e-7:
            raise SystemExit(f"{name}: {key}={st[key]:.6f} differs from pinned {row[col]}")


def build(recipe_dir: Path, data_root: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    expected_names = set()
    index_rows = []
    per_file = []
    for row in load_sources(recipe_dir):
        src = downloads / local_name(row)
        buf = src.read_bytes()
        if len(buf) != int(row["size_bytes"]) or hashlib.sha256(buf).hexdigest() != row["sha256"]:
            raise SystemExit(f"{src}: size/sha256 differs from sources.tsv; re-run download.sh")
        info = ps1mask.parse_file(buf)
        if (info["width"], info["height"]) != (int(row["znaxis1"]), int(row["znaxis2"])):
            raise SystemExit(f"{src}: ZNAXIS differs from sources.tsv")
        if float(info["cards"].get("MJD-OBS")) != float(row["mjd_obs"]):
            raise SystemExit(f"{src}: MJD-OBS differs from sources.tsv")
        if str(info["cards"].get("HIERARCH FPA.FILTER", "")).split(".")[0] != "r":
            raise SystemExit(f"{src}: not an r-band warp")
        data = b"".join(ps1mask.decode_rows_fast(buf, info))
        if len(data) != 2 * info["width"] * info["height"]:
            raise SystemExit(f"{src}: decoded size mismatch")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["decoded_le_sha256"]:
            raise SystemExit(f"{src}: decoded sha256 {digest} != pinned {row['decoded_le_sha256']}")
        st = file_stats(data)
        check_stats(src.name, st, row)
        name = sample_name(row)
        expected_names.add(name)
        dest = out_dir / name
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dest.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": st["value_count"],
            "shape": [info["height"], info["width"]],
            "axes": ["skycell_row", "skycell_column"],
            "min": st["min"],
            "max": st["max"],
            "sha256": digest,
            "source_url": row["url"],
            "source_label": row["label"],
            "mjd_obs": float(row["mjd_obs"]),
        })
        per_file.append({"sample": name, "source": row["url"], **st})
        print(f"built {name} {info['width']}x{info['height']} distinct={st['distinct']} "
              f"f0={st['frac_zero']:.3f} f8192={st['frac_conv_bad_only']:.3f}", flush=True)
    for stale in out_dir.iterdir():
        if stale.name not in expected_names:
            stale.unlink()
    total = sum(r["sample_size_bytes"] for r in index_rows)
    if total > PRIMARY_CAP:
        raise SystemExit(f"primary output {total} exceeds 1 GB cap")
    with open(index_path, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows), "total_bytes": total,
        "files": per_file}, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} values={sum(r['value_count'] for r in index_rows)} "
          f"bytes={total}")


def verify(recipe_dir: Path, data_root: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    series = series[0]
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    sources = load_sources(recipe_dir)
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, sources.tsv has {len(sources)}")
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(sample_name(s) for s in sources):
        raise SystemExit(f"sample directory contents differ from sources.tsv: {on_disk}")
    seen_hashes = set()
    total_bytes = 0
    for row, src_row in zip(rows, sources):
        name = sample_name(src_row)
        expect_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        if row["sample_path"] != expect_path:
            raise SystemExit(f"index order/path mismatch: {row['sample_path']} vs {expect_path}")
        for key, value in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                           ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row[key] != value:
                raise SystemExit(f"{name}: index {key}={row[key]!r}")
        buf = (downloads / local_name(src_row)).read_bytes()
        if hashlib.sha256(buf).hexdigest() != src_row["sha256"]:
            raise SystemExit(f"{name}: source sha256 mismatch")
        info = ps1mask.parse_file(buf)
        sample = (data_root / row["sample_path"]).read_bytes()
        expected_len = 2 * info["width"] * info["height"]
        if len(sample) != expected_len or row["sample_size_bytes"] != expected_len \
                or row["value_count"] != info["width"] * info["height"]:
            raise SystemExit(f"{name}: size mismatch")
        pos = 0
        for chunk in ps1mask.decode_rows_reference(buf, info):
            if sample[pos:pos + len(chunk)] != chunk:
                raise SystemExit(f"{name}: sample differs from independent decode at byte {pos}")
            pos += len(chunk)
        if pos != len(sample):
            raise SystemExit(f"{name}: trailing bytes in sample")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != src_row["decoded_le_sha256"] or digest != row["sha256"]:
            raise SystemExit(f"{name}: decoded sha256 mismatch")
        if digest in seen_hashes:
            raise SystemExit(f"{name}: duplicate sample")
        seen_hashes.add(digest)
        st = file_stats(sample)
        check_stats(name, st, src_row)
        if (st["min"], st["max"]) != (row["min"], row["max"]):
            raise SystemExit(f"{name}: min/max mismatch with index")
        total_bytes += len(sample)
        print(f"verified {name} distinct={st['distinct']} max_single={st['max_single_value_fraction']:.3f}",
              flush=True)
    mjds = [float(s["mjd_obs"]) for s in sources]
    if len(set(mjds)) != len(mjds) or len({(s["projcell"], s["subcell"]) for s in sources}) != len(sources):
        raise SystemExit("exposures or skycells are not distinct")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes ({series['sample_count']}, "
                         f"{series['total_size_bytes']}) != realized ({len(rows)}, {total_bytes})")
    if total_bytes > PRIMARY_CAP:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify ok samples={len(rows)} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "verify", "selftest"])
    ap.add_argument("--recipe-dir", type=Path)
    ap.add_argument("--data-root", type=Path)
    a = ap.parse_args()
    if a.mode == "selftest":
        ps1mask.self_test()
    elif a.mode == "build":
        ps1mask.self_test()
        build(a.recipe_dir, a.data_root)
    else:
        verify(a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
