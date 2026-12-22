#!/usr/bin/env python3
"""Lc0 test79 V6 training records -> per-game uint64 piece-occupancy bitboards.

Pure standard library. Two independent code paths:

* ``build``   : hand-written ustar walker + per-plane ``struct.unpack_from('<Q')``
                gather of planes[0..11], written per game in plane -> side_to_move
                (record byte 8276: 0 then 1) -> game order.
* ``verify``  : ``tarfile``-based walker + full ``struct.unpack('<104Q')`` of every
                record, regrouped the same way, byte-compared against every
                emitted sample and the index.
* ``check``   : semantic check of one downloaded tar prefix (used by download.sh).
* ``selftest``: synthetic tar/gzip/V6 input exercised through build and verify.

V6 record layout (lc0 ``V6TrainingData``, 8356 bytes, little-endian):
  0    u32 version (== 6)
  4    u32 input_format (== 1 in test79: classic planes, no canonicalisation)
  8    f32 probabilities[1858]
  7440 u64 planes[104]   (13 planes x 8 history positions; planes[0..11] =
                          current position: own P N B R Q K, opponent P N B R Q K;
                          planes[12] = repetition flag plane)
  8272 u8 castling x4, side_to_move, rule50, invariance_info, dummy
  8280 f32 x15 Q/D/M/plies_left/result values
  8340 u32 visits, u16 played_idx, u16 best_idx, f32 policy_kl, u32 reserved

Bitboard convention (lc0 input_format 1): bit i = square i with a1 = bit 0,
h8 = bit 63. When black is to move the client mirrors the board vertically
(byte-reverses each u64) so the side to move always plays "up"; this native
representation is kept as stored.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tarfile
import zlib
from pathlib import Path

DATASET_ID = "lczero_test79_selfplay_piece_bitboard_planes_u64"
SERIES_ID = "lczero_test79_selfplay_piece_bitboard_planes_u64"
REC = 8356
PLANES_OFF = 7440
NPLANES_KEPT = 12
STM_OFF = 8276
MAX_DROP_FRACTION = 0.01
FILL_LIMIT = 0.80
LAYOUT = "plane_major_stm_grouped"
BACK_RANKS = 0xFF000000000000FF
MEMBER_RE = re.compile(r"^training-run2-test79-(\d{8}-\d{4})/training\.(\d+)\.gz$")
Q = struct.Struct("<Q")
II = struct.Struct("<II")


class GameReject(Exception):
    pass


def popcount(x: int) -> int:
    return bin(x).count("1")


def board_problem(p) -> str | None:
    """Chess-legality sanity checks on the 12 current-position bitboards."""
    if popcount(p[5]) != 1 or popcount(p[11]) != 1:
        return "king count != 1"
    acc = 0
    for x in p:
        if acc & x:
            return "overlapping piece bitboards"
        acc |= x
    if (p[0] | p[6]) & BACK_RANKS:
        return "pawn on first/last rank"
    if popcount(p[0] | p[1] | p[2] | p[3] | p[4] | p[5]) > 16 or popcount(p[6] | p[7] | p[8] | p[9] | p[10] | p[11]) > 16:
        return "more than 16 pieces for one side"
    return None


def mirror(x: int) -> int:
    return int.from_bytes(x.to_bytes(8, "little")[::-1], "little")


# --------------------------------------------------------------------------- build path

def ustar_members(buf: bytes):
    """Yield (name, typeflag, data) for every complete member of a tar prefix."""
    off = 0
    n = len(buf)
    while off + 512 <= n:
        hdr = buf[off:off + 512]
        if hdr == b"\0" * 512:
            return
        stored = int(hdr[148:156].rstrip(b"\0 ").decode("ascii") or "0", 8)
        calc = sum(hdr[:148]) + 8 * 32 + sum(hdr[156:])
        if stored != calc:
            raise ValueError(f"ustar header checksum mismatch at offset {off}")
        if hdr[257:262] != b"ustar":
            raise ValueError(f"not a ustar header at offset {off}")
        name = hdr[:100].rstrip(b"\0").decode("utf-8")
        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8")
        if prefix:
            name = prefix + "/" + name
        size = int(hdr[124:136].rstrip(b"\0 ").decode("ascii") or "0", 8)
        typ = hdr[156:157]
        end = off + 512 + size
        if end > n:
            return  # truncated final member of the bounded prefix: excluded
        yield name, typ, buf[off + 512:end]
        off += 512 + ((size + 511) // 512) * 512


def gather_game_fast(raw: bytes) -> tuple[bytes, int, int, tuple[int, int]]:
    """Return (payload, positions, history-consistency mismatches, (n_stm0, n_stm1)).

    Payload order: for plane p in 0..11, for side_to_move s in (0, 1), planes[p]
    of the records whose side_to_move byte == s, in game order.
    """
    if len(raw) == 0 or len(raw) % REC:
        raise GameReject(f"decompressed size {len(raw)} not a positive multiple of {REC}")
    nrec = len(raw) // REC
    cols = [[[] for _ in range(NPLANES_KEPT)] for _ in range(2)]  # cols[stm][plane]
    hist_mismatch = 0
    prev = None
    for r in range(nrec):
        base = r * REC
        version, fmt = II.unpack_from(raw, base)
        if version != 6 or fmt != 1:
            raise GameReject(f"record {r}: version/input_format {version}/{fmt}")
        stm = raw[base + STM_OFF]
        if stm > 1:
            raise GameReject(f"record {r}: side_to_move byte {stm}")
        p = [Q.unpack_from(raw, base + PLANES_OFF + 8 * i)[0] for i in range(NPLANES_KEPT)]
        prob = board_problem(p)
        if prob:
            raise GameReject(f"record {r}: {prob}")
        if prev is not None:
            h = [Q.unpack_from(raw, base + PLANES_OFF + 8 * (13 + i))[0] for i in range(NPLANES_KEPT)]
            if h != [mirror(x) for x in prev[6:12] + prev[0:6]]:
                hist_mismatch += 1
        prev = p
        dst = cols[stm]
        for i in range(NPLANES_KEPT):
            dst[i].append(p[i])
    flat = []
    for i in range(NPLANES_KEPT):
        flat += cols[0][i]
        flat += cols[1][i]
    return struct.pack(f"<{len(flat)}Q", *flat), nrec, hist_mismatch, (len(cols[0][0]), len(cols[1][0]))


def stored_stats(payload: bytes):
    vals = struct.unpack(f"<{len(payload) // 8}Q", payload)
    return vals, min(vals), max(vals), len(set(vals))


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    series_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    prefixes = [Path(p) for p in args.prefix]

    if series_dir.exists():
        for p in sorted(series_dir.rglob("*"), reverse=True):
            if p.is_file():
                p.unlink()
            else:
                p.rmdir()
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    seen = {}
    per_tar = []
    agg = hashlib.sha256()
    value_counter: collections.Counter = collections.Counter()
    plane_zero = [0] * NPLANES_KEPT
    total_positions = 0
    stm_totals = [0, 0]
    start_kinds: collections.Counter = collections.Counter()
    for prefix in prefixes:
        stamp_expected = re.search(r"(\d{8}-\d{4})", prefix.name).group(1)
        buf = prefix.read_bytes()
        st = {"prefix": prefix.name, "prefix_bytes": len(buf), "members": 0, "dirs": 0, "other_files": 0,
              "games_ok": 0, "games_dropped": 0, "dropped_reasons": {}, "duplicates": 0, "positions": 0,
              "values": 0, "history_mismatch_positions": 0}
        outdir = series_dir / stamp_expected
        outdir.mkdir(parents=True, exist_ok=True)
        for name, typ, data in ustar_members(buf):
            st["members"] += 1
            if typ == b"5":
                st["dirs"] += 1
                continue
            if typ not in (b"0", b"\0"):
                raise SystemExit(f"{prefix.name}: unexpected tar member type {typ!r} for {name}")
            m = MEMBER_RE.match(name)
            if not m or m.group(1) != stamp_expected or len(data) == 0:
                st["other_files"] += 1
                print(f"note: non-game member {name!r} ({len(data)} bytes) not used", file=sys.stderr)
                continue
            try:
                try:
                    raw = zlib.decompress(data, 31)
                except zlib.error as exc:
                    raise GameReject(f"gzip: {exc}")
                payload, nrec, hmis, (n0, n1) = gather_game_fast(raw)
                vals, vmin, vmax, distinct = stored_stats(payload)
                if distinct < 2:
                    raise GameReject("degenerate game: fewer than 2 distinct values")
            except GameReject as exc:
                st["games_dropped"] += 1
                key = re.sub(r"\d+", "#", str(exc))[:80]
                st["dropped_reasons"][key] = st["dropped_reasons"].get(key, 0) + 1
                print(f"drop {name}: {exc}", file=sys.stderr)
                continue
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen:
                st["duplicates"] += 1
                print(f"drop duplicate {name} == {seen[digest]}", file=sys.stderr)
                continue
            seen[digest] = name
            out = outdir / f"training.{m.group(2)}.u64"
            out.write_bytes(payload)
            agg.update(payload)
            value_counter.update(vals)
            for i in range(NPLANES_KEPT):
                plane_zero[i] += vals[i * nrec:(i + 1) * nrec].count(0)
            total_positions += nrec
            stm_totals[0] += n0
            stm_totals[1] += n1
            first = [Q.unpack_from(raw, PLANES_OFF + 8 * i)[0] for i in range(NPLANES_KEPT)]
            if raw[STM_OFF] != 0:
                start_kinds["first_record_black_to_move"] += 1
            elif first == INITIAL:
                start_kinds["standard_initial"] += 1
            elif sum(popcount(x) for x in first) == 32:
                start_kinds["shuffled_32_piece_white_to_move"] += 1
            else:
                start_kinds["other_white_to_move"] += 1
            st["games_ok"] += 1
            st["positions"] += nrec
            st["values"] += len(vals)
            st["history_mismatch_positions"] += hmis
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "positions": nrec,
                "positions_stm0": n0,
                "positions_stm1": n1,
                "layout": LAYOUT,
                "min": vmin,
                "max": vmax,
                "sample_sha256": digest,
                "source_tar": f"training-run2-test79-{stamp_expected}.tar",
                "source_member": name,
            })
        total = st["games_ok"] + st["games_dropped"]
        if total == 0:
            raise SystemExit(f"{prefix.name}: no game members parsed")
        if st["games_dropped"] > MAX_DROP_FRACTION * total:
            raise SystemExit(f"{prefix.name}: dropped {st['games_dropped']}/{total} games (> {MAX_DROP_FRACTION:.0%})")
        per_tar.append(st)
        print(json.dumps(st, sort_keys=True))

    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    tmp.replace(index_path)
    counts = [r["value_count"] for r in rows]
    total_values = sum(counts)
    top = value_counter.most_common(5)
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "positions": total_positions,
        "positions_stm0": stm_totals[0],
        "positions_stm1": stm_totals[1],
        "game_start_kinds": dict(sorted(start_kinds.items())),
        "layout": LAYOUT,
        "total_values": total_values,
        "total_bytes": 8 * total_values,
        "median_sample_values": statistics.median(counts),
        "min_sample_values": min(counts),
        "max_sample_values": max(counts),
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "distinct_values": len(value_counter),
        "top_values": [[hex(v), c, round(c / total_values, 6)] for v, c in top],
        "most_common_value_share": round(top[0][1] / total_values, 6),
        "zero_share_per_plane": [round(z / total_positions, 6) for z in plane_zero],
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "aggregate_sha256": agg.hexdigest(),
        "per_tar": per_tar,
    }
    if stats["most_common_value_share"] >= FILL_LIMIT:
        raise SystemExit(f"most common value covers {stats['most_common_value_share']:.1%} >= {FILL_LIMIT:.0%}")
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_tar"}, sort_keys=True))
    return 0


# --------------------------------------------------------------------------- verify path

def tar_complete_members(path: Path):
    """Independent walker using the stdlib tarfile module on the truncated prefix."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        tf = tarfile.open(fileobj=fh, mode="r:")
        while True:
            try:
                ti = tf.next()
            except (tarfile.ReadError, EOFError):
                return
            if ti is None:
                return
            if ti.offset_data + ti.size > size:
                return
            if ti.isdir():
                yield ti.name, "dir", b""
                continue
            if not ti.isreg():
                raise SystemExit(f"unexpected member type for {ti.name}")
            fh.seek(ti.offset_data)
            yield ti.name, "file", fh.read(ti.size)


