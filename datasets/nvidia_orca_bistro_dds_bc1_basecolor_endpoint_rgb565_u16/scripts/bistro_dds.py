#!/usr/bin/env python3
"""Bistro v5.2 BC1 BaseColor endpoint extraction (pure standard library).

Subcommands (all local, no network):
  plan       parse the fetched ZIP tail (EOCD + central directory), validate
             the pinned archive layout and write the member fetch plan
  member     validate one fetched ZIP member byte range (local header, DEFLATE
             stream, CRC32, DDS/BC1 header) and optionally inflate it
  build      decode every planned member into a color0-plane and a
             color1-plane little-endian uint16 sample per kept texture and
             write the sample index
  selftest   check the DDS/BC1 parser and member validator on synthetic input
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

ARCHIVE_BYTES = 894_377_473
ARCHIVE_ENTRIES = 644
CD_OFFSET = 894_289_730
CD_SIZE = 87_721
PREFIX = "Bistro_v5_2/Textures/"
SUFFIX = "_BaseColor.dds"
BC1_FILE_BYTES = 2_796_344
EXPECTED_CANDIDATES = 142
EXPECTED_UNIQUE = 108
TEX_SIZE = 2048
MIP_COUNT = 12
HEADER_BYTES = 128
TOP_BLOCKS = (TEX_SIZE // 4) * (TEX_SIZE // 4)
TOP_MIP_BYTES = TOP_BLOCKS * 8
VALUES_PER_SAMPLE = TOP_BLOCKS
# Near-constant albedo policy (applied identically by build and verify).
MIN_DISTINCT = 16
MAX_TOP_FILL = 0.80
MAX_TOP_PAIR_FILL = 0.80
# Near-duplicate policy: drop a texture when >= 50% of its blocks carry the same
# (color0, color1) pair as the same-position block of an earlier kept texture
# (member-name order). Screen: only textures sharing >= 32 identical
# same-position 512-block rows are fully compared.
NEAR_DUP_FRACTION = 0.50
NEAR_DUP_ROW_SCREEN = 32

DATASET_ID = "nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16"
SERIES_C0 = "bistro_bc1_basecolor_endpoint_color0_rgb565_u16"
SERIES_C1 = "bistro_bc1_basecolor_endpoint_color1_rgb565_u16"
SERIES_IDS = (SERIES_C0, SERIES_C1)


# --------------------------------------------------------------------------- ZIP
def parse_central_directory(tail: bytes, tail_start: int) -> list[dict]:
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0 or len(tail) - eocd != 22:
        raise SystemExit("EOCD not found at the archive end (or archive comment present)")
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack_from(
        "<4s4H2IH", tail, eocd
    )
    if (disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen) != (
        0, 0, ARCHIVE_ENTRIES, ARCHIVE_ENTRIES, CD_SIZE, CD_OFFSET, 0
    ):
        raise SystemExit(
            f"EOCD mismatch: entries={n_total} cd_size={cd_size} cd_off={cd_off} comment={clen}"
        )
    if tail_start + eocd != cd_off + cd_size:
        raise SystemExit("central directory does not end at the EOCD")
    pos = cd_off - tail_start
    if pos < 0:
        raise SystemExit("ZIP tail range does not cover the central directory")
    entries = []
    for _ in range(n_total):
        f = struct.unpack_from("<4s6H3I5H2I", tail, pos)
        if f[0] != b"PK\x01\x02":
            raise SystemExit(f"bad central directory signature at {tail_start + pos}")
        flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
        nl, xl, cl, lho = f[10], f[11], f[12], f[16]
        raw = tail[pos + 46 : pos + 46 + nl]
        name = raw.decode("utf-8" if flags & 0x800 else "cp437")
        entries.append(
            dict(name=name, flags=flags, method=method, crc32=crc, csize=csize, usize=usize, lho=lho)
        )
        pos += 46 + nl + xl + cl
    if tail_start + pos != cd_off + cd_size:
        raise SystemExit("central directory length mismatch")
    return entries


def central_directory_sha256(tail: bytes, tail_start: int) -> str:
    start = CD_OFFSET - tail_start
    return hashlib.sha256(tail[start : start + CD_SIZE]).hexdigest()


def member_ranges(entries: list[dict]) -> dict[str, tuple[int, int]]:
    """Map name -> (start, end_inclusive) spanning local header .. next header."""
    offs = sorted({e["lho"] for e in entries})
    if len(offs) != len(entries):
        raise SystemExit("duplicate local header offsets")
    nxt = {offs[i]: (offs[i + 1] if i + 1 < len(offs) else CD_OFFSET) for i in range(len(offs))}
    return {e["name"]: (e["lho"], nxt[e["lho"]] - 1) for e in entries}


def inflate_member(blob: bytes, entry: dict) -> bytes:
    if len(blob) < 30 or blob[:4] != b"PK\x03\x04":
        raise ValueError("missing ZIP local header signature")
    f = struct.unpack_from("<4s5H3I2H", blob, 0)
    flags, method, nl, xl = f[2], f[3], f[9], f[10]
    name = blob[30 : 30 + nl].decode("utf-8" if flags & 0x800 else "cp437")
    if name != entry["name"]:
        raise ValueError(f"local header name {name!r} != {entry['name']!r}")
    if method != 8 or entry["method"] != 8:
        raise ValueError(f"unexpected compression method {method}")
    start = 30 + nl + xl
    end = start + entry["csize"]
    if end > len(blob):
        raise ValueError("member range shorter than compressed size")
    if blob[end:] and not (flags & 0x08):
        # Range spans to the next local header; anything past the stream must be empty
        # unless a data descriptor is declared.
        raise ValueError("unexpected trailing bytes after compressed stream")
    d = zlib.decompressobj(-zlib.MAX_WBITS)
    out = d.decompress(blob[start:end]) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError("DEFLATE stream did not end at the declared compressed size")
    if len(out) != entry["usize"]:
        raise ValueError(f"inflated size {len(out)} != {entry['usize']}")
    if zlib.crc32(out) & 0xFFFFFFFF != entry["crc32"]:
        raise ValueError("CRC32 mismatch")
    return out


# --------------------------------------------------------------------------- DDS
def check_dds_bc1(data: bytes, expect_size: int = TEX_SIZE, expect_mips: int = MIP_COUNT) -> None:
    if len(data) < HEADER_BYTES or data[:4] != b"DDS ":
        raise ValueError("missing DDS magic")
    hsize, flags, height, width, _pitch, _depth, mips = struct.unpack_from("<7I", data, 4)
    pf_size, pf_flags, fourcc = struct.unpack_from("<II4s", data, 76)
    if hsize != 124 or pf_size != 32:
        raise ValueError(f"bad DDS header sizes {hsize}/{pf_size}")
    if not (pf_flags & 0x4):
        raise ValueError("DDPF_FOURCC flag not set")
    if fourcc != b"DXT1":
        raise ValueError(f"FourCC {fourcc!r} is not DXT1 (DX10/DXT5/ATI2 rejected)")
    if (width, height) != (expect_size, expect_size):
        raise ValueError(f"dimensions {width}x{height} != {expect_size}x{expect_size}")
    if mips != expect_mips:
        raise ValueError(f"mip count {mips} != {expect_mips}")
    total = HEADER_BYTES
    w = h = expect_size
    for _ in range(expect_mips):
        total += max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * 8
        w, h = max(1, w // 2), max(1, h // 2)
    if len(data) != total:
        raise ValueError(f"DDS length {len(data)} != expected mip-chain length {total}")


def top_mip_planes(data: bytes, size: int = TEX_SIZE) -> tuple[bytes, bytes]:
    """Return (color0 plane, color1 plane) of the top mip as LE uint16 bytes.

    Each 8-byte BC1 block = color0 (bytes 0-1, LE), color1 (bytes 2-3, LE),
    4 index bytes. Plane k holds one word per block in block raster order.
    """
    nblocks = (size // 4) * (size // 4)
    top = memoryview(data)[HEADER_BYTES : HEADER_BYTES + nblocks * 8]
    if len(top) != nblocks * 8:
        raise ValueError("top mip truncated")
    c0 = bytearray(nblocks * 2)
    c1 = bytearray(nblocks * 2)
    c0[0::2] = top[0::8]
    c0[1::2] = top[1::8]
    c1[0::2] = top[2::8]
    c1[1::2] = top[3::8]
    return bytes(c0), bytes(c1)


def plane_stats(plane: bytes) -> dict:
    vals = struct.unpack(f"<{len(plane) // 2}H", plane)
    counts: dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    top_val, top_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return dict(
        value_count=len(vals),
        distinct=len(counts),
        top_value=top_val,
        top_fill=top_n / len(vals),
        min=min(vals),
        max=max(vals),
        zlib6_ratio=len(plane) / len(zlib.compress(plane, 6)),
    )


def pair_words(c0: bytes, c1: bytes) -> list[int]:
    """One 32-bit key per block: (color0 << 16) | color1."""
    a = struct.unpack(f"<{len(c0) // 2}H", c0)
    b = struct.unpack(f"<{len(c1) // 2}H", c1)
    return [(x << 16) | y for x, y in zip(a, b)]


def pair_stats(c0: bytes, c1: bytes) -> dict:
    a = struct.unpack(f"<{len(c0) // 2}H", c0)
    b = struct.unpack(f"<{len(c1) // 2}H", c1)
    pairs: dict[tuple[int, int], int] = {}
    for pr in zip(a, b):
        pairs[pr] = pairs.get(pr, 0) + 1
    n = len(a)
    return dict(
        blocks=n,
        distinct_pairs=len(pairs),
        top_pair_fill=max(pairs.values()) / n,
        four_color_block_fraction=sum(1 for x, y in zip(a, b) if x > y) / n,
        equal_endpoint_block_fraction=sum(1 for x, y in zip(a, b) if x == y) / n,
        color0_lt_color1_blocks=sum(1 for x, y in zip(a, b) if x < y),
    )


def near_constant_reasons(s0: dict, s1: dict, sp: dict) -> list[str]:
    why = []
    for tag, st in (("color0", s0), ("color1", s1)):
        if st["distinct"] < MIN_DISTINCT:
            why.append(f"{tag}_distinct={st['distinct']}")
        if st["top_fill"] > MAX_TOP_FILL:
            why.append(f"{tag}_top_fill={st['top_fill']:.3f}")
    if sp["top_pair_fill"] > MAX_TOP_PAIR_FILL:
        why.append(f"top_pair_fill={sp['top_pair_fill']:.3f}")
    return why


def row_digests(c0: bytes, c1: bytes, size: int = TEX_SIZE) -> list[bytes]:
    """Digest of each 512-block row (both planes) for the near-duplicate screen."""
    bpr = size // 4
    rb = bpr * 2
    return [
        hashlib.blake2b(c0[r * rb : (r + 1) * rb] + c1[r * rb : (r + 1) * rb], digest_size=16).digest()
        for r in range(bpr)
    ]


def pair_equality(pa: list[int], pb: list[int]) -> float:
    return sum(1 for x, y in zip(pa, pb) if x == y) / len(pa)


def find_near_duplicate(rows: list[bytes], pairs: list[int], kept: list[dict]) -> tuple[str, float, int] | None:
    """First earlier kept texture with >= NEAR_DUP_FRACTION same-position pair equality.

    Full comparison only for textures sharing >= NEAR_DUP_ROW_SCREEN identical
    same-position block rows. Returns (partner, equality, shared_rows).
    """
    best = None
    for k in kept:
        shared = sum(1 for x, y in zip(rows, k["rows"]) if x == y)
        if shared < NEAR_DUP_ROW_SCREEN:
            continue
        eq = pair_equality(pairs, k["pairs"])
        if eq >= NEAR_DUP_FRACTION and (best is None or eq > best[1]):
            best = (k["stem"], eq, shared)
    return best


# --------------------------------------------------------------------------- plan
def select_candidates(entries: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return (unique representatives, duplicate aliases) of BC1 BaseColor members."""
    cands = [
        e
        for e in entries
        if e["name"].startswith(PREFIX)
        and "/" not in e["name"][len(PREFIX) :]
        and e["name"].endswith(SUFFIX)
        and e["usize"] == BC1_FILE_BYTES
    ]
    if len(cands) != EXPECTED_CANDIDATES:
        raise SystemExit(f"expected {EXPECTED_CANDIDATES} BC1-sized BaseColor members, found {len(cands)}")
    groups: dict[tuple[int, int, int], list[dict]] = {}
    for e in cands:
        groups.setdefault((e["crc32"], e["usize"], e["csize"]), []).append(e)
    reps, aliases = [], []
    for key in sorted(groups, key=lambda k: min(x["name"] for x in groups[k])):
        members = sorted(groups[key], key=lambda x: x["name"])
        rep = members[0]
        reps.append(rep)
        for dup in members[1:]:
            aliases.append(dict(name=dup["name"], same_as=rep["name"]))
    if len(reps) != EXPECTED_UNIQUE:
        raise SystemExit(f"expected {EXPECTED_UNIQUE} unique BaseColor members, found {len(reps)}")
    return reps, aliases


