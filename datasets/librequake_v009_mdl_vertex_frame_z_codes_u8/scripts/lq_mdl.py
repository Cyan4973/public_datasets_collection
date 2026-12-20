#!/usr/bin/env python3
"""Quake alias model (MDL, ident IDPO, version 6) vertex-frame code extractor.

Pure standard library. Subcommands:
  selftest                 parse synthetic MDLs with skin groups and frame groups
  check-downloads          validate pinned downloads (size, git blob SHA-1, IDPO v6, exact parse)
  build                    emit one uint8 sample per kept model per axis series
  stats                    scratch statistics for the per-axis streams (no output files)

MDL v6 layout (id Software modelgen.h / QuakeSpasm r_alias / Mod_LoadAliasModel):
  header 84 B : ident[4] version i32 scale 3f translate 3f boundingradius f
                eyeposition 3f numskins skinwidth skinheight numverts numtris
                numframes synctype flags i32 size f
  skins       : per skin i32 group; group 0 -> w*h bytes; else i32 n,
                n f32 intervals, n*w*h bytes
  stverts     : numverts * 12 B (onseam, s, t)
  triangles   : numtris * 16 B (facesfront, vertindex[3])
  trailer     : optional extension block starting with b"QMEX" (ignored)
  frames      : per frame i32 type; type 0 -> simple frame; else i32 n,
                trivertx bboxmin, trivertx bboxmax, n f32 intervals, n simple frames
  simple frame: trivertx bboxmin (4 B), trivertx bboxmax (4 B), name[16],
                numverts * trivertx (v[3] u8, lightnormalindex u8)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "librequake_v009_mdl_vertex_frame_z_codes_u8"
HEADER = struct.Struct("<4si3f3ff3f8if")
assert HEADER.size == 84
QMEX_MAGIC = b"QMEX"
AXES = {"x": 0, "y": 1, "z": 2}
# Primary series emitted by build (axis name -> series id), one de-interleaved
# trivertx byte lane each. Any axis the Strict v2 gate flags as a sibling clone
# of another is removed here and in manifest.toml.
SERIES = {
    "x": "mdl_vertex_frame_x_code_u8",
    "y": "mdl_vertex_frame_y_code_u8",
    "z": "mdl_vertex_frame_z_code_u8",
}


class MdlError(ValueError):
    pass


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def parse_mdl(data: bytes) -> dict:
    """Return header fields and the byte offsets of every simple frame's vertex array."""
    if len(data) < HEADER.size:
        raise MdlError("shorter than the 84-byte header")
    f = HEADER.unpack_from(data, 0)
    ident, version = f[0], f[1]
    if ident != b"IDPO" or version != 6:
        raise MdlError(f"not IDPO v6 (ident={ident!r} version={version})")
    scale, translate = f[2:5], f[5:8]
    numskins, sw, sh, numverts, numtris, numframes, synctype, flags = f[12:20]
    if numskins < 1 or sw <= 0 or sh <= 0 or numverts <= 0 or numtris <= 0 or numframes <= 0:
        raise MdlError(f"bad counts skins={numskins} {sw}x{sh} verts={numverts} tris={numtris} frames={numframes}")
    n = len(data)
    p = HEADER.size

    def need(k: int) -> None:
        if k < 0 or p + k > n:
            raise MdlError(f"truncated at offset {p} (need {k} bytes, file {n})")

    skin_groups = 0
    for _ in range(numskins):
        need(4)
        (group,) = struct.unpack_from("<i", data, p)
        p += 4
        if group == 0:
            need(sw * sh)
            p += sw * sh
        else:
            skin_groups += 1
            need(4)
            (cnt,) = struct.unpack_from("<i", data, p)
            p += 4
            if cnt <= 0:
                raise MdlError(f"skin group count {cnt}")
            need(4 * cnt + cnt * sw * sh)
            p += 4 * cnt + cnt * sw * sh
    need(12 * numverts)
    p += 12 * numverts
    need(16 * numtris)
    p += 16 * numtris
    vsize = 4 * numverts
    frame_offsets: list[int] = []
    frame_groups = 0
    for _ in range(numframes):
        need(4)
        (ftype,) = struct.unpack_from("<i", data, p)
        p += 4
        if ftype == 0:
            need(24 + vsize)
            frame_offsets.append(p + 24)
            p += 24 + vsize
        else:
            frame_groups += 1
            need(12)
            (cnt,) = struct.unpack_from("<i", data, p)
            p += 12  # count + group bboxmin + group bboxmax
            if cnt <= 0:
                raise MdlError(f"frame group count {cnt}")
            need(4 * cnt)
            p += 4 * cnt  # intervals
            for _ in range(cnt):
                need(24 + vsize)
                frame_offsets.append(p + 24)
                p += 24 + vsize
    qmex_bytes = 0
    if p != n:
        # Blender/FTE exporters may append a "QMEX" extension block (skin and
        # frame names, extension metadata) after the standard v6 body. Vanilla
        # engines ignore it; it is accepted only with that exact magic.
        if data[p:p + 4] != QMEX_MAGIC:
            raise MdlError(f"parse ended at {p}, file length {n}, no QMEX trailer")
        qmex_bytes = n - p
    return {
        "scale": list(scale),
        "translate": list(translate),
        "numskins": numskins,
        "skinwidth": sw,
        "skinheight": sh,
        "numverts": numverts,
        "numtris": numtris,
        "numframes": numframes,
        "skin_groups": skin_groups,
        "frame_groups": frame_groups,
        "simple_frames": len(frame_offsets),
        "body_bytes": p,
        "qmex_trailer_bytes": qmex_bytes,
        "frame_offsets": frame_offsets,
    }


