"""Build: decode the 1,800 imagesTr FNTD readout PNGs from the downloaded zip
prefix (reader A + decoder A) and emit one raw little-endian uint16 raster
per image plus the sample index and ingest stats."""
from __future__ import annotations

import collections
import hashlib
import json
import os
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fntd_pins as P  # noqa: E402
import fntd_png  # noqa: E402
import fntd_zip  # noqa: E402

MIN_DISTINCT = 64
MAX_MODE_SHARE = 0.5


def frame_stats(le: bytes) -> dict:
    vals = array("H")
    vals.frombytes(le)
    if sys.byteorder == "big":
        vals.byteswap()
    counts = collections.Counter(vals)
    mode_val, mode_n = counts.most_common(1)[0]
    n_odd = sum(c for v, c in counts.items() if v & 1 and v != 65535)
    return {
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "mode_value": mode_val, "mode_share": round(mode_n / len(vals), 6),
        "n_zero": counts.get(0, 0), "n_65535": counts.get(65535, 0), "n_odd_other": n_odd,
        "sum": sum(v * c for v, c in counts.items()),
    }


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
    dl = Path(os.environ["DOWNLOAD_DIR"])
    samples_root = Path(os.environ["SAMPLES_DIR"])
    index_dir = Path(os.environ["INDEX_DIR"])
    filter_dir = Path(os.environ["FILTER_DIR"])

    tail_path = dl / "pwh8tph424-3.cd_tail.bin"
    prefix_path = dl / "pwh8tph424-3.imagesTr_prefix.bin"
    for p in (tail_path, prefix_path):
        if not p.is_file():
            raise SystemExit(f"missing {p}; run download.sh first")
    tail = tail_path.read_bytes()
    if hashlib.sha256(tail).hexdigest() != P.CD_TAIL_SHA256:
        raise SystemExit("central-directory tail sha256 mismatch")
    if prefix_path.stat().st_size != P.PREFIX_LEN:
        raise SystemExit(f"prefix size {prefix_path.stat().st_size} != {P.PREFIX_LEN}")
    prefix = prefix_path.read_bytes()
    prefix_sha = hashlib.sha256(prefix).hexdigest()
    if P.PREFIX_SHA256 and prefix_sha != P.PREFIX_SHA256:
        raise SystemExit("prefix sha256 mismatch")

    entries = fntd_zip.parse_cd_tail(tail, P.ZIP_SIZE, P.CD_OFFSET, P.CD_SIZE, P.ZIP_ENTRIES)
    sel = {}
    for e in entries:
        k = P.member_index(e["name"])
        if k is not None:
            if k in sel:
                raise SystemExit(f"duplicate imagesTr index {k}")
            sel[k] = e
    if sorted(sel) != list(range(1, P.N_FRAMES + 1)):
        raise SystemExit(f"imagesTr indices are not exactly 1..{P.N_FRAMES}")

    series_dir = samples_root / P.SERIES_ID
    shutil.rmtree(samples_root, ignore_errors=True)
    series_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filter_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    filt_hist = [0] * 5
    total = 0
    agg = collections.Counter()
    gmin, gmax = 65535, 0
    seen_sha = {}
    for k in range(1, P.N_FRAMES + 1):
        e = sel[k]
        png = fntd_zip.read_member(prefix, e)
        width, height, le, hist = fntd_png.decode_gray16(png, P.WIDTH, P.HEIGHT)
        st = frame_stats(le)
        if st["min"] == st["max"] or st["distinct"] < MIN_DISTINCT or st["mode_share"] > MAX_MODE_SHARE:
            raise SystemExit(f"degenerate frame {k}: {st}")
        sha = hashlib.sha256(le).hexdigest()
        if sha in seen_sha:
            raise SystemExit(f"frame {k} duplicates frame {seen_sha[sha]}")
        seen_sha[sha] = k
        out = series_dir / f"PTB_all_energies_1mm_no_background_{k:04d}.bin"
        out.write_bytes(le)
        total += len(le)
        for i in range(5):
            filt_hist[i] += hist[i]
        for key in ("n_zero", "n_65535", "n_odd_other"):
            agg[key] += st[key]
            if st[key]:
                agg["frames_with_" + key] += 1
        gmin, gmax = min(gmin, st["min"]), max(gmax, st["max"])
        rows.append({
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "role": "primary",
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(le),
            "value_count": width * height,
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "mode_share": st["mode_share"],
            "n_zero": st["n_zero"],
            "n_65535": st["n_65535"],
            "sample_sha256": sha,
            "sample_geometry": "fntd_confocal_readout_raster_2d",
            "sample_rank": 2,
            "sample_shape": [height, width],
            "sample_axes": ["image_row_y", "image_column_x"],
            "natural_record_kind": "fntd_confocal_readout_image",
            "source_member": e["name"],
            "source_crc32": e["crc32"],
            "source_png_bytes": e["usize"],
            "case_index": k,
        })
        if k % 300 == 0:
            print(f"  decoded {k}/{P.N_FRAMES}", flush=True)
    if total != P.TOTAL_BYTES or len(rows) != P.N_FRAMES:
        raise SystemExit(f"totals {len(rows)} frames / {total} bytes differ from pins")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": P.DATASET_ID,
        "series_id": P.SERIES_ID,
        "frames": len(rows),
        "primary_bytes": total,
        "values": total // 2,
        "shape": [P.HEIGHT, P.WIDTH],
        "global_min": gmin,
        "global_max": gmax,
        "png_filter_rows": dict(zip(["none", "sub", "up", "average", "paeth"], filt_hist)),
        "prefix_sha256": prefix_sha,
        "cd_tail_sha256": P.CD_TAIL_SHA256,
        **{k: agg.get(k, 0) for k in ("n_zero", "n_65535", "n_odd_other", "frames_with_n_zero",
                                      "frames_with_n_65535", "frames_with_n_odd_other")},
    }
    (filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
