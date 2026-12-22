#!/usr/bin/env python3
"""OpenNeuro ds004230 [11C]PS13 Biograph mCT dynamic PET: one fixed frame per session.

Pure standard library. Subcommands:
  prefix-status    does a (possibly truncated) .nii.gz prefix decompress far
                   enough to contain the whole selected frame?  exit 0 yes, 3 no
  check-downloads  semantic validation of every downloaded sidecar and prefix
  build            emit one little-endian float32 sample per session + index
  verify           independent re-decode (gzip.GzipFile seek, not zlib
                   streaming), bit-exact sample comparison, recomputed
                   statistics, manifest scope check

The NIfTI-1 files are 4D (200, 200, 111, 33) float32 (datatype 16) with
vox_offset 352 and identity scaling; frames are the slowest axis, so frame k is
the byte range [352 + k*N*4, 352 + (k+1)*N*4) of the decompressed stream with
N = 200*200*111 = 4,440,000 voxels.
"""
from __future__ import annotations

import argparse
import array
import concurrent.futures as cf
import gzip
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "openneuro_ds004230_ps13_mct_pet_frame_activity_f32"
SERIES_ID = "ps13_mct_frame09_activity_bq_per_ml_f32"
FRAME = 9
FRAME_START_S = {360, 363}  # sub-PS39 ses-baseline has a 3 s later time grid
FRAME_DURATION_S = 120
DECAY_KEYS = ("DecayFactor", "DecayCorrectionFactor", "DecayCorrectFactor")
DIMS = (4, 200, 200, 111, 33, 1, 1, 1)
NVOX = 200 * 200 * 111
FRAME_BYTES = NVOX * 4
VOX_OFFSET = 352
FLOOR_TOTAL_BYTES = 100_000
CAP_TOTAL_BYTES = 1_000_000_000

if sys.byteorder != "little":
    raise SystemExit("FATAL: this script assumes a little-endian host for array('f') I/O")


def needed_bytes(frame: int = FRAME) -> int:
    return VOX_OFFSET + (frame + 1) * FRAME_BYTES


