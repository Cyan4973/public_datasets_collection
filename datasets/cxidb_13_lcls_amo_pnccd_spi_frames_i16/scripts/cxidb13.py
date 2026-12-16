#!/usr/bin/env python3
"""CXIDB ID 13 (amo15010) back-pnCCD single-shot frames -> raw int16 samples.

Subcommands
  check-license HTML           CC0 sentence + JSON-LD licence + every pinned tar link
  pins                         print tar, url, tar_size, prefix_bytes, prefix_sha256
  check-range-headers HDR S E T  exact '206' + 'Content-Range: bytes S-E/T'
  check-prefix TAR PATH        validate one downloaded prefix (exit 10 = incomplete)
  build --download-dir D --data-root R
  selftest                     synthetic HDF5/tar tests of the decoder
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cxi_h5 import H5Error, H5File  # noqa: E402

DATASET_ID = "cxidb_13_lcls_amo_pnccd_spi_frames_i16"
SERIES_ID = "back_pnccd_frame_i16"
SOURCES = Path(__file__).resolve().parent / "sources.tsv"
HALF_DIMS = (512, 1024)
CHUNK = (64, 128)
HALVES = ((3, "back pnCCD top half"), (4, "back pnCCD bottom half"))
FRONT = ((1, "font pnCCD top half"), (2, "front pnCCD bottom half"))  # 'font' is the source's typo
VALUES = 2 * HALF_DIMS[0] * HALF_DIMS[1]
LICENSE_SENTENCE = "Licensed under the CC0 Public Domain Dedication Waiver."
LICENSE_JSONLD = re.compile(r'"license"\s*:\s*"http://creativecommons\.org/about/cc0"')
EXPECTED_SERIES_COUNT = 69


class Incomplete(Exception):
    pass


# ---------------------------------------------------------------------------
def load_pins() -> list[dict]:
    rows = []
    with open(SOURCES, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            r["tar_size"] = int(r["tar_size"])
            r["prefix_bytes"] = int(r["prefix_bytes"])
            r["members"] = int(r["members"])
            mem = []
            for item in r["member_list"].split(";"):
                name, off, size = item.rsplit(":", 2)
                mem.append((name, int(off), int(size)))
            if len(mem) != r["members"]:
                raise SystemExit(f"sources.tsv: member count mismatch for {r['tar']}")
            if r["half_rows"].split(",") != [str(HALF_DIMS[0])] * len(mem):
                raise SystemExit(f"sources.tsv: {r['tar']} half_rows {r['half_rows']} not all {HALF_DIMS[0]}")
            r["member_list"] = mem
            rows.append(r)
    return rows


def tar_header(h: bytes) -> tuple[str, int, bytes]:
    chk = int(h[148:156].split(b"\0")[0].strip() or b"0", 8)
    calc = sum(h[:148]) + 8 * 32 + sum(h[156:])
    if chk != calc:
        raise ValueError("tar header checksum mismatch")
    if h[257:263] not in (b"ustar ", b"ustar\0"):
        raise ValueError("not a ustar/GNU tar header")
    name = h[:100].split(b"\0")[0].decode()
    size = int(h[124:136].split(b"\0")[0].strip() or b"0", 8)
    return name, size, h[156:157]


def walk_members(buf: bytes, pin: dict) -> list[tuple[str, bytes]]:
    """Walk the tar headers of a prefix; return the pinned members' bytes."""
    run_dir = pin["tar"][:-4]
    out = []
    off = 0
    for name, poff, psize in pin["member_list"]:
        if off != poff:
            raise ValueError(f"{pin['tar']}: member offset {off} != pinned {poff}")
        if off + 512 > len(buf):
            raise Incomplete(f"header at {off} beyond prefix")
        tname, size, typ = tar_header(buf[off:off + 512])
        if typ not in (b"0", b"\0"):
            raise ValueError(f"{pin['tar']}: member at {off} is not a regular file")
        if tname != f"{run_dir}/{name}" or size != psize:
            raise ValueError(f"{pin['tar']}: member {tname}/{size} != pinned {name}/{psize}")
        if off + 512 + size > len(buf):
            raise Incomplete(f"member {name} truncated")
        out.append((name, buf[off + 512:off + 512 + size]))
        off += 512 + size + (-size) % 512
    return out


