"""Independent verification of the CESNET-QUICEXT-25 ppi_ipt_ms_u16 output.

For every pinned day in days.tsv:
  * re-check the pinned footer sha256 and re-decode the local ppi_ipt / ppi_len chunks
    (row counts, ppi_len == list lengths, leaf count == sum(ppi_len), no null or empty lists)
  * re-derive the integer conversion through a second path: reinterpret the raw binary32 bit
    patterns as array('f') and require float == stored uint16 element by element (so +-0.0 -> 0
    and every other value is an exact integer), with no NaN in the stream
  * compare the re-derived little-endian uint16 stream byte-for-byte with the sample file
    and with the sha256 recorded by download.sh (check.json)
  * recompute every index field from the sample bytes (count, size, min, max)
  * reject constant or near-constant samples: < 500 distinct values, one value covering >= 80%,
    max <= 255, or fewer than 0.5% of values above 255 (a 16-bit stream that never or almost never
    leaves the 8-bit range)
Then check sample count, totals against manifest.toml, and the repository floors.
Usage: verify_ppi.py DATA_ROOT RECIPE_DIR
"""

from __future__ import annotations

import collections
import hashlib
import json
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cesnet_pq as pq  # noqa: E402
import cesnet_ppi as cp  # noqa: E402

DATASET_ID = "hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16"
SERIES_ID = "ppi_ipt_ms_u16"
N_DAYS = 24


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def main(root: Path, recipe: Path) -> int:
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1 or series[0]["role"] != "primary":
        fail("manifest must declare exactly one primary series ppi_ipt_ms_u16")
    series = series[0]
    days = cp.read_days(recipe / "days.tsv")
    if len(days) != N_DAYS or len({d["day"] for d in days}) != N_DAYS:
        fail(f"days.tsv must pin {N_DAYS} distinct days, has {len(days)}")
    for d in days:
        if d["day"][6:8] not in cp.SELECT_DOM:
            fail(f"{d['day']} is not a 1st/15th day")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows) or len(rows) != len(days):
        fail(f"index has {len(rows)} rows for {len(days)} days")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    if on_disk != sorted(f"D{d['day']}.bin" for d in days):
        fail("sample directory does not hold exactly one file per pinned day")
    dl = root / "downloads" / DATASET_ID
    total_values = total_bytes = 0
    sizes = []
    global_counts: collections.Counter = collections.Counter()
    for d in days:
        daydir = dl / d["day"]
        footer = (daydir / "footer.bin").read_bytes()
        if hashlib.sha256(footer).hexdigest() != d["footer_sha256"] or len(footer) != d["footer_len"]:
            fail(f"{d['day']}: footer differs from pin")
        meta = pq.parse_footer(footer)
        if meta[3] != d["rows"] or len(meta[4]) != d["row_groups"]:
            fail(f"{d['day']}: footer rows / row groups differ from pin")
        data, info, rawbits = cp.decode_day(daydir, meta, keep_bits=True)
        if info["flows"] != d["rows"] or info["values"] != d["ipt_values"]:
            fail(f"{d['day']}: decoded flows/values {info['flows']}/{info['values']} != pinned "
                 f"{d['rows']}/{d['ipt_values']}")
        chk = json.loads((daydir / "check.json").read_text())
        if chk["sha256_u16le"] != info["sha256_u16le"]:
            fail(f"{d['day']}: re-derived stream differs from the download-time check")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/D{d['day']}.bin"
        blob = (root / rel).read_bytes()
        if blob != data:
            fail(f"{d['day']}: sample bytes differ from the re-derived stream")
        vals = array("H")
        vals.frombytes(blob)
        floats = array("f")
        floats.frombytes(rawbits)
        if sys.byteorder != "little":
            vals.byteswap()
            floats.byteswap()
        n = len(vals)
        if len(floats) != n:
            fail(f"{d['day']}: raw float count {len(floats)} != sample count {n}")
        # second conversion path: float32 value must equal the stored integer exactly (NaN != anything)
        mism = sum(1 for f, v in zip(floats, vals) if f != v)
        if mism:
            fail(f"{d['day']}: {mism} values where float32 source != stored uint16 (rounding or NaN)")
        cnt = collections.Counter(vals)
        lo, hi = min(cnt), max(cnt)
        top_v, top_n = cnt.most_common(1)[0]
        if len(cnt) < 500 or top_n >= 0.8 * n:
            fail(f"{d['day']}: degenerate ({len(cnt)} distinct, top value {top_v} x{top_n})")
        above8 = sum(c for v, c in cnt.items() if v > 255)
        if hi <= 255 or above8 < 0.005 * n:
            fail(f"{d['day']}: only {above8} of {n} values exceed 255 (max {hi})")
        zeros = cnt.get(0, 0)
        r = by_path.get(rel)
        if r is None:
            fail(f"{rel} missing from index")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
                "value_count": n, "min": lo, "max": hi, "source_file": d["file"],
                "collection_day": d["day"], "flows": info["flows"], "sha256": info["sha256_u16le"]}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index field {k}={r.get(k)!r}, expected {v!r}")
        global_counts.update(cnt)
        total_values += n
        total_bytes += len(blob)
        sizes.append(n)
        print(f"verify {d['day']} ok flows={info['flows']} values={n} distinct={len(cnt)} max={hi} "
              f"zero={zeros / n:.4f} gt255={above8 / n:.4f} top={top_v}:{top_n / n:.4f} "
              f"first_ipt_nonzero_flows={info['first_ipt_nonzero_flows']}", flush=True)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_values < 10_000 or median < 1000 or sizes[0] < 1000:
        fail("below repository floor")
    top = global_counts.most_common(1)[0]
    gt = sum(c for v, c in global_counts.items() if v > 255)
    print(f"verify done samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
          f"distinct={len(global_counts)} top={top[0]}:{top[1] / total_values:.4f} gt255={gt / total_values:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
