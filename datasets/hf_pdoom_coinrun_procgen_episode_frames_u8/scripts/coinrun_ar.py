#!/usr/bin/env python3
"""Pure-stdlib ArrayRecord/Riegeli reader for the p(doom) CoinRun test split.

Subcommands:
  selftest  build a synthetic ArrayRecord file and check the decoder on it
  build     decode the two pinned test shards into one uint8 sample per record
  verify    re-derive every sample through the footer chunk index and check

Format notes (see README.md):
  * Riegeli block size 65536; every block starts with a 24-byte block header
    <QQQ header_hash, previous_chunk, next_chunk>, interleaved even inside
    chunks that span blocks.
  * Chunk header 40 bytes <QQQQQ header_hash, data_size, data_hash,
    chunk_type | num_records << 8, decoded_data_size>.
  * Chunk types used: 's' signature, 'r' simple chunk, 'p' padding.
  * Simple chunk data: compression byte (0 none, 'z' zstd), varint
    sizes_size, sizes block, values block; a compressed block is prefixed by
    the varint uncompressed size.
  * ArrayRecord layout: signature, N data chunks (one record each), a footer
    chunk with N+1 protobuf records, padding, then a postscript chunk at the
    start of the last block holding the footer offset (3 identical copies).

Each data record is a pickle of {raw_video: bytes, sequence_length: int,
actions: numpy int32[T]}. The pickle is never executed: it is walked with
pickletools.genops only.

HighwayHash header/data hashes are not checked; integrity is instead pinned by
the SHA-256 of each shard plus the structural cross-checks below (block-header
prev/next pointers, chunk sizes, footer index, postscript offset).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import pickletools
import random
import statistics
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

BLOCK = 65536
BLOCK_HEADER = 24
CHUNK_HEADER = 40
FRAME_H, FRAME_W, FRAME_C = 64, 64, 3
FRAME_BYTES = FRAME_H * FRAME_W * FRAME_C  # 12288
MAX_SEQ = 160

DATASET_ID = "hf_pdoom_coinrun_procgen_episode_frames_u8"
SERIES_ID = "coinrun_episode_frames_u8"
SHARDS = ["data_0000", "data_0001"]
SPLIT = "test"


class FormatError(Exception):
    pass


def fail(msg: str) -> None:
    raise FormatError(msg)


# --------------------------------------------------------------------------
# primitives


def read_varint(buf: bytes, i: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if i >= len(buf):
            fail("truncated varint")
        c = buf[i]
        i += 1
        value |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            return value, i
        if shift > 63:
            fail("varint too long")


def write_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zstd_decompress(frame: bytes, expected: int) -> bytes:
    proc = subprocess.run(["zstd", "-q", "-d", "-c"], input=frame, capture_output=True)
    if proc.returncode != 0:
        fail(f"zstd failed: {proc.stderr.decode(errors='replace').strip()}")
    if len(proc.stdout) != expected:
        fail(f"zstd output {len(proc.stdout)} bytes != declared {expected}")
    return proc.stdout


def zstd_compress(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-q", "-3", "-c"], input=data, capture_output=True, check=True).stdout


def parse_proto(buf: bytes) -> dict[int, list]:
    """Minimal protobuf parser: varint (0) and length-delimited (2) fields."""
    fields: dict[int, list] = {}
    i = 0
    while i < len(buf):
        key, i = read_varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            v, i = read_varint(buf, i)
        elif wire == 2:
            n, i = read_varint(buf, i)
            if i + n > len(buf):
                fail("truncated protobuf bytes field")
            v = buf[i : i + n]
            i += n
        else:
            fail(f"unsupported protobuf wire type {wire}")
        fields.setdefault(field, []).append(v)
    return fields


# --------------------------------------------------------------------------
# Riegeli block layer


def add_with_overhead(pos: int, n: int) -> int:
    """Physical end position after n logical bytes starting at pos."""
    while n > 0:
        r = pos % BLOCK
        if r < BLOCK_HEADER:
            pos += BLOCK_HEADER - r
            continue
        take = min(n, BLOCK - r)
        pos += take
        n -= take
    return pos


class RiegeliFile:
    def __init__(self, buf: bytes):
        self.buf = buf

    def read(self, pos: int, n: int) -> tuple[bytes, int]:
        out = bytearray()
        while n > 0:
            r = pos % BLOCK
            if r < BLOCK_HEADER:
                pos += BLOCK_HEADER - r
                continue
            take = min(n, BLOCK - r)
            if pos + take > len(self.buf):
                fail(f"read past end of file at {pos}")
            out += self.buf[pos : pos + take]
            pos += take
            n -= take
        return bytes(out), pos

    def block_header(self, block_begin: int) -> tuple[int, int, int]:
        return struct.unpack_from("<QQQ", self.buf, block_begin)

    def read_chunk(self, begin: int) -> dict:
        hdr, p = self.read(begin, CHUNK_HEADER)
        _hh, data_size, _dh, type_nrec, decoded = struct.unpack("<QQQQQ", hdr)
        ctype = chr(type_nrec & 0xFF)
        nrec = type_nrec >> 8
        if data_size > len(self.buf):
            fail(f"chunk at {begin}: absurd data_size {data_size}")
        data, end = self.read(p, data_size)
        # num_records also reserves positions (irrelevant here but per spec)
        min_end = begin + nrec
        if min_end > end:
            r = min_end % BLOCK
            end = min_end + (BLOCK_HEADER - r if r < BLOCK_HEADER and r else 0)
        # block headers inside [begin, end) must point back/forward correctly
        b = ((begin + BLOCK - 1) // BLOCK) * BLOCK
        while b < end:
            _h, prev, nxt = self.block_header(b)
            if prev != b - begin or nxt != end - b:
                fail(
                    f"block header at {b} inconsistent with chunk [{begin},{end}): "
                    f"prev={prev} next={nxt}"
                )
            b += BLOCK
        return {
            "begin": begin,
            "end": end,
            "type": ctype,
            "num_records": nrec,
            "data_size": data_size,
            "decoded_size": decoded,
            "data": data,
        }


def decode_block(buf: bytes, comp: int, what: str) -> bytes:
    if comp == 0:
        return buf
    if comp == ord("z"):
        size, i = read_varint(buf, 0)
        return zstd_decompress(buf[i:], size)
    fail(f"{what}: unsupported compression byte {comp!r}")
    return b""


def decode_simple_chunk(chunk: dict, require_compression: int | None = None) -> list[bytes]:
    if chunk["type"] != "r":
        fail(f"chunk at {chunk['begin']}: expected simple chunk 'r', got {chunk['type']!r}")
    data = chunk["data"]
    if not data:
        fail("empty simple chunk")
    comp = data[0]
    if require_compression is not None and comp != require_compression:
        fail(f"chunk at {chunk['begin']}: compression {comp!r} != required {require_compression!r}")
    sizes_size, i = read_varint(data, 1)
    if i + sizes_size > len(data):
        fail("sizes block overruns chunk")
    sizes = decode_block(data[i : i + sizes_size], comp, "sizes")
    values = decode_block(data[i + sizes_size :], comp, "values")
    lengths = []
    j = 0
    while j < len(sizes):
        v, j = read_varint(sizes, j)
        lengths.append(v)
    if len(lengths) != chunk["num_records"]:
        fail(f"chunk at {chunk['begin']}: {len(lengths)} sizes != num_records {chunk['num_records']}")
    if sum(lengths) != len(values) or len(values) != chunk["decoded_size"]:
        fail(
            f"chunk at {chunk['begin']}: record sizes {sum(lengths)} / values {len(values)} / "
            f"decoded_data_size {chunk['decoded_size']} disagree"
        )
    out = []
    p = 0
    for n in lengths:
        out.append(values[p : p + n])
        p += n
    return out


def walk_array_record(buf: bytes) -> dict:
    """Sequentially walk every chunk; return data chunks, footer and postscript."""
    if len(buf) < 2 * BLOCK or len(buf) % BLOCK:
        fail(f"file size {len(buf)} is not a positive multiple of {BLOCK} (>= 2 blocks)")
    rf = RiegeliFile(buf)
    sig = rf.read_chunk(0)
    if sig["type"] != "s" or sig["data_size"] or sig["num_records"] or sig["decoded_size"]:
        fail("missing Riegeli signature chunk at offset 0")
    pos = sig["end"]
    last_block = len(buf) - BLOCK
    rchunks = []
    n_padding = 0
    while pos < last_block:
        ch = rf.read_chunk(pos)
        if ch["type"] == "r":
            rchunks.append(ch)
        elif ch["type"] == "p":
            n_padding += 1
            if any(ch["data"]):
                fail(f"padding chunk at {pos} has non-zero data")
        else:
            fail(f"unexpected chunk type {ch['type']!r} at {pos}")
        pos = ch["end"]
    if pos != last_block:
        fail(f"chunk walk ended at {pos}, not at the postscript block {last_block}")
    post = rf.read_chunk(last_block)
    # The Riegeli writer fills the rest of the final block with one padding
    # chunk ('p', zero records, all-zero data), as observed in both real shards
    # (data_size 65382 after a 114-byte postscript). Accept only that.
    tpos = post["end"]
    n_trailing_padding = 0
    while tpos < len(buf):
        if len(buf) - tpos < CHUNK_HEADER:
            if any(buf[tpos:]):
                fail("non-zero bytes after the postscript chunk")
            break
        tp = rf.read_chunk(tpos)
        if tp["type"] != "p" or tp["num_records"] or tp["decoded_size"] or any(tp["data"]):
            fail(f"non-padding content after the postscript chunk at {tpos} (type {tp['type']!r})")
        if tp["end"] > len(buf):
            fail("trailing padding chunk overruns the file")
        n_trailing_padding += 1
        tpos = tp["end"]
    if tpos != len(buf):
        fail("trailing padding does not end at the file end")
    post_recs = decode_simple_chunk(post)
    if len(post_recs) < 1 or len(set(post_recs)) != 1:
        fail("postscript records are not identical copies")
    pfields = parse_proto(post_recs[0])
    footer_offset = pfields.get(1, [None])[0]
    if len(rchunks) < 2:
        fail("no data chunks before footer")
    footer = rchunks[-1]
    data_chunks = rchunks[:-1]
    if footer_offset != footer["begin"]:
        fail(f"postscript footer_offset {footer_offset} != last simple chunk {footer['begin']}")
    footer_index = parse_footer(footer)
    if len(footer_index) != len(data_chunks):
        fail(f"footer lists {len(footer_index)} chunks, walk found {len(data_chunks)}")
    for entry, ch in zip(footer_index, data_chunks):
        if (entry["chunk_offset"], entry["decoded_size"], entry["num_records"]) != (
            ch["begin"],
            ch["decoded_size"],
            ch["num_records"],
        ):
            fail(f"footer entry {entry} disagrees with walked chunk at {ch['begin']}")
    return {
        "data_chunks": data_chunks,
        "footer_index": footer_index,
        "footer_offset": footer_offset,
        "padding_chunks": n_padding,
        "trailing_padding_chunks": n_trailing_padding,
        "postscript_magic": pfields.get(2, [None])[0],
    }


def parse_footer(footer: dict) -> list[dict]:
    recs = decode_simple_chunk(footer)
    outer = parse_proto(recs[0])
    if not isinstance(outer.get(1, [None])[0], bytes):
        fail("footer header lacks the nested ArrayRecord metadata message")
    head = parse_proto(outer[1][0])  # {1: version, 2: num_chunks, 3: num_records, 4: options}
    if head.get(1, [None])[0] != 1:
        fail(f"unsupported ArrayRecord footer version {head.get(1)}")
    num_chunks = head.get(2, [None])[0]
    num_records = head.get(3, [None])[0]
    entries = []
    for r in recs[1:]:
        f = parse_proto(r)
        entries.append(
            {
                "chunk_offset": f.get(1, [0])[0],
                "decoded_size": f.get(2, [0])[0],
                "num_records": f.get(3, [0])[0],
            }
        )
    if num_chunks != len(entries) or num_records != sum(e["num_records"] for e in entries):
        fail(f"footer header num_chunks={num_chunks} num_records={num_records} vs {len(entries)} entries")
    return entries


def read_footer_index(buf: bytes) -> list[dict]:
    """Random-access path used by verify: postscript -> footer -> chunk offsets."""
    rf = RiegeliFile(buf)
    post = rf.read_chunk(len(buf) - BLOCK)
    recs = decode_simple_chunk(post)
    off = parse_proto(recs[0]).get(1, [None])[0]
    if off is None:
        fail("postscript without footer offset")
    return parse_footer(rf.read_chunk(off))


# --------------------------------------------------------------------------
# pickle opcode walk (never executes the pickle)

_SKIP = {"MEMOIZE", "FRAME", "PUT", "BINPUT", "LONG_BINPUT"}
_BYTES = {"BINBYTES", "SHORT_BINBYTES", "BINBYTES8"}
_INTS = {"BININT", "BININT1", "BININT2"}
_STRS = {"SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8"}


def parse_episode_pickle(raw: bytes) -> dict:
    ops = [(op.name, arg) for op, arg, _pos in pickletools.genops(raw)]
    if not ops or ops[0][0] != "PROTO" or ops[-1][0] != "STOP":
        fail("record is not a framed pickle")
    sig = [(n, a) for n, a in ops if n not in _SKIP]
    if sig[1][0] != "EMPTY_DICT":
        fail("pickle top level is not a dict")
    found: dict[str, int] = {}
    for idx, (name, arg) in enumerate(sig):
        if name in _STRS and arg in ("raw_video", "sequence_length", "actions"):
            if arg in found:
                fail(f"duplicate key {arg!r} in pickle")
            found[arg] = idx
    if set(found) != {"raw_video", "sequence_length", "actions"}:
        fail(f"pickle keys {sorted(found)} != raw_video/sequence_length/actions")
    name, video = sig[found["raw_video"] + 1]
    if name not in _BYTES:
        fail(f"raw_video value opcode {name} is not a bytes opcode")
    name, seq = sig[found["sequence_length"] + 1]
    if name not in _INTS:
        fail(f"sequence_length value opcode {name} is not an int opcode")
    action_bytes = [a for n, a in sig[found["actions"] + 1 :] if n in _BYTES and len(a) > 1]
    if not action_bytes:
        fail("no actions buffer after 'actions' key")
    return {"raw_video": bytes(video), "sequence_length": int(seq), "actions_len": len(action_bytes[-1])}


def extract_frames(record: bytes) -> tuple[bytes, int, int]:
    """Return (frames, T, raw_video_len). frames = first T*12288 bytes."""
    if not record or record[0] != 0x80:
        fail("data record does not start with a pickle PROTO opcode")
    rec = parse_episode_pickle(record)
    t = rec["sequence_length"]
    video = rec["raw_video"]
    if not 1 <= t <= MAX_SEQ:
        fail(f"sequence_length {t} outside 1..{MAX_SEQ}")
    need = t * FRAME_BYTES
    if len(video) < need or len(video) % FRAME_BYTES:
        fail(f"raw_video length {len(video)} incompatible with sequence_length {t}")
    if rec["actions_len"] != 4 * t:
        fail(f"actions buffer {rec['actions_len']} bytes != 4*sequence_length {4 * t}")
    return video[:need], t, len(video)


# --------------------------------------------------------------------------
# helpers shared by build/verify


def shard_path(downloads: Path, shard: str) -> Path:
    return downloads / f"{SPLIT}_{shard}.array_record"


def sample_rel(shard: str, rec_idx: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{SPLIT}_{shard}_rec{rec_idx:03d}.bin"


def load_metadata(path: Path) -> dict[str, dict]:
    meta = json.loads(path.read_text())
    if meta.get("env") != "coinrun":
        fail("metadata.json env is not coinrun")
    out = {}
    for e in meta["episode_metadata_test"]:
        out[Path(e["path"]).stem] = e
    for shard in SHARDS:
        if shard not in out:
            fail(f"metadata.json lacks test/{shard}")
    return out


def frame_stats(frames: bytes, t: int) -> dict:
    hist = Counter(frames)
    const_frames = 0
    dup_adjacent = 0
    prev = None
    for k in range(t):
        f = frames[k * FRAME_BYTES : (k + 1) * FRAME_BYTES]
        if f.count(f[0]) == len(f):
            const_frames += 1
        if prev is not None and f == prev:
            dup_adjacent += 1
        prev = f
    return {
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "top_value_fraction": max(hist.values()) / len(frames),
        "constant_frames": const_frames,
        "identical_adjacent_frames": dup_adjacent,
    }


# --------------------------------------------------------------------------
# build


def cmd_build(a: argparse.Namespace) -> None:
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    meta = load_metadata(downloads / "metadata.json")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        for p in out_dir.glob("*.bin"):
            p.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path = Path(a.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(a.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    seq_lengths = []
    hashes: dict[str, str] = {}
    duplicates = []
    per_shard = {}
    for shard in SHARDS:
        buf = shard_path(downloads, shard).read_bytes()
        walk = walk_array_record(buf)
        rf = RiegeliFile(buf)
        shard_t = []
        for rec_idx, ch in enumerate(walk["data_chunks"]):
            if ch["num_records"] != 1:
                fail(f"{shard} chunk {rec_idx}: num_records {ch['num_records']} != 1")
            (record,) = decode_simple_chunk(ch, require_compression=ord("z"))
            frames, t, raw_len = extract_frames(record)
            if raw_len != t * FRAME_BYTES:
                print(f"note: {shard} rec {rec_idx} raw_video {raw_len} bytes trimmed to T={t}")
            st = frame_stats(frames, t)
            if st["distinct_values"] < 2:
                fail(f"{shard} rec {rec_idx}: constant sample")
            digest = hashlib.sha256(frames).hexdigest()
            rel = sample_rel(shard, rec_idx)
            if digest in hashes:
                duplicates.append({"sample": rel, "duplicate_of": hashes[digest]})
                print(f"WARNING: exact duplicate record {rel} == {hashes[digest]}")
            else:
                hashes[digest] = rel
            (data_root / rel).write_bytes(frames)
            shard_t.append(t)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(frames),
                    "value_count": len(frames),
                    "shape": [t, FRAME_H, FRAME_W, FRAME_C],
                    "axes": ["frame", "row", "column", "rgb_channel"],
                    "source_file": f"{SPLIT}/{shard}.array_record",
                    "record_index": rec_idx,
                    "chunk_offset": ch["begin"],
                    "sequence_length": t,
                    "raw_video_bytes": raw_len,
                    "sha256": digest,
                    "min": st["min"],
                    "max": st["max"],
                    "distinct_values": st["distinct_values"],
                    "constant_frames": st["constant_frames"],
                    "identical_adjacent_frames": st["identical_adjacent_frames"],
                }
            )
        m = meta[shard]
        if len(shard_t) != m["num_chunks"]:
            fail(f"{shard}: {len(shard_t)} records != metadata num_chunks {m['num_chunks']}")
        avg = sum(shard_t) / len(shard_t)
        if abs(avg - m["avg_seq_len"]) > 1e-6:
            fail(f"{shard}: mean sequence_length {avg} != metadata avg_seq_len {m['avg_seq_len']}")
        per_shard[shard] = {
            "records": len(shard_t),
            "frames": sum(shard_t),
            "mean_sequence_length": avg,
            "padding_chunks": walk["padding_chunks"],
            "footer_offset": walk["footer_offset"],
        }
        seq_lengths += shard_t
        print(f"{shard}: records={len(shard_t)} frames={sum(shard_t)} mean_T={avg:.2f}")

    with index_path.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    hist = Counter(seq_lengths)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_frames": sum(seq_lengths),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "sequence_length": {
            "min": min(seq_lengths),
            "max": max(seq_lengths),
            "mean": statistics.mean(seq_lengths),
            "median": statistics.median(seq_lengths),
            "count_full_160": hist.get(MAX_SEQ, 0),
            "count_below_160": len(seq_lengths) - hist.get(MAX_SEQ, 0),
            "histogram": {str(k): v for k, v in sorted(hist.items())},
        },
        "exact_duplicate_records": duplicates,
        "constant_frames_total": sum(r["constant_frames"] for r in rows),
        "identical_adjacent_frames_total": sum(r["identical_adjacent_frames"] for r in rows),
        "per_shard": per_shard,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: stats[k] for k in ("sample_count", "total_frames", "total_size_bytes")}))
    print("sequence_length:", json.dumps(stats["sequence_length"]))
    print(f"exact_duplicate_records={len(duplicates)}")


# --------------------------------------------------------------------------
# verify


def cmd_verify(a: argparse.Namespace) -> None:
    downloads = Path(a.downloads)
    data_root = Path(a.data_root)
    meta = load_metadata(downloads / "metadata.json")
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    expected_paths = set()
    total_bytes = 0
    seen_hashes: dict[str, str] = {}
    dup_count = 0
    for shard in SHARDS:
        buf = shard_path(downloads, shard).read_bytes()
        rf = RiegeliFile(buf)
        index = read_footer_index(buf)  # independent navigation: footer offsets
        if len(index) != meta[shard]["num_chunks"]:
            fail(f"{shard}: footer lists {len(index)} chunks, metadata {meta[shard]['num_chunks']}")
        t_sum = 0
        for rec_idx, entry in enumerate(index):
            ch = rf.read_chunk(entry["chunk_offset"])
            if ch["type"] != "r" or ch["num_records"] != 1 or ch["decoded_size"] != entry["decoded_size"]:
                fail(f"{shard} footer entry {rec_idx} does not point at a one-record simple chunk")
            (record,) = decode_simple_chunk(ch, require_compression=ord("z"))
            frames, t, raw_len = extract_frames(record)
            rel = sample_rel(shard, rec_idx)
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"missing index row for {rel}")
            path = data_root / rel
            on_disk = path.read_bytes()
            if on_disk != frames:
                fail(f"{rel}: sample bytes differ from re-decoded raw_video")
            want = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": t * FRAME_BYTES,
                "value_count": t * FRAME_BYTES,
                "sequence_length": t,
                "shape": [t, FRAME_H, FRAME_W, FRAME_C],
                "chunk_offset": entry["chunk_offset"],
                "sha256": hashlib.sha256(on_disk).hexdigest(),
                "raw_video_bytes": raw_len,
            }
            for k, v in want.items():
                if row.get(k) != v:
                    fail(f"{rel}: index field {k}={row.get(k)!r} expected {v!r}")
            if path.stat().st_size != row["sample_size_bytes"]:
                fail(f"{rel}: file size mismatch")
            lo, hi = min(on_disk), max(on_disk)
            if (lo, hi) != (row["min"], row["max"]):
                fail(f"{rel}: min/max mismatch")
            if lo == hi:
                fail(f"{rel}: constant sample")
            if len(set(on_disk)) < 16:
                fail(f"{rel}: degenerate sample with {len(set(on_disk))} distinct values")
            if row["sha256"] in seen_hashes:
                dup_count += 1
                print(f"WARNING: exact duplicate {rel} == {seen_hashes[row['sha256']]}")
            seen_hashes.setdefault(row["sha256"], rel)
            t_sum += t
            total_bytes += len(on_disk)
        avg = t_sum / len(index)
        if abs(avg - meta[shard]["avg_seq_len"]) > 1e-6:
            fail(f"{shard}: mean sequence_length {avg} != metadata {meta[shard]['avg_seq_len']}")
        print(f"{shard}: verified records={len(index)} frames={t_sum}")
    if set(by_path) != expected_paths:
        fail(f"index has extra rows: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk_files = {
        f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}"
        for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")
    }
    if on_disk_files != expected_paths:
        fail("sample directory contents differ from the index")
    if a.expect_samples is not None and len(rows) != a.expect_samples:
        fail(f"sample_count {len(rows)} != manifest {a.expect_samples}")
    if a.expect_bytes is not None and total_bytes != a.expect_bytes:
        fail(f"total_size_bytes {total_bytes} != manifest {a.expect_bytes}")
    print(f"verify ok samples={len(rows)} total_bytes={total_bytes} exact_duplicates={dup_count}")


# --------------------------------------------------------------------------
# self-test on a synthetic ArrayRecord file


def _chunk_bytes(ctype: str, nrec: int, data: bytes, decoded: int) -> bytes:
    return struct.pack("<QQQQQ", 0xA5A5, len(data), 0x5A5A, ord(ctype) | (nrec << 8), decoded) + data


def _simple_chunk(records: list[bytes], comp: int) -> tuple[bytes, int]:
    sizes = b"".join(write_varint(len(r)) for r in records)
    values = b"".join(records)
    if comp == ord("z"):
        sizes_b = write_varint(len(sizes)) + zstd_compress(sizes)
        values_b = write_varint(len(values)) + zstd_compress(values)
    else:
        sizes_b, values_b = sizes, values
    return bytes([comp]) + write_varint(len(sizes_b)) + sizes_b + values_b, len(values)


def _proto(fields: list[tuple[int, object]]) -> bytes:
    out = bytearray()
    for f, v in fields:
        if isinstance(v, bytes):
            out += write_varint((f << 3) | 2) + write_varint(len(v)) + v
        else:
            out += write_varint(f << 3) + write_varint(v)
    return bytes(out)


class _Writer:
    def __init__(self):
        self.buf = bytearray()

    def pos(self) -> int:
        return len(self.buf)

    def put_chunk(self, chunk: bytes, nrec: int = 0) -> int:
        begin = self.pos()
        end = add_with_overhead(begin, len(chunk))
        i = 0
        p = begin
        while i < len(chunk):
            if p % BLOCK == 0:
                self.buf += struct.pack("<QQQ", 0xB10C, p - begin, end - p)
                p += BLOCK_HEADER
                continue
            take = min(len(chunk) - i, BLOCK - p % BLOCK)
            self.buf += chunk[i : i + take]
            i += take
            p += take
        return begin


def build_synthetic(records: list[bytes], pad_trailing: bool = True) -> tuple[bytes, list[int]]:
    w = _Writer()
    w.put_chunk(_chunk_bytes("s", 0, b"", 0))
    offsets = []
    footer_entries = []
    for r in records:
        data, dec = _simple_chunk([r], ord("z"))
        offsets.append(w.put_chunk(_chunk_bytes("r", 1, data, dec)))
        footer_entries.append(_proto([(1, offsets[-1]), (2, dec), (3, 1)]))
    head = _proto([(1, _proto([(1, 1), (2, len(records)), (3, len(records)), (4, b"group_size:1,zstd:3")]))])
    fdata, fdec = _simple_chunk([head] + footer_entries, ord("z"))
    footer_off = w.put_chunk(_chunk_bytes("r", len(records) + 1, fdata, fdec))
    # padding chunk up to the next block boundary (needs room for its header)
    begin = w.pos()
    target = ((begin + CHUNK_HEADER + BLOCK_HEADER) // BLOCK + 1) * BLOCK
    pad_len = 0
    while add_with_overhead(begin, CHUNK_HEADER + pad_len) < target:
        pad_len += 1
    w.put_chunk(_chunk_bytes("p", 0, bytes(pad_len), 0))
    assert w.pos() == target, (w.pos(), target)
    post = _proto([(1, footer_off), (2, 0x71930E704FDAE05E)])
    pdata, pdec = _simple_chunk([post] * 3, 0)
    w.put_chunk(_chunk_bytes("r", 3, pdata, pdec))
    if pad_trailing:
        # as in the real shards: one padding chunk filling the final block
        rest = BLOCK - len(w.buf) % BLOCK
        w.put_chunk(_chunk_bytes("p", 0, bytes(rest - CHUNK_HEADER), 0))
        assert len(w.buf) % BLOCK == 0
    return bytes(w.buf), offsets


def _fake_record(t: int, raw_frames: int, rng: random.Random) -> tuple[bytes, bytes]:
    # sprite-like content: random palette blocks, so zstd keeps it multi-block
    video = bytearray()
    for _ in range(raw_frames):
        frame = bytearray(rng.getrandbits(8) for _ in range(256)) * (FRAME_BYTES // 256)
        for _k in range(64):
            frame[rng.randrange(FRAME_BYTES)] = rng.getrandbits(8)
        video += frame
    video = bytes(video)
    rec = pickle.dumps(
        {"raw_video": video, "sequence_length": t, "actions": bytes(4 * t)}, protocol=4
    )
    return rec, video[: t * FRAME_BYTES]


def _expect_fail(fn, label: str) -> None:
    try:
        fn()
    except FormatError:
        print(f"  negative case ok: {label}")
        return
    raise AssertionError(f"negative case not detected: {label}")


def cmd_selftest(_a: argparse.Namespace) -> None:
    rng = random.Random(1234)
    specs = [(160, 160), (43, 43), (7, 9), (160, 160), (1, 1), (120, 120)]
    recs, expect = [], []
    for t, n in specs:
        r, v = _fake_record(t, n, rng)
        recs.append(r)
        expect.append((v, t))
    buf, offsets = build_synthetic(recs)
    walk = walk_array_record(buf)
    assert len(walk["data_chunks"]) == len(specs)
    spanning = sum(1 for ch in walk["data_chunks"] if ch["begin"] // BLOCK != (ch["end"] - 1) // BLOCK)
    assert spanning >= 2, f"synthetic chunks do not span block boundaries ({spanning})"
    for ch, off, (v, t) in zip(walk["data_chunks"], offsets, expect):
        assert ch["begin"] == off
        (rec,) = decode_simple_chunk(ch, require_compression=ord("z"))
        frames, tt, _raw = extract_frames(rec)
        assert tt == t and frames == v
    idx = read_footer_index(buf)
    assert [e["chunk_offset"] for e in idx] == offsets
    print(f"  positive case ok: {len(specs)} records, {spanning} block-spanning chunks, footer index matches")

    # the real pickle layout: actions as a numpy-style reduce with BINBYTES
    def corrupt_block_header():
        b = bytearray(buf)
        struct.pack_into("<Q", b, BLOCK + 16, 12345)
        walk_array_record(bytes(b))

    def bad_compression():
        ch = dict(walk["data_chunks"][0])
        ch["data"] = b"b" + ch["data"][1:]
        decode_simple_chunk(ch, require_compression=ord("z"))

    def bad_length():
        rec = pickle.dumps({"raw_video": bytes(100), "sequence_length": 3, "actions": bytes(12)}, protocol=4)
        extract_frames(rec)

    def bad_actions():
        rec = pickle.dumps(
            {"raw_video": bytes(FRAME_BYTES * 2), "sequence_length": 2, "actions": bytes(4)}, protocol=4
        )
        extract_frames(rec)

    def truncated():
        walk_array_record(buf[: len(buf) - BLOCK])

    def dirty_trailing_padding():
        b = bytearray(buf)
        b[-1] = 1
        walk_array_record(bytes(b))

    def bad_footer():
        b = bytearray(buf)
        # break postscript footer offset by rewriting the postscript chunk
        post_begin = len(b) - BLOCK
        w = _Writer()
        w.buf = bytearray(b[:post_begin])
        post = _proto([(1, 64), (2, 1)])
        pdata, pdec = _simple_chunk([post] * 3, 0)
        w.put_chunk(_chunk_bytes("r", 3, pdata, pdec))
        w.put_chunk(_chunk_bytes("p", 0, bytes(BLOCK - len(w.buf) % BLOCK - CHUNK_HEADER), 0))
        try:
            walk_array_record(bytes(w.buf))
        except FormatError as e:
            if "footer_offset" not in str(e):
                raise AssertionError(f"bad_footer failed for the wrong reason: {e}")
            raise

    for fn, label in [
        (corrupt_block_header, "block header next pointer"),
        (bad_compression, "non-zstd compression byte"),
        (bad_length, "raw_video length vs sequence_length"),
        (bad_actions, "actions length vs sequence_length"),
        (truncated, "truncated file"),
        (dirty_trailing_padding, "non-zero trailing padding after postscript"),
        (bad_footer, "postscript footer offset"),
    ]:
        _expect_fail(fn, label)
    print("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--expect-samples", type=int)
            p.add_argument("--expect-bytes", type=int)
    a = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)
    except FormatError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
