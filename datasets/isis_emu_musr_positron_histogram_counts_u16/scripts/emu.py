#!/usr/bin/env python3
"""ISIS EMU muSR positron histograms: pin table, per-run validation, build, self-test.

Commands
  pins                         print "inv_key rank datafile_id name size run" for download.sh
  check-license FILE           ISIS data policy page must carry the CC-BY release sentence
  check-file FILE SIZE         exit 0 = admissible run, exit 3 = valid file but inadmissible run
                               (caller deletes it and falls back to the next pinned rank)
  selftest                     synthetic HDF5 round trips + validator rejections
  build --download-dir D --data-root R
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import html
import json
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import isis_h5  # noqa: E402

DATASET_ID = "isis_emu_musr_positron_histogram_counts_u16"
SERIES_ID = "positron_counts_u16"
PINS = HERE / "pins.tsv"

# EMU after its 2012/2013 DAE change: 96 positron detectors x 2048 bins of 16 ns
# (32.768 us window), single period. 2012 runs are [1, 94, 2000] and are skipped.
N_DET = 96
N_BIN = 2048
BIN_NS = 16.0
MIN_PEAK = 1024          # width honesty: the high byte must be genuinely used
PER_INV = 2              # runs kept per investigation
MIN_SAMPLES = 100        # collection floor (expected ~300-370)
RUN_GAP = 3              # kept runs of one investigation differ by >= 3 run numbers
TAU_BINS = 137           # 2.197 us muon lifetime / 16 ns
DECAY_LO, DECAY_HI = 0.28, 0.46   # sum(next lifetime) / sum(first lifetime) after the peak
PEAK_MAX_BIN = 64        # summed histogram peaks within ~1 us of the window start
DET = "/raw_data_1/detector_1"


class Reject(Exception):
    """The run file is a valid download but not admissible material."""


def inv_key(rb: str, visit: str) -> str:
    return f"{rb}_{re.sub(r'[^A-Za-z0-9]', '', visit)}"


def load_pins() -> list[dict]:
    with open(PINS, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit("empty pins.tsv")
    for r in rows:
        r["inv_key"] = inv_key(r["investigation"], r["visit"])
    return rows


def pins_by_investigation() -> list[tuple[str, list[dict]]]:
    out: dict[str, list[dict]] = {}
    for r in load_pins():
        out.setdefault(r["inv_key"], []).append(r)
    return [(k, sorted(v, key=lambda r: int(r["rank"]))) for k, v in out.items()]


def too_close(run: int, kept: list[int]) -> bool:
    return any(abs(run - k) < RUN_GAP for k in kept)


def check_license(path: str) -> None:
    t = Path(path).read_text(encoding="utf-8", errors="replace")
    t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", t)).split())
    need = ["embargo period of three years", "under the CC-BY license", "acknowledge ISIS",
            "Digital Object Identifiers"]
    missing = [n for n in need if n not in t]
    if missing:
        raise SystemExit(f"ERROR: ISIS data policy page lacks {missing}")
    print("license: ISIS data policy 3.4.2 CC-BY release sentence present")


def _string(h5: isis_h5.H5File, path: str) -> str:
    info, raw = h5.read_raw(path)
    if info["dtype"]["class"] != 3:
        raise Reject(f"{path} is not a string")
    return raw.split(b"\0")[0].decode("latin-1").strip()


def read_floats(h5: isis_h5.H5File, path: str) -> list[float]:
    info, raw = h5.read_raw(path)
    dt = info["dtype"]
    if dt["class"] != 1 or dt["size"] not in (4, 8):
        raise Reject(f"{path}: not an IEEE float dataset ({dt})")
    code = "f" if dt["size"] == 4 else "d"
    end = ">" if dt["big_endian"] else "<"
    return list(struct.unpack(f"{end}{len(raw) // dt['size']}{code}", raw))


def time_axis(h5: isis_h5.H5File, n_bin: int = N_BIN) -> str:
    """Check the bin-edge axis is exactly 0, 16, ..., 32768 ns. Older files store
    detector_1/time_of_flight in ns, 2020+ files detector_1/raw_time in us."""
    for name in ("time_of_flight", "raw_time"):
        p = f"{DET}/{name}"
        if not h5.exists(p):
            continue
        e = read_floats(h5, p)
        if len(e) != n_bin + 1:
            raise Reject(f"{name} has {len(e)} edges, expected {n_bin + 1}")
        scale = 1.0 if e[-1] > 1000 else 1000.0  # ns or us
        for k, v in enumerate(e):
            if abs(v * scale - k * BIN_NS) > 0.05:
                raise Reject(f"{name}[{k}] = {v} is not on the {BIN_NS:g} ns lattice")
        return name
    raise Reject("no detector_1/time_of_flight or raw_time bin edges")


def decay_stats(vals, n_det: int = N_DET, n_bin: int = N_BIN) -> tuple[int, float]:
    tot = [sum(vals[t::n_bin]) for t in range(n_bin)] if len(vals) == n_det * n_bin else None
    if tot is None:
        raise ValueError("bad length")
    pk = max(range(n_bin), key=lambda t: tot[t])
    a = sum(tot[pk:pk + TAU_BINS])
    b = sum(tot[pk + TAU_BINS:pk + 2 * TAU_BINS])
    return pk, (b / a if a else 0.0)


def check_run(h5: isis_h5.H5File, *, n_det: int = N_DET, n_bin: int = N_BIN, min_peak: int = MIN_PEAK,
              physics: bool = True) -> tuple[bytes, dict]:
    """Return (little-endian uint16 counts bytes, stats) or raise Reject."""
    try:
        bl = _string(h5, "/raw_data_1/beamline")
    except isis_h5.H5Error as exc:
        raise Reject(f"no beamline: {exc}") from exc
    if bl != "EMU":
        raise Reject(f"beamline {bl!r} != 'EMU'")
    try:
        cinfo = h5.info(f"{DET}/counts")
        spec = h5.read_ints(f"{DET}/spectrum_index")
    except isis_h5.H5Error as exc:
        raise Reject(f"no detector_1 histogram: {exc}") from exc
    dims = cinfo["dims"]
    if dims != [1, n_det, n_bin]:
        raise Reject(f"detector_1/counts dims {dims} != [1, {n_det}, {n_bin}]")
    dt = cinfo["dtype"]
    if dt["class"] != 0 or dt["size"] != 4:
        raise Reject(f"counts is not a 32-bit integer dataset: {dt}")
    if spec != list(range(1, n_det + 1)):
        raise Reject("detector_1/spectrum_index is not 1..N")
    if h5.exists("/raw_data_1/periods/number"):
        np_ = h5.read_ints("/raw_data_1/periods/number")
        if np_ != [1]:
            raise Reject(f"periods/number {np_} != [1]")
    axis = time_axis(h5, n_bin)
    gf = h5.read_ints("/raw_data_1/good_frames")
    if len(gf) != 1 or gf[0] <= 0:
        raise Reject(f"good_frames {gf}")
    _, raw = h5.read_uint_le(f"{DET}/counts", 4)
    v = array.array("i" if dt["signed"] else "I")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    lo, hi = min(v), max(v)
    if lo < 0 or hi > 65535:
        raise Reject(f"counts range [{lo},{hi}] outside uint16 (not clipped)")
    if hi < min_peak:
        raise Reject(f"low statistics: max count {hi} < {min_peak}")
    pk, ratio = decay_stats(v, n_det, n_bin)
    if physics:
        if pk >= PEAK_MAX_BIN:
            raise Reject(f"summed histogram peaks at bin {pk} >= {PEAK_MAX_BIN}")
        if not (DECAY_LO <= ratio <= DECAY_HI):
            raise Reject(f"one-lifetime decay ratio {ratio:.3f} outside [{DECAY_LO},{DECAY_HI}]")
    u = array.array("H", v)
    if sys.byteorder != "little":
        u.byteswap()
    n = len(v)
    dead = sum(1 for s in range(n_det) if not any(v[s * n_bin:(s + 1) * n_bin]))
    stats = {"min": lo, "max": hi, "sum": sum(v), "zero_fraction": round(v.count(0) / n, 4),
             "gt255_fraction": round(sum(1 for x in v if x > 255) / n, 4), "distinct": len(set(v)),
             "peak_bin": pk, "decay_ratio": round(ratio, 4), "dead_detectors": dead,
             "good_frames": gf[0], "time_axis": axis}
    return u.tobytes(), stats


def cmd_check_file(path: str, size: int) -> int:
    p = Path(path)
    if p.stat().st_size != size:
        print(f"ERROR: {p.name}: {p.stat().st_size} bytes != pinned {size}", file=sys.stderr)
        return 2
    buf = p.read_bytes()
    if buf[:4] == b"\x0e\x03\x13\x01":
        print(f"REJECT {p.name}: HDF4 file (muon NeXus v1), not HDF5")
        return 3
    if buf[:8] != isis_h5.SIG:
        print(f"ERROR: {p.name}: no HDF5 signature", file=sys.stderr)
        return 2
    try:
        _, stats = check_run(isis_h5.H5File(buf))
    except Reject as exc:
        print(f"REJECT {p.name}: {exc}")
        return 3
    except isis_h5.H5Error as exc:
        print(f"REJECT {p.name}: HDF5 structure out of scope: {exc}")
        return 3
    print(f"OK {p.name}: {json.dumps(stats)}")
    return 0


def cmd_build(download_dir: Path, data_root: Path) -> None:
    runs_dir = download_dir / "runs"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    rows, table, short = [], [], []
    for key, cands in pins_by_investigation():
        kept: list[int] = []
        for c in cands:
            if len(kept) >= PER_INV:
                break
            run = int(c["run"])
            if too_close(run, kept):
                continue
            f = runs_dir / c["name"]
            if not f.exists():
                continue
            buf = f.read_bytes()
            if len(buf) != int(c["size_bytes"]):
                raise SystemExit(f"ERROR: {f.name} size {len(buf)} != pinned {c['size_bytes']}")
            try:
                raw, stats = check_run(isis_h5.H5File(buf))
            except (Reject, isis_h5.H5Error) as exc:
                print(f"skip {key} rank {c['rank']} {c['name']}: {exc}")
                continue
            kept.append(run)
            out = sample_dir / f"RB{key}_EMU{run:08d}.bin"
            out.write_bytes(raw)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": out.relative_to(data_root).as_posix(),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(raw) // 2,
                "shape": [N_DET, N_BIN], "min": stats["min"], "max": stats["max"],
                "source_run": c["name"], "run_number": run, "investigation": c["investigation"],
                "visit": c["visit"], "doi": c["doi"], "icat_datafile_id": int(c["datafile_id"]),
                "pin_rank": int(c["rank"]), "create_time": c["create_time"],
                "zero_fraction": stats["zero_fraction"], "gt255_fraction": stats["gt255_fraction"],
                "distinct_values": stats["distinct"], "total_counts": stats["sum"],
                "good_frames": stats["good_frames"], "decay_ratio": stats["decay_ratio"],
                "peak_bin": stats["peak_bin"], "dead_detectors": stats["dead_detectors"],
                "time_axis": stats["time_axis"], "sha256": hashlib.sha256(raw).hexdigest(),
            })
            table.append([c["investigation"], c["visit"], c["name"], c["rank"], c["doi"], c["create_time"],
                          str(stats["sum"]), str(stats["max"]), c["title"]])
            print(f"{key} {c['name']} rank={c['rank']} max={stats['max']} sum={stats['sum']} "
                  f"zeros={stats['zero_fraction']} decay={stats['decay_ratio']}")
        if len(kept) < PER_INV:
            short.append((key, len(kept)))
            print(f"investigation {key}: {len(kept)} admissible run(s)")
    if len(rows) < MIN_SAMPLES:
        raise SystemExit(f"ERROR: only {len(rows)} admissible runs")
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(index_dir / "runs.tsv", "w") as fh:
        fh.write("investigation\tvisit\trun_file\trank\tdoi\tcreate_time\ttotal_counts\tmax_count\ttitle\n")
        for t in table:
            fh.write("\t".join(t) + "\n")
    tot = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_bytes={tot} values={sum(r['value_count'] for r in rows)} "
          f"investigations={len({r['investigation'] + r['visit'] for r in rows})} "
          f"short_investigations={len(short)} {short}")


# --------------------------------------------------------------------------
# self-test


def _synth_run(counts: list[int], *, n_det: int, n_bin: int, axis: str = "time_of_flight",
               beamline: bytes = b"EMU", periods: int = 1, edge_step: float = BIN_NS,
               good_frames: int = 1000, n_per: int = 1) -> bytes:
    import synth_h5
    w = synth_h5.Writer()

    def contiguous(payload: bytes, dims: tuple[int, ...], dtype_msg: bytes) -> int:
        addr = w.alloc(payload)
        rank = len(dims)
        dspace = struct.pack(f"<BBBx4x{rank}Q", 1, rank, 0, *dims)
        layout = struct.pack("<BBQQ", 3, 1, addr, len(payload))
        return w.ohdr([(0x01, dspace), (0x03, dtype_msg), (0x08, layout)])

    def f32(vals: list[float]) -> int:
        dt = struct.pack("<BBBBI", 0x11, 0x20, 0x1F, 0x00, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
        return contiguous(struct.pack(f"<{len(vals)}f", *vals), (len(vals),), dt)

    def string(s: bytes) -> int:
        dt = struct.pack("<BBBBI", 0x13, 0x00, 0x00, 0x00, len(s))
        return contiguous(s, (1,), dt)

    scale = 1.0 if axis == "time_of_flight" else 1e-3
    edges = [k * edge_step * scale for k in range(n_bin + 1)]
    det = {
        "counts": w.chunked((n_per, n_det, n_bin), counts, (1, 3, n_bin), 4, True, raw_chunk=1),
        "spectrum_index": w.chunked((n_det,), list(range(1, n_det + 1)), (n_det,), 4, True),
        axis: f32(edges),
    }
    raw = {
        "detector_1": w.group(det),
        "beamline": string(beamline),
        "good_frames": w.scalar(good_frames, 4, True),
        "periods": w.group({"number": w.scalar(periods, 4, True)}),
    }
    root = w.group({"raw_data_1": w.group(raw)})
    return w.finish(root)


def _synth_counts(n_det: int, n_bin: int, amp: float, seed: int = 3) -> list[int]:
    import math
    import random
    rng = random.Random(seed)
    out = []
    for s in range(n_det):
        a = amp * (0.6 + 0.4 * rng.random())
        for t in range(n_bin):
            if t < 3:
                lam = 0.5
            else:
                lam = a * math.exp(-(t - 3) * BIN_NS / 2197.0) * (1 + 0.2 * math.cos(0.05 * t + s))
            out.append(max(0, int(lam + rng.gauss(0, math.sqrt(lam + 0.25)))))
    return out


def cmd_selftest() -> None:
    n_det, n_bin = 10, 400
    c = _synth_counts(n_det, n_bin, 3000.0)
    ref = struct.pack(f"<{len(c)}H", *c)
    for axis in ("time_of_flight", "raw_time"):
        h5 = isis_h5.H5File(_synth_run(c, n_det=n_det, n_bin=n_bin, axis=axis))
        raw, st = check_run(h5, n_det=n_det, n_bin=n_bin)
        assert raw == ref, "uint16 round trip"
        assert st["max"] == max(c) and st["time_axis"] == axis
        assert DECAY_LO <= st["decay_ratio"] <= DECAY_HI, st["decay_ratio"]
    kw = dict(n_det=n_det, n_bin=n_bin)
    bad = {
        "beamline": _synth_run(c, beamline=b"MUSR", **kw),
        "periods": _synth_run(c, periods=2, **kw),
        "multi-period dims": _synth_run(c + c, n_per=2, **kw),
        "bin width": _synth_run(c, edge_step=8.0, **kw),
        "good_frames": _synth_run(c, good_frames=0, **kw),
        "overflow": _synth_run([70000] + c[1:], **kw),
        "negative": _synth_run([-1] + c[1:], **kw),
        "low statistics": _synth_run(_synth_counts(n_det, n_bin, 300.0), **kw),
        "flat (no decay)": _synth_run([2000] * (n_det * n_bin), **kw),
    }
    for name, buf in bad.items():
        try:
            check_run(isis_h5.H5File(buf), **kw)
        except Reject:
            continue
        raise AssertionError(f"validator accepted bad run: {name}")
    try:
        check_run(isis_h5.H5File(_synth_run(c, **kw)), n_det=n_det + 1, n_bin=n_bin)
        raise AssertionError("validator accepted wrong detector count")
    except Reject:
        pass
    # corrupted deflate chunk is a structural error, never silently decoded
    import synth_h5
    w = synth_h5.Writer()
    start = len(w.buf)
    d = w.chunked((11,), list(range(11)), (4,), 4, False)
    buf = bytearray(w.finish(w.group({"x": d})))
    assert isis_h5.H5File(bytes(buf)).read_ints("/x") == list(range(11))
    buf[start + 3] ^= 0xFF
    buf[start + 4] ^= 0xFF
    try:
        isis_h5.H5File(bytes(buf)).read_ints("/x")
        raise AssertionError("corrupted chunk decoded")
    except isis_h5.H5Error:
        pass
    assert too_close(100, [98]) and not too_close(100, [97])
    print(f"selftest OK: {len(c)} synthetic counts, ns and us time axes, raw (mask=1) chunk, "
          f"{len(bad) + 1} rejection cases, corrupted chunk")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pins")
    p = sub.add_parser("check-license")
    p.add_argument("file")
    p = sub.add_parser("check-file")
    p.add_argument("file")
    p.add_argument("size", type=int)
    sub.add_parser("selftest")
    p = sub.add_parser("build")
    p.add_argument("--download-dir", required=True, type=Path)
    p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "pins":
        for r in load_pins():
            print(r["inv_key"], r["rank"], r["datafile_id"], r["name"], r["size_bytes"], r["run"])
    elif a.cmd == "check-license":
        check_license(a.file)
    elif a.cmd == "check-file":
        sys.exit(cmd_check_file(a.file, a.size))
    elif a.cmd == "selftest":
        cmd_selftest()
    elif a.cmd == "build":
        cmd_build(a.download_dir, a.data_root)


if __name__ == "__main__":
    main()