def axis_stream(data: bytes, info: dict, axis: int) -> bytes:
    """Byte `axis` of every trivertx, frame-major (file order), vertex index minor."""
    vsize = 4 * info["numverts"]
    return b"".join(data[o + axis:o + vsize:4] for o in info["frame_offsets"])


# ---------------------------------------------------------------- selftest

def synth_mdl(numverts: int, numtris: int, sw: int, sh: int, skins: list, frames: list) -> tuple[bytes, list]:
    """skins: list of int (0 simple, k>0 group of k); frames: list of int (0 simple, k>0 group of k).
    Returns (file bytes, expected list of per-simple-frame vertex arrays)."""
    import random
    rng = random.Random(1234 + numverts)
    numframes = len(frames)
    out = bytearray(HEADER.pack(b"IDPO", 6, 0.5, 0.25, 0.125, -1.0, -2.0, -3.0, 10.0, 0.0, 0.0, 22.0,
                                len(skins), sw, sh, numverts, numtris, numframes, 0, 0, 1.0))
    for s in skins:
        if s == 0:
            out += struct.pack("<i", 0) + bytes(rng.randrange(256) for _ in range(sw * sh))
        else:
            out += struct.pack("<ii", 1, s) + struct.pack(f"<{s}f", *[0.1 * (i + 1) for i in range(s)])
            out += bytes(rng.randrange(256) for _ in range(s * sw * sh))
    for i in range(numverts):
        out += struct.pack("<iii", i % 2, rng.randrange(sw), rng.randrange(sh))
    for i in range(numtris):
        out += struct.pack("<iiii", 1, i % numverts, (i + 1) % numverts, (i + 2) % numverts)
    expected = []

    def simple() -> bytes:
        verts = bytes(rng.randrange(256) for _ in range(4 * numverts))
        expected.append(verts)
        return bytes([1, 2, 3, 0]) + bytes([250, 251, 252, 0]) + b"frame".ljust(16, b"\0") + verts

    for fr in frames:
        if fr == 0:
            out += struct.pack("<i", 0) + simple()
        else:
            out += struct.pack("<ii", 1, fr) + bytes([0, 0, 0, 0, 255, 255, 255, 0])
            out += struct.pack(f"<{fr}f", *[0.1 * (i + 1) for i in range(fr)])
            for _ in range(fr):
                out += simple()
    return bytes(out), expected