def decode_member(data: bytes) -> dict:
    """Decode one per-shot CXI file into the back-pnCCD frame + metadata."""
    f = H5File(data)
    base = "entry_1/instrument_1"
    for k, want in HALVES + FRONT:
        got = f.read_string(f"{base}/detector_{k}/description")
        if got != want:
            raise H5Error(f"detector_{k} description {got!r} != {want!r}")
    halves = []
    sums_ok = []
    zs = []
    for k, _desc in HALVES:
        raw = f.read_int16_2d(f"{base}/detector_{k}/data", HALF_DIMS, CHUNK)
        a = array.array("h")
        a.frombytes(raw)
        stored_sum = f.read_int64_scalar(f"{base}/detector_{k}/data_sum")
        # Cheetah's data_sum agrees with the stored pixels modulo 2**16 (its
        # accumulator wraps on strong frames); exact agreement is not required.
        if (sum(a) - stored_sum) % 65536 != 0:
            raise H5Error(f"detector_{k}: pixel sum {sum(a)} not congruent to data_sum {stored_sum} mod 2^16")
        sums_ok.append(sum(a) == stored_sum)
        _info, cp = f.read_contiguous(f"{base}/detector_{k}/corner_position")
        zs.append(struct.unpack("<3d", cp[:24])[2])
        halves.append(raw)
    meta = {
        "sample_name": f.read_string("entry_1/sample_1/name"),
        "start_time": f.read_string("entry_1/start_time"),
        "data_sum_exact": sums_ok,
        "corner_z_m": zs,
    }
    try:
        meta["dark_note"] = f.read_string(f"{base}/detector_3/note_1/data")
    except H5Error:
        meta["dark_note"] = ""
    if "T4" not in meta["sample_name"]:
        raise H5Error(f"sample name {meta['sample_name']!r} is not T4 phage")
    return {"frame": halves[0] + halves[1], "meta": meta}


def frame_stats(frame: bytes) -> dict:
    a = array.array("h")
    a.frombytes(frame)
    if len(a) != VALUES:
        raise ValueError(f"frame has {len(a)} values, expected {VALUES}")
    c = collections.Counter(a)
    n = len(a)
    mode_v, mode_n = c.most_common(1)[0]
    ent = -sum(v / n * math.log2(v / n) for v in c.values())
    big = sum(v for k, v in c.items() if abs(k) > 20)
    cols = HALF_DIMS[1]
    const_rows = 0
    for r in range(2 * HALF_DIMS[0]):
        row = a[r * cols:(r + 1) * cols]
        if min(row) == max(row):
            const_rows += 1
    return {
        "min": min(a), "max": max(a), "mean": round(sum(a) / n, 4),
        "distinct": len(c), "mode_value": mode_v, "mode_fraction": round(mode_n / n, 6),
        "entropy_bits": round(ent, 4), "frac_abs_gt20": round(big / n, 6),
        "constant_rows": const_rows,
    }


def check_quality(st: dict, label: str) -> None:
    problems = []
    if st["min"] == st["max"]:
        problems.append("constant frame")
    if st["distinct"] < 32:
        problems.append(f"only {st['distinct']} distinct values")
    if st["mode_fraction"] > 0.5:
        problems.append(f"mode fraction {st['mode_fraction']}")
    if st["constant_rows"] > 64:
        problems.append(f"{st['constant_rows']} constant rows")
    if st["max"] < 50:
        problems.append(f"max {st['max']} < 50 (no photon signal at all)")
    if problems:
        raise ValueError(f"{label}: degenerate frame: {'; '.join(problems)}")


