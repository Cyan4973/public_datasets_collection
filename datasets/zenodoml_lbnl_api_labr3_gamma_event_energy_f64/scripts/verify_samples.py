"""Independent re-derivation and check of the LBNL API gamma-energy samples.

For every run: re-validate the pinned footer, re-decode the `energy`,
`energy_orig` and `LaBr[y/n]` column chunks straight from the downloads,
rebuild the expected sample bytes, and compare them with the emitted sample
file and its index row (every field). The LaBr and calibration policies are
re-checked here with separate code (sort-based instead of dict-based), and the
manifest's sample_count / total_size_bytes are compared with the realized
output. Constant, low-cardinality or out-of-envelope samples are fatal.
"""

import argparse
import bisect
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lbnl  # noqa: E402
import lbnlpq as pq  # noqa: E402

INDEX_KEYS = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "float_format", "element_size_bytes", "sample_size_bytes", "value_count", "source_file",
    "source_column", "run", "run_rows", "run_row_groups", "calibration_segment",
    "calibration_segments_in_run", "row_start", "row_end", "channel_offset_vs_previous_segment",
    "distinct_values", "calibration_channels", "calibration_monotone_breaks", "energy_orig_min",
    "energy_orig_max", "min", "max", "sha256",
}


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def decode(dl, prow):
    path = os.path.join(dl, prow["local_name"])
    buf = open(path, "rb").read()
    if len(buf) != prow["length"]:
        fail(f"{path}: {len(buf)} bytes != {prow['length']}")
    inf = {"type": lbnl.COL_TYPES[prow["column"]], "codec": prow["codec"],
           "num_values": prow["num_values"], "uncompressed": prow["uncompressed"], "length": prow["length"]}
    defs, vals = pq.decode_chunk(buf, inf, 1)
    if len(vals) != prow["num_values"] or 0 in defs:
        fail(f"{path}: value count or null mismatch")
    return vals


def calibration_by_sort(orig, energy, label):
    """Return the sorted (channel, energy) table and its monotone breaks; fatal
    if one channel has two energies within the segment."""
    pairs = sorted(zip(orig, energy))
    table = []
    breaks = 0
    for k, v in pairs:
        if table and k == table[-1][0]:
            if v != table[-1][1]:
                fail(f"{label}: energy_orig {k!r} maps to {table[-1][1]!r} and {v!r}")
            continue
        if table and v < table[-1][1]:
            breaks += 1
        table.append((k, v))
    return table, breaks


def lookup(table, k):
    """Binary search the sorted (channel, energy) table; None if absent."""
    i = bisect.bisect_left(table, (k, -math.inf))
    if i < len(table) and table[i][0] == k:
        return table[i][1]
    return None


