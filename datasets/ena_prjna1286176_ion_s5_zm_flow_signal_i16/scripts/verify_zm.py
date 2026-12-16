#!/usr/bin/env python3
"""Independent verifier for ena_prjna1286176_ion_s5_zm_flow_signal_i16.

Shares no code with scripts/ion_zm.py: BGZF members are inflated with the
stdlib gzip module (which checks every member CRC32/ISIZE), and BAM records
and aux tags are walked by a separate table-driven reader. Every emitted
sample must be byte-identical to the re-derived ZM:B:s concatenation, and the
auxiliary per-read length arrays must match. Distribution checks reject
constant or structurally degenerate output.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "ena_prjna1286176_ion_s5_zm_flow_signal_i16"
PRIMARY = "ion_zm_flow_signal_i16"
AUX = "ion_zm_read_flow_count_u16"
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")
# aux value sizes by type byte; 0 = NUL-terminated, -1 = typed array
TYPE_SIZE = {ord("A"): 1, ord("c"): 1, ord("C"): 1, ord("s"): 2, ord("S"): 2, ord("i"): 4, ord("I"): 4,
             ord("f"): 4, ord("Z"): 0, ord("H"): 0, ord("B"): -1}
ARRAY_ELEM = {ord("c"): 1, ord("C"): 1, ord("s"): 2, ord("S"): 2, ord("i"): 4, ord("I"): 4, ord("f"): 4}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def exact(fh, n: int) -> bytes:
    b = fh.read(n)
    if len(b) != n:
        fail(f"truncated BAM stream (wanted {n}, got {len(b)})")
    return b


def rederive(path: Path) -> tuple[bytearray, list[int]]:
    zm_all = bytearray()
    lens: list[int] = []
    with gzip.open(path, "rb") as fh:
        if exact(fh, 4) != b"BAM\x01":
            fail(f"{path.name}: bad BAM magic")
        (l_text,) = struct.unpack("<i", exact(fh, 4))
        exact(fh, l_text)
        (n_ref,) = struct.unpack("<i", exact(fh, 4))
        for _ in range(n_ref):
            (l_name,) = struct.unpack("<i", exact(fh, 4))
            exact(fh, l_name + 4)
        while True:
            head = fh.read(4)
            if not head:
                break
            if len(head) < 4:
                fail(f"{path.name}: truncated record size")
            (bs,) = struct.unpack("<i", head)
            r = exact(fh, bs)
            l_rn = r[8]
            n_cig = r[12] | (r[13] << 8)
            (l_seq,) = struct.unpack_from("<i", r, 16)
            k = 32 + l_rn + 4 * n_cig + ((l_seq + 1) >> 1) + l_seq
            found = None
            while k < bs:
                tag = r[k:k + 2]
                ty = r[k + 2]
                k += 3
                size = TYPE_SIZE.get(ty)
                if size is None:
                    fail(f"{path.name}: unknown aux type {chr(ty)!r}")
                if size > 0:
                    k += size
                elif size == 0:
                    k = r.index(0, k) + 1
                else:
                    sub = r[k]
                    (count,) = struct.unpack_from("<I", r, k + 1)
                    start = k + 5
                    k = start + count * ARRAY_ELEM[sub]
                    if tag == b"ZM":
                        if found is not None or sub != ord("s"):
                            fail(f"{path.name}: duplicate ZM or ZM not int16")
                        found = (start, k, count)
            if k != bs:
                fail(f"{path.name}: aux walk ended at {k}, record size {bs}")
            if found is None:
                fail(f"{path.name}: read without ZM")
            zm_all += r[found[0]:found[1]]
            lens.append(found[2])
    return zm_all, lens


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sources", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    data_root = args.data_root
    manifest = tomllib.loads(args.manifest.read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY, AUX} or series[PRIMARY]["role"] != "primary" or series[AUX]["role"] != "auxiliary":
        fail("manifest series set/roles changed")
    with args.sources.open(newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    idx: dict[tuple[str, str], dict] = {}
    for row in rows:
        missing = [k for k in REQUIRED_KEYS if k not in row]
        if missing:
            fail(f"index row missing {missing}")
        want = (DATASET_ID, "int" if row["series_id"] == PRIMARY else "uint", 16, "little", 2)
        if row["series_id"] not in (PRIMARY, AUX) or \
                (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != want:
            fail(f"index row type fields wrong: {row['sample_path']}")
        idx[(row["series_id"], row["source_file"])] = row
    if len(rows) != 2 * len(sources) or any((s, src["bam_file"]) not in idx for s in (PRIMARY, AUX) for src in sources):
        fail("index rows do not cover exactly the pinned BAMs for both series")
    for sid in (PRIMARY, AUX):
        on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / sid).glob("*"))
        if on_disk != sorted(Path(idx[(sid, s["bam_file"])]["sample_path"]).name for s in sources):
            fail(f"{sid}: sample directory has unindexed or missing files")

    totals = {PRIMARY: 0, AUX: 0}
    global_hist: Counter = Counter()
    for i, src in enumerate(sources, 1):
        bam = data_root / "downloads" / DATASET_ID / src["bam_file"]
        md5 = hashlib.md5()
        with bam.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                md5.update(chunk)
        if md5.hexdigest() != src["submitted_md5"]:
            fail(f"{src['bam_file']}: source md5 mismatch")
        expected, lens = rederive(bam)
        if len(lens) != int(src["ena_read_count"]):
            fail(f"{src['bam_file']}: {len(lens)} reads != ENA read_count {src['ena_read_count']}")
        prow, arow = idx[(PRIMARY, src["bam_file"])], idx[(AUX, src["bam_file"])]
        sample = (data_root / prow["sample_path"]).read_bytes()
        if sample != expected:
            fail(f"{prow['sample_path']}: bytes differ from independent re-derivation")
        if len(sample) != prow["sample_size_bytes"] or len(sample) != 2 * prow["value_count"] \
                or hashlib.sha256(sample).hexdigest() != prow["sha256"]:
            fail(f"{prow['sample_path']}: size/value_count/sha256 mismatch")
        aux = (data_root / arow["sample_path"]).read_bytes()
        if aux != struct.pack(f"<{len(lens)}H", *lens) or arow["value_count"] != len(lens) \
                or arow["sample_size_bytes"] != len(aux) or sum(lens) != prow["value_count"]:
            fail(f"{arow['sample_path']}: per-read ZM lengths mismatch")
        vals = memoryview(sample).cast("h")  # little-endian host asserted below
        hist = Counter(vals)
        n = len(vals)
        vmin, vmax = min(hist), max(hist)
        if (vmin, vmax) != (prow["min"], prow["max"]):
            fail(f"{prow['sample_path']}: min/max mismatch")
        top_v, top_c = hist.most_common(1)[0]
        odd = sum(c for v, c in hist.items() if v & 1)
        neg = sum(c for v, c in hist.items() if v < 0)

        def band(lo: int, hi: int) -> float:
            return sum(c for v, c in hist.items() if lo <= v <= hi) / n

        zero, trough1, one, trough2, two = band(-32, 32), band(96, 160), band(192, 288), band(320, 384), band(416, 512)
        problems = []
        if vmin == vmax or len(hist) < 300 or top_c / n > 0.25:
            problems.append(f"degenerate distinct={len(hist)} top={top_v}:{top_c / n:.3f}")
        if odd / n > 0.001:
            problems.append(f"odd fraction {odd / n:.5f} breaks the even (x256, LSB 0) lattice")
        if not 0.02 <= neg / n <= 0.40:
            problems.append(f"negative fraction {neg / n:.3f} outside 0-mer noise expectations")
        if not (zero > 2 * trough1 and one > 2 * trough1 and two > trough2):
            problems.append(f"homopolymer peaks missing 0:{zero:.3f} t1:{trough1:.3f} 1:{one:.3f} t2:{trough2:.3f} 2:{two:.3f}")
        if problems:
            fail(f"{prow['sample_path']}: " + "; ".join(problems))
        global_hist.update(hist)
        totals[PRIMARY] += len(sample)
        totals[AUX] += len(aux)
        print(f"[{i}/{len(sources)}] ok {src['bam_file']} reads={len(lens)} values={n} range={vmin}..{vmax} "
              f"neg={neg / n:.4f} odd={odd} distinct={len(hist)} top={top_v}:{top_c / n:.3f} "
              f"bands 0:{zero:.3f} 96-160:{trough1:.3f} 192-288:{one:.3f} 320-384:{trough2:.3f} 416-512:{two:.3f}")

    for sid in (PRIMARY, AUX):
        s = series[sid]
        if s["sample_count"] != len(sources) or s["total_size_bytes"] != totals[sid]:
            fail(f"manifest {sid} sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {len(sources)}/{totals[sid]}")
    if totals[PRIMARY] > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    vc = sorted(idx[(PRIMARY, s["bam_file"])]["value_count"] for s in sources)
    print(f"verify complete samples={len(sources)} primary_bytes={totals[PRIMARY]} aux_bytes={totals[AUX]} "
          f"median_values={vc[len(vc) // 2]} distinct_global={len(global_hist)} "
          f"range={min(global_hist)}..{max(global_hist)}")


if __name__ == "__main__":
    if struct.pack("=H", 1) != b"\x01\x00":
        fail("verifier assumes a little-endian host")
    main()