def selftest() -> None:
    cases = [
        (7, 5, 8, 4, [0], [0]),
        (13, 9, 6, 6, [0, 3, 0], [0, 2, 0, 4]),
        (5, 3, 4, 2, [2], [3]),
        (31, 40, 16, 8, [0, 0, 1], [0, 0, 0, 5, 0, 1]),
    ]
    for nv, nt, sw, sh, skins, frames in cases:
        data, expected = synth_mdl(nv, nt, sw, sh, skins, frames)
        info = parse_mdl(data)
        assert info["simple_frames"] == len(expected), (info["simple_frames"], len(expected))
        assert info["frame_groups"] == sum(1 for f in frames if f), info
        assert info["skin_groups"] == sum(1 for s in skins if s), info
        for name, ax in AXES.items():
            want = b"".join(v[ax::4] for v in expected)
            got = axis_stream(data, info, ax)
            assert got == want, (name, nv, frames)
        # a QMEX trailer is tolerated and recorded, anything else is fatal
        q = parse_mdl(data + QMEX_MAGIC + b"\4\0\0\0junk")
        assert q["qmex_trailer_bytes"] == 12 and q["body_bytes"] == len(data)
        assert axis_stream(data + QMEX_MAGIC + b"\4\0\0\0junk", q, 2) == b"".join(v[2::4] for v in expected)
        for bad in (data[:-1], data + b"\0", data + b"QMEY\4\0\0\0"):
            try:
                parse_mdl(bad)
            except MdlError:
                pass
            else:
                raise AssertionError("malformed MDL accepted")
        # misreading a skin group as simple must fail the exact-length check
        if any(skins):
            try:
                parse_mdl(data.replace(struct.pack("<ii", 1, max(skins)), struct.pack("<ii", 0, max(skins)), 1))
            except MdlError:
                pass
    print(f"selftest ok cases={len(cases)} (skin groups, frame groups, QMEX trailer, truncation, foreign trailing bytes)")


# ---------------------------------------------------------------- pins / downloads

def load_pins(path: Path) -> list[dict]:
    pins = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha1 = line.split("\t")
        pins.append({"name": name, "size": int(size), "git_blob_sha1": sha1})
    return pins


def check_downloads(pins_path: Path, mdl_dir: Path) -> None:
    pins = load_pins(pins_path)
    total = 0
    for pin in pins:
        path = mdl_dir / pin["name"]
        data = path.read_bytes()
        if len(data) != pin["size"]:
            raise SystemExit(f"FATAL: {pin['name']} size {len(data)} != pinned {pin['size']}")
        if git_blob_sha1(data) != pin["git_blob_sha1"]:
            raise SystemExit(f"FATAL: {pin['name']} git blob SHA-1 mismatch")
        try:
            parse_mdl(data)
        except MdlError as exc:
            raise SystemExit(f"FATAL: {pin['name']}: {exc}")
        total += len(data)
    extra = sorted(set(p.name for p in mdl_dir.glob("*.mdl")) - {p["name"] for p in pins})
    if extra:
        raise SystemExit(f"FATAL: unexpected files in {mdl_dir}: {extra}")
    print(f"downloads_ok models={len(pins)} bytes={total}")


# ---------------------------------------------------------------- build

