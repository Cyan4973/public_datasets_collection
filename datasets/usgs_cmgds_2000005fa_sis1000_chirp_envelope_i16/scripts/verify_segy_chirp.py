#!/usr/bin/env python3
"""Independent verifier for usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16.

Re-derives every sample from the downloaded SEG-Y files with a separate decode
path (struct.unpack of big-endian '>h' words and struct.pack of '<h', rather
than the builder's array.byteswap), then checks sample bytes, every index
field, stored-value statistics, degeneracy thresholds (same policy as the
build: no value dropped, zeros and negatives kept verbatim), and the manifest
sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import json
import re
import struct
from pathlib import Path

DATASET_ID = "usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16"
SERIES_ID = "sis1000_chirp_envelope_i16"
REQUIRED_INDEX_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                         "element_size_bytes", "sample_size_bytes", "value_count")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def manifest_series_totals(manifest_text: str) -> tuple[int, int]:
    block = manifest_text.split("[[series]]", 1)
    if len(block) != 2:
        fail("manifest has no [[series]] block")
    body = block[1]
    if f'id = "{SERIES_ID}"' not in body:
        fail("manifest series id mismatch")
    count = re.search(r"^sample_count\s*=\s*(\d+)", body, re.M)
    total = re.search(r"^total_size_bytes\s*=\s*(\d+)", body, re.M)
    if not count or not total:
        fail("manifest lacks sample_count / total_size_bytes")
    return int(count.group(1)), int(total.group(1))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    data_root = Path(args.data_dir).resolve()
    recipe_dir = Path(args.recipe_dir).resolve()

    with (recipe_dir / "sources.tsv").open(newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(sources):
        fail(f"index has {len(rows)} rows, sources.tsv has {len(sources)}")
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if len(on_disk) != len(rows):
        fail(f"{len(on_disk)} files in {samples_dir}, expected {len(rows)}")

    total_bytes = total_values = total_zeros = total_neg = 0
    for src, row in zip(sources, rows):
        for field in REQUIRED_INDEX_FIELDS:
            if field not in row:
                fail(f"index row lacks {field}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail(f"index row type fields wrong: {row['sample_path']}")
        if row["source_file"] != src["file"]:
            fail(f"index order differs from sources.tsv at {src['file']}")
        seg = data_root / "downloads" / DATASET_ID / "segy" / src["file"]
        ns, traces, size = int(src["ns"]), int(src["traces"]), int(src["size_bytes"])
        if seg.stat().st_size != size:
            fail(f"{seg.name}: size mismatch")
        sample = data_root / row["sample_path"]
        if not sample.is_file():
            fail(f"missing sample {sample}")
        expected_values = ns * traces
        if row["value_count"] != expected_values or row["shape"] != [traces, ns]:
            fail(f"{sample.name}: value_count/shape mismatch")
        if sample.stat().st_size != 2 * expected_values or row["sample_size_bytes"] != 2 * expected_values:
            fail(f"{sample.name}: byte size mismatch")

        rec = 240 + 2 * ns
        unpack_be = struct.Struct(f">{ns}h").unpack
        pack_le = struct.Struct(f"<{ns}h").pack
        src_hash = hashlib.sha256()
        out_hash = hashlib.sha256()
        zeros = neg = 0
        vmin, vmax = 32767, -32768
        seen: set[int] = set()
        with seg.open("rb") as fin, sample.open("rb") as fout:
            head = fin.read(3600)
            src_hash.update(head)
            text = codecs.decode(head[:3200], "cp037")
            if "Triton" not in text or "SIS-1000" not in text:
                fail(f"{seg.name}: EBCDIC header does not name Triton / SIS-1000")
            dt, bns = struct.unpack(">H", head[3216:3218])[0], struct.unpack(">H", head[3220:3222])[0]
            fmt = struct.unpack(">H", head[3224:3226])[0]
            if (dt, bns, fmt) != (263, ns, 3):
                fail(f"{seg.name}: binary header dt/ns/fmt = {(dt, bns, fmt)}")
            if (size - 3600) != traces * rec:
                fail(f"{seg.name}: file is not consumed exactly")
            for t in range(traces):
                block = fin.read(rec)
                src_hash.update(block)
                if len(block) != rec:
                    fail(f"{seg.name}: truncated at trace {t}")
                if struct.unpack(">H", block[114:116])[0] != ns or struct.unpack(">H", block[116:118])[0] != 263:
                    fail(f"{seg.name}: trace {t} header ns/dt mismatch")
                vals = unpack_be(block[240:])
                expected = pack_le(*vals)
                got = fout.read(2 * ns)
                if got != expected:
                    fail(f"{sample.name}: bytes differ from source at trace {t}")
                out_hash.update(got)
                zeros += vals.count(0)
                neg += sum(1 for v in vals if v < 0)
                lo, hi = min(vals), max(vals)
                vmin = lo if lo < vmin else vmin
                vmax = hi if hi > vmax else vmax
                seen.update(vals)
            if fin.read(1) or fout.read(1):
                fail(f"{seg.name}: trailing bytes in source or sample")
        if src_hash.hexdigest() != row["source_sha256"]:
            fail(f"{seg.name}: source SHA-256 differs from index")
        if src.get("sha256", "-") not in ("", "-") and src["sha256"] != row["source_sha256"]:
            fail(f"{seg.name}: source SHA-256 differs from pinned sources.tsv value")
        if out_hash.hexdigest() != row["sha256"]:
            fail(f"{sample.name}: sample SHA-256 differs from index")
        if (vmin, vmax, len(seen)) != (row["min"], row["max"], row["distinct_values"]):
            fail(f"{sample.name}: min/max/distinct differ from index")
        zf = zeros / expected_values
        if abs(zf - row["zero_fraction"]) > 1e-6 or abs(neg / expected_values - row["negative_fraction"]) > 1e-6:
            fail(f"{sample.name}: zero/negative fraction differs from index")
        if vmin == vmax or len(seen) < 256 or zf >= 0.8 or vmax < 1000:
            fail(f"{sample.name}: degenerate sample")
        total_bytes += sample.stat().st_size
        total_values += expected_values
        total_zeros += zeros
        total_neg += neg
        print(f"ok {sample.name}: traces={traces} ns={ns} min={vmin} max={vmax} distinct={len(seen)} "
              f"zero={zf:.4f} neg={neg / expected_values:.5f}", flush=True)

    m_count, m_bytes = manifest_series_totals((recipe_dir / "manifest.toml").read_text())
    if (m_count, m_bytes) != (len(rows), total_bytes):
        fail(f"manifest sample_count/total_size_bytes {(m_count, m_bytes)} != realized {(len(rows), total_bytes)}")
    values_sorted = sorted(r["value_count"] for r in rows)
    median = values_sorted[len(values_sorted) // 2]
    if total_values < 10_000 or median < 1_000:
        fail("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"zero_fraction={total_zeros / total_values:.4f} negative_fraction={total_neg / total_values:.5f}")


if __name__ == "__main__":
    main()
