"""Independent verification of the built samples.

Usage: verify_samples.py <recipe_dir> <data_dir>

1. Index schema, file presence, sizes, SHA-256, shape bookkeeping.
2. Re-derivation: re-decode every pinned range from the downloads and require
   each row to be byte-identical to its sample (and positions = len(input_ids)-1).
3. Value checks recomputed from the sample files with a different method than
   build (float rank mapping instead of uint16 word order): finiteness, sign,
   exact min/max from the stored bf16, per-position rank-order violations.
4. Degeneracy: no constant sample, >= 1000 distinct words overall, >= 99.9 %
   non-increasing steps (a misaligned decode gives ~50 %), duplicate rows <= 1 %.
5. Aggregates against manifest.toml and the repository floors.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import operator
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_download  # noqa: E402
import glmpq  # noqa: E402

DATASET_ID = "hf_glm47_distillkit_top128_logprobs_bf16"
SERIES_ID = "glm47_fp8_top128_next_token_logprobs_bf16"
TOP_K = 128
POSITIVE_TOLERANCE = 1e-6  # same policy as build_samples.py
REQUIRED = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 16,
    "float_format": "bfloat16", "endianness": "little", "element_size_bytes": 2,
}


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def words(data):
    a = array.array("H")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def main():
    recipe = Path(sys.argv[1]).resolve()
    data_dir = Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    ms = series[0]
    if ms.get("float_format") != "bfloat16" or ms.get("bit_width") != 16:
        fail("manifest series must be 16-bit bfloat16")
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_key = {}
    for r in rows:
        for k, v in REQUIRED.items():
            if r.get(k) != v:
                fail(f"{r.get('sample_path')}: {k}={r.get(k)!r}")
        key = (r["source_file"], r["source_row"])
        if key in by_key:
            fail(f"duplicate index entry {key}")
        by_key[key] = r

    # 2. re-derivation from the downloads
    res_path = recipe / "scripts" / "resources.json"
    res = json.loads(res_path.read_text())
    dl = data_dir / "downloads" / DATASET_ID
    expected = 0
    for pin in res["parquet_files"]:
        name = pin["name"]
        stem = name.removesuffix(".parquet")
        tail = dl / f"{stem}.footer.bin"
        rng = dl / f"{stem}.range_0_logprobs_end.bin"
        check_download.cmd_range(str(res_path), name, str(tail), str(rng))
        _, cols = check_download.parse_footer(pin, tail)
        buf = rng.read_bytes()
        ids_len = glmpq.list_lengths(buf, cols[check_download.IDS_PATH], 0, 3, 1)
        n = 0
        for r, row in glmpq.iter_list_list_u8_rows(buf, cols[check_download.LOGPROB_PATH], 0, 5, 2, 2 * TOP_K, {}):
            ent = by_key.get((name, r))
            if ent is None:
                fail(f"{name} row {r} missing from the index")
            if len(row) != 2 * TOP_K * (ids_len[r] - 1):
                fail(f"{name} row {r}: positions != len(input_ids) - 1")
            if hashlib.sha256(row).hexdigest() != ent["sha256"]:
                fail(f"{name} row {r}: re-decoded bytes differ from the build's hash")
            n += 1
        if n != pin["num_rows"]:
            fail(f"{name}: re-decoded {n} rows, expected {pin['num_rows']}")
        expected += n
        del buf
    if expected != len(rows):
        fail(f"index has {len(rows)} rows, re-derivation produced {expected}")

    # 3./4. per-sample value checks from the sample files
    total_values = total_bytes = total_steps = total_viol = total_zero = total_positive = 0
    gmin, gmax = math.inf, -math.inf
    distinct = set()
    hashes = Counter()
    sizes = []
    for r in rows:
        p = data_dir / r["sample_path"]
        if not p.is_file():
            fail(f"missing sample {p}")
        data = p.read_bytes()
        if len(data) != r["sample_size_bytes"] or len(data) != 2 * r["value_count"]:
            fail(f"{p}: size bookkeeping mismatch")
        if r["value_count"] % TOP_K or r["shape"] != [r["value_count"] // TOP_K, TOP_K]:
            fail(f"{p}: not positions x {TOP_K}")
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            fail(f"{p}: SHA-256 mismatch")
        hashes[r["sha256"]] += 1
        a = words(data)
        uniq = set(a)
        if len(uniq) < 2:
            fail(f"{p}: constant sample")
        fv = {w: struct.unpack("<f", struct.pack("<I", w << 16))[0] for w in uniq}
        if any(not math.isfinite(v) for v in fv.values()):
            fail(f"{p}: non-finite bf16 value")
        total_positive += sum(a.count(w) for w, v in fv.items() if v > 0)
        lo, hi = min(fv.values()), max(fv.values())
        if lo != r["min"] or hi != r["max"]:
            fail(f"{p}: min/max {lo}/{hi} != index {r['min']}/{r['max']}")
        # rank mapping: equal floats share a rank; violation = next rank larger
        order = sorted(set(fv.values()))
        rank_of_val = {v: i for i, v in enumerate(order)}
        rank = {w: rank_of_val[v] for w, v in fv.items()}
        rk = [rank[w] for w in a]
        viol = sum(map(operator.lt, rk[:-1], rk[1:]))
        viol -= sum(map(operator.lt, rk[TOP_K - 1 :: TOP_K], rk[TOP_K::TOP_K]))
        if viol != r["rank_order_violations"]:
            fail(f"{p}: rank-order violations {viol} != index {r['rank_order_violations']}")
        npos = r["value_count"] // TOP_K
        total_steps += npos * (TOP_K - 1)
        total_viol += viol
        total_zero += sum(a.count(w) for w, v in fv.items() if v == 0)
        total_values += r["value_count"]
        total_bytes += len(data)
        sizes.append(r["value_count"])
        gmin, gmax = min(gmin, lo), max(gmax, hi)
        distinct |= uniq
    on_disk = sorted(x.name for x in (data_dir / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from the index")
    if total_positive > POSITIVE_TOLERANCE * total_values:
        fail(f"{total_positive} positive log-probabilities (same tolerance as build)")
    frac = 1 - total_viol / total_steps
    if frac < 0.999:
        fail(f"non-increasing fraction {frac:.6f} < 0.999: rank layout is wrong")
    if len(distinct) < 1000:
        fail(f"only {len(distinct)} distinct bf16 words")
    dups = sum(c - 1 for c in hashes.values() if c > 1)
    if dups > 0.01 * len(rows):
        fail(f"{dups} duplicate sample rows")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_values < 10000 or median < 1000:
        fail("below repository floors")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
          f"min_values={sizes[0]} distinct_words={len(distinct)} min={gmin} max={gmax} exact_zero_values={total_zero} "
          f"positive_values={total_positive} nonincreasing_fraction={frac:.7f} rank_violations={total_viol} duplicate_rows={dups}")


if __name__ == "__main__":
    main()