def sample_name(tar: str, member: str) -> str:
    m = re.match(r"LCLS_2010_(\w{3}\d{2})_r(\d{4})_(\d{6})_(\d+)_pnCCD\.cxi$", member)
    if not m or f"r{m.group(2)}" not in tar:
        raise ValueError(f"unexpected member name {member} in {tar}")
    return f"amo15010_r{m.group(2)}_{m.group(1)}_{m.group(3)}_{m.group(4)}.bin"


# ---------------------------------------------------------------------------
def cmd_check_license(html_path: str) -> None:
    html = Path(html_path).read_text(encoding="utf-8", errors="replace")
    if LICENSE_SENTENCE not in html:
        raise SystemExit("ERROR: CC0 sentence missing from id-13 page")
    if not LICENSE_JSONLD.search(html):
        raise SystemExit("ERROR: JSON-LD cc0 licence missing from id-13 page")
    if "T4 bacteriophage" not in html or "Single Particle X-ray Diffraction Imaging" not in html:
        raise SystemExit("ERROR: id-13 page no longer describes the T4 SPI deposition")
    for p in load_pins():
        if f'href="data/13/{p["tar"]}"' not in html:
            raise SystemExit(f"ERROR: pinned tar {p['tar']} not linked from id-13 page")
    print("license ok: CC0 (id-13 page sentence + JSON-LD); all pinned tars linked")


def cmd_pins() -> None:
    pins = load_pins()
    if sum(p["members"] for p in pins) != EXPECTED_SERIES_COUNT:
        raise SystemExit("ERROR: pin table member total changed")
    for p in pins:
        print("\t".join([p["tar"], p["url"], str(p["tar_size"]), str(p["prefix_bytes"]), p["prefix_sha256"]]))


def cmd_check_range_headers(hdr: str, start: str, end: str, total: str) -> None:
    text = Path(hdr).read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    last = blocks[-1] if blocks else ""
    status = re.match(r"HTTP/[\d.]+\s+(\d+)", last)
    if not status or status.group(1) != "206":
        raise SystemExit(f"not a 206 response: {last.splitlines()[:1]}")
    cr = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not cr or cr.groups() != (start, end, total):
        raise SystemExit(f"Content-Range {cr.groups() if cr else None} != {(start, end, total)}")


def cmd_check_prefix(tar: str, path: str) -> int:
    pins = {p["tar"]: p for p in load_pins()}
    pin = pins[tar]
    buf = Path(path).read_bytes()
    if len(buf) < pin["prefix_bytes"]:
        print(f"incomplete: {len(buf)}/{pin['prefix_bytes']} bytes")
        return 10
    if len(buf) != pin["prefix_bytes"]:
        print(f"ERROR: {tar} prefix has {len(buf)} bytes, pinned {pin['prefix_bytes']}")
        return 1
    sha = hashlib.sha256(buf).hexdigest()
    if pin["prefix_sha256"] != "-" and sha != pin["prefix_sha256"]:
        print(f"ERROR: {tar} prefix sha256 {sha} != pinned {pin['prefix_sha256']}")
        return 1
    try:
        members = walk_members(buf, pin)
        for name, data in members:
            d = decode_member(data)
            st = frame_stats(d["frame"])
            check_quality(st, f"{tar}:{name}")
    except Incomplete as e:
        print(f"incomplete: {e}")
        return 10
    except (ValueError, H5Error) as e:
        print(f"ERROR: {tar}: {e}")
        return 1
    print(f"prefix ok {tar} {len(buf)} bytes sha256={sha} members={len(members)}")
    return 0