def collect(pins_path: Path, mdl_dir: Path, axes: list[str]) -> tuple[list[dict], list[dict]]:
    """Return (kept records, inventory). Deterministic: pins sorted by name.

    Selection rule (axis independent): keep a model iff its stored simple frames
    hold at least two distinct trivertx arrays (genuine vertex animation) and its
    complete frame data is not byte-identical to an earlier kept model. Kept
    models are emitted with every stored frame, in file order.
    """
    pins = sorted(load_pins(pins_path), key=lambda p: p["name"])
    seen: dict[str, str] = {}
    kept, inventory = [], []
    for pin in pins:
        data = (mdl_dir / pin["name"]).read_bytes()
        if len(data) != pin["size"] or git_blob_sha1(data) != pin["git_blob_sha1"]:
            raise SystemExit(f"FATAL: {pin['name']} size or git blob SHA-1 mismatch")
        info = parse_mdl(data)
        vsize = 4 * info["numverts"]
        frames = [data[o:o + vsize] for o in info["frame_offsets"]]
        distinct = len(set(frames))
        key = hashlib.sha256(b"".join(frames)).hexdigest()
        inv = {k: v for k, v in info.items() if k != "frame_offsets"}
        inv.update(name=pin["name"], file_bytes=len(data), git_blob_sha1=pin["git_blob_sha1"],
                   distinct_frames=distinct, values_per_axis=info["numverts"] * info["simple_frames"])
        if info["simple_frames"] == 1:
            inv["status"] = "excluded_static_single_frame"
        elif distinct < 2:
            inv["status"] = "excluded_replicated_single_pose"
        elif key in seen:
            inv["status"] = f"excluded_duplicate_of:{seen[key]}"
        else:
            streams = {a: axis_stream(data, info, AXES[a]) for a in axes}
            const = [a for a in axes if len(set(streams[a])) < 2]
            if const:
                raise SystemExit(f"FATAL: {pin['name']} animated model has constant axis {const}")
            seen[key] = pin["name"]
            inv["status"] = "kept"
            kept.append({"pin": pin, "info": info, "streams": streams})
        inventory.append(inv)
    return kept, inventory


def build(args) -> None:
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    axes = list(SERIES)
    kept, inventory = collect(Path(args.pins), Path(args.mdl_dir), axes)
    rows = []
    for axis in axes:
        sid = SERIES[axis]
        out_dir = samples_dir / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("*.u8"):
            old.unlink()
        for rec in kept:
            stream = rec["streams"][axis]
            stem = rec["pin"]["name"][:-4]
            path = out_dir / f"{stem}.u8"
            path.write_bytes(stream)
            info = rec["info"]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(path.resolve().relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(stream),
                "value_count": len(stream),
                "source_member": f"lq1/progs/{rec['pin']['name']}",
                "git_blob_sha1": rec["pin"]["git_blob_sha1"],
                "numverts": info["numverts"],
                "numframes_header": info["numframes"],
                "simple_frames": info["simple_frames"],
                "frame_groups": info["frame_groups"],
                "axis": axis,
                "scale": info["scale"][AXES[axis]],
                "translate": info["translate"][AXES[axis]],
                "min": min(stream),
                "max": max(stream),
                "distinct_values": len(set(stream)),
                "sha256": hashlib.sha256(stream).hexdigest(),
            })
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = Path(args.stats)
    stats.parent.mkdir(parents=True, exist_ok=True)
    stats.write_text(json.dumps({"models": inventory}, indent=1) + "\n")
    for axis in axes:
        counts = [r["value_count"] for r in rows if r["axis"] == axis]
        print(f"series={SERIES[axis]} samples={len(counts)} values={sum(counts)} "
              f"median={statistics.median(counts)} min={min(counts)} max={max(counts)}")
    excl = [i for i in inventory if i["status"] != "kept"]
    for i in excl:
        print(f"excluded {i['name']}: {i['status']}")


# ---------------------------------------------------------------- scratch stats

def h0(b: bytes) -> float:
    import math
    from collections import Counter
    c = Counter(b)
    n = len(b)
    return -sum(v / n * math.log2(v / n) for v in c.values())


def stats_cmd(args) -> None:
    for path in sorted(Path(args.mdl_dir).glob("*.mdl")):
        data = path.read_bytes()
        info = parse_mdl(data)
        parts = []
        for name, ax in AXES.items():
            s = axis_stream(data, info, ax)
            parts.append(f"{name}:H0={h0(s):.2f} z={len(zlib.compress(s, 9)) / len(s):.3f} "
                         f"rng={min(s)}-{max(s)}")
        print(path.name, info["numverts"], info["simple_frames"], info["frame_groups"], info["skin_groups"], *parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-downloads")
    c.add_argument("--pins", required=True)
    c.add_argument("--mdl-dir", required=True)
    b = sub.add_parser("build")
    for k in ("--pins", "--mdl-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(k, required=True)
    s = sub.add_parser("stats")
    s.add_argument("--mdl-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        check_downloads(Path(args.pins), Path(args.mdl_dir))
    elif args.cmd == "build":
        build(args)
    else:
        stats_cmd(args)


if __name__ == "__main__":
    main()