def check_switch(prev, cur, first_row, label):
    """The new segment must start exactly at the first conflicting row, keep no
    channel energy, and be the previous curve at one constant channel offset.
    Returns the offset."""
    k0, v0 = first_row
    pv = lookup(prev, k0)
    if pv is None or pv == v0:
        fail(f"{label}: first row of the segment does not conflict with the previous segment")
    shared = keep = 0
    for k, v in cur:
        pv = lookup(prev, k)
        if pv is not None:
            shared += 1
            keep += pv == v
    if shared < lbnl.MIN_SHARED or keep:
        fail(f"{label}: switch shares {shared} channels and keeps {keep}")
    by_energy = sorted((v, k) for k, v in prev)
    offs = set()
    matched = 0
    for k, v in cur:
        i = bisect.bisect_left(by_energy, (v, -math.inf))
        if i < len(by_energy) and by_energy[i][0] == v:
            if i + 1 < len(by_energy) and by_energy[i + 1][0] == v:
                fail(f"{label}: previous segment has two channels at energy {v!r}")
            offs.add(k - by_energy[i][1])
            matched += 1
    if len(offs) != 1 or matched < 0.9 * len(cur):
        fail(f"{label}: not a rigid channel shift (offsets {sorted(offs)[:5]}, matched {matched}/{len(cur)})")
    off = offs.pop()
    if off == 0 or off != int(off):
        fail(f"{label}: channel offset {off!r}")
    return int(off)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    dl, root = a.downloads, a.data_root
    try:
        files = lbnl.read_files(a.files)
        plan = lbnl.read_plan(a.plan)
    except lbnl.LbnlError as e:
        fail(str(e))
    idx_path = os.path.join(root, "index", lbnl.DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path) if line.strip()]
    by_run = {}
    for r in rows:
        by_run.setdefault(r["run"], []).append(r)
    if set(by_run) != {f["run"] for f in files}:
        fail(f"index covers runs {sorted(by_run)}; expected the 13 pinned runs")
    sdir = os.path.join(root, "samples", lbnl.DATASET_ID, lbnl.SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir))
    expect_names = sorted(os.path.basename(r["sample_path"]) for r in rows)
    if len(set(expect_names)) != len(rows):
        fail("duplicate sample paths in the index")
    if on_disk != expect_names:
        fail(f"sample directory holds {on_disk}, expected {expect_names}")
    if sorted(os.listdir(os.path.join(root, "samples", lbnl.DATASET_ID))) != [lbnl.SERIES_ID]:
        fail("unexpected extra series directories")

    total_bytes = 0
    total_values = 0
    for fr in files:
        run = fr["run"]
        try:
            meta = lbnl.load_footer(os.path.join(dl, lbnl.footer_name(run)), fr)
            layout = lbnl.check_meta(meta, fr)
            lbnl.compare_plan(run, layout, fr["codec"], plan)
        except (lbnl.LbnlError, pq.ParquetError) as e:
            fail(str(e))
        prow = {(p["row_group"], p["column"]): p for p in plan if p["run"] == run}
        energy = array("d")
        orig = array("d")
        for rg in range(fr["num_row_groups"]):
            lab = decode(dl, prow[(rg, "LaBr[y/n]")])
            if any(v != 1 for v in lab):
                fail(f"run {run} rg {rg}: non-LaBr rows present")
            e = decode(dl, prow[(rg, "energy")])
            o = decode(dl, prow[(rg, "energy_orig")])
            st = layout[rg]["cols"]["energy"]
            if struct.pack("<d", min(e)) != st["stat_min"] or struct.pack("<d", max(e)) != st["stat_max"]:
                fail(f"run {run} rg {rg}: decoded energy min/max differ from footer statistics")
            energy.extend(e)
            orig.extend(o)
        if len(energy) != fr["num_rows"]:
            fail(f"run {run}: {len(energy)} values != footer num_rows {fr['num_rows']}")
        if any(not math.isfinite(x) or not (0.0 < x < 20.0) for x in energy):
            fail(f"run {run}: energy outside (0, 20) MeV or non-finite")
        if any(not math.isfinite(x) or x != int(x) for x in orig):
            fail(f"run {run}: non-integer energy_orig")
        segs = sorted(by_run[run], key=lambda r: r["calibration_segment"])
        if [r["calibration_segment"] for r in segs] != list(range(1, len(segs) + 1)):
            fail(f"run {run}: calibration_segment numbering {[r['calibration_segment'] for r in segs]}")
        cuts = [r["row_start"] for r in segs] + [segs[-1]["row_end"]]
        if cuts[0] != 0 or cuts[-1] != len(energy) or any(
                r["row_end"] != cuts[i + 1] for i, r in enumerate(segs)):
            fail(f"run {run}: segments do not tile the run's rows ({cuts})")
        if cuts[1:-1] != lbnl.EXPECTED_SPLITS.get(run, []):
            fail(f"run {run}: split rows {cuts[1:-1]} != pinned {lbnl.EXPECTED_SPLITS.get(run, [])}")
        prev_table = None
        for si, r in enumerate(segs, 1):
            s0, s1 = r["row_start"], r["row_end"]
            label = f"run {run} cal{si}"
            if s1 - s0 < lbnl.MIN_SEG_ROWS:
                fail(f"{label}: only {s1 - s0} rows")
            table, breaks = calibration_by_sort(orig[s0:s1], energy[s0:s1], label)
            off = None
            if prev_table is not None:
                off = check_switch(prev_table, table, (orig[s0], energy[s0]), label)
            prev_table = table
            seg = energy[s0:s1]
            out = seg
            if sys.byteorder != "little":
                out = array("d", seg)
                out.byteswap()
            exp = out.tobytes()
            got = open(os.path.join(root, r["sample_path"]), "rb").read()
            if got != exp:
                fail(f"{label}: sample bytes differ from the re-derived energy rows")
            # stored-dtype stats straight from the sample bytes
            stored = array("d")
            stored.frombytes(got)
            if sys.byteorder != "little":
                stored.byteswap()
            distinct = len(set(stored))
            lo, hi = min(stored), max(stored)
            if lo == hi or distinct < 1000:
                fail(f"{label}: degenerate sample (distinct={distinct})")
            expect_row = {
                "dataset_id": lbnl.DATASET_ID, "series_id": lbnl.SERIES_ID,
                "sample_path": os.path.join("samples", lbnl.DATASET_ID, lbnl.SERIES_ID,
                                            f"run_{run}_cal{si}.bin"),
                "numeric_kind": "float", "bit_width": 64, "endianness": "little", "float_format": "ieee754",
                "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": len(stored),
                "source_file": fr["file"], "source_column": "energy", "run": run,
                "run_rows": fr["num_rows"], "run_row_groups": fr["num_row_groups"],
                "calibration_segment": si, "calibration_segments_in_run": len(segs),
                "row_start": s0, "row_end": s1, "channel_offset_vs_previous_segment": off,
                "distinct_values": distinct, "calibration_channels": len(table),
                "calibration_monotone_breaks": breaks,
                "energy_orig_min": table[0][0], "energy_orig_max": table[-1][0],
                "min": lo, "max": hi, "sha256": hashlib.sha256(got).hexdigest(),
            }
            if set(r) != INDEX_KEYS:
                fail(f"{label}: index keys {sorted(r)}")
            for k, v in expect_row.items():
                if r[k] != v:
                    fail(f"{label}: index field {k}={r[k]!r}, re-derived {v!r}")
            if distinct != len(table):
                print(f"note: {label} distinct energies {distinct} != calibration channels {len(table)}")
            total_bytes += len(got)
            total_values += len(stored)
            print(f"verified run={run} cal{si}/{len(segs)} rows=[{s0},{s1}) values={len(stored)} "
                  f"distinct={distinct} channels={len(table)} monotone_breaks={breaks} offset={off} "
                  f"min={lo!r} max={hi!r}", flush=True)

    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != lbnl.SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = prim[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if s.get("value_count", total_values) != total_values:
        fail(f"manifest value_count {s.get('value_count')} != realized {total_values}")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