def gather_game_slow(raw: bytes):
    if len(raw) == 0 or len(raw) % REC:
        return None
    nrec = len(raw) // REC
    boards = []
    for r in range(nrec):
        rec = raw[r * REC:(r + 1) * REC]
        if struct.unpack("<II", rec[:8]) != (6, 1):
            return None
        if rec[STM_OFF] not in (0, 1):
            return None
        planes = struct.unpack("<104Q", rec[PLANES_OFF:PLANES_OFF + 104 * 8])
        cur = list(planes[:NPLANES_KEPT])
        if board_problem(cur) is not None:
            return None
        boards.append((rec[STM_OFF], cur))
    # transpose positions x planes -> planes x side_to_move x positions
    flat = []
    for i in range(NPLANES_KEPT):
        for s in (0, 1):
            flat.extend(b[i] for st, b in boards if st == s)
    n0 = sum(1 for st, _ in boards if st == 0)
    return flat, nrec, (n0, nrec - n0)


def cmd_verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        raise SystemExit("duplicate source_member in index")
    expected_rows = 0
    seen = set()
    problems = []
    counter: collections.Counter = collections.Counter()
    for prefix in [Path(p) for p in args.prefix]:
        stamp = re.search(r"(\d{8}-\d{4})", prefix.name).group(1)
        ok = dropped = 0
        for name, kind, data in tar_complete_members(prefix):
            if kind == "dir":
                continue
            m = MEMBER_RE.match(name)
            if not m or m.group(1) != stamp or not data:
                continue
            try:
                raw = gzip.GzipFile(fileobj=io.BytesIO(data)).read()
                res = gather_game_slow(raw)
            except (OSError, EOFError, zlib.error):
                res = None
            if res is not None and len(set(res[0])) < 2:
                res = None
            if res is None:
                dropped += 1
                if name in by_member:
                    problems.append(f"{name}: indexed but fails re-derivation policy")
                continue
            flat, nrec, (n0, n1) = res
            payload = b"".join(Q.pack(v) for v in flat)
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen:
                if name in by_member:
                    problems.append(f"{name}: duplicate payload indexed")
                continue
            seen.add(digest)
            row = by_member.get(name)
            if row is None:
                problems.append(f"{name}: valid game missing from index")
                continue
            expected_rows += 1
            ok += 1
            counter.update(flat)
            sample = (data_root / row["sample_path"]).read_bytes()
            if sample != payload:
                problems.append(f"{name}: sample bytes differ from re-derived payload")
            if row["value_count"] != len(flat) or row["sample_size_bytes"] != len(payload) or row["positions"] != nrec \
                    or len(flat) != NPLANES_KEPT * nrec:
                problems.append(f"{name}: index counts disagree")
            if row.get("positions_stm0") != n0 or row.get("positions_stm1") != n1 or n0 + n1 != nrec:
                problems.append(f"{name}: index positions_stm0/positions_stm1 disagree")
            if row.get("layout") != LAYOUT:
                problems.append(f"{name}: index layout={row.get('layout')!r}")
            if row["min"] != min(flat) or row["max"] != max(flat):
                problems.append(f"{name}: index min/max disagree with stored uint64")
            if row["sample_sha256"] != digest:
                problems.append(f"{name}: sha256 disagree")
            for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                              ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8)):
                if row.get(key) != want:
                    problems.append(f"{name}: index {key}={row.get(key)!r}")
            if len(problems) > 20:
                break
        print(json.dumps({"prefix": prefix.name, "games_ok": ok, "games_dropped": dropped}))
        if ok + dropped == 0 or dropped > MAX_DROP_FRACTION * (ok + dropped):
            problems.append(f"{prefix.name}: drop budget exceeded or empty ({dropped}/{ok + dropped})")
    if expected_rows != len(rows):
        problems.append(f"index rows {len(rows)} != re-derived games {expected_rows}")
    if not rows:
        problems.append("empty index")
        counts = [0]
    else:
        counts = [r["value_count"] for r in rows]
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    med = statistics.median(counts)
    top_share = counter.most_common(1)[0][1] / total_values if counter else 1.0
    if not args.no_floor and med < 1000:
        problems.append(f"median sample values {med} < 1000")
    if not args.no_floor and total_values < 10000:
        problems.append("total values below floor")
    if top_share >= FILL_LIMIT:
        problems.append(f"most common value share {top_share:.3f} >= {FILL_LIMIT}")
    if len(counter) < 2:
        problems.append("degenerate output: fewer than 2 distinct values")
    if total_bytes > 1_000_000_000:
        problems.append("primary output exceeds 1 GB cap")
    if args.manifest_samples is not None and args.manifest_samples != len(rows):
        problems.append(f"manifest sample_count {args.manifest_samples} != {len(rows)}")
    if args.manifest_bytes is not None and args.manifest_bytes != total_bytes:
        problems.append(f"manifest total_size_bytes {args.manifest_bytes} != {total_bytes}")
    summary = {"samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
               "median_sample_values": med, "min_sample_values": min(counts), "max_sample_values": max(counts),
               "distinct_values": len(counter), "most_common_value_share": round(top_share, 6)}
    print(json.dumps(summary, sort_keys=True))
    if problems:
        for p in problems[:25]:
            print("FAIL", p, file=sys.stderr)
        return 1
    print("verify_ok=1")
    return 0


