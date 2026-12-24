#!/usr/bin/env python3
"""StepUP-P150 (FRDR doi:10.20383/103.01285) BF/W1 footstep crops, pure stdlib.

Subcommands:
  resources        print the pinned download list (one line per file)
  check-trial      structurally validate one downloaded trial.npz (ZIP64 member
                   arr_0.npy, full raw-deflate inflate, CRC-32, NPY header)
  check-metadata   validate one downloaded metadata.csv
  selftest         synthetic ZIP64/NPY round trip of both decoders + negatives
  build            emit one little-endian uint16 sample per kept footstep
  verify           independently re-derive every sample (zipfile decoder,
                   array slicing) and byte-compare; check index and manifest

Two independent decoders:
  build  : hand-parsed ZIP local header + central directory, zlib raw inflate
           (wbits=-15) with bounded output, ast.literal_eval NPY header, crops
           written as raw byte slices of each '<u2' frame.
  verify : zipfile.ZipFile(...).open('arr_0.npy') streaming read (zipfile's own
           CRC check), regex NPY header, array('H') per frame, crops gathered
           by array slicing and serialized little-endian.
"""
from __future__ import annotations

import argparse
import array
import ast
import csv
import hashlib
import io
import json
import os
import random
import re
import statistics
import struct
import sys
import tempfile
import tomllib
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "frdr_unb_stepup_p150_barefoot_footstep_plantar_pressure_kpa_u16"
SERIES_ID = "stepscan_bf_w1_footstep_pressure_kpa_u16"
ROWS, COLS = 720, 240
MEMBER = b"arr_0.npy"
MEMBER_S = "arr_0.npy"
NPY_DESCR = "<u2"
FOOTWEAR, SPEED = "BF", "W1"
SENTINEL_FLOOR = 65000  # any stored value >= this is treated as a sentinel -> fatal
SENSOR_RANGE_KPA = 1510  # documented sensing range; values above are counted/reported
META_COLUMNS = [
    "ParticipantID", "Footwear", "Speed", "FootstepID", "PassID", "StartFrame", "EndFrame",
    "Ymin", "Ymax", "Xmin", "Xmax", "Orientation", "Side", "Standing", "Incomplete", "Rscore",
    "Outlier", "Exclude", "RotationAngle", "FootLength", "FootWidth", "MeanPressure",
]
RECIPE_DIR = Path(__file__).resolve().parents[1]
PINS_PATH = RECIPE_DIR / "scripts" / "stepup_pins.tsv"
EXPECTED_PIDS = [f"{1 + 5 * k:03d}" for k in range(30)]
INFLATE_IN = 1 << 20
INFLATE_OUT = 8 << 20


class Fatal(Exception):
    pass


def die(msg: str) -> None:
    raise Fatal(msg)


# ---------------------------------------------------------------- pins

def load_pins() -> list[dict]:
    lines = PINS_PATH.read_text().splitlines()
    head = lines[0].split("\t")
    want = ["pid", "trial_npz_bytes", "arr0_crc32", "arr0_npy_bytes", "arr0_deflate_bytes", "frames",
            "metadata_csv_bytes", "metadata_csv_sha256", "trial_npz_sha256"]
    if head != want:
        die(f"pin table header {head} != {want}")
    pins = []
    for line in lines[1:]:
        f = dict(zip(head, line.split("\t")))
        pins.append({
            "pid": f["pid"],
            "trial_bytes": int(f["trial_npz_bytes"]),
            "crc32": int(f["arr0_crc32"], 16),
            "usz": int(f["arr0_npy_bytes"]),
            "csz": int(f["arr0_deflate_bytes"]),
            "frames": int(f["frames"]),
            "meta_bytes": int(f["metadata_csv_bytes"]),
            "meta_sha256": f["metadata_csv_sha256"],
            "trial_sha256": None if f["trial_npz_sha256"] == "-" else f["trial_npz_sha256"],
        })
    if [p["pid"] for p in pins] != EXPECTED_PIDS:
        die("pinned participant list is not 001,006,...,146")
    return pins


def rel_trial(pid: str) -> str:
    return f"py/{pid}/{FOOTWEAR}/{SPEED}/trial.npz"


def rel_meta(pid: str) -> str:
    return f"py/{pid}/{FOOTWEAR}/{SPEED}/metadata.csv"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- build decoder (hand ZIP + raw inflate)