def read_selection(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["nifti_bytes"] = int(r["nifti_bytes"])
        r["json_bytes"] = int(r["json_bytes"])
    return rows


def prefix_path(download_dir: Path, row: dict) -> Path:
    return download_dir / "pet" / f"{row['session']}_pet.prefix.nii.gz"


def sidecar_path(download_dir: Path, row: dict) -> Path:
    return download_dir / "pet" / f"{row['session']}_pet.json"


# ---------------------------------------------------------------- header ---

def parse_header(h: bytes) -> dict:
    if len(h) < VOX_OFFSET:
        raise ValueError("short header")
    sizeof_hdr = struct.unpack("<i", h[0:4])[0]
    if sizeof_hdr != 348:
        raise ValueError(f"sizeof_hdr {sizeof_hdr} (not little-endian NIfTI-1)")
    dim = struct.unpack("<8h", h[40:56])
    datatype, bitpix = struct.unpack("<hh", h[70:74])
    pixdim = struct.unpack("<8f", h[76:108])
    vox_offset = struct.unpack("<f", h[108:112])[0]
    scl_slope, scl_inter = struct.unpack("<ff", h[112:120])
    magic = h[344:348]
    return {
        "dim": dim, "datatype": datatype, "bitpix": bitpix, "pixdim": pixdim,
        "vox_offset": vox_offset, "scl_slope": scl_slope, "scl_inter": scl_inter, "magic": magic,
    }


def check_header(hd: dict, where: str) -> None:
    problems = []
    if hd["dim"] != DIMS:
        problems.append(f"dim {hd['dim']}")
    if hd["datatype"] != 16 or hd["bitpix"] != 32:
        problems.append(f"datatype/bitpix {hd['datatype']}/{hd['bitpix']}")
    if hd["vox_offset"] != float(VOX_OFFSET):
        problems.append(f"vox_offset {hd['vox_offset']}")
    if hd["scl_slope"] not in (0.0, 1.0) or hd["scl_inter"] != 0.0:
        problems.append(f"scaling slope={hd['scl_slope']} inter={hd['scl_inter']}")
    if hd["magic"] != b"n+1\x00":
        problems.append(f"magic {hd['magic']!r}")
    px = hd["pixdim"]
    if not (abs(px[1] - 2.03642) < 1e-3 and abs(px[2] - 2.03642) < 1e-3 and abs(px[3] - 2.0) < 1e-6):
        problems.append(f"pixdim {px[1:4]}")
    if problems:
        raise ValueError(f"{where}: unexpected NIfTI header: {'; '.join(problems)}")


# ------------------------------------------------------ decode (build) -----

def stream_frame(path: Path, frame: int = FRAME) -> tuple[dict, bytes, int]:
    """zlib streaming decode of a (possibly truncated) gzip prefix.

    Returns (header, frame_bytes, decompressed_length_reached). Raises if the
    prefix ends before the frame is complete."""
    start = VOX_OFFSET + frame * FRAME_BYTES
    end = start + FRAME_BYTES
    d = zlib.decompressobj(31)
    header = b""
    out = bytearray()
    pos = 0
    with path.open("rb") as fh:
        while pos < end:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            data = d.decompress(chunk)
            if len(header) < VOX_OFFSET:
                header += data[:VOX_OFFSET - len(header)]
            lo = max(start - pos, 0)
            hi = min(end - pos, len(data))
            if lo < hi:
                out += data[lo:hi]
            pos += len(data)
            if d.eof:
                break
    if len(out) != FRAME_BYTES:
        raise ValueError(f"{path.name}: prefix decompresses to {pos} bytes, frame {frame} needs {end}")
    return parse_header(header), bytes(out), pos


def prefix_reach(path: Path, limit: int) -> int:
    d = zlib.decompressobj(31)
    pos = 0
    with path.open("rb") as fh:
        while pos < limit:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            pos += len(d.decompress(chunk))
            if d.eof:
                break
    return pos


# ---------------------------------------------------- decode (verify) ------

def gzip_seek_frame(path: Path, frame: int = FRAME) -> tuple[dict, bytes]:
    """Independent decode path: gzip.GzipFile header read + seek."""
    with gzip.open(path, "rb") as g:
        header = g.read(VOX_OFFSET)
        g.seek(VOX_OFFSET + frame * FRAME_BYTES)
        payload = g.read(FRAME_BYTES)
    if len(payload) != FRAME_BYTES:
        raise ValueError(f"{path.name}: gzip seek read {len(payload)} bytes")
    return parse_header(header), payload


# ---------------------------------------------------------------- stats ----

def frame_stats(payload: bytes, lattice: bool = False) -> dict:
    a = array.array("f")
    a.frombytes(payload)
    nonfinite = sum(1 for v in a if not math.isfinite(v))
    if nonfinite:
        return {"nonfinite": nonfinite}
    zeros = a.count(0.0)
    neg = sum(1 for v in a if v < 0.0)
    mn = min(a)
    mx = max(a)
    total = math.fsum(a)
    nz = len(a) - zeros
    words = array.array("I")
    words.frombytes(payload)
    distinct = len(set(words))
    st = {
        "nonfinite": 0,
        "zero_fraction": zeros / len(a),
        "negative_count": neg,
        "min": mn,
        "max": mx,
        "mean_nonzero": total / nz if nz else 0.0,
        "distinct_values": distinct,
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    if lattice:
        # Informational: slices whose nonzero values are exact integer
        # multiples (k <= 65535) of slice_max/65535 (Siemens per-slice uint16
        # DICOM rescale slope reproduced by dcm2niix as float32).
        on = 0
        for s in range(111):
            sl = a[s * 40000:(s + 1) * 40000]
            smax = max(sl)
            if smax <= 0:
                continue
            step = smax / 65535.0
            ok = True
            for v in sl:
                if v:
                    r = v / step
                    if abs(r - round(r)) > 1e-2:
                        ok = False
                        break
            on += ok
        st["slices_on_max65535_lattice"] = on
    return st


def check_stats(st: dict, where: str) -> None:
    if st["nonfinite"]:
        raise ValueError(f"{where}: {st['nonfinite']} non-finite values")
    problems = []
    if st["negative_count"]:
        problems.append(f"{st['negative_count']} negative activity values")
    if not (0.001 <= st["zero_fraction"] <= 0.6):
        problems.append(f"zero fraction {st['zero_fraction']:.4f} outside 0.001..0.6")
    if st["distinct_values"] < 50_000:
        problems.append(f"only {st['distinct_values']} distinct values")
    if not (1_000.0 <= st["max"] <= 5.0e6):
        problems.append(f"max {st['max']} outside 1e3..5e6 Bq/mL")
    if not (50.0 <= st["mean_nonzero"] <= 50_000.0):
        problems.append(f"nonzero mean {st['mean_nonzero']} outside 50..5e4 Bq/mL")
    if st["min"] == st["max"]:
        problems.append("constant frame")
    if problems:
        raise ValueError(f"{where}: degenerate frame: {'; '.join(problems)}")


# -------------------------------------------------------------- sidecar ----

def check_sidecar(path: Path, row: dict) -> dict:
    raw = path.read_bytes()
    if len(raw) != row["json_bytes"] or hashlib.md5(raw).hexdigest() != row["json_md5"]:
        raise ValueError(f"{path.name}: size/md5 mismatch")
    d = json.loads(raw)
    problems = []
    for key, want in (("Modality", "PT"), ("Manufacturer", "Siemens"),
                      ("ManufacturersModelName", "Biograph 64_mCT"), ("Units", "Bq/mL"),
                      ("TracerName", "[11C]PS13"), ("ImageDecayCorrected", True),
                      ("AcquisitionMode", "dynamic")):
        if d.get(key) != want:
            problems.append(f"{key}={d.get(key)!r}")
    # The per-frame decay-correction table is spelled three ways across this
    # dataset's sidecars (DecayFactor / DecayCorrectionFactor / DecayCorrectFactor);
    # require exactly one of them.
    decay_keys = [k for k in DECAY_KEYS if k in d]
    if len(decay_keys) != 1:
        problems.append(f"decay table keys {decay_keys}")
    fts, fd = d.get("FrameTimesStart") or [], d.get("FrameDuration") or []
    dfac = (d.get(decay_keys[0]) if decay_keys else None) or []
    if not isinstance(dfac, list) or not (1.0 <= float(dfac[FRAME] if len(dfac) > FRAME else 0) <= 1.5):
        problems.append(f"decay factor for frame {FRAME} implausible")
    if not (len(fts) == len(fd) == len(dfac) == 33):
        problems.append(f"frame table lengths {len(fts)}/{len(fd)}/{len(dfac)}")
    elif fts[FRAME] not in FRAME_START_S or fd[FRAME] != FRAME_DURATION_S:
        problems.append(f"frame {FRAME} start={fts[FRAME]} duration={fd[FRAME]}")
    if problems:
        raise ValueError(f"{path.name}: unexpected sidecar: {'; '.join(problems)}")
    return {"frame_start_s": fts[FRAME], "frame_duration_s": fd[FRAME], "decay_factor": dfac[FRAME],
            "injected_radioactivity_bq": d.get("InjectedRadioactivity")}


# ------------------------------------------------------------ commands -----

def cmd_prefix_status(args) -> int:
    path = Path(args.file)
    need = needed_bytes(args.frame)
    try:
        reach = prefix_reach(path, need)
    except zlib.error as exc:
        print(f"gzip_error {exc}")
        return 2
    print(f"reach={reach} need={need} prefix_bytes={path.stat().st_size}")
    return 0 if reach >= need else 3


def _check_one(row: dict, download_dir: str) -> dict:
    dd = Path(download_dir)
    side = check_sidecar(sidecar_path(dd, row), row)
    p = prefix_path(dd, row)
    hd, payload, _ = stream_frame(p)
    check_header(hd, p.name)
    a = array.array("f")
    a.frombytes(payload)
    bad = sum(1 for v in a if not math.isfinite(v))
    if bad:
        raise ValueError(f"{p.name}: {bad} non-finite values in frame {FRAME}")
    if min(a) == max(a):
        raise ValueError(f"{p.name}: constant frame {FRAME}")
    return {"session": row["session"], "prefix_bytes": p.stat().st_size, **side}


def cmd_check_downloads(args) -> int:
    rows = read_selection(Path(args.selection))
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        results = list(ex.map(_check_one, rows, [args.download_dir] * len(rows)))
    for r in results:
        print(f"ok {r['session']} prefix_bytes={r['prefix_bytes']} start={r['frame_start_s']}s"
              f" dur={r['frame_duration_s']}s decay={r['decay_factor']}")
    print(f"check-downloads ok sessions={len(results)} prefix_bytes={sum(r['prefix_bytes'] for r in results)}")
    return 0


def _build_one(row: dict, download_dir: str, samples_dir: str) -> dict:
    dd = Path(download_dir)
    side = check_sidecar(sidecar_path(dd, row), row)
    p = prefix_path(dd, row)
    hd, payload, _ = stream_frame(p)
    check_header(hd, p.name)
    st = frame_stats(payload, lattice=True)
    check_stats(st, row["session"])
    out = Path(samples_dir) / SERIES_ID / f"{row['session']}_frame{FRAME:02d}.bin"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".bin.tmp")
    tmp.write_bytes(payload)
    tmp.replace(out)
    prefix_sha = hashlib.sha256(p.read_bytes()).hexdigest()
    return {"row": row, "side": side, "stats": st, "out": str(out),
            "prefix_bytes": p.stat().st_size, "prefix_sha256": prefix_sha}


def cmd_build(args) -> int:
    rows = read_selection(Path(args.selection))
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root)
    if (samples_dir / SERIES_ID).exists():
        for old in (samples_dir / SERIES_ID).glob("*.bin*"):
            old.unlink()
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        results = list(ex.map(_build_one, rows, [args.download_dir] * len(rows),
                              [str(samples_dir)] * len(rows)))
    shas = [r["stats"]["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise SystemExit("FATAL: duplicate frame payloads across sessions")
    total = FRAME_BYTES * len(results)
    if not (FLOOR_TOTAL_BYTES <= total <= CAP_TOTAL_BYTES):
        raise SystemExit(f"FATAL: total {total} outside floor/cap")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("w", encoding="utf-8") as fh:
        for r in results:
            row, st = r["row"], r["stats"]
            subject, session = row["session"].split("_", 1)
            fh.write(json.dumps({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(Path(r["out"]).resolve().relative_to(data_root.resolve())),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": FRAME_BYTES,
                "value_count": NVOX,
                "shape": [200, 200, 111],
                "axes": ["i", "j", "k_slice"],
                "subject": subject,
                "session": session,
                "source_key": row["nifti_key"],
                "source_md5": row["nifti_md5"],
                "frame_index": FRAME,
                "frame_start_s": r["side"]["frame_start_s"],
                "frame_duration_s": r["side"]["frame_duration_s"],
                "decay_factor": r["side"]["decay_factor"],
                "min": st["min"],
                "max": st["max"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "distinct_values": st["distinct_values"],
                "sha256": st["sha256"],
            }, sort_keys=False) + "\n")
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "frame_index": FRAME,
        "sample_count": len(results), "total_size_bytes": total, "total_values": NVOX * len(results),
        "zero_fraction_overall": sum(r["stats"]["zero_fraction"] for r in results) / len(results),
        "zero_fraction_range": [min(r["stats"]["zero_fraction"] for r in results),
                                max(r["stats"]["zero_fraction"] for r in results)],
        "max_range": [min(r["stats"]["max"] for r in results), max(r["stats"]["max"] for r in results)],
        "mean_nonzero_range": [min(r["stats"]["mean_nonzero"] for r in results),
                               max(r["stats"]["mean_nonzero"] for r in results)],
        "distinct_values_range": [min(r["stats"]["distinct_values"] for r in results),
                                  max(r["stats"]["distinct_values"] for r in results)],
        "slices_on_max65535_lattice_range": [min(r["stats"]["slices_on_max65535_lattice"] for r in results),
                                             max(r["stats"]["slices_on_max65535_lattice"] for r in results)],
        "prefix_bytes_total": sum(r["prefix_bytes"] for r in results),
        "sessions": [{"session": r["row"]["session"], "prefix_bytes": r["prefix_bytes"],
                      "prefix_sha256": r["prefix_sha256"], **r["side"],
                      **{k: v for k, v in r["stats"].items() if k != "nonfinite"}} for r in results],
    }
    sp = Path(args.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "sessions"}, indent=1))
    return 0