# --------------------------------------------------------------------------- self-test

INITIAL = [0xFF00, 0x42, 0x24, 0x81, 0x10, 0x8,
           0xFF000000000000, 0x4200000000000000, 0x2400000000000000, 0x8100000000000000,
           0x1000000000000000, 0x800000000000000]


def _synthetic_record(cur, prev=None, version=6, fmt=1, stm=0) -> bytes:
    planes = [0] * 104
    planes[:12] = cur
    if prev is not None:
        planes[13:25] = [mirror(x) for x in prev[6:12] + prev[0:6]]
    rec = struct.pack("<II", version, fmt) + struct.pack("<1858f", *([-1.0] * 1858))
    rec += struct.pack("<104Q", *planes)
    rec += bytes([1, 1, 1, 1, stm, 0, 0, 0])
    rec += struct.pack("<15f", *([0.0] * 15)) + struct.pack("<IHHfI", 100, 0, 0, 0.0, 0)
    assert len(rec) == REC, len(rec)
    return rec


def _game(boards, stms=None, **kw) -> bytes:
    out = b""
    prev = None
    for k, b in enumerate(boards):
        out += _synthetic_record(b, prev, stm=(k % 2 if stms is None else stms[k]), **kw)
        # next position is seen from the other side: mirror + swap colours
        prev = b
    return out


