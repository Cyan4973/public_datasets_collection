"""Decode the pinned DistillKit ranges into one bf16 sample per Parquet row.

Usage: build_samples.py <recipe_dir> <data_dir>

For each pinned file: parse the footer, decode the input_ids levels (per-row
token counts), then stream the compressed_logprobs list<list<uint8>> column
row by row. Each inner list is exactly 256 bytes = 128 little-endian bfloat16
log-probabilities of one token position (DistillKit writes
`logprobs[..., :128].to(bfloat16).view(uint8)`). Row r is written verbatim as
`<file>_row<r>.bin`: positions x 128 bf16, position-major, little-endian.
"""

from __future__ import annotations

import array
import hashlib
import json
import operator
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_download  # noqa: E402
import glmpq  # noqa: E402

DATASET_ID = "hf_glm47_distillkit_top128_logprobs_bf16"
SERIES_ID = "glm47_fp8_top128_next_token_logprobs_bf16"
TOP_K = 128
INNER_BYTES = 2 * TOP_K
POSITIVE_TOLERANCE = 1e-6  # fraction of values > 0 tolerated (reported); none expected


def bf16(w):
    return struct.unpack("<f", struct.pack("<I", w << 16))[0]


def row_stats(row):
    """Stats of one row of little-endian bf16 words (exact, from the stored words)."""
    a = array.array("H")
    a.frombytes(bytes(row))
    if sys.byteorder != "little":
        a.byteswap()
    uniq = set(a)
    fv = {w: bf16(w) for w in uniq}
    nonfinite = sum(a.count(w) for w, v in fv.items() if v != v or v in (float("inf"), float("-inf")))
    positive = sum(a.count(w) for w, v in fv.items() if v > 0)
    finite_vals = [v for v in fv.values() if v == v and abs(v) != float("inf")]
    n = len(a)
    npos = n // TOP_K
    if positive == 0 and not (0x0000 in uniq and 0x8000 in uniq):
        # all values <= 0: float order is the reverse of uint16 word order for
        # sign-set words, and +0 (word 0) is the maximum; a step i -> i+1 increases
        # (violates non-increasing order) iff word[i] > word[i+1].
        viol = sum(map(operator.gt, a[:-1], a[1:]))
        last = a[TOP_K - 1 :: TOP_K]
        first = a[TOP_K::TOP_K]
        viol -= sum(map(operator.gt, last[: len(first)], first))
    else:
        viol = 0
        for p in range(npos):
            blk = [bf16(w) for w in a[p * TOP_K : (p + 1) * TOP_K]]
            viol += sum(1 for x, y in zip(blk, blk[1:]) if y > x)
    return {
        "value_count": n,
        "positions": npos,
        "distinct_words": len(uniq),
        "nonfinite": nonfinite,
        "positive": positive,
        "min": min(finite_vals) if finite_vals else None,
        "max": max(finite_vals) if finite_vals else None,
        "steps": npos * (TOP_K - 1),
        "violations": viol,
        "top1_sum": sum(bf16(w) for w in a[0::TOP_K]),
    }