def cmd_plan(args: argparse.Namespace) -> None:
    tail = Path(args.tail).read_bytes()
    tail_start = ARCHIVE_BYTES - len(tail)
    digest = central_directory_sha256(tail, tail_start)
    if digest != args.cd_sha256:
        raise SystemExit(f"central directory SHA-256 changed: {digest}")
    entries = parse_central_directory(tail, tail_start)
    ranges = member_ranges(entries)
    reps, aliases = select_candidates(entries)
    extras = []
    for name in args.extra:
        match = [e for e in entries if e["name"] == name]
        if len(match) != 1:
            raise SystemExit(f"missing archive member {name}")
        extras.append(match[0])
    plan = []
    for e in reps + extras:
        start, end = ranges[e["name"]]
        if e["method"] != 8 or (e["flags"] & 0x1):
            raise SystemExit(f"unsupported member flags/method: {e['name']}")
        plan.append(dict(e, range_start=start, range_end=end, kind="texture" if e in reps else "doc"))
    out = dict(
        archive_bytes=ARCHIVE_BYTES,
        entries=len(entries),
        central_directory_sha256=digest,
        candidates=EXPECTED_CANDIDATES,
        unique=len(reps),
        members=plan,
        duplicate_aliases=aliases,
    )
    Path(args.out).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    tex_bytes = sum(p["range_end"] - p["range_start"] + 1 for p in plan)
    print(
        f"plan=ok entries={len(entries)} candidates={EXPECTED_CANDIDATES} unique={len(reps)} "
        f"aliases={len(aliases)} fetch_members={len(plan)} fetch_bytes={tex_bytes}"
    )
    # Shell-friendly list: local_name start end
    with open(args.tsv, "w") as fh:
        for p in plan:
            fh.write(f"{p['name'].split('/')[-1]}\t{p['range_start']}\t{p['range_end']}\n")


