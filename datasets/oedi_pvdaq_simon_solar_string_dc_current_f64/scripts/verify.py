"""Independently verify the PVDAQ 9069 string-current float64 samples.

Usage: python3 -I verify.py <DATA_ROOT> <RECIPE_DIR>

Re-parses every pinned CSV with the csv module (build.py splits lines by
hand), re-applies the same missing-value policy and quality rejection rules,
and checks that the emitted samples, the sample index and the manifest agree
byte for byte. Rejects constant, degenerate or width-dishonest output.
"""

import csv
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
from datetime import datetime

DATASET_ID = "oedi_pvdaq_simon_solar_string_dc_current_f64"
SERIES_ID = "string_01_dc_current_f64"


def manifest_series(recipe_dir):
    """Minimal TOML read of the primary series sample_count / total_size_bytes."""
    text = open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read()
    block = text.split("[[series]]")[1]
    count = int(re.search(r"^sample_count\s*=\s*(\d+)", block, re.M).group(1))
    size = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", block, re.M).group(1))
    sid = re.search(r'^id\s*=\s*"([^"]+)"', block, re.M).group(1)
    return sid, count, size


def reparse(path):
    with open(path, newline="", encoding="ascii") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        values, dates, last_ts, monotonic = [], [], None, True
        for rec in reader:
            if not rec:
                continue
            if len(rec) != 2:
                raise SystemExit("malformed record %r in %s" % (rec, path))
            ts = datetime.strptime(rec[0], "%Y-%m-%d %H:%M:%S")
            cell = rec[1].strip()
            if not cell:
                continue
            try:
                v = float(cell)
            except ValueError:
                continue
            if v != v or v in (math.inf, -math.inf):
                continue
            if last_ts is not None and ts <= last_ts:
                monotonic = False
            last_ts = ts
            values.append(v)
            dates.append(ts.date())
    return header, values, dates, monotonic


def dead_day_share(values, dates):
    """Share of values in calendar days with >= 48 rows, all exactly 0.0."""
    per_day = {}
    for v, d in zip(values, dates):
        rows, live = per_day.get(d, (0, False))
        per_day[d] = (rows + 1, live or v != 0.0)
    dead = sum(rows for rows, live in per_day.values() if rows >= 48 and not live)
    return dead / len(values)


def expected_reject(values, dates, monotonic):
    n = len(values)
    if n < 1000:
        return True
    hist = {}
    for v in values:
        hist[v] = hist.get(v, 0) + 1
    top = max(hist.values())
    zeros = hist.get(0.0, 0)
    stale, i = 0, 0
    while i < n:
        j = i
        while j + 1 < n and values[j + 1] == values[i]:
            j += 1
        if values[i] != 0.0 and j - i + 1 >= 96:
            stale += j - i + 1
        i = j + 1
    return (not monotonic or top / n >= 0.80 or (n - zeros) / n < 0.20
            or len(hist) < 100 or stale / n > 0.10
            or dead_day_share(values, dates) > 0.30)


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    meta = json.load(open(os.path.join(ddir, "9069_system_metadata.json"), encoding="utf-8"))
    metrics = meta["Metrics"]
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for line in open(index_path, encoding="utf-8"):
        row = json.loads(line)
        assert row["dataset_id"] == DATASET_ID and row["series_id"] == SERIES_ID, row
        assert row["numeric_kind"] == "float" and row["bit_width"] == 64, row
        assert row["endianness"] == "little" and row["element_size_bytes"] == 8, row
        assert row["float_format"] == "ieee754", row
        index[row["combiner"]] = row

    sources = [ln.rstrip("\n").split("\t") for ln in open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8")][1:]
    csvs = sorted((r[1], r[3]) for r in sources if r[0] == "string01_csv")
    assert len(csvs) == 104, len(csvs)

    total_bytes = total_values = 0
    long_repr = nonzero_f32_exact = nonzero = 0
    seen_digests = set()
    for cid, filename in csvs:
        header, values, dates, monotonic = reparse(os.path.join(ddir, filename))
        assert header[0] == "measured_on", header
        assert header[1].startswith("combiner_dc_input_%s.01_dc_current_string_01_(a)_o_" % cid), header
        assert metrics[header[1]]["units"] == "A", header
        rejected = expected_reject(values, dates, monotonic)
        row = index.get(cid)
        if rejected:
            assert row is None, ("sample should have been rejected", cid)
            continue
        assert row is not None, ("missing sample for accepted combiner", cid)
        sample = os.path.join(data_root, row["sample_path"])
        blob = open(sample, "rb").read()
        expect = b"".join(struct.pack("<d", v) for v in values)
        assert blob == expect, ("sample bytes differ from re-derived values", cid)
        assert row["sample_size_bytes"] == len(blob) == 8 * row["value_count"], row
        assert row["value_count"] == len(values), row
        assert row["sha256"] == hashlib.sha256(blob).hexdigest(), row
        stored = struct.unpack("<%dd" % len(values), blob)
        assert row["min"] == min(stored) and row["max"] == max(stored), row
        assert min(stored) != max(stored), ("constant sample", cid)
        assert min(stored) >= -1.0 and max(stored) <= 60.0, ("implausible string current", cid)
        assert row["source_header"] == header[1], row
        assert abs(row["dead_day_share"] - dead_day_share(values, dates)) < 1e-6, row
        digest = hashlib.sha256(blob).digest()
        assert digest not in seen_digests, ("duplicate sample", cid)
        seen_digests.add(digest)
        for v in stored:
            if v != 0.0:
                nonzero += 1
                if struct.unpack("<f", struct.pack("<f", v))[0] == v:
                    nonzero_f32_exact += 1
                if len(repr(v)) > 8:
                    long_repr += 1
        total_bytes += len(blob)
        total_values += len(values)
        del index[cid]
    assert not index, ("index rows without a pinned CSV", sorted(index))

    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = [n for n in os.listdir(sample_dir) if n.endswith(".bin")]
    assert len(on_disk) == len(seen_digests), (len(on_disk), len(seen_digests))

    sid, m_count, m_size = manifest_series(recipe_dir)
    assert sid == SERIES_ID, sid
    assert m_count == len(seen_digests), ("manifest sample_count", m_count, len(seen_digests))
    assert m_size == total_bytes, ("manifest total_size_bytes", m_size, total_bytes)
    assert len(seen_digests) >= 50, len(seen_digests)
    assert total_bytes <= 1_000_000_000, total_bytes
    # Width honesty: a float32 store would not be lossless.
    f32_share = nonzero_f32_exact / nonzero
    assert f32_share < 0.10, ("non-zero values mostly float32-exact", f32_share)
    print("verify ok samples=%d values=%d bytes=%d nonzero_f32_exact_share=%.4f "
          "nonzero_long_repr_share=%.4f" % (len(seen_digests), total_values, total_bytes,
                                            f32_share, long_repr / nonzero))


if __name__ == "__main__":
    main()