def main():
    recipe = Path(sys.argv[1]).resolve()
    data_dir = Path(sys.argv[2])
    res_path = recipe / "scripts" / "resources.json"
    res = json.loads(res_path.read_text())
    dl = data_dir / "downloads" / DATASET_ID
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    check_download.cmd_card(str(dl / "dataset_card.md"), str(dl / "compression_config.yaml"))
    index_rows = []
    per_file = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "positions": 0, "steps": 0, "violations": 0,
              "positive": 0, "nonfinite": 0, "min": None, "max": None, "distinct_words": set()}
    for pin in res["parquet_files"]:
        name = pin["name"]
        stem = name.removesuffix(".parquet")
        tail = dl / f"{stem}.footer.bin"
        rng = dl / f"{stem}.range_0_logprobs_end.bin"
        check_download.cmd_range(str(res_path), name, str(tail), str(rng))
        _, cols = check_download.parse_footer(pin, tail)
        buf = rng.read_bytes()
        ids_len = glmpq.list_lengths(buf, cols[check_download.IDS_PATH], 0, 3, 1)
        if len(ids_len) != pin["num_rows"] or sum(ids_len) != pin["input_ids"]["num_values"]:
            raise SystemExit(f"{name}: input_ids levels disagree with the footer")
        stats = {}
        fstat = {"file": name, "rows": 0, "values": 0, "positions": 0, "violations": 0, "steps": 0,
                 "positive": 0, "min": None, "max": None, "min_positions": None, "max_positions": None}
        lp_col = cols[check_download.LOGPROB_PATH]
        for r, row in glmpq.iter_list_list_u8_rows(buf, lp_col, 0, 5, 2, INNER_BYTES, stats):
            if r >= pin["num_rows"]:
                raise SystemExit(f"{name}: more logprob rows than num_rows")
            if len(row) % INNER_BYTES:
                raise SystemExit(f"{name} row {r}: byte length not a multiple of {INNER_BYTES}")
            npos = len(row) // INNER_BYTES
            if npos != ids_len[r] - 1:
                raise SystemExit(f"{name} row {r}: {npos} positions but {ids_len[r]} input ids")
            st = row_stats(row)
            if st["nonfinite"]:
                raise SystemExit(f"{name} row {r}: {st['nonfinite']} non-finite bf16 values")
            if st["distinct_words"] < 2:
                raise SystemExit(f"{name} row {r}: constant row")
            rel = Path("samples") / DATASET_ID / SERIES_ID / f"{stem}_row{r:04d}.bin"
            data = bytes(row)
            (data_dir / rel).write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(rel),
                "numeric_kind": "float",
                "bit_width": 16,
                "float_format": "bfloat16",
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(data),
                "value_count": st["value_count"],
                "shape": [npos, TOP_K],
                "source_file": name,
                "source_row": r,
                "token_positions": npos,
                "min": st["min"],
                "max": st["max"],
                "distinct_words": st["distinct_words"],
                "rank_order_violations": st["violations"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            fstat["rows"] += 1
            for k in ("values", "positions", "violations", "steps", "positive"):
                fstat[k] += st["value_count" if k == "values" else k]
            fstat["min"] = st["min"] if fstat["min"] is None else min(fstat["min"], st["min"])
            fstat["max"] = st["max"] if fstat["max"] is None else max(fstat["max"], st["max"])
            fstat["min_positions"] = npos if fstat["min_positions"] is None else min(fstat["min_positions"], npos)
            fstat["max_positions"] = npos if fstat["max_positions"] is None else max(fstat["max_positions"], npos)
            totals["distinct_words"].update(set(array.array("H", data)))
        if fstat["rows"] != pin["num_rows"] or fstat["values"] * 2 != pin["logprobs"]["num_values"]:
            raise SystemExit(f"{name}: realized rows/values disagree with the footer: {fstat}")
        fstat["page_stats"] = {k: (v if not isinstance(v, dict) else {str(a): b for a, b in v.items()})
                               for k, v in stats.items()}
        per_file.append(fstat)
        print(f"file={name} rows={fstat['rows']} values={fstat['values']} positions={fstat['positions']} "
              f"min={fstat['min']} max={fstat['max']} positive={fstat['positive']} "
              f"nonincreasing_fraction={1 - fstat['violations'] / fstat['steps']:.7f} pages={stats.get('page_types')}",
              flush=True)
        for k in ("values", "positions", "violations", "steps", "positive"):
            totals[k] += fstat[k]
        totals["samples"] += fstat["rows"]
        totals["bytes"] += fstat["values"] * 2
        totals["min"] = fstat["min"] if totals["min"] is None else min(totals["min"], fstat["min"])
        totals["max"] = fstat["max"] if totals["max"] is None else max(totals["max"], fstat["max"])
        del buf

    if totals["positive"] > POSITIVE_TOLERANCE * totals["values"]:
        raise SystemExit(f"{totals['positive']} values > 0: log-probabilities cannot be positive; decode is suspect")
    distinct = len(totals.pop("distinct_words"))
    if distinct < 1000:
        raise SystemExit(f"only {distinct} distinct bf16 words overall")
    sizes = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        **totals,
        "distinct_words": distinct,
        "nonincreasing_fraction": 1 - totals["violations"] / totals["steps"],
        "median_sample_values": sizes[len(sizes) // 2],
        "min_sample_values": sizes[0],
        "missing_value_policy": "no rows dropped; non-finite values fatal; positive values reported (none expected)",
        "files": per_file,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print(f"build_summary samples={totals['samples']} values={totals['values']} bytes={totals['bytes']} "
          f"median_values={summary['median_sample_values']} distinct_words={distinct} "
          f"min={totals['min']} max={totals['max']} positive={totals['positive']} "
          f"nonincreasing_fraction={summary['nonincreasing_fraction']:.7f}")


if __name__ == "__main__":
    main()
