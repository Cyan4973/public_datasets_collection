#!/usr/bin/env python3
"""Decode AudioSet v1 released VGGish embeddings from a byte prefix of features.tar.gz.

Pure standard library. The pipeline is:

  gzip prefix --zlib.decompressobj(31)--> ustar stream --512-byte header walk-->
  audioset_v1_embeddings/<split>/<XX>.tfrecord members --TFRecord framing with
  masked CRC32C checks--> tf.SequenceExample protobuf --wire walk-->
  feature_lists["audio_embedding"]: one 128-byte bytes_list value per second.

One emitted sample = one SequenceExample (one labelled 10-s YouTube segment):
the uint8 embedding frames in time order, frames x 128 values.

The tar member order of the pinned object is eval/, bal_train/, unbal_train/.
The walk keeps only regular members of the kept splits and stops at the first
header that belongs to a different split (unbal_train). It never decodes a
member whose bytes are not wholly present in the prefix: if the prefix ends
before the stop header, the run fails.

Subcommands:
  scan   <prefix.tar.gz>                 validate the prefix reaches the stop header
  build  --data-dir D --prefix P ...     emit samples, index and segment metadata
  selftest                               synthetic round trip
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tarfile
import time
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "google_audioset_vggish_embeddings_u8"
SERIES_ID = "audioset_vggish_audio_embedding_u8"
TOP_DIR = "audioset_v1_embeddings"
KEPT_SPLITS = ("eval", "bal_train")
STOP_SPLIT = "unbal_train"
EMBED_DIM = 128
FEATURE_LIST_KEY = b"audio_embedding"
CHUNK = 1 << 20

# ---------------------------------------------------------------- CRC32C


def _crc32c_table() -> list[int]:
    poly = 0x82F63B78
    table = []
    for n in range(256):
        c = n
        for _ in range(8):
            c = (c >> 1) ^ poly if c & 1 else c >> 1
        table.append(c)
    return table


_CRC_TABLE = _crc32c_table()


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    table = _CRC_TABLE
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def masked_crc(data: bytes) -> int:
    crc = crc32c(data)
    return (((crc >> 15) | (crc << 17)) + 0xA282EAD8) & 0xFFFFFFFF


# ---------------------------------------------------------------- tar walk


class PrefixTruncated(Exception):
    pass


def _octal(field: bytes) -> int:
    text = field.split(b"\0", 1)[0].strip()
    return int(text, 8) if text else 0


def iter_prefix_members(prefix_path: Path, log=None):
    """Yield (ordinal, split, member_name, data) for whole kept tfrecord members.

    Stops at the first header of STOP_SPLIT. Raises PrefixTruncated if the
    compressed prefix runs out before that header is reached.
    """
    decomp = zlib.decompressobj(31)
    buf = bytearray()
    ordinal = 0
    seen_splits: list[str] = []
    with open(prefix_path, "rb") as handle:
        eof = False

        def fill(n: int) -> bool:
            nonlocal eof
            while len(buf) < n and not eof:
                chunk = handle.read(CHUNK)
                if not chunk:
                    eof = True
                    break
                buf.extend(decomp.decompress(chunk))
            return len(buf) >= n

        while True:
            if not fill(512):
                raise PrefixTruncated(f"prefix ended inside a tar header after {ordinal} kept members")
            header = bytes(buf[:512])
            del buf[:512]
            if header == b"\0" * 512:
                raise ValueError("unexpected end-of-archive block before the stop split")
            stored = _octal(header[148:156])
            computed = sum(header[:148]) + 8 * 32 + sum(header[156:512])
            if stored != computed:
                raise ValueError(f"tar header checksum mismatch after member {ordinal}")
            if header[257:262] != b"ustar":
                raise ValueError("tar header is not ustar")
            name = header[:100].split(b"\0", 1)[0].decode("utf-8")
            pre = header[345:500].split(b"\0", 1)[0].decode("utf-8")
            full = f"{pre}/{name}" if pre else name
            size = _octal(header[124:136])
            typeflag = header[156:157]
            if typeflag not in (b"0", b"\0", b"5"):
                raise ValueError(f"unsupported tar member type {typeflag!r} for {full}")
            parts = full.rstrip("/").split("/")
            if parts[0] != TOP_DIR:
                raise ValueError(f"unexpected tar path {full}")
            split = parts[1] if len(parts) > 1 else ""
            if split == STOP_SPLIT:
                if log:
                    log(f"stop_header member={full} splits_seen={seen_splits}")
                return
            if split and split not in seen_splits:
                if split not in KEPT_SPLITS:
                    raise ValueError(f"unexpected split directory {split!r} before {STOP_SPLIT}")
                expected = KEPT_SPLITS[len(seen_splits)] if len(seen_splits) < len(KEPT_SPLITS) else None
                if split != expected:
                    raise ValueError(f"split order {seen_splits + [split]} differs from {list(KEPT_SPLITS)}")
                seen_splits.append(split)
                if log:
                    log(f"split_start split={split} member_ordinal={ordinal}")
            padded = (size + 511) // 512 * 512
            if typeflag == b"5":
                if size:
                    raise ValueError(f"directory member with size {size}: {full}")
                continue
            if len(parts) != 3 or not parts[2].endswith(".tfrecord"):
                raise ValueError(f"unexpected regular member {full}")
            if not fill(padded):
                raise PrefixTruncated(f"prefix ended inside member {full}")
            data = bytes(buf[:size])
            del buf[:padded]
            yield ordinal, split, full, data
            ordinal += 1


# ---------------------------------------------------------------- TFRecord


def iter_tfrecords(data: bytes, member: str):
    pos = 0
    n = len(data)
    while pos < n:
        if pos + 12 > n:
            raise ValueError(f"{member}: truncated TFRecord length header at {pos}")
        length_bytes = data[pos:pos + 8]
        (length,) = struct.unpack("<Q", length_bytes)
        (len_crc,) = struct.unpack("<I", data[pos + 8:pos + 12])
        if masked_crc(length_bytes) != len_crc:
            raise ValueError(f"{member}: TFRecord length CRC mismatch at {pos}")
        start = pos + 12
        end = start + length
        if end + 4 > n:
            raise ValueError(f"{member}: truncated TFRecord body at {pos}")
        body = data[start:end]
        (body_crc,) = struct.unpack("<I", data[end:end + 4])
        if masked_crc(body) != body_crc:
            raise ValueError(f"{member}: TFRecord data CRC mismatch at {pos}")
        yield body
        pos = end + 4


# ---------------------------------------------------------------- protobuf


def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def iter_fields(buf: bytes):
    """Yield (field_number, wire_type, value) where value is int or bytes."""
    pos = 0
    n = len(buf)
    while pos < n:
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 7
        if field == 0:
            raise ValueError("protobuf field number 0")
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 1:
            if pos + 8 > n:
                raise ValueError("truncated fixed64")
            value = buf[pos:pos + 8]
            pos += 8
        elif wire == 2:
            length, pos = _varint(buf, pos)
            if pos + length > n:
                raise ValueError("truncated length-delimited field")
            value = buf[pos:pos + length]
            pos += length
        elif wire == 5:
            if pos + 4 > n:
                raise ValueError("truncated fixed32")
            value = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError(f"unsupported wire type {wire}")
        yield field, wire, value


def parse_feature(buf: bytes) -> tuple[str, list]:
    """tf.Feature: oneof bytes_list=1, float_list=2, int64_list=3."""
    kind = None
    values: list = []
    for field, wire, value in iter_fields(buf):
        if wire != 2 or field not in (1, 2, 3):
            raise ValueError(f"unexpected tf.Feature field {field}/{wire}")
        if kind is not None:
            raise ValueError("tf.Feature has more than one list")
        kind = {1: "bytes", 2: "float", 3: "int64"}[field]
        for f2, w2, v2 in iter_fields(value):
            if f2 != 1:
                raise ValueError(f"unexpected list field {f2}")
            if kind == "bytes":
                if w2 != 2:
                    raise ValueError("bytes_list value with wrong wire type")
                values.append(bytes(v2))
            elif kind == "float":
                if w2 == 5:
                    values.append(struct.unpack("<f", v2)[0])
                elif w2 == 2:
                    if len(v2) % 4:
                        raise ValueError("packed float_list length not a multiple of 4")
                    values.extend(struct.unpack(f"<{len(v2) // 4}f", v2))
                else:
                    raise ValueError("float_list value with wrong wire type")
            else:
                if w2 == 0:
                    values.append(v2)
                elif w2 == 2:
                    p = 0
                    while p < len(v2):
                        v, p = _varint(v2, p)
                        values.append(v)
                else:
                    raise ValueError("int64_list value with wrong wire type")
    if kind is None:
        raise ValueError("empty tf.Feature")
    values = [v - (1 << 64) if kind == "int64" and v >= 1 << 63 else v for v in values]
    return kind, values


def _map_entries(buf: bytes):
    """Entries of map<string, Message> stored as repeated field 1 (key=1, value=2)."""
    for field, wire, value in iter_fields(buf):
        if field != 1 or wire != 2:
            raise ValueError(f"unexpected map container field {field}/{wire}")
        key = None
        val = None
        for f2, w2, v2 in iter_fields(value):
            if w2 != 2 or f2 not in (1, 2):
                raise ValueError(f"unexpected map entry field {f2}/{w2}")
            if f2 == 1:
                key = bytes(v2)
            else:
                val = bytes(v2)
        if key is None:
            raise ValueError("map entry without key")
        yield key, (val if val is not None else b"")


def parse_sequence_example(buf: bytes) -> dict:
    context: dict[str, tuple[str, list]] = {}
    feature_lists: dict[str, list[tuple[str, list]]] = {}
    for field, wire, value in iter_fields(buf):
        if wire != 2 or field not in (1, 2):
            raise ValueError(f"unexpected SequenceExample field {field}/{wire}")
        if field == 1:
            for key, val in _map_entries(value):
                context[key.decode("utf-8")] = parse_feature(val)
        else:
            for key, val in _map_entries(value):
                frames = []
                for f3, w3, v3 in iter_fields(val):
                    if f3 != 1 or w3 != 2:
                        raise ValueError(f"unexpected FeatureList field {f3}/{w3}")
                    frames.append(parse_feature(v3))
                feature_lists[key.decode("utf-8")] = frames
    return {"context": context, "feature_lists": feature_lists}


def decode_segment(record: bytes, member: str, index: int) -> tuple[bytes, dict]:
    parsed = parse_sequence_example(record)
    frames = parsed["feature_lists"].get(FEATURE_LIST_KEY.decode())
    if not frames:
        raise ValueError(f"{member}#{index}: missing or empty feature_lists/audio_embedding")
    out = bytearray()
    for t, (kind, values) in enumerate(frames):
        if kind != "bytes" or len(values) != 1 or len(values[0]) != EMBED_DIM:
            raise ValueError(
                f"{member}#{index}: frame {t} is {kind} x{len(values)} "
                f"len={len(values[0]) if values and kind == 'bytes' else 'n/a'}, expected one {EMBED_DIM}-byte value"
            )
        out += values[0]
    ctx = parsed["context"]
    meta: dict = {"frames": len(frames)}
    for key in ("video_id", "start_time_seconds", "end_time_seconds", "labels"):
        if key not in ctx:
            raise ValueError(f"{member}#{index}: context lacks {key}")
    meta["video_id"] = ctx["video_id"][1][0].decode("ascii")
    meta["start_time_seconds"] = ctx["start_time_seconds"][1][0]
    meta["end_time_seconds"] = ctx["end_time_seconds"][1][0]
    meta["labels"] = list(ctx["labels"][1])
    extra = sorted(set(ctx) - {"video_id", "start_time_seconds", "end_time_seconds", "labels"})
    if extra:
        meta["extra_context_keys"] = extra
    other_lists = sorted(set(parsed["feature_lists"]) - {FEATURE_LIST_KEY.decode()})
    if other_lists:
        raise ValueError(f"{member}#{index}: unexpected feature lists {other_lists}")
    return bytes(out), meta


# ---------------------------------------------------------------- commands


def resolve_data_dir(repo_root: Path, data_dir: str) -> Path:
    path = Path(data_dir)
    return path if path.is_absolute() else repo_root / path


def cmd_scan(prefix: Path) -> int:
    counts: dict[str, int] = {}
    records = 0
    t0 = time.time()
    try:
        for _, split, member, data in iter_prefix_members(prefix, log=lambda m: print(m, flush=True)):
            counts[split] = counts.get(split, 0) + 1
            # Light framing check only (length fields); CRCs are checked in build.
            pos = 0
            while pos < len(data):
                (length,) = struct.unpack("<Q", data[pos:pos + 8])
                pos += 16 + length
                records += 1
            if pos != len(data):
                raise ValueError(f"{member}: TFRecord framing does not end at member end")
    except PrefixTruncated as exc:
        print(f"FATAL: {exc}; the prefix does not reach the {STOP_SPLIT} header", file=sys.stderr)
        return 1
    if tuple(counts) != KEPT_SPLITS:
        print(f"FATAL: kept splits {list(counts)} != {list(KEPT_SPLITS)}", file=sys.stderr)
        return 1
    print(f"scan_ok members={counts} records={records} seconds={time.time() - t0:.1f}")
    return 0


def cmd_build(repo_root: Path, data_dir: str, prefix_rel: str) -> int:
    root = resolve_data_dir(repo_root, data_dir)
    prefix = root / prefix_rel
    samples_root = root / "samples" / DATASET_ID
    series_dir = samples_root / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    if samples_root.exists():
        shutil.rmtree(samples_root)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_tmp = index_dir / "samples.jsonl.tmp"
    meta_tmp = filtered_dir / "segments.jsonl.tmp"
    stats = {
        "members": {s: 0 for s in KEPT_SPLITS},
        "segments": {s: 0 for s in KEPT_SPLITS},
        "values": 0,
        "frame_histogram": {},
        "byte_histogram": [0] * 256,
    }
    aggregate = hashlib.sha256()
    seen_keys: set[tuple[str, float]] = set()
    t0 = time.time()
    for split in KEPT_SPLITS:
        (series_dir / split).mkdir()
    with open(index_tmp, "w", encoding="utf-8") as index_out, open(meta_tmp, "w", encoding="utf-8") as meta_out:
        for ordinal, split, member, data in iter_prefix_members(prefix, log=lambda m: print(m, flush=True)):
            stats["members"][split] += 1
            shard = member.rsplit("/", 1)[1][: -len(".tfrecord")]
            for rec_index, record in enumerate(iter_tfrecords(data, member)):
                values, meta = decode_segment(record, member, rec_index)
                key = (meta["video_id"], meta["start_time_seconds"])
                if key in seen_keys:
                    raise ValueError(f"duplicate segment {key} in {member}")
                seen_keys.add(key)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{split}/{ordinal:05d}_{rec_index:03d}.bin"
                with open(root / rel, "wb") as out:
                    out.write(values)
                digest = hashlib.sha256(values).hexdigest()
                aggregate.update(rel.encode() + b"\0" + digest.encode() + b"\n")
                n = len(values)
                stats["segments"][split] += 1
                stats["values"] += n
                fh = stats["frame_histogram"]
                fh[str(meta["frames"])] = fh.get(str(meta["frames"]), 0) + 1
                hist = stats["byte_histogram"]
                for value, count in Counter(values).items():
                    hist[value] += count
                index_out.write(json.dumps({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": n,
                    "value_count": n,
                    "sample_shape": [meta["frames"], EMBED_DIM],
                    "split": split,
                    "sha256": digest,
                }, separators=(",", ":")) + "\n")
                meta_out.write(json.dumps({
                    "sample_path": rel,
                    "split": split,
                    "tar_member": member,
                    "tfrecord_shard": shard,
                    "record_index": rec_index,
                    **meta,
                }, separators=(",", ":")) + "\n")
            if (ordinal + 1) % 1000 == 0:
                print(f"progress members={ordinal + 1} segments={sum(stats['segments'].values())} "
                      f"seconds={time.time() - t0:.0f}", flush=True)
    for split in KEPT_SPLITS:
        if stats["members"][split] == 0 or stats["segments"][split] == 0:
            raise ValueError(f"split {split} produced no segments")
    os.replace(index_tmp, index_dir / "samples.jsonl")
    os.replace(meta_tmp, filtered_dir / "segments.jsonl")
    total_segments = sum(stats["segments"].values())
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": total_segments,
        "total_size_bytes": stats["values"],
        "members": stats["members"],
        "segments": stats["segments"],
        "frame_histogram": dict(sorted(stats["frame_histogram"].items(), key=lambda kv: int(kv[0]))),
        "zero_fraction": stats["byte_histogram"][0] / stats["values"],
        "max_fraction": stats["byte_histogram"][255] / stats["values"],
        "distinct_values": sum(1 for c in stats["byte_histogram"] if c),
        "aggregate_sha256": aggregate.hexdigest(),
        "build_seconds": round(time.time() - t0, 1),
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


# ---------------------------------------------------------------- self-test


def _enc_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ld(field: int, payload: bytes) -> bytes:
    return _enc_varint(field << 3 | 2) + _enc_varint(len(payload)) + payload


def synth_sequence_example(video_id: str, start: float, labels: list[int], frames: list[bytes], packed: bool = True) -> bytes:
    def feature_bytes(vals):
        return _ld(1, b"".join(_ld(1, v) for v in vals))

    def feature_float(vals):
        if packed:
            return _ld(2, _ld(1, struct.pack(f"<{len(vals)}f", *vals)))
        return _ld(2, b"".join(_enc_varint(1 << 3 | 5) + struct.pack("<f", v) for v in vals))

    def feature_int(vals):
        if packed:
            return _ld(3, _ld(1, b"".join(_enc_varint(v) for v in vals)))
        return _ld(3, b"".join(_enc_varint(1 << 3 | 0) + _enc_varint(v) for v in vals))

    def entry(key: str, val: bytes) -> bytes:
        return _ld(1, _ld(1, key.encode()) + _ld(2, val))

    context = (entry("video_id", feature_bytes([video_id.encode()]))
               + entry("labels", feature_int(labels))
               + entry("start_time_seconds", feature_float([start]))
               + entry("end_time_seconds", feature_float([start + 10.0])))
    flist = b"".join(_ld(1, feature_bytes([f])) for f in frames)
    lists = entry("audio_embedding", flist)
    return _ld(1, context) + _ld(2, lists)


def synth_tfrecord(records: list[bytes]) -> bytes:
    out = bytearray()
    for r in records:
        length = struct.pack("<Q", len(r))
        out += length + struct.pack("<I", masked_crc(length)) + r + struct.pack("<I", masked_crc(r))
    return bytes(out)


def synth_prefix(path: Path) -> list[bytes]:
    """Write a gzip-truncated tar with eval, bal_train, then unbal_train; return expected samples."""
    import random

    rng = random.Random(7)
    expected = []
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        def add_dir(name):
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            tar.addfile(info)

        def add_file(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

        add_dir(TOP_DIR + "/")
        for split, shards in (("eval", 3), ("bal_train", 2), ("unbal_train", 3)):
            add_dir(f"{TOP_DIR}/{split}/")
            for s in range(shards):
                recs = []
                for r in range(rng.randint(1, 4)):
                    nf = rng.choice([10, 10, 10, 7, 2])
                    frames = [bytes(rng.randrange(256) for _ in range(EMBED_DIM)) for _ in range(nf)]
                    recs.append(synth_sequence_example(f"v{split}{s}{r}", 30.0 * r, [r, 5, 300], frames, packed=bool(r % 2)))
                    if split != STOP_SPLIT:
                        expected.append(b"".join(frames))
                add_file(f"{TOP_DIR}/{split}/{chr(65 + s)}x.tfrecord", synth_tfrecord(recs))
    gz = zlib.compressobj(6, zlib.DEFLATED, 31)
    blob = gz.compress(raw.getvalue()) + gz.flush()
    path.write_bytes(blob[: len(blob) - 300])  # truncate inside unbal_train
    return expected


def cmd_selftest(workdir: Path) -> int:
    assert crc32c(b"123456789") == 0xE3069283, hex(crc32c(b"123456789"))
    workdir.mkdir(parents=True, exist_ok=True)
    prefix = workdir / "synthetic_prefix.tar.gz"
    expected = synth_prefix(prefix)
    got = []
    for _, split, member, data in iter_prefix_members(prefix):
        for i, rec in enumerate(iter_tfrecords(data, member)):
            values, meta = decode_segment(rec, member, i)
            assert meta["labels"] == [i, 5, 300], meta
            assert meta["end_time_seconds"] - meta["start_time_seconds"] == 10.0
            got.append(values)
    assert got == expected, (len(got), len(expected))
    # Truncation inside a kept split must fail.
    blob = prefix.read_bytes()
    short = workdir / "short.tar.gz"
    short.write_bytes(blob[: len(blob) // 3])
    try:
        for _ in iter_prefix_members(short):
            pass
    except PrefixTruncated:
        pass
    else:
        raise AssertionError("truncated prefix was not rejected")
    # Corrupted CRC must fail.
    rec = synth_tfrecord([synth_sequence_example("x", 0.0, [1], [bytes(EMBED_DIM)])])
    bad = rec[:-1] + bytes([rec[-1] ^ 1])
    try:
        list(iter_tfrecords(bad, "bad"))
    except ValueError:
        pass
    else:
        raise AssertionError("bad CRC was not rejected")
    # Wrong frame width must fail.
    rec = synth_sequence_example("x", 0.0, [1], [bytes(EMBED_DIM), bytes(EMBED_DIM - 1)])
    try:
        decode_segment(rec, "bad", 0)
    except ValueError:
        pass
    else:
        raise AssertionError("short frame was not rejected")
    print(f"selftest_ok segments={len(got)} values={sum(map(len, got))}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan")
    p.add_argument("prefix", type=Path)
    p = sub.add_parser("build")
    p.add_argument("--repo-root", type=Path, required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--prefix", required=True, help="prefix path relative to DATA_DIR")
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "scan":
        return cmd_scan(args.prefix)
    if args.cmd == "build":
        return cmd_build(args.repo_root, args.data_dir, args.prefix)
    return cmd_selftest(args.workdir)


if __name__ == "__main__":
    sys.exit(main())
