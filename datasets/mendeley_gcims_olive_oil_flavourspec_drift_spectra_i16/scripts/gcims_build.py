"""Build: decode the 21 selected GC-IMS runs from the downloaded zip spans
(reader A + decoder A) and emit one raw little-endian int16 sample per run,
plus the sample index and ingest stats."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gcims_download_check as C  # noqa: E402
import gcims_mea as M  # noqa: E402
import gcims_pins as P  # noqa: E402


def check_degenerate(stem: str, st: dict) -> None:
    problems = []
    if st["min"] == st["max"]:
        problems.append("constant")
    if st["distinct"] < P.MIN_DISTINCT:
        problems.append(f"distinct {st['distinct']} < {P.MIN_DISTINCT}")
    if st["mode_share"] > P.MAX_MODE_SHARE:
        problems.append(f"mode share {st['mode_share']} > {P.MAX_MODE_SHARE}")
    if st["rip_row_share"] < P.MIN_RIP_ROW_SHARE:
        problems.append(f"RIP row share {st['rip_row_share']} < {P.MIN_RIP_ROW_SHARE}")
    if st["median_row_max"] < P.MIN_RIP_MEDIAN:
        problems.append(f"median spectrum maximum {st['median_row_max']} < {P.MIN_RIP_MEDIAN}")
    if problems:
        raise SystemExit(f"{stem}: degenerate or misaligned run: {'; '.join(problems)}")


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
    dl = Path(os.environ["DOWNLOAD_DIR"])
    samples_root = Path(os.environ["SAMPLES_DIR"])
    index_dir = Path(os.environ["INDEX_DIR"])
    filter_dir = Path(os.environ["FILTER_DIR"])

    C.check_meta(dl / "dataset_v3.json")
    C.check_tail(dl / "fr9t5fkkvz-3.cd_tail.bin")

    out_dir = samples_root / P.SERIES_ID
    stage = samples_root / (P.SERIES_ID + ".building")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    rows, stats, seen = [], [], {}
    for country, oil, fname, offset, span, csize, usize, crc in P.SELECTION:
        stem = P.sample_stem(country, oil, fname)
        src = dl / "members" / P.span_filename(country, oil, fname)
        if not src.is_file():
            raise SystemExit(f"missing {src}; run download.sh first")
        data = src.read_bytes()
        if len(data) != span:
            raise SystemExit(f"{src.name}: {len(data)} bytes != span {span}")
        try:
            raw = M.read_member_span(data, P.member_name(country, oil, fname), csize, usize, crc)
            header, payload = M.decode_mea(raw, P.HEADER_KEYS, P.EXPECTED_HEADER, P.CHUNKS,
                                           P.SAMPLES_PER_CHUNK, P.timestamp_from_fname(fname))
        except M.MeaError as exc:
            raise SystemExit(f"{src.name}: {exc}") from None
        st = M.matrix_stats(payload, P.SAMPLES_PER_CHUNK, P.RIP_WINDOW)
        check_degenerate(stem, st)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            raise SystemExit(f"{stem}: identical payload to {seen[digest]}")
        seen[digest] = stem
        # The .mea payload is already little-endian int16 in chunk-major order;
        # it is written unchanged (no rescaling, cropping or reordering).
        (stage / f"{stem}.bin").write_bytes(payload)
        rel = (out_dir / f"{stem}.bin").relative_to(data_root).as_posix()
        rows.append({
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2, "sample_shape": [P.CHUNKS, P.SAMPLES_PER_CHUNK],
            "sample_axes": ["retention_chunk", "drift_sample"],
            "min": st["min"], "max": st["max"], "sha256": digest,
            "country": country, "oil_id": oil, "run_timestamp": P.timestamp_from_fname(fname),
            "mea_sample_number": int(header["Sample"]),
            "source_member": P.member_name(country, oil, fname),
        })
        stats.append({"sample": stem, **st, "sha256": digest})
        print(f"  {stem}: min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"|v|>255={st['frac_abs_gt_255']:.4%} neg={st['frac_negative']:.4%} "
              f"rip_rows={st['rip_row_share']:.4f} median_row_max={st['median_row_max']}")

    total = sum(r["sample_size_bytes"] for r in rows)
    if len(rows) != P.SAMPLE_COUNT or total != P.TOTAL_SAMPLE_BYTES:
        raise SystemExit(f"realized {len(rows)} samples / {total} bytes")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    stage.rename(out_dir)
    index_dir.mkdir(parents=True, exist_ok=True)
    with open(index_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    n_all = sum(s["value_count"] for s in stats)
    summary = {
        "dataset_id": P.DATASET_ID, "samples": len(rows), "total_bytes": total, "values": n_all,
        "min": min(s["min"] for s in stats), "max": max(s["max"] for s in stats),
        "frac_abs_gt_255": round(sum(s["n_abs_gt_255"] for s in stats) / n_all, 6),
        "frac_negative": round(sum(s["n_negative"] for s in stats) / n_all, 6),
        "per_sample": stats,
    }
    filter_dir.mkdir(parents=True, exist_ok=True)
    (filter_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(rows)} bytes={total} values={n_all} "
          f"min={summary['min']} max={summary['max']} |v|>255={summary['frac_abs_gt_255']:.4%} "
          f"neg={summary['frac_negative']:.4%}")


if __name__ == "__main__":
    main()