def parse_zip64_extra(extra: bytes) -> list[int] | None:
    j = 0
    while j + 4 <= len(extra):
        hid, sz = struct.unpack("<HH", extra[j:j + 4])
        body = extra[j + 4:j + 4 + sz]
        if hid == 0x0001:
            return [struct.unpack("<Q", body[k:k + 8])[0] for k in range(0, len(body) - len(body) % 8, 8)]
        j += 4 + sz
    return None


def zip_layout(fh, pin: dict) -> int:
    """Validate local header + single central-directory entry; return data offset."""
    fh.seek(0, os.SEEK_END)
    size = fh.tell()
    if size != pin["trial_bytes"]:
        die(f"trial size {size} != pinned {pin['trial_bytes']}")
    fh.seek(0)
    lh = fh.read(30)
    sig, _ver, flag, meth, _t, _d, lcrc, lcsz, lusz, nl, el = struct.unpack("<IHHHHHIIIHH", lh)
    if sig != 0x04034B50:
        die("not a ZIP local file header")
    if flag & 0x0001:
        die("encrypted ZIP member")
    if flag & 0x0008:
        die("ZIP general-purpose bit 3 (data descriptor) set; refusing (pinned layout has no descriptor)")
    if meth != 8:
        die(f"ZIP compression method {meth} != 8 (deflate)")
    name = fh.read(nl)
    extra = fh.read(el)
    if name != MEMBER:
        die(f"first ZIP member {name!r} != {MEMBER!r}")
    if lcsz == 0xFFFFFFFF or lusz == 0xFFFFFFFF:
        z = parse_zip64_extra(extra)
        if not z or len(z) < 2:
            die("ZIP64 sizes signalled but no ZIP64 extra field")
        lusz, lcsz = z[0], z[1]
    if (lusz, lcsz) != (pin["usz"], pin["csz"]):
        die(f"local header sizes usz={lusz} csz={lcsz} != pinned {pin['usz']}/{pin['csz']}")
    if lcrc != pin["crc32"]:
        die(f"local header CRC {lcrc:08x} != pinned {pin['crc32']:08x}")
    data_off = 30 + nl + el
    # central directory: exactly one entry, consistent with the local header
    tail_len = min(size, 65536 + 22)
    fh.seek(size - tail_len)
    tail = fh.read(tail_len)
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        die("no end-of-central-directory record")
    n_this, n_total = struct.unpack("<HH", tail[eocd + 8:eocd + 12])
    if n_total not in (1, 0xFFFF) or n_this not in (1, 0xFFFF):
        die(f"ZIP has {n_total} entries, expected 1")
    cd = tail.find(b"PK\x01\x02")
    if cd < 0 or tail.find(b"PK\x01\x02", cd + 4) >= 0:
        die("expected exactly one central directory entry")
    (_s, _vm, _vn, cflag, cmeth, _mt, _md, ccrc, ccsz, cusz, cnl, cel, _cl, _dn, _ia, _ea,
     clho) = struct.unpack("<IHHHHHHIIIHHHHHII", tail[cd:cd + 46])
    cname = tail[cd + 46:cd + 46 + cnl]
    cextra = tail[cd + 46 + cnl:cd + 46 + cnl + cel]
    z = parse_zip64_extra(cextra) or []
    zi = 0
    if cusz == 0xFFFFFFFF:
        cusz = z[zi]; zi += 1
    if ccsz == 0xFFFFFFFF:
        ccsz = z[zi]; zi += 1
    if clho == 0xFFFFFFFF:
        clho = z[zi]; zi += 1
    if (cname, cmeth, ccrc, cusz, ccsz, clho) != (MEMBER, 8, pin["crc32"], pin["usz"], pin["csz"], 0) or cflag & 0x0009:
        die("central directory entry disagrees with local header / pins")
    if data_off + pin["csz"] > size - tail_len + cd:
        die("compressed member overruns the central directory")
    return data_off


def inflate_member(path: Path, pin: dict):
    """Yield decompressed chunks of arr_0.npy; validate EOF, size and CRC-32 at the end."""
    with open(path, "rb") as fh:
        off = zip_layout(fh, pin)
        fh.seek(off)
        d = zlib.decompressobj(-15)
        remaining = pin["csz"]
        crc = 0
        total = 0
        pending = b""
        while True:
            if not pending:
                if remaining == 0:
                    break
                pending = fh.read(min(INFLATE_IN, remaining))
                if not pending:
                    die("truncated compressed member")
                remaining -= len(pending)
            out = d.decompress(pending, INFLATE_OUT)
            pending = d.unconsumed_tail
            if out:
                crc = zlib.crc32(out, crc)
                total += len(out)
                yield out
            if d.eof:
                break
        while not d.eof:
            out = d.decompress(b"", INFLATE_OUT)
            if not out:
                break
            crc = zlib.crc32(out, crc)
            total += len(out)
            yield out
        if not d.eof:
            die("deflate stream did not reach its end marker")
        if pending or d.unused_data or remaining:
            die("trailing bytes after the deflate stream inside the pinned compressed size")
        if total != pin["usz"]:
            die(f"inflated {total} bytes != pinned {pin['usz']}")
        if crc != pin["crc32"]:
            die(f"CRC-32 {crc:08x} != pinned {pin['crc32']:08x}")


