#!/usr/bin/env python3
"""Independent verification of the WIBS-5 per-particle float64 samples.

Re-derives every sample from the local raw HDF5 files with a separate chunk
assembly path (field-level datatype decode, chunks placed by offset into a
preallocated buffer with coverage bookkeeping, values unpacked with ``array``
instead of ``struct``), then checks it byte-for-byte against the emitted
sample, re-checks the missing-value policy (Asphericity instrument NaN kept, only the
0xfff8000000000000 pattern; null records with 0x7fffffffffffffff in Size_um,
Asphericity and NF_Sizer_Relative_Peak of the same row kept; nothing else), recomputes index statistics,
confirms every skipped file really is below MIN_PARTICLES (or degenerate),
rejects constant/degenerate samples and series, and checks manifest totals.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import array  # noqa: E402
import json  # noqa: E402
import tomllib  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wibs as W  # noqa: E402  (constants and file list only)
from wibs import H  # noqa: E402  (repository HDF5 reader)

INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def le_doubles(data: bytes) -> array.array:
    a = array.array("d")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def le_u64(data: bytes) -> array.array:
    a = array.array("Q")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def check_dtype_fields(dtype: bytes) -> None:
    klass, version = dtype[0] & 0x0F, dtype[0] >> 4
    bits0, bits1 = dtype[1], dtype[2]
    size = int.from_bytes(dtype[4:8], "little")
    offset = int.from_bytes(dtype[8:10], "little")
    precision = int.from_bytes(dtype[10:12], "little")
    exp_loc, exp_size, man_loc, man_size = dtype[12], dtype[13], dtype[14], dtype[15]
    bias = int.from_bytes(dtype[16:20], "little")
    ok = (klass == 1 and version == 1 and (bits0 & 0x41) == 0 and (bits0 & 0x30) == 0x20 and bits1 == 63
          and size == 8 and offset == 0 and precision == 64 and exp_loc == 52 and exp_size == 11
          and man_loc == 0 and man_size == 52 and bias == 1023)
    if not ok:
        raise ValueError(f"datatype is not little-endian IEEE binary64: {dtype.hex()}")


def assemble(h5: H.H5File, address: int) -> bytes:
    info = h5.dataset(address)
    check_dtype_fields(bytes(info["datatype"]))
    if info["filters"] or info["layout_class"] != 2:
        raise ValueError(f"filters={info['filters']} layout={info['layout_class']}")
    (n,) = info["shape"]
    (c,) = info["chunk_shape"]
    if int(info["element_size"]) != 8:
        raise ValueError("element size != 8")
    if n == 0:
        return b""
    nchunks = -(-n // c)
    buf = bytearray(nchunks * c * 8)
    seen = [False] * nchunks
    for entry in h5.chunks(int(info["chunk_btree"]), 1):
        start, tail = entry["offsets"]
        if tail != 0 or start % c or not 0 <= start // c < nchunks:
            raise ValueError(f"bad chunk offset {entry['offsets']}")
        k = start // c
        if seen[k]:
            raise ValueError(f"duplicate chunk {start}")
        if entry["filter_mask"] or entry["stored_bytes"] != c * 8:
            raise ValueError("filtered or short chunk")
        seen[k] = True
        buf[k * c * 8 : (k + 1) * c * 8] = h5.read(int(entry["address"]), c * 8)
    if not all(seen):
        raise ValueError(f"missing chunks: {[i * c for i, s in enumerate(seen) if not s][:5]}")
    return bytes(buf[: n * 8])


def file_stats(size_raw: bytes, asph_raw: bytes, peak_raw: bytes) -> dict:
    """Same missing-value policy as wibs.check_values, written independently.

    A row whose Size_um bits are NULL_BITS must have NULL_BITS in Asphericity
    and NF_Sizer_Relative_Peak too (null record, kept, counted as NaN in both
    series).  Elsewhere NULL_BITS is fatal, Size_um must be in range, and
    Asphericity is in range or exactly NAN_BITS.
    """
    sb, ab, pb = le_u64(size_raw), le_u64(asph_raw), le_u64(peak_raw)
    if not len(sb) == len(ab) == len(pb):
        raise ValueError("Size_um/Asphericity/peak length mismatch")
    null_idx = {i for i, b in enumerate(sb) if b == W.NULL_BITS}
    if {i for i, b in enumerate(ab) if b == W.NULL_BITS} != null_idx or \
            {i for i, b in enumerate(pb) if b == W.NULL_BITS} != null_idx:
        raise ValueError("null records do not coincide across Size_um/Asphericity/peak")
    sv, av = le_doubles(size_raw), le_doubles(asph_raw)
    size_f = [v for i, v in enumerate(sv) if i not in null_idx]
    bad = [v for v in size_f if not (W.SIZE_MIN <= v <= W.SIZE_MAX)]
    if bad:
        raise ValueError(f"Size_um value {bad[0]!r} invalid")
    asph_f, inst_nan = [], 0
    for i, v in enumerate(av):
        if i in null_idx:
            continue
        if v != v:
            if ab[i] != W.NAN_BITS:
                raise ValueError(f"unexpected Asphericity NaN bits {ab[i]:#x}")
            inst_nan += 1
        elif W.ASPH_MIN <= v <= W.ASPH_MAX:
            asph_f.append(v)
        else:
            raise ValueError(f"Asphericity value {v!r} invalid")
    k = len(null_idx)
    out = {}
    for sid, finite, nan, inst in ((W.SERIES[0][0], size_f, k, 0), (W.SERIES[1][0], asph_f, k + inst_nan, inst_nan)):
        out[sid] = {"n": len(sv), "nan": nan, "null_rows": k, "instrument_nan": inst,
                    "min": min(finite) if finite else None, "max": max(finite) if finite else None,
                    "distinct": len(set(finite)), "finite": finite}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    rows = W.read_sources(Path(args.sources))
    dl = root / "downloads" / W.DATASET_ID / "h5"
    index_path = root / "index" / W.DATASET_ID / "samples.jsonl"
    ingest = json.loads((root / "index" / W.DATASET_ID / "ingest_stats.json").read_text())
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_source: dict[str, dict[str, dict]] = {}
    for r in index:
        for key in INDEX_KEYS:
            if key not in r:
                fail(f"index row missing {key}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (W.DATASET_ID, "float", 64, "little", 8):
            fail(f"bad type fields in {r['sample_path']}")
        if r["series_id"] not in dict(W.SERIES):
            fail(f"unknown series {r['series_id']}")
        if r["sample_size_bytes"] != 8 * r["value_count"]:
            fail(f"size/count mismatch {r['sample_path']}")
        if r["sample_path"] != f"samples/{W.DATASET_ID}/{r['series_id']}/{r['site']}/{r['source_file'][:-3]}.f64":
            fail(f"unexpected sample path {r['sample_path']}")
        slot = by_source.setdefault(r["source_file"], {})
        if r["series_id"] in slot:
            fail(f"duplicate sample for {r['source_file']} {r['series_id']}")
        slot[r["series_id"]] = r
    on_disk = sorted(p.relative_to(root).as_posix() for p in (root / "samples" / W.DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in index):
        fail("sample files on disk do not match the index")

    skipped_small = {name for name, _ in ingest["skipped_below_min_particles"]}
    skipped_degen = {name for name, _ in ingest["skipped_degenerate"]}
    series_values = {sid: set() for sid, _ in W.SERIES}
    totals = {sid: [0, 0] for sid, _ in W.SERIES}
    nan_total = particles = null_total = inst_nan_total = 0
    for i, row in enumerate(rows):
        path = dl / row["filename"]
        try:
            h5 = H.H5File(path.read_bytes(), int(row["size"]))
            links = h5.group_links(h5.resolve(W.PARTICLE_GROUP))
            decoded = {sid: assemble(h5, links[field]) for sid, field in W.SERIES}
            peak = assemble(h5, links["NF_Sizer_Relative_Peak"])
        except (ValueError, KeyError) as exc:
            fail(f"{row['filename']}: decode error {exc}")
        n = len(decoded[W.SERIES[0][0]]) // 8
        if len(decoded[W.SERIES[1][0]]) // 8 != n:
            fail(f"{row['filename']}: Size_um/Asphericity length mismatch")
        slot = by_source.get(row["filename"])
        if slot is None:
            if row["filename"] in skipped_small:
                if n >= W.MIN_PARTICLES:
                    fail(f"{row['filename']} skipped as small but has {n} particles")
            elif row["filename"] in skipped_degen:
                st = file_stats(decoded[W.SERIES[0][0]], decoded[W.SERIES[1][0]], peak)
                if n < W.MIN_PARTICLES or all(s["distinct"] >= 2 for s in st.values()):
                    fail(f"{row['filename']} skipped as degenerate but is not")
            else:
                fail(f"{row['filename']} neither emitted nor recorded as skipped")
            continue
        if n < W.MIN_PARTICLES or set(slot) != set(dict(W.SERIES)):
            fail(f"{row['filename']}: emitted with n={n} or incomplete series {sorted(slot)}")
        cal = W.neo_calibration(h5)
        if any(cal.get(k) != v for k, v in W.PINNED_CALIBRATION.items()):
            fail(f"{row['filename']}: calibration differs from pinned set")
        samples = {sid: (root / slot[sid]["sample_path"]).read_bytes() for sid, _ in W.SERIES}
        try:
            fst = file_stats(samples[W.SERIES[0][0]], samples[W.SERIES[1][0]], peak)
        except ValueError as exc:
            fail(f"{row['filename']}: {exc}")
        null_total += fst[W.SERIES[0][0]]["null_rows"]
        inst_nan_total += fst[W.SERIES[1][0]]["instrument_nan"]
        for sid, _ in W.SERIES:
            r = slot[sid]
            sample = samples[sid]
            if sample != decoded[sid]:
                fail(f"{r['sample_path']}: bytes differ from independent re-derivation")
            st = fst[sid]
            if st["distinct"] < 2:
                fail(f"{r['sample_path']}: degenerate (fewer than 2 distinct finite values)")
            if (st["n"], st["nan"], st["min"], st["max"]) != (r["value_count"], r["nan_count"], r["min"], r["max"]):
                fail(f"{r['sample_path']}: index stats mismatch")
            if sid == W.SERIES[0][0] and st["nan"] != st["null_rows"]:
                fail(f"{r['sample_path']}: Size_um NaN outside null records")
            series_values[sid].update(st["finite"])
            totals[sid][0] += 1
            totals[sid][1] += len(sample)
            if sid == W.SERIES[1][0]:
                nan_total += st["nan"]
        particles += n
        if (i + 1) % 200 == 0:
            print(f"verify {i + 1}/{len(rows)}", flush=True)
    if set(by_source) - {r["filename"] for r in rows}:
        fail("index references files not in sources.tsv")

    manifest = tomllib.loads(Path(args.manifest).read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, _ in W.SERIES:
        if len(series_values[sid]) < 100:
            fail(f"series {sid} has only {len(series_values[sid])} distinct finite values")
        count, size = totals[sid]
        m = mseries.get(sid)
        if m is None:
            fail(f"manifest lacks series {sid}")
        if (m["sample_count"], m["total_size_bytes"]) != (count, size):
            fail(f"manifest {sid}: sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} "
                 f"!= realized {count}/{size}")
        print(f"series {sid}: samples={count} bytes={size} distinct_finite={len(series_values[sid])}")
    if (particles, nan_total, null_total, inst_nan_total) != (
            ingest["particles_emitted"], ingest["asphericity_nan_emitted"], ingest["null_rows_emitted"],
            ingest["asphericity_instrument_nan_emitted"]):
        fail("ingest_stats particle/NaN/null-record totals disagree with re-derivation")
    print(f"verify ok files={len(rows)} emitted={len(by_source)} skipped_small={len(skipped_small)} "
          f"skipped_degenerate={len(skipped_degen)} particles={particles} "
          f"asphericity_nan={nan_total} ({nan_total / max(particles, 1):.4%}; instrument NaN {inst_nan_total}, "
          f"null records {null_total}) size_um_nan={null_total} ({null_total / max(particles, 1):.6%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
