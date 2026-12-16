#!/usr/bin/env python3
"""Lc0 test80 V6 training records -> per-game float32 MCTS policy targets over legal moves.

Pure standard library. Two independent code paths:

* ``build``  : hand-written ustar walker + fast top-byte gather of legal entries.
* ``verify`` : ``tarfile``-based walker + full ``struct.unpack('<1858I')`` gather,
               byte-compared against every emitted sample and the index.
* ``selftest``: synthetic tar/gzip/V6 input exercised through both paths.

V6 record layout (lc0 ``V6TrainingData``, 8356 bytes, little-endian):
  0    u32 version (== 6)
  4    u32 input_format (== 1 in test80)
  8    f32 probabilities[1858]     (-1.0 = 0xBF800000 marks an illegal move)
  7440 u64 planes[104]
  8272 u8 castling x4, side_to_move_or_enpassant, rule50, invariance_info, dummy
  8280 f32 root_q best_q root_d best_d root_m best_m plies_left
  8308 f32 result_q result_d played_q played_d played_m orig_q orig_d orig_m
  8340 u32 visits
  8344 u16 played_idx, u16 best_idx
  8348 f32 policy_kl
  8352 u32 reserved
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import re
import statistics
import struct
import sys
import tarfile
import zlib
from pathlib import Path

DATASET_ID = "lczero_test80_selfplay_mcts_policy_f32"
SERIES_ID = "lczero_test80_selfplay_mcts_policy_f32"
REC = 8356
NPOL = 1858
POL_OFF = 8
POL_LEN = NPOL * 4
SENT = 0xBF800000
SENT_BYTES = struct.pack("<I", SENT)
SENT_BLOCK = SENT_BYTES * NPOL
SUM_TOL = 1e-3
MAX_DROP_FRACTION = 0.01
MEMBER_RE = re.compile(r"^training-run1-test80-(\d{8}-\d{4})/training\.(\d+)\.gz$")
TOP_NOT_BF = re.compile(rb"[^\xbf]")
F32 = struct.Struct("<f")


class GameReject(Exception):
    pass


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


def gather_game_fast(raw: bytes) -> tuple[bytes, int]:
    if len(raw) == 0 or len(raw) % REC:
        raise GameReject(f"decompressed size {len(raw)} not a positive multiple of {REC}")
    out = bytearray()
    nrec = len(raw) // REC
    for r in range(nrec):
        base = r * REC
        version, fmt = struct.unpack_from("<II", raw, base)
        if version != 6 or fmt != 1:
            raise GameReject(f"record {r}: version/input_format {version}/{fmt}")
        block = raw[base + POL_OFF:base + POL_OFF + POL_LEN]
        tops = block[3::4]
        idx = [m.start() for m in TOP_NOT_BF.finditer(tops)]
        if not idx:
            raise GameReject(f"record {r}: no legal policy entries")
        recon = bytearray(SENT_BLOCK)
        kept = bytearray()
        for i in idx:
            w = block[4 * i:4 * i + 4]
            recon[4 * i:4 * i + 4] = w
            kept += w
        if bytes(recon) != block:
            raise GameReject(f"record {r}: non-legal entry is not exactly the -1.0 sentinel")
        vals = struct.unpack(f"<{len(idx)}f", kept)
        s = 0.0
        for v in vals:
            if not (v == v and 0.0 <= v <= 1.0):
                raise GameReject(f"record {r}: policy value {v!r} outside [0,1]")
            s += v
        if abs(s - 1.0) > SUM_TOL:
            raise GameReject(f"record {r}: policy sum {s}")
        visits, played, best = struct.unpack_from("<IHH", raw, base + 8340)
        if visits < 1:
            raise GameReject(f"record {r}: visits {visits}")
        idxset = set(idx)
        if played not in idxset or best not in idxset:
            raise GameReject(f"record {r}: played/best idx {played}/{best} not a legal entry")
        out += kept
    return bytes(out), nrec


def stored_minmax(payload: bytes) -> tuple[float, float, int]:
    vals = struct.unpack(f"<{len(payload) // 4}f", payload)
    return min(vals), max(vals), len(set(vals))


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    series_dir = samples_root / SERIES_ID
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
    for prefix in prefixes:
        stamp_expected = re.search(r"(\d{8}-\d{4})", prefix.name).group(1)
        buf = prefix.read_bytes()
        st = {"prefix": prefix.name, "prefix_bytes": len(buf), "members": 0, "dirs": 0, "other_files": 0,
              "games_ok": 0, "games_dropped": 0, "dropped_reasons": {}, "duplicates": 0, "positions": 0,
              "values": 0}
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
                continue
            try:
                try:
                    raw = gzip.decompress(data)
                except (OSError, EOFError, zlib.error) as exc:
                    raise GameReject(f"gzip: {exc}")
                payload, nrec = gather_game_fast(raw)
                vmin, vmax, distinct = stored_minmax(payload)
                if distinct < 2:
                    raise GameReject("degenerate game: fewer than 2 distinct policy values")
            except GameReject as exc:
                st["games_dropped"] += 1
                key = re.sub(r"-?\d+(\.\d+)?(e[-+]?\d+)?", "#", str(exc))[:80]
                st["dropped_reasons"][key] = st["dropped_reasons"].get(key, 0) + 1
                print(f"drop {name}: {exc}", file=sys.stderr)
                continue
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen:
                st["duplicates"] += 1
                print(f"drop duplicate {name} == {seen[digest]}", file=sys.stderr)
                continue
            seen[digest] = name
            out = outdir / f"training.{m.group(2)}.f32"
            out.write_bytes(payload)
            agg.update(payload)
            st["games_ok"] += 1
            st["positions"] += nrec
            st["values"] += len(payload) // 4
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": len(payload) // 4,
                "positions": nrec,
                "min": vmin,
                "max": vmax,
                "sample_sha256": digest,
                "source_tar": f"training-run1-test80-{stamp_expected}.tar",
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
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": sum(counts),
        "total_bytes": 4 * sum(counts),
        "median_sample_values": statistics.median(counts),
        "min_sample_values": min(counts),
        "max_sample_values": max(counts),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "aggregate_sha256": agg.hexdigest(),
        "per_tar": per_tar,
    }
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


def gather_game_slow(raw: bytes) -> tuple[bytes, int] | None:
    if len(raw) == 0 or len(raw) % REC:
        return None
    pieces = []
    nrec = len(raw) // REC
    for r in range(nrec):
        rec = memoryview(raw)[r * REC:(r + 1) * REC]
        version, fmt = struct.unpack_from("<II", rec, 0)
        if (version, fmt) != (6, 1):
            return None
        words = struct.unpack_from(f"<{NPOL}I", rec, POL_OFF)
        floats = struct.unpack_from(f"<{NPOL}f", rec, POL_OFF)
        legal = [i for i, w in enumerate(words) if w != SENT]
        if not legal:
            return None
        vals = [floats[i] for i in legal]
        if any(math.isnan(v) or v < 0.0 or v > 1.0 for v in vals):
            return None
        if abs(math.fsum(vals) - 1.0) > SUM_TOL:
            return None
        visits, played, best = struct.unpack_from("<IHH", rec, 8340)
        if visits < 1:
            return None
        if played >= NPOL or words[played] == SENT:
            return None
        if best >= NPOL or words[best] == SENT:
            return None
        pieces.append(struct.pack(f"<{len(legal)}I", *[words[i] for i in legal]))
    return b"".join(pieces), nrec


def cmd_verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        raise SystemExit("duplicate source_member in index")
    expected_rows = 0
    seen = set()
    problems = []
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
            if res is not None:
                payload, nrec = res
                vals = struct.unpack(f"<{len(payload) // 4}f", payload)
                if len(set(vals)) < 2:
                    res = None
            if res is None:
                dropped += 1
                if name in by_member:
                    problems.append(f"{name}: indexed but fails re-derivation policy")
                continue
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
            sample = (data_root / row["sample_path"]).read_bytes()
            if sample != payload:
                problems.append(f"{name}: sample bytes differ from re-derived payload")
            if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(payload) or row["positions"] != nrec:
                problems.append(f"{name}: index counts disagree")
            if row["min"] != min(vals) or row["max"] != max(vals):
                problems.append(f"{name}: index min/max disagree with stored float32")
            if row["sample_sha256"] != digest:
                problems.append(f"{name}: sha256 disagree")
            for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                              ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                              ("float_format", "ieee754")):
                if row.get(key) != want:
                    problems.append(f"{name}: index {key}={row.get(key)!r}")
            if len(problems) > 20:
                break
        print(json.dumps({"prefix": prefix.name, "games_ok": ok, "games_dropped": dropped}))
        if ok + dropped == 0 or dropped > MAX_DROP_FRACTION * (ok + dropped):
            problems.append(f"{prefix.name}: drop budget exceeded or empty ({dropped}/{ok + dropped})")
    if expected_rows != len(rows):
        problems.append(f"index rows {len(rows)} != re-derived games {expected_rows}")
    counts = [r["value_count"] for r in rows]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    gmin = min(r["min"] for r in rows)
    gmax = max(r["max"] for r in rows)
    med = statistics.median(counts)
    if not args.no_floor and med < 1000:
        problems.append(f"median sample values {med} < 1000")
    if not args.no_floor and sum(counts) < 10000:
        problems.append("total values below floor")
    if not (0.0 < gmax <= 1.0 and 0.0 <= gmin < gmax):
        problems.append(f"degenerate global range {gmin}..{gmax}")
    if total_bytes > 1_000_000_000:
        problems.append("primary output exceeds 1 GB cap")
    if args.manifest_samples is not None and args.manifest_samples != len(rows):
        problems.append(f"manifest sample_count {args.manifest_samples} != {len(rows)}")
    if args.manifest_bytes is not None and args.manifest_bytes != total_bytes:
        problems.append(f"manifest total_size_bytes {args.manifest_bytes} != {total_bytes}")
    summary = {"samples": len(rows), "total_values": sum(counts), "total_bytes": total_bytes,
               "median_sample_values": med, "min_sample_values": min(counts), "max_sample_values": max(counts),
               "global_min": gmin, "global_max": gmax}
    print(json.dumps(summary, sort_keys=True))
    if problems:
        for p in problems[:25]:
            print("FAIL", p, file=sys.stderr)
        return 1
    print("verify_ok=1")
    return 0


# --------------------------------------------------------------------------- self-test

def _synthetic_record(legal: dict[int, float], played: int, best: int, version: int = 6, fmt: int = 1) -> bytes:
    pol = [-1.0] * NPOL
    for i, v in legal.items():
        pol[i] = v
    rec = struct.pack("<II", version, fmt) + struct.pack(f"<{NPOL}f", *pol)
    rec += b"\x11" * (104 * 8) + bytes(8)
    rec += struct.pack("<15f", *([0.25] * 15)) + struct.pack("<IHHfI", 100, played, best, 0.1, 0)
    assert len(rec) == REC, len(rec)
    return rec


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
    stamp = "20990101-0017"
    top = f"training-run1-test80-{stamp}"
    g1 = _synthetic_record({0: 0.5, 7: 0.25, 1857: 0.25}, 7, 0) + _synthetic_record({3: 0.75, 4: 0.25}, 3, 3)
    # value whose low bytes contain 0xBF and 0x80 patterns to exercise misalignment hazards
    tricky = struct.unpack("<f", b"\xbf\x80\x00\x3e")[0]
    g2 = _synthetic_record({10: tricky, 11: 1.0 - tricky}, 10, 11)
    bad_neg = _synthetic_record({0: 1.25, 1: -0.25}, 0, 0)
    bad_fmt = _synthetic_record({0: 0.5, 1: 0.5}, 0, 1, fmt=3)
    bad_sent = bytearray(_synthetic_record({0: 0.5, 1: 0.5}, 0, 1))
    bad_sent[8 + 4 * 100:8 + 4 * 101] = struct.pack("<f", -0.75)
    const = _synthetic_record({5: 1.0}, 5, 5)
    with tempfile.TemporaryDirectory(dir=args.tmp) as td:
        tdp = Path(td)
        bio = io.BytesIO()
        with tarfile.open(fileobj=bio, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            _tar_add(tf, top, None)
            _tar_add(tf, f"{top}/training.1.gz", gzip.compress(g1, mtime=0))
            _tar_add(tf, f"{top}/training.2.gz", gzip.compress(g2, mtime=0))
            _tar_add(tf, f"{top}/training.3.gz", gzip.compress(bad_neg, mtime=0))
            _tar_add(tf, f"{top}/training.4.gz", gzip.compress(bad_fmt, mtime=0))
            _tar_add(tf, f"{top}/training.5.gz", gzip.compress(bytes(bad_sent), mtime=0))
            _tar_add(tf, f"{top}/training.6.gz", gzip.compress(const, mtime=0))
            _tar_add(tf, f"{top}/training.7.gz", gzip.compress(g1, mtime=0))  # duplicate payload
            for k in range(8, 300):
                _tar_add(tf, f"{top}/training.{k}.gz", gzip.compress(
                    _synthetic_record({k % NPOL: k / 1024, (k + 1) % NPOL: 0.5 - k / 1024, (k + 2) % NPOL: 0.5},
                                      k % NPOL, k % NPOL), mtime=0))
            _tar_add(tf, f"{top}/training.999.gz", gzip.compress(g1 + g2, mtime=0))
        full = bio.getvalue()
        with tarfile.open(fileobj=io.BytesIO(full), mode="r:") as tf:
            last = tf.getmember(f"{top}/training.999.gz")
        cut = last.offset_data + last.size // 2  # truncate inside the final member
        pfx = tdp / f"training-run1-test80-{stamp}.tar.prefix"
        pfx.write_bytes(full[:cut])
        # drop budget is 1%: synthetic has 4 rejected of ~297 games -> relax for the test
        global MAX_DROP_FRACTION
        MAX_DROP_FRACTION = 0.05
        ns = argparse.Namespace(data_root=str(tdp), samples_dir=str(tdp / "samples" / DATASET_ID),
                                index=str(tdp / "index.jsonl"), stats=str(tdp / "stats.json"), prefix=[str(pfx)])
        assert cmd_build(ns) == 0
        rows = [json.loads(x) for x in (tdp / "index.jsonl").read_text().splitlines()]
        members = [r["source_member"].rsplit("/", 1)[1] for r in rows]
        assert members[:2] == ["training.1.gz", "training.2.gz"], members[:4]
        assert "training.3.gz" not in members and "training.4.gz" not in members
        assert "training.5.gz" not in members and "training.6.gz" not in members
        assert "training.7.gz" not in members and "training.999.gz" not in members
        assert len(rows) == 1 + 1 + (300 - 8), len(rows)
        s1 = (tdp / rows[0]["sample_path"]).read_bytes()
        assert struct.unpack("<5f", s1) == (0.5, 0.25, 0.25, 0.75, 0.25), struct.unpack("<5f", s1)
        s2 = (tdp / rows[1]["sample_path"]).read_bytes()
        assert s2[:4] == b"\xbf\x80\x00\x3e" and len(s2) == 8
        ns_v = argparse.Namespace(data_root=str(tdp), index=str(tdp / "index.jsonl"), prefix=[str(pfx)],
                                  manifest_samples=len(rows), manifest_bytes=sum(r["sample_size_bytes"] for r in rows),
                                  no_floor=True)
        assert cmd_verify(ns_v) == 0
        # tamper with one sample: verify must fail
        p0 = tdp / rows[0]["sample_path"]
        p0.write_bytes(p0.read_bytes()[:-4] + struct.pack("<f", 0.2))
        assert cmd_verify(ns_v) == 1
        print("tamper_detected=1")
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
                payload, nrec = gather_game_fast(gzip.decompress(data))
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
    c.add_argument("--decode", type=int, default=20)
    t = sub.add_parser("selftest")
    t.add_argument("--tmp", default=None)
    args = ap.parse_args()
    return {"build": cmd_build, "verify": cmd_verify, "check": cmd_check, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