def parse_npy_header_ast(buf: bytes) -> tuple[int, tuple]:
    if buf[:6] != b"\x93NUMPY":
        die("arr_0.npy lacks the NPY magic")
    major = buf[6]
    if major == 1:
        hl = struct.unpack("<H", buf[8:10])[0]; start = 10
    elif major in (2, 3):
        hl = struct.unpack("<I", buf[8:12])[0]; start = 12
    else:
        die(f"unsupported NPY version {major}")
    hdr = ast.literal_eval(buf[start:start + hl].decode("latin1"))
    if not isinstance(hdr, dict) or set(hdr) != {"descr", "fortran_order", "shape"}:
        die(f"unexpected NPY header {hdr!r}")
    if hdr["descr"] != NPY_DESCR:
        die(f"NPY descr {hdr['descr']!r} != {NPY_DESCR!r}")
    if hdr["fortran_order"] is not False:
        die("NPY fortran_order is not False")
    return start + hl, tuple(hdr["shape"])


def iter_frames_build(path: Path, pin: dict, rows: int, cols: int):
    fb = rows * cols * 2
    buf = bytearray()
    header = None
    count = 0
    for chunk in inflate_member(path, pin):
        buf += chunk
        if header is None:
            if len(buf) < 12 or len(buf) < 10 + struct.unpack("<H", buf[8:10])[0]:
                continue
            hlen, shape = parse_npy_header_ast(bytes(buf[:4096]))
            if shape != (pin["frames"], rows, cols):
                die(f"NPY shape {shape} != pinned {(pin['frames'], rows, cols)}")
            header = shape
            del buf[:hlen]
        pos = 0
        while len(buf) - pos >= fb:
            yield bytes(buf[pos:pos + fb])
            pos += fb
            count += 1
        if pos:
            del buf[:pos]
    if header is None or buf or count != pin["frames"]:
        die(f"frame count {count} / leftover {len(buf)} inconsistent with shape")


# ---------------------------------------------------------------- metadata