def load_plan(path: str) -> dict:
    return json.loads(Path(path).read_text())


def cmd_member(args: argparse.Namespace) -> None:
    plan = load_plan(args.plan)
    entry = next((m for m in plan["members"] if m["name"].split("/")[-1] == args.name), None)
    if entry is None:
        raise SystemExit(f"{args.name} not in plan")
    blob = Path(args.file).read_bytes()
    want = entry["range_end"] - entry["range_start"] + 1
    if len(blob) != want:
        raise SystemExit(f"{args.name}: range length {len(blob)} != {want}")
    try:
        data = inflate_member(blob, entry)
        if entry["kind"] == "texture":
            check_dds_bc1(data)
    except ValueError as exc:
        raise SystemExit(f"{args.name}: {exc}")
    if args.inflate_to:
        Path(args.inflate_to).write_bytes(data)
    print(f"member_ok {args.name} usize={len(data)} crc32={entry['crc32']:08x}")


# --------------------------------------------------------------------------- build
def evaluate_texture(stem: str, top_sha: str, c0: bytes, c1: bytes, seen_top: dict, kept: list) -> dict:
    """Apply the full drop policy; append to `kept`/`seen_top` when the texture is kept."""
    s0, s1, sp = plane_stats(c0), plane_stats(c1), pair_stats(c0, c1)
    rec = dict(texture=stem, top_mip_sha256=top_sha, color0=s0, color1=s1, pairs=sp)
    if top_sha in seen_top:
        rec["decision"] = "dropped_duplicate_top_mip"
        rec["duplicate_of"] = seen_top[top_sha]
        return rec
    why = near_constant_reasons(s0, s1, sp)
    if why:
        rec["decision"] = "dropped_near_constant"
        rec["reasons"] = why
        return rec
    rows = row_digests(c0, c1, int(round((len(c0) // 2) ** 0.5)) * 4)
    pairs = pair_words(c0, c1)
    nd = find_near_duplicate(rows, pairs, kept)
    if nd is not None:
        rec["decision"] = "dropped_near_duplicate"
        rec["near_duplicate_of"], rec["near_duplicate_pair_equality"], rec["near_duplicate_shared_rows"] = (
            nd[0], round(nd[1], 6), nd[2]
        )
        return rec
    rec["decision"] = "kept"
    seen_top[top_sha] = stem
    kept.append(dict(stem=stem, rows=rows, pairs=pairs))
    return rec


def index_row(series_id: str, path: Path, data_root: Path, plane: bytes, st: dict, member: str) -> dict:
    return dict(
        dataset_id=DATASET_ID,
        series_id=series_id,
        sample_path=str(path.relative_to(data_root)),
        numeric_kind="uint",
        bit_width=16,
        endianness="little",
        element_size_bytes=2,
        sample_size_bytes=len(plane),
        value_count=st["value_count"],
        min=st["min"],
        max=st["max"],
        distinct_values=st["distinct"],
        top_value_fill=round(st["top_fill"], 6),
        source_member=member,
        texture_width=TEX_SIZE,
        texture_height=TEX_SIZE,
        blocks=TOP_BLOCKS,
    )


def cmd_build(args: argparse.Namespace) -> None:
    plan = load_plan(args.plan)
    members_dir = Path(args.members_dir)
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    samples_root.mkdir(parents=True, exist_ok=True)
    # Remove stale outputs, including series directories of earlier layouts.
    for sub in samples_root.iterdir():
        if sub.is_dir():
            for stale in sub.glob("*.bin"):
                stale.unlink()
            if sub.name not in SERIES_IDS:
                sub.rmdir()
    out_dirs = {sid: samples_root / sid for sid in SERIES_IDS}
    for d in out_dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    rows: dict[str, list[dict]] = {sid: [] for sid in SERIES_IDS}
    per_texture: list[dict] = []
    seen_top: dict[str, str] = {}
    kept: list[dict] = []
    for entry in sorted((m for m in plan["members"] if m["kind"] == "texture"), key=lambda m: m["name"]):
        fname = entry["name"].split("/")[-1]
        stem = fname[: -len(".dds")]
        blob = (members_dir / (fname + ".zipmember")).read_bytes()
        data = inflate_member(blob, entry)
        check_dds_bc1(data)
        c0, c1 = top_mip_planes(data)
        top_sha = hashlib.sha256(data[HEADER_BYTES : HEADER_BYTES + TOP_MIP_BYTES]).hexdigest()
        rec = evaluate_texture(stem, top_sha, c0, c1, seen_top, kept)
        rec["member"] = entry["name"]
        if rec["decision"] == "kept":
            for sid, plane, st in ((SERIES_C0, c0, rec["color0"]), (SERIES_C1, c1, rec["color1"])):
                path = out_dirs[sid] / f"{stem}.bin"
                path.write_bytes(plane)
                rows[sid].append(index_row(sid, path, data_root, plane, st, entry["name"]))
        per_texture.append(rec)
        extra = ""
        if rec["decision"] == "dropped_near_duplicate":
            extra = f" near_dup_of={rec['near_duplicate_of']} eq={rec['near_duplicate_pair_equality']:.3f}"
        elif rec["decision"] == "dropped_near_constant":
            extra = " " + ",".join(rec["reasons"])
        print(
            f"{rec['decision']:>22.22} {stem} c0_distinct={rec['color0']['distinct']} "
            f"c0_fill={rec['color0']['top_fill']:.3f} c1_distinct={rec['color1']['distinct']} "
            f"c1_fill={rec['color1']['top_fill']:.3f} pair_fill={rec['pairs']['top_pair_fill']:.3f} "
            f"c0<c1={rec['pairs']['color0_lt_color1_blocks']}{extra}"
        )
    n0, n1 = len(rows[SERIES_C0]), len(rows[SERIES_C1])
    if n0 != n1:
        raise SystemExit("series sample sets differ")
    if any(r["pairs"]["color0_lt_color1_blocks"] for r in per_texture if r["decision"] == "kept"):
        raise SystemExit("a kept texture has color0 < color1 blocks; semantic_meaning would be wrong")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("w") as fh:
        for sid in SERIES_IDS:
            for r in rows[sid]:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    count = lambda d: sum(r["decision"] == d for r in per_texture)  # noqa: E731
    summary = dict(
        dataset_id=DATASET_ID,
        series_ids=list(SERIES_IDS),
        unique_members=len(per_texture),
        kept=n0,
        dropped_near_constant=count("dropped_near_constant"),
        dropped_near_duplicate=count("dropped_near_duplicate"),
        dropped_duplicate_top_mip=count("dropped_duplicate_top_mip"),
        duplicate_aliases=plan["duplicate_aliases"],
        per_series={
            sid: dict(
                samples=len(rows[sid]),
                total_values=sum(r["value_count"] for r in rows[sid]),
                total_bytes=sum(r["sample_size_bytes"] for r in rows[sid]),
            )
            for sid in SERIES_IDS
        },
        policy=dict(
            min_distinct_per_plane=MIN_DISTINCT,
            max_top_fill_per_plane=MAX_TOP_FILL,
            max_top_pair_fill=MAX_TOP_PAIR_FILL,
            near_duplicate_pair_equality=NEAR_DUP_FRACTION,
            near_duplicate_row_screen=NEAR_DUP_ROW_SCREEN,
        ),
        textures=per_texture,
    )
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(
        f"build=ok kept={n0} of {len(per_texture)} per_series_bytes={summary['per_series'][SERIES_C0]['total_bytes']} "
        f"total_bytes={sum(v['total_bytes'] for v in summary['per_series'].values())}"
    )
    if not n0:
        raise SystemExit("no samples kept")


# --------------------------------------------------------------------------- selftest
def synthetic_dds(size: int, fourcc: bytes, blocks: list[tuple[int, int, int]]) -> bytes:
    mips = 0
    w = size
    while True:
        mips += 1
        if w == 1:
            break
        w //= 2
    hdr = bytearray(128)
    hdr[0:4] = b"DDS "
    struct.pack_into("<7I", hdr, 4, 124, 0x000A1007, size, size, (size // 4) ** 2 * 8, 0, mips)
    struct.pack_into("<II4s", hdr, 76, 32, 0x4, fourcc)
    body = bytearray()
    for c0, c1, idx in blocks:
        body += struct.pack("<HHI", c0, c1, idx)
    w = size // 2
    for _ in range(mips - 1):
        body += b"\xAA" * (max(1, (w + 3) // 4) ** 2 * 8)
        w = max(1, w // 2)
    return bytes(hdr) + bytes(body), mips


def _planes(blocks: list[tuple[int, int]]) -> tuple[bytes, bytes]:
    return (
        b"".join(struct.pack("<H", a) for a, _ in blocks),
        b"".join(struct.pack("<H", b) for _, b in blocks),
    )


def cmd_selftest(_args: argparse.Namespace) -> None:
    import random

    rng = random.Random(7)
    size = 16
    nb = (size // 4) ** 2
    blocks = [(rng.randrange(65536), rng.randrange(65536), rng.randrange(1 << 32)) for _ in range(nb)]
    dds, mips = synthetic_dds(size, b"DXT1", blocks)
    check_dds_bc1(dds, size, mips)
    p0, p1 = top_mip_planes(dds, size)
    assert struct.unpack(f"<{nb}H", p0) == tuple(b[0] for b in blocks), "color0 plane mismatch"
    assert struct.unpack(f"<{nb}H", p1) == tuple(b[1] for b in blocks), "color1 plane mismatch"
    for bad, msg in ((b"DXT5", "DXT5"), (b"ATI2", "ATI2")):
        d2, _ = synthetic_dds(size, bad, blocks)
        try:
            check_dds_bc1(d2, size, mips)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{msg} not rejected")
    try:
        check_dds_bc1(dds[:-8], size, mips)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated DDS not rejected")
    # ZIP member round trip.
    name = PREFIX + "Synthetic" + SUFFIX
    c = zlib.compressobj(6, zlib.DEFLATED, -zlib.MAX_WBITS)
    comp = c.compress(dds) + c.flush()
    crc = zlib.crc32(dds) & 0xFFFFFFFF
    lh = struct.pack("<4s5H3I2H", b"PK\x03\x04", 20, 0, 8, 0, 0, crc, len(comp), len(dds), len(name), 0)
    blob = lh + name.encode() + comp
    entry = dict(name=name, method=8, crc32=crc, csize=len(comp), usize=len(dds))
    assert inflate_member(blob, entry) == dds
    try:
        inflate_member(blob[:-1], entry)
    except ValueError:
        pass
    else:
        raise AssertionError("truncated member not rejected")
    try:
        inflate_member(blob, dict(entry, crc32=crc ^ 1))
    except ValueError:
        pass
    else:
        raise AssertionError("bad CRC not rejected")

    # Drop policy on a 64x64 synthetic texture (16x16 blocks, 16 block rows).
    gsize, gb = 64, 256
    good = [(1000 + 37 * i, 500 + 11 * i) for i in range(gb)]
    g0, g1 = _planes(good)
    keep: list = []
    seen: dict = {}

    def ev(stem, blk, sha=None):
        a, b = _planes(blk)
        return evaluate_texture(stem, sha or hashlib.sha256(a + b).hexdigest(), a, b, seen, keep)

    global NEAR_DUP_ROW_SCREEN
    saved_screen = NEAR_DUP_ROW_SCREEN
    NEAR_DUP_ROW_SCREEN = 4  # 16 block rows in the synthetic texture
    try:
        assert ev("A", good)["decision"] == "kept"
        assert row_digests(g0, g1, gsize)[0] == keep[0]["rows"][0]
        # exact duplicate top mip
        assert ev("A_alias", good)["decision"] == "dropped_duplicate_top_mip"
        # color1 plane with < 16 distinct words (color0 rich)
        r = ev("C1few", [(40000 + i, i % 15) for i in range(gb)])
        assert r["decision"] == "dropped_near_constant" and r["reasons"] == ["color1_distinct=15"], r.get("reasons")
        # color0 plane with one word over 80%
        blk = [(60000, 7 + i) if i < 210 else (50000 + i, 7 + i) for i in range(gb)]
        r = ev("C0fill", blk)
        assert r["decision"] == "dropped_near_constant" and r["reasons"] == ["color0_top_fill=0.820"], r.get("reasons")
        # pair over 80% with each plane individually varied enough? (pair implies plane fill too)
        blk = [(50000, 1000)] * 210 + [(40000 + i, 300 + i) for i in range(gb - 210)]
        r = ev("Pairfill", blk)
        assert r["decision"] == "dropped_near_constant" and "top_pair_fill=0.820" in r["reasons"]
        # near-duplicate: 9 of 16 rows identical to A (56%), rest different -> dropped
        nd = good[: 9 * 16] + [(30000 + i, 20 + i) for i in range(gb - 9 * 16)]
        r = ev("NearDup", nd)
        assert r["decision"] == "dropped_near_duplicate" and r["near_duplicate_of"] == "A", r
        assert abs(r["near_duplicate_pair_equality"] - 0.5625) < 1e-9
        # 7 identical rows (44%) -> kept
        far = good[: 7 * 16] + [(20000 + i, 10 + i) for i in range(gb - 7 * 16)]
        assert ev("Partial", far)["decision"] == "kept"
        # >= 50% equal blocks scattered so no full row matches -> screened out, kept
        sc = [g if i % 16 else (9000 + i, 9 + i) for i, g in enumerate(good)]
        sc = [g if (i % 16) < 12 else (8000 + i, 8 + i) for i, g in enumerate(sc)]
        sc = [(a + 1, b) if i % 16 == 15 else (a, b) for i, (a, b) in enumerate(sc)]
        assert ev("Scattered", sc)["decision"] == "kept"
        # a near-constant texture is never a near-duplicate comparator
        assert [k["stem"] for k in keep] == ["A", "Partial", "Scattered"]
    finally:
        NEAR_DUP_ROW_SCREEN = saved_screen
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--tail", required=True)
    p.add_argument("--cd-sha256", required=True)
    p.add_argument("--extra", action="append", default=[])
    p.add_argument("--out", required=True)
    p.add_argument("--tsv", required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("member")
    p.add_argument("--plan", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--inflate-to")
    p.set_defaults(func=cmd_member)
    p = sub.add_parser("build")
    p.add_argument("--plan", required=True)
    p.add_argument("--members-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