def _flip_side(b):
    return [mirror(x) for x in b[6:12] + b[0:6]]


def _tar_add(tf: tarfile.TarFile, name: str, data: bytes | None) -> None:
    ti = tarfile.TarInfo(name)
    if data is None:
        ti.type = tarfile.DIRTYPE
        tf.addfile(ti)
    else:
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))


def cmd_selftest(args: argparse.Namespace) -> int:
    import tempfile
    global MAX_DROP_FRACTION
    stamp = "20990101-0017"
    top = f"training-run2-test79-{stamp}"
    # 1.e4 from the initial position, then the reply position seen from black (mirrored).
    after_e4 = list(INITIAL)
    after_e4[0] = 0xEF00 | 0x10000000  # e2 -> e4
    b1 = _flip_side(after_e4)  # black to move, board mirrored and colours swapped
    assert b1[0] == 0xFF00 and b1[6] == mirror(0xEF00 | 0x10000000) and b1[11] == 0x0800000000000000
    g1 = _game([INITIAL, b1])
    assert board_problem(b1) is None, board_problem(b1)
    # misc games with sparse late-game boards
    sparse = [0x100, 0, 0, 0, 0, 0x2, 0x80000000000000, 0, 0, 0x100000000000000, 0, 0x4000000000000000]
    assert board_problem(sparse) is None
    bad_king = list(INITIAL)
    bad_king[11] = 0
    bad_overlap = list(INITIAL)
    bad_overlap[1] |= 0x8  # knight on the own king square
    bad_pawn = list(INITIAL)
    bad_pawn[0] = 0xFE00 | 0x1  # own pawn moved onto a1 (rank 1) ...
    bad_pawn[3] = 0x80  # ... after the a1 rook was removed, so only the rank rule fails
    assert board_problem(bad_pawn) == "pawn on first/last rank"
    assert board_problem(bad_king) == "king count != 1"
    assert board_problem(bad_overlap) == "overlapping piece bitboards"

    def _knight(sq):
        b = list(sparse)
        b[1] = 1 << sq
        return b
    g5_boards = [INITIAL, b1, _knight(20), _knight(21), _knight(22)]          # stm 0,1,0,1,0
    g5b_boards = [_knight(40), _knight(41), _knight(42), _knight(43), _knight(44)]  # stm 1,0,1,0,1
    for b in g5_boards + g5b_boards:
        assert board_problem(b) is None, board_problem(b)
    with tempfile.TemporaryDirectory(dir=args.tmp) as td:
        tdp = Path(td)
        bio = io.BytesIO()
        with tarfile.open(fileobj=bio, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            _tar_add(tf, top, None)
            _tar_add(tf, f"{top}/training.1.gz", gzip.compress(g1, mtime=0))
            _tar_add(tf, f"{top}/training.2.gz", gzip.compress(_game([INITIAL, sparse]), mtime=0))
            _tar_add(tf, f"{top}/training.3.gz", gzip.compress(_game([INITIAL, bad_king]), mtime=0))
            _tar_add(tf, f"{top}/training.4.gz", gzip.compress(_game([INITIAL, bad_overlap]), mtime=0))
            _tar_add(tf, f"{top}/training.5.gz", gzip.compress(_game([INITIAL, bad_pawn]), mtime=0))
            _tar_add(tf, f"{top}/training.6.gz", gzip.compress(_game([INITIAL], fmt=3), mtime=0))
            _tar_add(tf, f"{top}/training.7.gz", gzip.compress(g1, mtime=0))  # duplicate payload
            _tar_add(tf, f"{top}/training.8.gz", gzip.compress(g1[:-100], mtime=0))  # not a multiple of 8356
            _tar_add(tf, f"{top}/training.9.gz", b"\x1f\x8b\x08\x00garbage")  # broken gzip
            for k in range(10, 400):
                b = list(sparse)
                b[1] = 1 << (16 + (k - 10) % 32)  # a wandering knight on ranks 3-6 (free in `sparse`)
                reps = 1 + (k - 10) // 32  # and a varying game length -> every payload distinct
                _tar_add(tf, f"{top}/training.{k}.gz", gzip.compress(_game([INITIAL] + [b] * reps + [sparse]), mtime=0))
            # 5-position games: alternating side_to_move from white (parity == byte) and
            # from black (byte != index parity), to pin the plane -> stm -> move order.
            _tar_add(tf, f"{top}/training.400.gz", gzip.compress(_game(g5_boards), mtime=0))
            _tar_add(tf, f"{top}/training.401.gz", gzip.compress(_game(g5b_boards, stms=[1, 0, 1, 0, 1]), mtime=0))
            _tar_add(tf, f"{top}/training.999.gz", gzip.compress(_game([INITIAL, sparse, INITIAL]), mtime=0))
        full = bio.getvalue()
        with tarfile.open(fileobj=io.BytesIO(full), mode="r:") as tf:
            last = tf.getmember(f"{top}/training.999.gz")
        cut = last.offset_data + last.size // 2  # truncate inside the final member
        pfx = tdp / f"training-run2-test79-{stamp}.tar.prefix"
        pfx.write_bytes(full[:cut])
        MAX_DROP_FRACTION = 0.05  # synthetic: 7 rejects of ~397 games
        ns = argparse.Namespace(data_root=str(tdp), samples_dir=str(tdp / "samples" / DATASET_ID),
                                index=str(tdp / "index.jsonl"), stats=str(tdp / "stats.json"), prefix=[str(pfx)])
        assert cmd_build(ns) == 0
        rows = [json.loads(x) for x in (tdp / "index.jsonl").read_text().splitlines()]
        members = [r["source_member"].rsplit("/", 1)[1] for r in rows]
        assert members[:2] == ["training.1.gz", "training.2.gz"], members[:4]
        for bad in ("training.3.gz", "training.4.gz", "training.5.gz", "training.6.gz", "training.7.gz",
                    "training.8.gz", "training.9.gz", "training.999.gz"):
            assert bad not in members, bad
        assert len(rows) == 2 + (400 - 10) + 2, len(rows)
        by_m = {r["source_member"].rsplit("/", 1)[1]: r for r in rows}
        for mem, boards, order, n0, n1 in (("training.400.gz", g5_boards, [0, 2, 4, 1, 3], 3, 2),
                                           ("training.401.gz", g5b_boards, [1, 3, 0, 2, 4], 2, 3)):
            r5 = by_m[mem]
            got = list(struct.unpack("<60Q", (tdp / r5["sample_path"]).read_bytes()))
            want = [boards[k][p] for p in range(12) for k in order]
            assert got == want, (mem, [hex(v) for v in got[:10]])
            naive = [boards[k][p] for p in range(12) for k in range(5)]  # old ply-order layout
            assert got != naive, mem
            assert (r5["positions"], r5["positions_stm0"], r5["positions_stm1"]) == (5, n0, n1), r5
            assert r5["layout"] == LAYOUT
        print("stm_grouped_order_ok=1")
        s1 = struct.unpack("<24Q", (tdp / rows[0]["sample_path"]).read_bytes())
        # plane-major: plane 0 of both positions, then plane 1, ...
        expect = []
        for i in range(12):
            expect += [INITIAL[i], b1[i]]
        assert list(s1) == expect, [hex(v) for v in s1]
        assert s1[0] == 0xFF00 and s1[2] == 0x42 and s1[4] == 0x24 and s1[6] == 0x81
        assert s1[1] == 0xFF00  # black to move: own pawns mirrored onto rank 2
        assert s1[13] == mirror(0xEF00 | 0x10000000)  # opponent (white) pawns after e4, mirrored
        assert rows[0]["min"] == min(s1) and rows[0]["max"] == max(s1)
        stats = json.loads((tdp / "stats.json").read_text())
        assert stats["per_tar"][0]["history_mismatch_positions"] == 0, stats["per_tar"][0]
        ns_v = argparse.Namespace(data_root=str(tdp), index=str(tdp / "index.jsonl"), prefix=[str(pfx)],
                                  manifest_samples=len(rows), manifest_bytes=sum(r["sample_size_bytes"] for r in rows),
                                  no_floor=True)
        assert cmd_verify(ns_v) == 0
        # same values in ply order (old layout) must be rejected by verify
        p5 = tdp / by_m["training.400.gz"]["sample_path"]
        good5 = p5.read_bytes()
        p5.write_bytes(struct.pack("<60Q", *[g5_boards[k][p] for p in range(12) for k in range(5)]))
        assert cmd_verify(ns_v) == 1
        p5.write_bytes(good5)
        assert cmd_verify(ns_v) == 0
        print("reorder_tamper_detected=1")
        p0 = tdp / rows[0]["sample_path"]
        p0.write_bytes(p0.read_bytes()[:-8] + Q.pack(0x10))
        assert cmd_verify(ns_v) == 1
        print("tamper_detected=1")
    MAX_DROP_FRACTION = 0.01
    print("selftest_ok=1")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Semantic check of a downloaded tar prefix (used by download.sh)."""
    path = Path(args.prefix)
    stamp = re.search(r"(\d{8}-\d{4})", path.name).group(1)
    buf = path.read_bytes()
    games = decoded = 0
    for name, typ, data in ustar_members(buf):
        m = MEMBER_RE.match(name)
        if typ in (b"0", b"\0") and m and m.group(1) == stamp and data:
            games += 1
            if decoded < args.decode:
                gather_game_fast(zlib.decompress(data, 31))
                decoded += 1
    if games < args.min_games or decoded < min(args.decode, games):
        raise SystemExit(f"{path.name}: only {games} complete game members ({decoded} decoded)")
    print(f"prefix_check_ok=1 file={path.name} complete_game_members={games} decoded_v6={decoded}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--prefix", action="append", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--data-root", required=True)
    v.add_argument("--index", required=True)
    v.add_argument("--prefix", action="append", required=True)
    v.add_argument("--manifest-samples", type=int)
    v.add_argument("--manifest-bytes", type=int)
    v.add_argument("--no-floor", action="store_true", help="skip floors (synthetic self-test only)")
    c = sub.add_parser("check")
    c.add_argument("--prefix", required=True)
    c.add_argument("--min-games", type=int, default=1000)
    c.add_argument("--decode", type=int, default=50)
    t = sub.add_parser("selftest")
    t.add_argument("--tmp", default=None)
    args = ap.parse_args()
    return {"build": cmd_build, "verify": cmd_verify, "check": cmd_check, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