def _verify_one(row: dict, download_dir: str, data_root: str, idx: dict) -> dict:
    dd = Path(download_dir)
    side = check_sidecar(sidecar_path(dd, row), row)
    p = prefix_path(dd, row)
    hd, payload = gzip_seek_frame(p)
    check_header(hd, p.name)
    sample = Path(data_root) / idx["sample_path"]
    stored = sample.read_bytes()
    if stored != payload:
        raise ValueError(f"{sample}: not bit-exact with the independently decoded source frame")
    st = frame_stats(stored)
    check_stats(st, row["session"])
    for key in ("min", "max", "sha256", "distinct_values"):
        if idx[key] != st[key]:
            raise ValueError(f"{sample}: index {key}={idx[key]} != recomputed {st[key]}")
    if abs(idx["zero_fraction"] - round(st["zero_fraction"], 6)) > 1e-9:
        raise ValueError(f"{sample}: zero_fraction mismatch")
    if idx["frame_start_s"] != side["frame_start_s"] or idx["decay_factor"] != side["decay_factor"]:
        raise ValueError(f"{sample}: frame timing mismatch with sidecar")
    return {"session": row["session"], "zero_fraction": st["zero_fraction"], "max": st["max"]}


def cmd_verify(args) -> int:
    rows = read_selection(Path(args.selection))
    index_rows = [json.loads(ln) for ln in Path(args.index).read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_session = {}
    for r in index_rows:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                          ("sample_size_bytes", FRAME_BYTES), ("value_count", NVOX), ("frame_index", FRAME)):
            if r.get(key) != want:
                raise SystemExit(f"FATAL: index row {r.get('sample_path')}: {key}={r.get(key)!r}")
        sess = f"{r['subject']}_{r['session']}"
        if sess in by_session:
            raise SystemExit(f"FATAL: duplicate index rows for {sess}")
        sample = Path(args.data_root) / r["sample_path"]
        if not sample.is_file() or sample.stat().st_size != FRAME_BYTES:
            raise SystemExit(f"FATAL: missing or wrong-size sample {sample}")
        by_session[sess] = r
    if set(by_session) != {row["session"] for row in rows}:
        raise SystemExit("FATAL: index sessions do not match selection.tsv")
    with cf.ProcessPoolExecutor(max_workers=args.workers) as ex:
        results = list(ex.map(_verify_one, rows, [args.download_dir] * len(rows),
                              [args.data_root] * len(rows), [by_session[r["session"]] for r in rows]))
    shas = [by_session[r["session"]]["sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        raise SystemExit("FATAL: duplicate samples")
    series_dir = Path(args.data_root) / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(series_dir.glob("*.bin"))
    if len(on_disk) != len(rows):
        raise SystemExit(f"FATAL: {len(on_disk)} sample files on disk, expected {len(rows)}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("FATAL: manifest series entry missing")
    total = FRAME_BYTES * len(rows)
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        raise SystemExit(f"FATAL: manifest claims {series[0]['sample_count']} samples /"
                         f" {series[0]['total_size_bytes']} bytes, realized {len(rows)} / {total}")
    print(f"verify ok samples={len(results)} total_bytes={total} "
          f"zero_fraction={min(r['zero_fraction'] for r in results):.4f}..{max(r['zero_fraction'] for r in results):.4f} "
          f"max={min(r['max'] for r in results):.6g}..{max(r['max'] for r in results):.6g}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prefix-status")
    p.add_argument("--file", required=True)
    p.add_argument("--frame", type=int, default=FRAME)
    p.set_defaults(func=cmd_prefix_status)
    p = sub.add_parser("check-downloads")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_check_downloads)
    p = sub.add_parser("build")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("verify")
    p.add_argument("--selection", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--workers", type=int, default=8)
    p.set_defaults(func=cmd_verify)
    args = ap.parse_args()
    try:
        return args.func(args)
    except ValueError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
