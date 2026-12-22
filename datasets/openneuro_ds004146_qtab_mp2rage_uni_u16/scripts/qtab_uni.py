#!/usr/bin/env python3
"""QTAB (OpenNeuro ds004146) ses-01 MP2RAGE UNI volumes -> raw LE uint16.

Subcommands (pure standard library):

  check-downloads  validate every pinned sidecar and decode every volume
                   (header, length, exact-integer 0..4095 proof)
  build            emit one 192x300x320 little-endian uint16 volume per
                   subject plus samples.jsonl and ingest_stats.json
  verify           independent re-decode and byte-exact comparison with
                   the emitted samples, index re-derivation, scope/floors

Shared value policy: the NIfTI-1 voxel block is float32 (datatype 16) as
written by dcm2niix from the Siemens 12-bit UNI DICOM. Every voxel must be
an exact integer in 0..4095 (no NaN, no infinity, no -0.0, no fraction);
any other value is fatal, so the uint16 output is a lossless re-encoding of
the scanner codes. scl_slope must be 0 or 1 and scl_inter 0.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import struct
import sys
import zlib
from array import array
from pathlib import Path

DATASET_ID = "openneuro_ds004146_qtab_mp2rage_uni_u16"
SERIES_ID = "qtab_ses01_mp2rage_uni_u16"
NX, NY, NZ = 192, 300, 320
NVOX = NX * NY * NZ
VOX_OFFSET = 352
BLOCK_BYTES = NVOX * 4
MAX_CODE = 4095
EXPECTED_SAMPLES = 20
SAMPLE_BYTES = NVOX * 2
EXPECTED_TOTAL = EXPECTED_SAMPLES * SAMPLE_BYTES
PREFIX = "ds004146/"

SIDECAR_EXPECT = {
    "Manufacturer": "Siemens",
    "ManufacturersModelName": "Prisma_fit",
    "DeviceSerialNumber": "167001",
    "SoftwareVersions": "syngo_MR_E11",
    "ImageType": ["DERIVED", "PRIMARY", "M", "UNI", "DIS3D", "DIS2D"],
    "ImageComments": "MP2RAGE_UNIFORM_NCC",
    "SequenceName": "tfl3d1_16ns",
    "RepetitionTime": 4,
    "EchoTime": 0.00299,
    "PixelBandwidth": 240,
    "BaseResolution": 320,
    "SliceThickness": 0.8,
    "ConversionSoftware": "dcm2niix",
    "ConversionSoftwareVersion": "v1.0.20190410  GCC6.3.0",
}
PROTOCOLS = {"MP2RAGE_wip900C_VE11C", "MP2RAGE_wip900D_VE11C"}

# Degeneracy / fill policy (shared by build and verify).
MIN_DISTINCT = 1000          # probe sub-0001: 4096 distinct codes
FILL_WARN = 0.80             # zero fraction reported as fill warning
FILL_FATAL = 0.90            # zero fraction treated as degenerate
MIN_ZERO_FRACTION = 0.01     # defaced region must exist (probe: 0.318)
MIN_CODE_RANGE = 3000        # max - min must span most of the 12-bit range


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


# ---------------------------------------------------------------- selection
def read_selection(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text().splitlines()
    if lines[0].split("\t") != ["kind", "subject", "key", "bytes", "md5"]:
        fail(f"bad selection header {lines[0]!r}")
    for line in lines[1:]:
        if not line:
            continue
        kind, subject, key, size, md5 = line.split("\t")
        rows.append({"kind": kind, "subject": subject, "key": key, "bytes": int(size), "md5": md5})
    subjects = {}
    for r in rows:
        if r["kind"] not in ("unit1_nii", "unit1_json"):
            fail(f"unknown kind {r['kind']}")
        suffix = "_ses-01_UNIT1.nii.gz" if r["kind"] == "unit1_nii" else "_ses-01_UNIT1.json"
        want = f"{PREFIX}{r['subject']}/ses-01/anat/{r['subject']}{suffix}"
        if r["key"] != want:
            fail(f"unexpected key {r['key']}")
        subjects.setdefault(r["subject"], {})[r["kind"]] = r
    out = []
    for subject in sorted(subjects):
        d = subjects[subject]
        if set(d) != {"unit1_nii", "unit1_json"}:
            fail(f"{subject}: incomplete selection rows")
        out.append({"subject": subject, "nii": d["unit1_nii"], "json": d["unit1_json"]})
    if len(out) != EXPECTED_SAMPLES:
        fail(f"selection has {len(out)} subjects, expected {EXPECTED_SAMPLES}")
    return out


def local_path(download_dir: Path, key: str) -> Path:
    return download_dir / "ds004146" / key[len(PREFIX):]


def check_sidecar(path: Path) -> dict:
    meta = json.loads(path.read_text())
    bad = [f"{k}={meta.get(k)!r}" for k, v in SIDECAR_EXPECT.items() if meta.get(k) != v]
    proto = meta.get("ProtocolName")
    if proto not in PROTOCOLS or meta.get("SeriesDescription") != f"{proto}_UNI_Images":
        bad.append(f"ProtocolName={proto!r} SeriesDescription={meta.get('SeriesDescription')!r}")
    if bad:
        fail(f"{path.name}: sidecar mismatch: {'; '.join(bad)}")
    return {"protocol": proto, "institution_name": meta.get("InstitutionName")}


# ------------------------------------------------------------ build decoder
def parse_header_struct(hdr: bytes) -> dict:
    (sizeof_hdr,) = struct.unpack_from("<i", hdr, 0)
    dim = list(struct.unpack_from("<8h", hdr, 40))
    datatype, bitpix = struct.unpack_from("<hh", hdr, 70)
    pixdim = struct.unpack_from("<8f", hdr, 76)
    (vox_offset,) = struct.unpack_from("<f", hdr, 108)
    scl_slope, scl_inter = struct.unpack_from("<ff", hdr, 112)
    return {
        "sizeof_hdr": sizeof_hdr, "dim": dim, "datatype": datatype, "bitpix": bitpix,
        "pixdim": list(pixdim), "vox_offset": vox_offset, "scl_slope": scl_slope,
        "scl_inter": scl_inter, "magic": hdr[344:348], "extension": hdr[348:352],
    }


def header_problems(h: dict) -> list[str]:
    p = []
    if h["sizeof_hdr"] != 348:
        p.append(f"sizeof_hdr {h['sizeof_hdr']}")
    if h["dim"][:4] != [3, NX, NY, NZ]:
        p.append(f"dim {h['dim']}")
    if h["datatype"] != 16 or h["bitpix"] != 32:
        p.append(f"datatype {h['datatype']} bitpix {h['bitpix']}")
    if any(abs(h["pixdim"][i] - 0.8) > 1e-4 for i in (1, 2, 3)):
        p.append(f"pixdim {h['pixdim'][1:4]}")
    if h["vox_offset"] != float(VOX_OFFSET):
        p.append(f"vox_offset {h['vox_offset']}")
    if math.isnan(h["scl_slope"]) or h["scl_slope"] not in (0.0, 1.0):
        p.append(f"scl_slope {h['scl_slope']}")
    if math.isnan(h["scl_inter"]) or h["scl_inter"] != 0.0:
        p.append(f"scl_inter {h['scl_inter']}")
    if h["magic"] != b"n+1\x00":
        p.append(f"magic {h['magic']!r}")
    if h["extension"] != b"\x00\x00\x00\x00":
        p.append(f"extension flag {h['extension']!r}")
    return p


def decode_volume(path: Path) -> tuple[dict, array]:
    """gzip -> header checks -> float32 block -> exact uint16 codes."""
    raw = gzip.decompress(path.read_bytes())
    if len(raw) != VOX_OFFSET + BLOCK_BYTES:
        fail(f"{path.name}: decompressed {len(raw)} bytes, expected {VOX_OFFSET + BLOCK_BYTES}")
    hdr = parse_header_struct(raw[:VOX_OFFSET])
    probs = header_problems(hdr)
    if probs:
        fail(f"{path.name}: header {'; '.join(probs)}")
    block = raw[VOX_OFFSET:]
    floats = array("f")
    floats.frombytes(block)
    if sys.byteorder != "little":
        floats.byteswap()
    try:
        codes = array("H", map(int, floats))  # ValueError on NaN, OverflowError on inf/<0/>65535
    except (ValueError, OverflowError) as exc:
        fail(f"{path.name}: non-integer-representable voxel ({exc})")
    back = array("f", codes)
    if sys.byteorder != "little":
        back.byteswap()
    if back.tobytes() != block:
        fail(f"{path.name}: voxel block is not exactly integer-valued (fraction or -0.0 present)")
    if max(codes) > MAX_CODE:
        fail(f"{path.name}: code {max(codes)} above 12-bit ceiling {MAX_CODE}")
    return hdr, codes


def volume_stats(codes: array) -> dict:
    hist = collections.Counter(codes)
    n = len(codes)
    zeros = hist.get(0, 0)
    total = sum(k * v for k, v in hist.items())
    mean = total / n
    var = sum(v * (k - mean) ** 2 for k, v in hist.items()) / n
    nonzero = n - zeros
    h_nz = -sum(v / nonzero * math.log2(v / nonzero) for k, v in hist.items() if k) if nonzero else 0.0
    return {
        "min": min(hist), "max": max(hist), "distinct": len(hist),
        "zero_fraction": zeros / n, "max_code_fraction": hist.get(MAX_CODE, 0) / n,
        "mean": mean, "std": math.sqrt(var), "nonzero_entropy_bits": h_nz,
    }


def policy_problems(st: dict) -> tuple[list[str], list[str]]:
    fatal, warn = [], []
    if st["distinct"] < MIN_DISTINCT:
        fatal.append(f"only {st['distinct']} distinct codes")
    if st["zero_fraction"] >= FILL_FATAL:
        fatal.append(f"zero fraction {st['zero_fraction']:.3f} >= {FILL_FATAL}")
    elif st["zero_fraction"] >= FILL_WARN:
        warn.append(f"zero fraction {st['zero_fraction']:.3f} >= {FILL_WARN}")
    if st["zero_fraction"] < MIN_ZERO_FRACTION:
        fatal.append(f"zero fraction {st['zero_fraction']:.4f}: defaced region missing")
    if st["max"] - st["min"] < MIN_CODE_RANGE:
        fatal.append(f"code range {st['min']}..{st['max']} too narrow")
    if st["std"] <= 0:
        fatal.append("constant volume")
    return fatal, warn


def cmd_check_downloads(args) -> int:
    sel = read_selection(Path(args.selection))
    dl = Path(args.download_dir)
    protocols = collections.Counter()
    for item in sel:
        side = check_sidecar(local_path(dl, item["json"]["key"]))
        protocols[side["protocol"]] += 1
        _, codes = decode_volume(local_path(dl, item["nii"]["key"]))
        st = volume_stats(codes)
        fatal, warn = policy_problems(st)
        if fatal:
            fail(f"{item['subject']}: {'; '.join(fatal)}")
        print(f"ok {item['subject']} {side['protocol']} zero={st['zero_fraction']:.3f} "
              f"distinct={st['distinct']} max={st['max']}" + (f" WARN {warn}" if warn else ""))
    print(f"check-downloads ok: {len(sel)} volumes, protocols {dict(protocols)}")
    return 0


def cmd_build(args) -> int:
    sel = read_selection(Path(args.selection))
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.u16"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows, per_subject, digests = [], [], set()
    for item in sel:
        side = check_sidecar(local_path(dl, item["json"]["key"]))
        hdr, codes = decode_volume(local_path(dl, item["nii"]["key"]))
        st = volume_stats(codes)
        fatal, warn = policy_problems(st)
        if fatal:
            fail(f"{item['subject']}: {'; '.join(fatal)}")
        if sys.byteorder != "little":
            codes.byteswap()
        payload = codes.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            fail(f"{item['subject']}: duplicate volume")
        digests.add(digest)
        zratio = len(payload) / len(zlib.compress(payload, 6))
        sample = out_dir / f"{item['subject']}_ses-01_UNIT1.u16"
        tmp = sample.with_suffix(".u16.part")
        tmp.write_bytes(payload)
        tmp.replace(sample)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload), "value_count": NVOX,
            "shape": [NZ, NY, NX], "axes": ["z_slice", "y_row", "x_column"],
            "subject": item["subject"], "session": "ses-01",
            "source_key": item["nii"]["key"], "source_md5": item["nii"]["md5"],
            "protocol": side["protocol"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
            "zero_fraction": round(st["zero_fraction"], 6), "sha256": digest,
        })
        per_subject.append({"subject": item["subject"], **side, **st, "zlib6_ratio": zratio,
                            "warnings": warn, "sha256": digest})
        print(f"wrote {sample.name} zero={st['zero_fraction']:.3f} distinct={st['distinct']} "
              f"zlib6={zratio:.3f} H_nz={st['nonzero_entropy_bits']:.2f}" + (f" WARN {warn}" if warn else ""))

    total = sum(r["sample_size_bytes"] for r in rows)
    if len(rows) != EXPECTED_SAMPLES or total != EXPECTED_TOTAL:
        fail(f"realized {len(rows)} samples / {total} bytes")
    with index_path.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    zr = [p["zlib6_ratio"] for p in per_subject]
    zf = [p["zero_fraction"] for p in per_subject]
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(rows),
        "total_bytes": total, "values": NVOX * len(rows),
        "zlib6_ratio_min_median_max": [min(zr), sorted(zr)[len(zr) // 2], max(zr)],
        "zero_fraction_min_max": [min(zf), max(zf)],
        "protocols": dict(collections.Counter(p["protocol"] for p in per_subject)),
        "per_subject": per_subject,
    }
    stats_path.write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build ok: {len(rows)} samples, {total} bytes, zlib6 {summary['zlib6_ratio_min_median_max']}, "
          f"protocols {summary['protocols']}")
    return 0


# ----------------------------------------------------------- verify decoder
def stream_gunzip(path: Path) -> bytes:
    d = zlib.decompressobj(zlib.MAX_WBITS | 16)
    parts = []
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            parts.append(d.decompress(chunk))
    parts.append(d.flush())
    if not d.eof:
        fail(f"{path.name}: truncated gzip stream")
    if d.unused_data:
        fail(f"{path.name}: trailing bytes after gzip member")
    return b"".join(parts)


def header_by_bytes(raw: bytes) -> dict:
    le = lambda off, n: int.from_bytes(raw[off:off + n], "little", signed=True)  # noqa: E731
    f32 = lambda off: struct.unpack("<f", raw[off:off + 4])[0]  # noqa: E731
    return {
        "sizeof_hdr": le(0, 4), "dim": [le(40 + 2 * i, 2) for i in range(8)],
        "datatype": le(70, 2), "bitpix": le(72, 2), "pixdim": [f32(76 + 4 * i) for i in range(8)],
        "vox_offset": f32(108), "scl_slope": f32(112), "scl_inter": f32(116),
        "magic": raw[344:348], "extension": raw[348:352],
    }


ALLOWED_PATTERNS = frozenset(struct.unpack("<I", struct.pack("<f", float(k)))[0] for k in range(MAX_CODE + 1))


def cmd_verify(args) -> int:
    sel = read_selection(Path(args.selection))
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    rows = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    by_subject = {r["subject"]: r for r in rows}
    if sorted(by_subject) != [i["subject"] for i in sel]:
        fail("index subjects differ from selection")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail(f"sample directory content differs from index: {on_disk[:5]}")

    digests, total, warnings = set(), 0, 0
    for item in sel:
        r = by_subject[item["subject"]]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                          ("sample_size_bytes", SAMPLE_BYTES), ("value_count", NVOX)):
            if r.get(key) != want:
                fail(f"{item['subject']}: index {key}={r.get(key)!r} expected {want!r}")
        check_sidecar(local_path(dl, item["json"]["key"]))
        raw = stream_gunzip(local_path(dl, item["nii"]["key"]))
        if len(raw) != VOX_OFFSET + BLOCK_BYTES:
            fail(f"{item['subject']}: decompressed length {len(raw)}")
        probs = header_problems(header_by_bytes(raw))
        if probs:
            fail(f"{item['subject']}: header {'; '.join(probs)}")
        block = memoryview(raw)[VOX_OFFSET:]
        bits = block.cast("I")
        patterns = set(bits)
        if not patterns <= ALLOWED_PATTERNS:
            bad = sorted(patterns - ALLOWED_PATTERNS)[:3]
            fail(f"{item['subject']}: float32 patterns outside exact 0..4095 integers: {[hex(b) for b in bad]}")
        sample = data_root / r["sample_path"]
        payload = sample.read_bytes()
        if len(payload) != SAMPLE_BYTES:
            fail(f"{sample.name}: {len(payload)} bytes")
        codes = memoryview(payload).cast("H")
        # Independent direction: widen the emitted uint16 back to float32 and
        # compare with the untouched source block byte for byte.
        widened = array("f", codes)
        if widened.tobytes() != bytes(block):
            fail(f"{sample.name}: emitted codes do not reproduce the source float32 block")
        hist = collections.Counter(codes)
        n = len(codes)
        st = {"min": min(hist), "max": max(hist), "distinct": len(hist),
              "zero_fraction": hist.get(0, 0) / n,
              "std": math.sqrt(max(0.0, sum(v * k * k for k, v in hist.items()) / n
                                   - (sum(v * k for k, v in hist.items()) / n) ** 2))}
        fatal, warn = policy_problems(st)
        if fatal:
            fail(f"{item['subject']}: {'; '.join(fatal)}")
        warnings += len(warn)
        for key, val in (("min", st["min"]), ("max", st["max"]), ("distinct_values", st["distinct"]),
                         ("zero_fraction", round(st["zero_fraction"], 6))):
            if r.get(key) != val:
                fail(f"{item['subject']}: index {key}={r.get(key)!r} recomputed {val!r}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != r.get("sha256") or digest in digests:
            fail(f"{item['subject']}: sha256 mismatch or duplicate")
        digests.add(digest)
        total += len(payload)
        print(f"verified {item['subject']} zero={st['zero_fraction']:.3f} distinct={st['distinct']}")

    values = NVOX * len(rows)
    if total != EXPECTED_TOTAL or total > 1_000_000_000:
        fail(f"total bytes {total}")
    if values < 10_000 or NVOX < 1_000:
        fail("below floors")
    print(f"verify ok: {len(rows)} samples, {values} values, {total} bytes, fill warnings {warnings}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check-downloads", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--download-dir", required=True)
        if name != "check-downloads":
            p.add_argument("--data-root", required=True)
            p.add_argument("--index", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
    args = ap.parse_args()
    return {"check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