def select_footsteps(meta_path: Path, pid: str, frames: int, rows: int, cols: int, log=None) -> tuple[list[dict], dict]:
    with open(meta_path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != META_COLUMNS:
            die(f"{meta_path}: header {header} != expected")
        recs = [dict(zip(header, r)) for r in reader if r]
    stats = {"rows": len(recs), "excluded_flag": 0, "dropped_end_of_recording": 0, "kept": 0}
    seen = set()
    kept = []
    for r in recs:
        if len(r) != len(META_COLUMNS):
            die(f"{meta_path}: ragged row")
        if int(r["ParticipantID"]) != int(pid) or r["Footwear"] != FOOTWEAR or r["Speed"] != SPEED:
            die(f"{meta_path}: row for {r['ParticipantID']}/{r['Footwear']}/{r['Speed']}")
        fid = int(r["FootstepID"])
        if fid in seen or fid < 0:
            die(f"{meta_path}: duplicate/negative FootstepID {fid}")
        seen.add(fid)
        flags = {k: int(r[k]) for k in ("Standing", "Incomplete", "Outlier", "Exclude")}
        if any(v not in (0, 1) for v in flags.values()):
            die(f"{meta_path}: non-binary flag in footstep {fid}")
        if flags["Exclude"] != int(flags["Standing"] or flags["Incomplete"] or flags["Outlier"]):
            die(f"{meta_path}: Exclude != Standing|Incomplete|Outlier for footstep {fid}")
        if r["Side"] not in ("Left", "Right"):
            die(f"{meta_path}: Side {r['Side']!r}")
        a, b, y0, y1, x0, x1 = (int(r[k]) for k in ("StartFrame", "EndFrame", "Ymin", "Ymax", "Xmin", "Xmax"))
        if flags["Exclude"]:
            stats["excluded_flag"] += 1
            continue
        if not (0 <= a <= b and 0 <= y0 <= y1 < rows and 0 <= x0 <= x1 < cols):
            die(f"{meta_path}: footstep {fid} box out of range {(a, b, y0, y1, x0, x1)}")
        if b >= frames:
            if b == frames:
                # EndFrame == recording length: the footstep runs into the end of the recording
                # and the inclusive box points one frame past the tensor. Dropped, counted.
                stats["dropped_end_of_recording"] += 1
                if log:
                    log(f"drop pid={pid} footstep={fid} EndFrame={b} == frames={frames} (end of recording)")
                continue
            die(f"{meta_path}: footstep {fid} EndFrame {b} > frames {frames}")
        kept.append({"pid": pid, "footstep_id": fid, "pass_id": int(r["PassID"]), "side": r["Side"],
                     "a": a, "b": b, "y0": y0, "y1": y1, "x0": x0, "x1": x1})
    kept.sort(key=lambda s: (s["a"], s["footstep_id"]))
    stats["kept"] = len(kept)
    return kept, stats


def sample_name(step: dict) -> str:
    return f"{step['pid']}_{step['footstep_id']:03d}.bin"


def step_shape(s: dict) -> list[int]:
    return [s["b"] - s["a"] + 1, s["y1"] - s["y0"] + 1, s["x1"] - s["x0"] + 1]


# ---------------------------------------------------------------- build crops

def build_trial(npz: Path, pin: dict, steps: list[dict], rows: int, cols: int, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    ptr = 0
    active: list[tuple[dict, object, Path]] = []
    fi = -1
    for fi, fr in enumerate(iter_frames_build(npz, pin, rows, cols)):
        while ptr < len(steps) and steps[ptr]["a"] == fi:
            s = steps[ptr]
            tmp = out_dir / (sample_name(s) + ".tmp")
            active.append((s, open(tmp, "wb"), tmp))
            ptr += 1
        if ptr < len(steps) and steps[ptr]["a"] < fi:
            die("footstep start missed (unsorted)")
        still = []
        for s, fh, tmp in active:
            w = (s["x1"] - s["x0"] + 1) * 2
            for y in range(s["y0"], s["y1"] + 1):
                o = (y * cols + s["x0"]) * 2
                fh.write(fr[o:o + w])
            if s["b"] == fi:
                fh.close()
                os.replace(tmp, out_dir / sample_name(s))
            else:
                still.append((s, fh, tmp))
        active = still
    if active or ptr != len(steps) or fi + 1 != pin["frames"]:
        die(f"trial {pin['pid']}: unfinished footsteps active={len(active)} started={ptr}/{len(steps)}")


def u16_values(raw: bytes) -> array.array:
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def value_stats(raw: bytes) -> dict:
    a = u16_values(raw)
    zeros = a.count(0)
    return {"min": min(a), "max": max(a), "zero_count": zeros, "distinct": len(set(a)),
            "above_range": sum(1 for v in a if v > SENSOR_RANGE_KPA), "sum": sum(a), "n": len(a)}


# ---------------------------------------------------------------- verify decoder (zipfile + array)

NPY_RE = re.compile(r"^\{'descr': '([^']+)', 'fortran_order': (True|False), 'shape': \((\d+), (\d+), (\d+),?\), \}\s*$")


def verify_trial(npz: Path, pin: dict, steps: list[dict], rows: int, cols: int) -> dict[str, bytes]:
    with zipfile.ZipFile(npz) as zf:
        infos = zf.infolist()
        if [i.filename for i in infos] != [MEMBER_S]:
            die(f"zip members {[i.filename for i in infos]}")
        info = infos[0]
        if (info.CRC, info.file_size, info.compress_size, info.compress_type) != (pin["crc32"], pin["usz"], pin["csz"], zipfile.ZIP_DEFLATED):
            die("zipfile info disagrees with pins")
        with zf.open(info) as fh:
            magic = fh.read(10)
            if magic[:8] != b"\x93NUMPY\x01\x00":
                die("verify: NPY magic/version")
            hl = struct.unpack("<H", magic[8:10])[0]
            m = NPY_RE.match(fh.read(hl).decode("latin1"))
            if not m:
                die("verify: NPY header regex mismatch")
            descr, fo, t, r, c = m.group(1), m.group(2), int(m.group(3)), int(m.group(4)), int(m.group(5))
            if descr != NPY_DESCR or fo != "False" or (t, r, c) != (pin["frames"], rows, cols):
                die(f"verify: NPY header {descr} {fo} {(t, r, c)}")
            fb = rows * cols * 2
            starts: dict[int, list[dict]] = {}
            for s in steps:
                starts.setdefault(s["a"], []).append(s)
            active: list[tuple[dict, array.array]] = []
            done: dict[str, bytes] = {}
            for fi in range(t):
                raw = fh.read(fb)
                if len(raw) != fb:
                    die("verify: short frame")
                fr = array.array("H")
                fr.frombytes(raw)
                if sys.byteorder == "big":
                    fr.byteswap()
                for s in starts.get(fi, []):
                    active.append((s, array.array("H")))
                keep = []
                for s, acc in active:
                    for y in range(s["y0"], s["y1"] + 1):
                        acc.extend(fr[y * cols + s["x0"]: y * cols + s["x1"] + 1])
                    if s["b"] == fi:
                        if sys.byteorder == "big":
                            acc.byteswap()
                        done[sample_name(s)] = acc.tobytes()
                    else:
                        keep.append((s, acc))
                active = keep
            if fh.read(1):
                die("verify: bytes beyond declared shape")
    if active or len(done) != len(steps):
        die("verify: unfinished footsteps")
    return done


# ---------------------------------------------------------------- selftest

def _make_npz(path: Path, frames: int, rows: int, cols: int, seed: int, descr="<u2", fortran=False, shape=None) -> list[int]:
    rnd = random.Random(seed)
    vals = [0 if rnd.random() < 0.7 else rnd.randint(1, 700) for _ in range(frames * rows * cols)]
    vals[3] = 65535 - 1  # exercise high byte
    shape = shape or (frames, rows, cols)
    hdr = "{'descr': '%s', 'fortran_order': %s, 'shape': (%d, %d, %d), }" % (descr, fortran, *shape)
    pad = 64 - (10 + len(hdr) + 1) % 64
    header = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(hdr) + pad + 1) + (hdr + " " * pad + "\n").encode()
    body = struct.pack(f"<{len(vals)}H", *vals)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        with zf.open(MEMBER_S, "w", force_zip64=True) as w:
            w.write(header + body)
    return vals


def _pin_for(path: Path, frames: int) -> dict:
    with zipfile.ZipFile(path) as zf:
        i = zf.infolist()[0]
    return {"pid": "999", "trial_bytes": path.stat().st_size, "crc32": i.CRC, "usz": i.file_size,
            "csz": i.compress_size, "frames": frames}


def _write_meta(path: Path, rows_: list[tuple]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(META_COLUMNS)
        for (fid, a, b, y0, y1, x0, x1, excl) in rows_:
            w.writerow([999, "BF", "W1", fid, 0, a, b, y0, y1, x0, x1, 1, "Left" if fid % 2 else "Right",
                        0, excl, 0.5, excl, excl, 1.5, 10.0, 5.0, 123.4])


def _expect_fatal(fn, what: str) -> None:
    try:
        fn()
    except (Fatal, zipfile.BadZipFile, ValueError, KeyError, struct.error) as e:
        print(f"selftest negative ok: {what}: {type(e).__name__}: {str(e)[:90]}")
        return
    raise SystemExit(f"selftest FAILED: {what} was not rejected")


def selftest() -> None:
    F, R, C = 9, 14, 11
    with tempfile.TemporaryDirectory(prefix="stepup_selftest_") as td:
        td = Path(td)
        npz = td / "t.npz"
        vals = _make_npz(npz, F, R, C, seed=7)
        pin = _pin_for(npz, F)
        with open(npz, "rb") as fh:
            lh = fh.read(30)
        assert struct.unpack("<II", lh[18:26]) == (0xFFFFFFFF, 0xFFFFFFFF), "synthetic file is not ZIP64-local"
        # boxes: overlapping in time, touching every edge, frame 0 and last frame, one excluded,
        # one with EndFrame == frames (dropped), single-frame / single-pixel boxes.
        meta_rows = [(0, 0, 3, 0, 4, 0, 3, 0), (1, 2, 8, 9, 13, 7, 10, 0), (2, 1, 1, 5, 5, 5, 5, 0),
                     (3, 4, 6, 2, 11, 1, 9, 1), (4, 5, 9, 3, 8, 2, 6, 0), (5, 2, 5, 0, 13, 0, 10, 0),
                     (6, 8, 8, 13, 13, 10, 10, 0)]
        meta = td / "m.csv"
        _write_meta(meta, meta_rows)
        steps, st = select_footsteps(meta, "999", F, R, C)
        assert st == {"rows": 7, "excluded_flag": 1, "dropped_end_of_recording": 1, "kept": 5}, st
        out = td / "out"
        build_trial(npz, pin, steps, R, C, out)
        ver = verify_trial(npz, pin, steps, R, C)
        for s in steps:
            ref = [vals[(f * R + y) * C + x] for f in range(s["a"], s["b"] + 1)
                   for y in range(s["y0"], s["y1"] + 1) for x in range(s["x0"], s["x1"] + 1)]
            refb = struct.pack(f"<{len(ref)}H", *ref)
            got = (out / sample_name(s)).read_bytes()
            if got != refb or ver[sample_name(s)] != refb:
                raise SystemExit(f"selftest FAILED: crop mismatch for footstep {s['footstep_id']}")
        print(f"selftest positive ok: {len(steps)} crops byte-identical across build, verify and reference")
        # negatives
        _expect_fatal(lambda: list(iter_frames_build(npz, dict(pin, frames=F + 1), R, C)), "wrong pinned frame count")
        _expect_fatal(lambda: list(iter_frames_build(npz, dict(pin, crc32=pin["crc32"] ^ 1), R, C)), "wrong pinned CRC")
        _expect_fatal(lambda: list(iter_frames_build(npz, dict(pin, trial_bytes=pin["trial_bytes"] + 1), R, C)), "wrong pinned size")
        raw = bytearray(npz.read_bytes())
        bad = td / "corrupt.npz"
        mid = 30 + 9 + 20 + pin["csz"] // 2
        raw2 = bytearray(raw); raw2[mid] ^= 0x55
        bad.write_bytes(raw2)
        _expect_fatal(lambda: list(iter_frames_build(bad, pin, R, C)), "corrupted deflate byte (build)")
        _expect_fatal(lambda: verify_trial(bad, pin, steps, R, C), "corrupted deflate byte (verify)")
        raw3 = bytearray(raw); raw3[6] |= 0x08
        bad.write_bytes(raw3)
        _expect_fatal(lambda: list(iter_frames_build(bad, pin, R, C)), "data-descriptor flag bit 3")
        for kw, what in (({"descr": "<i2"}, "descr <i2"), ({"descr": ">u2"}, "descr >u2"),
                         ({"fortran": True}, "fortran_order True"), ({"shape": (F, C, R)}, "transposed shape")):
            p2 = td / "h.npz"
            _make_npz(p2, F, R, C, seed=7, **kw)
            pp = _pin_for(p2, F)
            _expect_fatal(lambda: list(iter_frames_build(p2, pp, R, C)), f"build {what}")
            _expect_fatal(lambda: verify_trial(p2, pp, steps, R, C), f"verify {what}")
        m2 = td / "m2.csv"
        _write_meta(m2, [(0, 0, F + 1, 0, 1, 0, 1, 0)])
        _expect_fatal(lambda: select_footsteps(m2, "999", F, R, C), "EndFrame > frames")
        _write_meta(m2, [(0, 0, 1, 0, R, 0, 1, 0)])
        _expect_fatal(lambda: select_footsteps(m2, "999", F, R, C), "Ymax out of range")
        _write_meta(m2, [(0, 0, 1, 0, 1, 0, 1, 0), (0, 2, 3, 0, 1, 0, 1, 0)])
        _expect_fatal(lambda: select_footsteps(m2, "999", F, R, C), "duplicate FootstepID")
        txt = m2.read_text().replace(",W1,", ",W2,")
        m2.write_text(txt)
        _expect_fatal(lambda: select_footsteps(m2, "999", F, R, C), "wrong Speed")
    print("selftest ok")


# ---------------------------------------------------------------- commands

def cmd_resources(args) -> None:
    print(f"README.txt {README_BYTES} {README_SHA256} -")
    for p in load_pins():
        print(f"{rel_meta(p['pid'])} {p['meta_bytes']} {p['meta_sha256']} -")
        print(f"{rel_trial(p['pid'])} {p['trial_bytes']} {p['trial_sha256'] or '-'} trial")


README_BYTES = 8918
README_SHA256 = "d9b228a0f5c3a3ecab89626c4e047f86ca2c79e7ef32868fa4b3288498780ce4"


def pin_by_rel(rel: str) -> dict:
    for p in load_pins():
        if rel == rel_trial(p["pid"]) or rel == rel_meta(p["pid"]):
            return p
    die(f"no pin for {rel}")


def cmd_check_trial(args) -> None:
    pin = pin_by_rel(args.rel)
    n = 0
    for _ in iter_frames_build(Path(args.path), pin, ROWS, COLS):
        n += 1
    print(f"trial_ok pid={pin['pid']} frames={n} crc32={pin['crc32']:08x} npy_bytes={pin['usz']}")


def cmd_check_metadata(args) -> None:
    pin = pin_by_rel(args.rel)
    steps, st = select_footsteps(Path(args.path), pin["pid"], pin["frames"], ROWS, COLS)
    if st["kept"] < 50:
        die(f"metadata {args.rel}: only {st['kept']} kept footsteps")
    print(f"metadata_ok pid={pin['pid']} {json.dumps(st, sort_keys=True)}")


def load_manifest_series(manifest: Path) -> dict:
    m = tomllib.loads(manifest.read_text())
    ser = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest lacks the series")
    return ser[0]


def cmd_build(args) -> None:
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    sdir = Path(args.samples_dir) / SERIES_ID
    idx = Path(args.index)
    stats_path = Path(args.stats)
    if sdir.exists():
        for f in sdir.iterdir():
            f.unlink()
    sdir.mkdir(parents=True, exist_ok=True)
    idx.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows_out = []
    per_pid = {}
    g = {"values": 0, "zeros": 0, "max": 0, "min": 65535, "above_range": 0, "sum": 0}
    distinct_all = set()
    for pin in load_pins():
        pid = pin["pid"]
        meta = dl / rel_meta(pid)
        npz = dl / rel_trial(pid)
        if sha256_file(meta) != pin["meta_sha256"]:
            die(f"{meta}: sha256 mismatch")
        steps, st = select_footsteps(meta, pid, pin["frames"], ROWS, COLS, log=print)
        build_trial(npz, pin, steps, ROWS, COLS, sdir)
        trial_sha = sha256_file(npz)
        for s in sorted(steps, key=lambda s: s["footstep_id"]):
            path = sdir / sample_name(s)
            raw = path.read_bytes()
            shape = step_shape(s)
            vc = shape[0] * shape[1] * shape[2]
            if len(raw) != 2 * vc:
                die(f"{path}: {len(raw)} bytes != 2*{vc}")
            vs = value_stats(raw)
            if vs["max"] >= SENTINEL_FLOOR:
                die(f"{path}: value {vs['max']} looks like a sentinel")
            if vs["min"] == vs["max"]:
                die(f"{path}: constant sample")
            distinct_all.update(set(u16_values(raw)))
            g["values"] += vc; g["zeros"] += vs["zero_count"]; g["sum"] += vs["sum"]
            g["max"] = max(g["max"], vs["max"]); g["min"] = min(g["min"], vs["min"])
            g["above_range"] += vs["above_range"]
            rows_out.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": os.path.relpath(path, data_root),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": vc,
                "shape": shape, "axes": ["frame_100hz", "runway_row_720_axis", "runway_col_240_axis"],
                "participant_id": pid, "footstep_id": s["footstep_id"], "pass_id": s["pass_id"],
                "side": s["side"], "start_frame": s["a"], "end_frame": s["b"],
                "ymin": s["y0"], "ymax": s["y1"], "xmin": s["x0"], "xmax": s["x1"],
                "min": vs["min"], "max": vs["max"], "zero_fraction": round(vs["zero_count"] / vc, 6),
                "distinct_values": vs["distinct"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                "source_resource": rel_trial(pid), "source_sha256": trial_sha,
            })
        per_pid[pid] = dict(st, frames=pin["frames"], trial_sha256=trial_sha,
                            values=sum(r["value_count"] for r in rows_out if r["participant_id"] == pid))
        print(f"pid={pid} frames={pin['frames']} kept={st['kept']} excluded={st['excluded_flag']} "
              f"dropped_eor={st['dropped_end_of_recording']} values={per_pid[pid]['values']}")
    leftovers = [f.name for f in sdir.iterdir() if f.suffix != ".bin"]
    if leftovers:
        die(f"leftover temp files {leftovers[:5]}")
    with open(idx, "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in rows_out]
    agg = hashlib.sha256("".join(r["sha256"] for r in rows_out).encode()).hexdigest()
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "participants": len(per_pid),
        "sample_count": len(rows_out), "total_values": g["values"], "total_size_bytes": 2 * g["values"],
        "median_values": statistics.median(sizes), "min_values": min(sizes), "max_values": max(sizes),
        "zero_fraction": round(g["zeros"] / g["values"], 6), "min": g["min"], "max": g["max"],
        "mean": round(g["sum"] / g["values"], 4), "values_above_1510_kpa": g["above_range"],
        "distinct_values": len(distinct_all),
        "left": sum(r["side"] == "Left" for r in rows_out), "right": sum(r["side"] == "Right" for r in rows_out),
        "excluded_flag_rows": sum(v["excluded_flag"] for v in per_pid.values()),
        "dropped_end_of_recording": sum(v["dropped_end_of_recording"] for v in per_pid.values()),
        "aggregate_sha256": agg, "per_participant": per_pid,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print("build_summary " + json.dumps({k: v for k, v in summary.items() if k != "per_participant"}, sort_keys=True))


def cmd_verify(args) -> None:
    dl = Path(args.download_dir)
    data_root = Path(args.data_root)
    sdir = Path(args.samples_dir) / SERIES_ID
    idx = Path(args.index)
    rows = [json.loads(l) for l in idx.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    on_disk = sorted(os.path.relpath(p, data_root) for p in sdir.iterdir())
    if on_disk != sorted(by_path):
        die("samples on disk differ from index rows")
    expected = set()
    total_vals = 0
    zeros = 0
    gmax = 0
    observed = {}
    obs_path = dl / "trial_sha256.observed.tsv"
    if obs_path.exists():
        for line in obs_path.read_text().splitlines():
            if line.strip():
                rel_o, sha_o = line.split("\t")
                observed[rel_o] = sha_o
    for pin in load_pins():
        pid = pin["pid"]
        meta = dl / rel_meta(pid)
        npz = dl / rel_trial(pid)
        if sha256_file(meta) != pin["meta_sha256"]:
            die(f"{meta}: sha256 mismatch")
        want_sha = pin["trial_sha256"] or observed.get(rel_trial(pid))
        if want_sha and sha256_file(npz) != want_sha:
            die(f"{npz}: sha256 != pinned/observed")
        steps, st = select_footsteps(meta, pid, pin["frames"], ROWS, COLS)
        crops = verify_trial(npz, pin, steps, ROWS, COLS)
        src_sha = sha256_file(npz)
        for s in steps:
            rel = os.path.relpath(sdir / sample_name(s), data_root)
            expected.add(rel)
            r = by_path.get(rel)
            if r is None:
                die(f"missing sample {rel}")
            want = crops[sample_name(s)]
            got = (data_root / rel).read_bytes()
            if got != want:
                die(f"{rel}: bytes differ from independent re-derivation")
            shape = step_shape(s)
            vc = shape[0] * shape[1] * shape[2]
            a = u16_values(got)
            zc = a.count(0)
            mn, mx = min(a), max(a)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * vc,
                "value_count": vc, "shape": shape, "participant_id": pid, "footstep_id": s["footstep_id"],
                "side": s["side"], "start_frame": s["a"], "end_frame": s["b"], "min": mn, "max": mx,
                "zero_fraction": round(zc / vc, 6), "sha256": hashlib.sha256(got).hexdigest(),
                "source_sha256": src_sha,
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    die(f"{rel}: index field {k}={r.get(k)!r} != {v!r}")
            if mn == mx:
                die(f"{rel}: constant sample")
            if len(set(a)) < 20:
                die(f"{rel}: fewer than 20 distinct values")
            if zc / vc > 0.98:
                die(f"{rel}: zero fraction {zc / vc:.3f} > 0.98")
            if mx >= SENTINEL_FLOOR:
                die(f"{rel}: sentinel-like value {mx}")
            if vc < 1000:
                die(f"{rel}: {vc} values < 1000")
            total_vals += vc
            zeros += zc
            gmax = max(gmax, mx)
        print(f"verify pid={pid} footsteps={len(steps)} byte-identical")
    if expected != set(by_path):
        die("index has rows not re-derived from metadata")
    sizes = sorted(r["value_count"] for r in rows)
    med = statistics.median(sizes)
    if total_vals < 10000 or med < 1000:
        die("floors not met")
    ser = load_manifest_series(Path(args.manifest))
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != 2 * total_vals:
        die(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(rows)}/{2 * total_vals}")
    stats = json.loads(Path(args.stats).read_text())
    agg = hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest()
    if stats["aggregate_sha256"] != agg or stats["sample_count"] != len(rows) or stats["total_values"] != total_vals:
        die("stats file disagrees with index")
    zf = zeros / total_vals
    if zf > 0.9:
        die(f"global zero fraction {zf:.3f} > 0.90")
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={2 * total_vals} median={med} "
          f"zero_fraction={zf:.4f} max={gmax}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("resources")
    sub.add_parser("selftest")
    for name in ("check-trial", "check-metadata"):
        p = sub.add_parser(name)
        p.add_argument("--rel", required=True)
        p.add_argument("--path", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for a in ("--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
            p.add_argument(a, required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"resources": cmd_resources, "selftest": lambda a: selftest(), "check-trial": cmd_check_trial,
         "check-metadata": cmd_check_metadata, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