def cmd_build(download_dir: Path, data_root: Path) -> None:
    pins = load_pins()
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows, realized, seen = [], [], {}
    for pin in pins:
        path = download_dir / f"{pin['tar']}.prefix"
        buf = path.read_bytes()
        if len(buf) != pin["prefix_bytes"]:
            raise SystemExit(f"ERROR: {path} has {len(buf)} bytes, pinned {pin['prefix_bytes']}")
        sha = hashlib.sha256(buf).hexdigest()
        if pin["prefix_sha256"] != "-" and sha != pin["prefix_sha256"]:
            raise SystemExit(f"ERROR: {path} sha256 mismatch")
        realized.append((pin["tar"], len(buf), sha))
        for name, data in walk_members(buf, pin):
            d = decode_member(data)
            frame = d["frame"]
            st = frame_stats(frame)
            check_quality(st, f"{pin['tar']}:{name}")
            fsha = hashlib.sha256(frame).hexdigest()
            if fsha in seen:
                raise SystemExit(f"ERROR: duplicate frame {name} == {seen[fsha]}")
            seen[fsha] = name
            fname = sample_name(pin["tar"], name)
            (out_dir / fname).write_bytes(frame)
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(frame), "value_count": VALUES,
                "sample_shape": [2 * HALF_DIMS[0], HALF_DIMS[1]],
                "source_tar": pin["tar"], "source_member": name,
                "source_field": "/entry_1/instrument_1/detector_3/data + /entry_1/instrument_1/detector_4/data",
                "start_time": d["meta"]["start_time"], "sample_name": d["meta"]["sample_name"],
                "dark_note": d["meta"]["dark_note"], "corner_z_m": d["meta"]["corner_z_m"],
                "data_sum_exact": d["meta"]["data_sum_exact"], "frame_sha256": fsha,
            }
            row.update(st)
            rows.append(row)
            print(f"ok {fname} min={st['min']} max={st['max']} H={st['entropy_bits']} "
                  f"|v|>20={st['frac_abs_gt20']} mode={st['mode_value']}")
    if len(rows) != EXPECTED_SERIES_COUNT:
        raise SystemExit(f"ERROR: {len(rows)} frames built, expected {EXPECTED_SERIES_COUNT}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filt_dir / "realized_pins.tsv", "w", encoding="utf-8") as fh:
        fh.write("tar\tprefix_bytes\tprefix_sha256\n")
        for t, n, s in realized:
            fh.write(f"{t}\t{n}\t{s}\n")
    fr = sorted(r["frac_abs_gt20"] for r in rows)
    stats = {
        "samples": len(rows), "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "values": sum(r["value_count"] for r in rows),
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "frac_abs_gt20_min": fr[0], "frac_abs_gt20_median": fr[len(fr) // 2], "frac_abs_gt20_max": fr[-1],
        "entropy_bits_median": sorted(r["entropy_bits"] for r in rows)[len(rows) // 2],
        "data_sum_exact_halves": sum(sum(r["data_sum_exact"]) for r in rows),
        "corner_z_values": sorted({round(z, 6) for r in rows for z in r["corner_z_m"]}),
        "dark_notes": sorted({r["dark_note"] for r in rows}),
        "sample_names": sorted({r["sample_name"] for r in rows}),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps(stats, indent=1))


# ---------------------------------------------------------------------------
def _synthetic_tar(members: list[tuple[str, bytes]]) -> bytes:
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w", format=tarfile.GNU_FORMAT) as tf:
        for name, data in members:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return bio.getvalue()


def cmd_selftest() -> None:
    import random
    from synth_h5 import make_cxi

    rng = random.Random(1234)
    # 1. odd dims exercise edge-chunk cropping and two-level, out-of-order B-trees
    for rows, cols in ((130, 300), (511, 256), (64, 128), (1, 5)):
        vals = [rng.randint(-700, 900) for _ in range(rows * cols)]
        blob = make_cxi(rows, cols, {3: vals}, {3: "x"})
        got = H5File(blob).read_int16_2d("entry_1/instrument_1/detector_3/data", (rows, cols), (64, 128))
        want = array.array("h", vals).tobytes()
        assert got == want, f"edge-chunk decode mismatch {rows}x{cols}"
    # 2. full-size frame through decode_member + tar walk
    rows, cols = HALF_DIMS
    top = [rng.choice((0, 0, 0, 1, -1, 2, -2, 3)) for _ in range(rows * cols)]
    bot = [rng.choice((0, 0, 1, -1, -3, 5)) for _ in range(rows * cols)]
    top[777] = 4321
    bot[12345] = -200
    desc = dict((k, v) for k, v in HALVES + FRONT)
    halves = {3: top, 4: bot, 1: [0] * (rows * cols), 2: [0] * (rows * cols)}
    sums = {3: sum(top) + 2 * 65536}  # wrapped data_sum, as Cheetah writes on strong frames
    blob = make_cxi(rows, cols, halves, desc, sums=sums)
    d = decode_member(blob)
    assert d["frame"] == array.array("h", top + bot).tobytes(), "frame assembly mismatch"
    assert d["meta"]["data_sum_exact"] == [False, True]
    # 3. rejections
    bad_cases = {
        "shuffle": make_cxi(rows, cols, halves, desc, shuffle=True),
        "dims": make_cxi(rows - 1, cols, {3: top[:-cols], 4: bot[:-cols], 1: [0] * ((rows - 1) * cols),
                                         2: [0] * ((rows - 1) * cols)}, desc),
        "description": make_cxi(rows, cols, halves, {**desc, 3: "front pnCCD top half"}),
        "data_sum": make_cxi(rows, cols, halves, desc, sums={4: sum(bot) + 1}),
        "sample": make_cxi(rows, cols, halves, desc, sample="buffer"),
    }
    for label, blob_bad in bad_cases.items():
        try:
            decode_member(blob_bad)
        except H5Error:
            continue
        raise AssertionError(f"selftest: {label} case not rejected")
    # 4. tar walk with truncated tail member
    tar = _synthetic_tar([("cxidb-13-amo15010-r0001/LCLS_2010_Jun18_r0001_000000_1_pnCCD.cxi", blob),
                          ("cxidb-13-amo15010-r0001/LCLS_2010_Jun18_r0001_000001_2_pnCCD.cxi", b"x" * 1000)])
    off2 = 512 + len(blob) + (-len(blob)) % 512
    pin = {"tar": "cxidb-13-amo15010-r0001.tar", "member_list": [
        ("LCLS_2010_Jun18_r0001_000000_1_pnCCD.cxi", 0, len(blob)),
        ("LCLS_2010_Jun18_r0001_000001_2_pnCCD.cxi", off2, 1000)]}
    assert len(walk_members(tar, pin)) == 2
    try:
        walk_members(tar[:off2 + 512 + 999], pin)
        raise AssertionError("truncated member not detected")
    except Incomplete:
        pass
    st = frame_stats(d["frame"])
    try:  # 10 distinct values: must be flagged as degenerate
        check_quality(st, "synthetic")
        raise AssertionError("low-diversity frame not rejected")
    except ValueError:
        pass
    print("selftest ok: edge chunks, 2-level B-tree, assembly, data_sum wrap, 5 rejections, "
          "tar truncation, degenerate-frame rejection")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-license")
    s.add_argument("html")
    sub.add_parser("pins")
    s = sub.add_parser("check-range-headers")
    for a in ("hdr", "start", "end", "total"):
        s.add_argument(a)
    s = sub.add_parser("check-prefix")
    s.add_argument("tar")
    s.add_argument("path")
    s = sub.add_parser("build")
    s.add_argument("--download-dir", type=Path, required=True)
    s.add_argument("--data-root", type=Path, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "check-license":
        cmd_check_license(a.html)
    elif a.cmd == "pins":
        cmd_pins()
    elif a.cmd == "check-range-headers":
        cmd_check_range_headers(a.hdr, a.start, a.end, a.total)
    elif a.cmd == "check-prefix":
        sys.exit(cmd_check_prefix(a.tar, a.path))
    elif a.cmd == "build":
        cmd_build(a.download_dir, a.data_root)
    elif a.cmd == "selftest":
        cmd_selftest()


if __name__ == "__main__":
    main()
