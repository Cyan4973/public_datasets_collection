#!/usr/bin/env python3
"""Decode the 22 SparseGPT 2:4-pruned MLP down_proj float16 weight tensors of
RedHatAI/TinyLlama-1.1B-Chat-v1.0-pruned2.4 from byte ranges of the pinned
pytorch_model.bin (torch ZIP serialization), without downloading the full
2.2 GB checkpoint.

download.sh fetches, with ranged curl requests only:
  ranges/zip_tail.bin            last TAIL_BYTES bytes of the file (EOCD,
                                 ZIP64 EOCD + locator, central directory)
  ranges/member__<name>.bin      one complete ZIP member record each:
                                 bytes [local header offset, next local header
                                 offset) = local header + stored data + data
                                 descriptor
This script plans those ranges (from the central directory and data.pkl) and
decodes them. Pure standard library. data.pkl is parsed with a restricted
Unpickler whose find_class whitelists only collections.OrderedDict,
torch._utils._rebuild_tensor_v2 and torch.HalfStorage; every other global
raises. No torch or model code is imported or executed.

Subcommands:
  plan-meta     --download-dir D     ranges for data.pkl and byteorder members
  plan-tensors  --download-dir D     ranges for the 22 down_proj storages
  validate      --download-dir D     (called by download.sh)
  build         --download-dir D --samples-dir S --index I --stats F
  verify        --download-dir D --samples-dir S --index I --stats F --manifest M
  selftest                           synthetic torch-zip round trip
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
import pickle
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "hf_redhatai_tinyllama_pruned24_down_proj_f16"
SERIES_ID = "tinyllama_pruned24_mlp_down_proj_weight_f16"

MODEL_BYTES = 2200164718
TAIL_BYTES = 65536
EXPECTED_ENTRIES = 205
EXPECTED_CD_OFFSET = 2200150776
EXPECTED_CD_SIZE = 13844
DATA_PKL_SIZE = 27780
DATA_PKL_SHA256 = "0a9855820bbac04faff235b7c8cef7f957f42060169a42738222dbf3efd9b8be"
EXPECTED_STATE_DICT_ENTRIES = 201

NUM_LAYERS = 22
HIDDEN = 2048
FFN = 5632
SHAPE = (HIDDEN, FFN)  # [out_features, in_features]; 2:4 groups run along in_features
NUMEL = HIDDEN * FFN
KEY_RE = re.compile(r"^model\.layers\.(\d+)\.mlp\.down_proj\.weight$")
EXPECTED_VALUES = NUM_LAYERS * NUMEL
MIN_DISTINCT_CODES = 1000

# The six 2-of-4 zero masks as little-endian uint32 views of four 0/1 bytes.
VALID_MASKS = {}
for _a in range(4):
    for _b in range(_a + 1, 4):
        VALID_MASKS[(1 << (8 * _a)) | (1 << (8 * _b))] = "".join("0" if i in (_a, _b) else "x" for i in range(4))

assert sys.byteorder == "little", "this script assumes a little-endian host"


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


# ------------------------------------------------------------- ZIP structure

def parse_central_directory(tail: bytes, tail_base: int, file_size: int,
                            pins: bool = True) -> tuple[dict[str, dict], int]:
    """Parse EOCD (+ ZIP64 EOCD/locator) and the central directory from the
    tail bytes, which start at absolute file offset tail_base.

    Returns ({name: entry}, cd_offset). entry: lho, size, crc, flags, end
    (absolute offset one past the member record = next lho or cd_offset)."""
    if tail_base + len(tail) != file_size:
        die("tail range does not end at end of file")
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(tail):
        die("ZIP end-of-central-directory record not found")
    (_, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len) = struct.unpack(
        "<4sHHHHIIH", tail[pos:pos + 22])
    if pos + 22 + comment_len != len(tail):
        die("trailing bytes after EOCD")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        die("multi-disk ZIP not supported")
    loc = pos - 20
    if loc >= 0 and tail[loc:loc + 4] == b"PK\x06\x07":
        (_, _, z64_off, ndisks) = struct.unpack("<4sIQI", tail[loc:loc + 20])
        zrel = z64_off - tail_base
        if ndisks != 1 or zrel < 0 or tail[zrel:zrel + 4] != b"PK\x06\x06":
            die("bad ZIP64 end-of-central-directory locator")
        (_, _, _, _, _, _, n64_disk, n64_total, cd64_size, cd64_off) = struct.unpack(
            "<4sQHHIIQQQQ", tail[zrel:zrel + 56])
        for classic, big, sentinel in ((n_total, n64_total, 0xFFFF), (cd_size, cd64_size, 0xFFFFFFFF),
                                       (cd_off, cd64_off, 0xFFFFFFFF)):
            if classic != sentinel and classic != big:
                die("ZIP64 EOCD disagrees with classic EOCD")
        n_total, cd_size, cd_off = n64_total, cd64_size, cd64_off
        cd_end = z64_off
    else:
        cd_end = tail_base + pos
    if cd_off + cd_size != cd_end:
        die("central directory does not end at (ZIP64) EOCD")
    if pins and (n_total, cd_off, cd_size) != (EXPECTED_ENTRIES, EXPECTED_CD_OFFSET, EXPECTED_CD_SIZE):
        die(f"central directory geometry changed: entries={n_total} offset={cd_off} size={cd_size}")
    rel = cd_off - tail_base
    if rel < 0:
        die("central directory not inside the fetched tail")
    cd = tail[rel:rel + cd_size]
    entries: dict[str, dict] = {}
    p = 0
    for _ in range(n_total):
        if cd[p:p + 4] != b"PK\x01\x02":
            die(f"bad central directory signature at {cd_off + p}")
        (_, _, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nlen].decode("utf-8")
        extra = cd[p + 46 + nlen:p + 46 + nlen + elen]
        i = 0
        while i + 4 <= len(extra):  # ZIP64 extended information extra field
            hid, hlen = struct.unpack("<HH", extra[i:i + 4])
            body, j = extra[i + 4:i + 4 + hlen], 0
            if hid == 0x0001:
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", body[j:j + 8])[0]; j += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", body[j:j + 8])[0]; j += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", body[j:j + 8])[0]; j += 8
            i += 4 + hlen
        p += 46 + nlen + elen + clen
        if method != 0 or csize != usize:
            die(f"member {name} is not stored uncompressed (method {method})")
        if flags & 0x1:
            die(f"member {name} is encrypted")
        if name in entries:
            die(f"duplicate member {name}")
        entries[name] = {"name": name, "lho": lho, "size": usize, "crc": crc, "flags": flags}
    if p != cd_size:
        die("central directory size mismatch")
    ordered = sorted(entries.values(), key=lambda e: e["lho"])
    for e, nxt in zip(ordered, ordered[1:] + [None]):
        e["end"] = nxt["lho"] if nxt else cd_off
        if e["end"] - e["lho"] < 30 + len(e["name"].encode()) + e["size"]:
            die(f"member {e['name']} record shorter than its data")
    return entries, cd_off


def member_data(record: bytes, entry: dict) -> bytes:
    """Validate one fetched member record (local header + data + optional data
    descriptor) and return the stored data bytes (CRC-32 checked)."""
    if len(record) != entry["end"] - entry["lho"]:
        die(f"{entry['name']}: record length {len(record)} != {entry['end'] - entry['lho']}")
    if record[:4] != b"PK\x03\x04":
        die(f"{entry['name']}: bad local header signature")
    (_, _, flags, method, _, _, lcrc, lcsize, lusize, lnlen, lelen) = struct.unpack("<4sHHHHHIIIHH", record[:30])
    if method != 0:
        die(f"{entry['name']}: local header method {method} is not stored")
    lname = record[30:30 + lnlen].decode("utf-8")
    if lname != entry["name"]:
        die(f"local/central name mismatch {lname!r} vs {entry['name']!r}")
    start = 30 + lnlen + lelen  # extra field (torch 64-byte alignment padding) is skipped
    data = record[start:start + entry["size"]]
    if len(data) != entry["size"]:
        die(f"{entry['name']}: short member data")
    if (zlib.crc32(data) & 0xFFFFFFFF) != entry["crc"]:
        die(f"{entry['name']}: CRC-32 mismatch")
    trailer = record[start + entry["size"]:]
    if flags & 0x8:
        if trailer[:4] == b"PK\x07\x08":
            trailer = trailer[4:]
        if len(trailer) not in (12, 20):
            die(f"{entry['name']}: unexpected data descriptor length {len(trailer)}")
        dcrc = struct.unpack("<I", trailer[:4])[0]
        if dcrc != entry["crc"]:
            die(f"{entry['name']}: data descriptor CRC disagrees with central directory")
    else:
        if trailer:
            die(f"{entry['name']}: unexpected bytes after member data")
        if lcrc != entry["crc"] or lusize != entry["size"] or lcsize != entry["size"]:
            die(f"{entry['name']}: local header sizes/CRC disagree with central directory")
    return data


# ------------------------------------------------------- restricted unpickler

class StorageType:
    def __init__(self, name: str):
        self.name = name


class StorageRef:
    def __init__(self, stype: StorageType, key: str, location: str, numel: int):
        self.stype, self.key, self.location, self.numel = stype, key, location, numel


class TensorRef:
    def __init__(self, storage: StorageRef, offset: int, size: tuple, stride: tuple):
        self.storage, self.offset, self.size, self.stride = storage, offset, tuple(size), tuple(stride)


def _rebuild_tensor_v2(storage, storage_offset, size, stride, requires_grad=False, backward_hooks=None, metadata=None):
    if not isinstance(storage, StorageRef):
        raise pickle.UnpicklingError("tensor storage is not a persistent storage reference")
    if not all(isinstance(v, int) for v in (storage_offset, *size, *stride)):
        raise pickle.UnpicklingError("non-integer tensor geometry")
    return TensorRef(storage, storage_offset, size, stride)


class RestrictedUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if module == "collections" and name == "OrderedDict":
            return collections.OrderedDict
        if module == "torch._utils" and name == "_rebuild_tensor_v2":
            return _rebuild_tensor_v2
        if module == "torch" and name == "HalfStorage":
            return StorageType(name)
        raise pickle.UnpicklingError(f"global {module}.{name} is not whitelisted")

    def persistent_load(self, pid):
        if (not isinstance(pid, tuple) or len(pid) != 5 or pid[0] != "storage"
                or not isinstance(pid[1], StorageType) or not isinstance(pid[2], str)
                or not isinstance(pid[4], int)):
            raise pickle.UnpicklingError(f"unexpected persistent id {pid!r}")
        return StorageRef(pid[1], pid[2], pid[3], pid[4])


def load_state_dict(pkl: bytes) -> dict:
    obj = RestrictedUnpickler(io.BytesIO(pkl)).load()
    if not isinstance(obj, dict):
        die("data.pkl root is not a dict")
    for k, v in obj.items():
        if not isinstance(k, str) or not isinstance(v, TensorRef):
            die(f"unexpected state_dict entry {k!r}")
    return obj


# ------------------------------------------------------------ range layout

def range_file(download_dir: Path, member_suffix: str) -> Path:
    return download_dir / "ranges" / ("member__" + member_suffix.replace("/", "__") + ".bin")


def load_tail(download_dir: Path, pins: bool = True, file_size: int | None = None):
    file_size = MODEL_BYTES if file_size is None else file_size
    tail = (download_dir / "ranges" / "zip_tail.bin").read_bytes()
    if len(tail) != min(TAIL_BYTES, file_size):
        die(f"zip_tail.bin has {len(tail)} bytes, expected {TAIL_BYTES}")
    return parse_central_directory(tail, file_size - len(tail), file_size, pins=pins)


def archive_prefix(entries: dict) -> str:
    pkl = [n for n in entries if n.endswith("/data.pkl")]
    if len(pkl) != 1:
        die("expected exactly one data.pkl member")
    return pkl[0][: -len("data.pkl")]


def read_range_member(download_dir: Path, entries: dict, prefix: str, suffix: str) -> bytes:
    path = range_file(download_dir, suffix)
    if not path.is_file():
        die(f"missing range file {path}")
    return member_data(path.read_bytes(), entries[prefix + suffix])


def contiguous_stride(shape: tuple) -> tuple:
    stride, acc = [], 1
    for dim in reversed(shape):
        stride.append(acc)
        acc *= dim
    return tuple(reversed(stride))


def select_tensors(download_dir: Path, pins: bool = True, file_size: int | None = None,
                   num_layers: int | None = None, shape: tuple | None = None) -> tuple[list[dict], dict, str, dict]:
    num_layers = NUM_LAYERS if num_layers is None else num_layers
    shape = SHAPE if shape is None else shape
    entries, _ = load_tail(download_dir, pins=pins, file_size=file_size)
    prefix = archive_prefix(entries)
    byteorder = read_range_member(download_dir, entries, prefix, "byteorder")
    if byteorder != b"little":
        die(f"checkpoint byteorder is {byteorder!r}, expected little")
    pkl = read_range_member(download_dir, entries, prefix, "data.pkl")
    if pins and (len(pkl) != DATA_PKL_SIZE or hashlib.sha256(pkl).hexdigest() != DATA_PKL_SHA256):
        die("data.pkl changed")
    sd = load_state_dict(pkl)
    if pins and len(sd) != EXPECTED_STATE_DICT_ENTRIES:
        die(f"state_dict has {len(sd)} entries, expected {EXPECTED_STATE_DICT_ENTRIES}")
    numel = shape[0] * shape[1]
    selected = []
    for key, t in sd.items():
        m = KEY_RE.match(key)
        if not m:
            continue
        layer = int(m.group(1))
        if not 0 <= layer < num_layers:
            die(f"unexpected layer index in {key}")
        if t.storage.stype.name != "HalfStorage":
            die(f"{key}: storage {t.storage.stype.name}, expected HalfStorage")
        if t.size != tuple(shape):
            die(f"{key}: shape {t.size}, expected {shape}")
        if t.stride != contiguous_stride(t.size):
            die(f"{key}: non-contiguous stride {t.stride}")
        if t.offset != 0 or t.storage.numel != numel:
            die(f"{key}: storage offset {t.offset} / numel {t.storage.numel} is not a whole-storage tensor")
        suffix = f"data/{t.storage.key}"
        if prefix + suffix not in entries:
            die(f"{key}: storage member {prefix + suffix} missing")
        entry = entries[prefix + suffix]
        if entry["size"] != numel * 2:
            die(f"{key}: storage member size {entry['size']} != numel*2")
        selected.append({"source_field": key, "layer": layer, "shape": list(t.size), "value_count": numel,
                         "member": prefix + suffix, "suffix": suffix, "entry": entry})
    selected.sort(key=lambda r: r["layer"])
    if [r["layer"] for r in selected] != list(range(num_layers)):
        die(f"expected down_proj for layers 0..{num_layers - 1}, found {[r['layer'] for r in selected]}")
    if len({r["member"] for r in selected}) != len(selected):
        die("selected tensors share storage")
    meta = {"zip_members": len(entries), "state_dict_entries": len(sd)}
    return selected, meta, prefix, entries


def tensor_bytes(download_dir: Path, rec: dict) -> bytes:
    path = range_file(download_dir, rec["suffix"])
    if not path.is_file():
        die(f"missing range file {path}")
    return member_data(path.read_bytes(), rec["entry"])


# --------------------------------------------------------------- statistics

_T_HI_ZERO = bytes(1 if (i & 0x7F) == 0 else 0 for i in range(256))
_T_HI_NEG0 = bytes(1 if i == 0x80 else 0 for i in range(256))
_T_LO_ZERO = bytes(1 if i == 0 else 0 for i in range(256))
_T_HI_NONFINITE = bytes(1 if (i & 0x7C) == 0x7C else 0 for i in range(256))


def _entropy(counter: collections.Counter) -> float:
    total = sum(counter.values())
    return -sum(c / total * math.log2(c / total) for c in counter.values() if c)


def f16_stats(raw: bytes, row_len: int | None = None, full: bool = False) -> dict:
    """Structure checks and statistics of a little-endian binary16 array.

    zero = +0.0 (0x0000) or -0.0 (0x8000). 2:4 groups are 4 consecutive
    elements along the last axis; row_len % 4 == 0 so flat groups never cross
    rows."""
    row_len = FFN if row_len is None else row_len
    if len(raw) % 8 or row_len % 4:
        die("tensor length is not a whole number of 2:4 groups")
    n = len(raw) // 2
    lo, hi = raw[0::2], raw[1::2]
    if hi.translate(_T_HI_NONFINITE).count(1):
        die("NaN or Inf in tensor")
    lo_zero = int.from_bytes(lo.translate(_T_LO_ZERO), "little")
    zi = int.from_bytes(hi.translate(_T_HI_ZERO), "little") & lo_zero
    neg_zero = (int.from_bytes(hi.translate(_T_HI_NEG0), "little") & lo_zero).bit_count()
    zeros = zi.bit_count()
    zmask = zi.to_bytes(n, "little")
    groups = collections.Counter(array.array("I", zmask))
    bad_groups = sum(c for g, c in groups.items() if g not in VALID_MASKS)
    codes = set(memoryview(raw).cast("H"))
    vals = sorted(struct.unpack(f"<{len(codes)}e", struct.pack(f"<{len(codes)}H", *codes)))
    nonzero_abs = sorted({abs(v) for v in vals if v != 0.0})
    st = {
        "value_count": n,
        "zero_count": zeros,
        "negative_zero_count": neg_zero,
        "zero_fraction": zeros / n,
        "groups": n // 4,
        "bad_2of4_groups": bad_groups,
        "mask_pattern_counts": {VALID_MASKS[g]: groups.get(g, 0) for g in sorted(VALID_MASKS)},
        "distinct_codes": len(codes),
        "min": vals[0],
        "max": vals[-1],
        "min_abs_nonzero": nonzero_abs[0] if nonzero_abs else 0.0,
        "max_abs_nonzero": nonzero_abs[-1] if nonzero_abs else 0.0,
    }
    if full:
        runs = collections.Counter(map(len, re.findall(rb"\x01+", zmask)))
        st["zero_run_length_counts"] = {str(k): runs[k] for k in sorted(runs)}
        st["high_byte_entropy_bits"] = round(_entropy(collections.Counter(hi)), 4)
        st["low_byte_entropy_bits"] = round(_entropy(collections.Counter(lo)), 4)
        st["high_nibble_entropy_bits"] = round(_entropy(collections.Counter(b >> 4 for b in hi)), 4)
        st["zlib6_ratio"] = round(len(raw) / len(zlib.compress(raw, 6)), 4)
    return st


def check_stats(name: str, st: dict) -> None:
    if st["bad_2of4_groups"]:
        die(f"{name}: {st['bad_2of4_groups']} groups of 4 do not hold exactly 2 zeros")
    if st["zero_count"] * 2 != st["value_count"]:
        die(f"{name}: zero fraction {st['zero_fraction']} != 0.5")
    if not st["min_abs_nonzero"] > 0.0 or st["min"] >= st["max"]:
        die(f"{name}: degenerate value range")
    if st["distinct_codes"] < MIN_DISTINCT_CODES:
        die(f"{name}: only {st['distinct_codes']} distinct float16 codes")


def sample_rel_path(rec: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/layer{rec['layer']:02d}_mlp_down_proj_weight.f16le.bin"


# ---------------------------------------------------------------- commands

def cmd_plan_meta(args) -> None:
    dd = Path(args.download_dir)
    entries, _ = load_tail(dd)
    prefix = archive_prefix(entries)
    for suffix in ("data.pkl", "byteorder"):
        e = entries[prefix + suffix]
        print(e["lho"], e["end"] - 1, range_file(dd, suffix).relative_to(dd))


def cmd_plan_tensors(args) -> None:
    dd = Path(args.download_dir)
    selected, _, _, _ = select_tensors(dd)
    for rec in selected:
        e = rec["entry"]
        print(e["lho"], e["end"] - 1, range_file(dd, rec["suffix"]).relative_to(dd))


def cmd_validate(args) -> None:
    dd = Path(args.download_dir)
    selected, meta, _, _ = select_tensors(dd)
    total = 0
    for rec in selected:
        st = f16_stats(tensor_bytes(dd, rec))
        check_stats(rec["source_field"], st)
        total += st["value_count"]
    if total != EXPECTED_VALUES:
        die("total value count drift")
    print(f"validated {len(selected)} down_proj members (CRC-32 ok, stored, HalfStorage {list(SHAPE)}, "
          f"exact 2:4 zero lattice, finite); {meta['zip_members']} ZIP members, "
          f"{meta['state_dict_entries']} state_dict entries")


def cmd_build(args) -> None:
    dd = Path(args.download_dir)
    data_root = Path(args.samples_dir).resolve().parents[1]
    samples_dir = Path(args.samples_dir) / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in list(samples_dir.glob("*.bin")) + list(samples_dir.glob("*.part")):
        old.unlink()
    rows, totals = [], collections.Counter()
    runs_total, masks_total = collections.Counter(), collections.Counter()
    selected, meta, _, _ = select_tensors(dd)
    for rec in selected:
        raw = tensor_bytes(dd, rec)
        st = f16_stats(raw, full=True)
        check_stats(rec["source_field"], st)
        rel = sample_rel_path(rec)
        out = data_root / rel
        tmp = out.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(out)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": st["value_count"],
            "source_field": rec["source_field"],
            "shape": rec["shape"],
            "source_member": rec["member"],
            "source_crc32": rec["entry"]["crc"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "zero_fraction": st["zero_fraction"],
            "negative_zero_count": st["negative_zero_count"],
            "distinct_codes": st["distinct_codes"],
            "min": st["min"],
            "max": st["max"],
            "min_abs_nonzero": st["min_abs_nonzero"],
            "max_abs_nonzero": st["max_abs_nonzero"],
            "mask_pattern_counts": st["mask_pattern_counts"],
            "zero_run_length_counts": st["zero_run_length_counts"],
            "high_byte_entropy_bits": st["high_byte_entropy_bits"],
            "low_byte_entropy_bits": st["low_byte_entropy_bits"],
            "high_nibble_entropy_bits": st["high_nibble_entropy_bits"],
            "zlib6_ratio": st["zlib6_ratio"],
        })
        totals["values"] += st["value_count"]
        totals["bytes"] += len(raw)
        totals["zeros"] += st["zero_count"]
        totals["neg_zeros"] += st["negative_zero_count"]
        runs_total.update({int(k): v for k, v in st["zero_run_length_counts"].items()})
        masks_total.update(st["mask_pattern_counts"])
        print(f"{rec['source_field']} zero_frac={st['zero_fraction']:.6f} neg0={st['negative_zero_count']} "
              f"codes={st['distinct_codes']} range=[{st['min']:.6g},{st['max']:.6g}] "
              f"min|nz|={st['min_abs_nonzero']:.3g} runs={st['zero_run_length_counts']} "
              f"Hhi={st['high_byte_entropy_bits']} Hlo={st['low_byte_entropy_bits']} "
              f"Hhinib={st['high_nibble_entropy_bits']} zlib6={st['zlib6_ratio']}")
    if totals["values"] != EXPECTED_VALUES:
        die(f"total values {totals['values']} != {EXPECTED_VALUES}")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index.with_suffix(".part"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    index.with_suffix(".part").replace(index)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "zip_members": meta["zip_members"],
        "state_dict_entries": meta["state_dict_entries"],
        "sample_count": len(rows),
        "total_values": totals["values"],
        "total_size_bytes": totals["bytes"],
        "total_zero_values": totals["zeros"],
        "total_negative_zero_values": totals["neg_zeros"],
        "overall_zero_fraction": totals["zeros"] / totals["values"],
        "zero_run_length_counts": {str(k): runs_total[k] for k in sorted(runs_total)},
        "mask_pattern_counts": dict(sorted(masks_total.items())),
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


def cmd_verify(args) -> None:
    import tomllib
    dd = Path(args.download_dir)
    data_root = Path(args.samples_dir).resolve().parents[1]
    manifest = tomllib.loads(Path(args.manifest).read_text())
    if len(manifest["series"]) != 1 or manifest["series"][0]["id"] != SERIES_ID:
        die("manifest must declare exactly the one primary series")
    s = manifest["series"][0]
    if s.get("float_format") != "ieee754" or s.get("bit_width") != 16 or s.get("role") != "primary":
        die("manifest series must be primary ieee754 16-bit")
    rows = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    if len(rows) != NUM_LAYERS:
        die(f"index has {len(rows)} rows, expected {NUM_LAYERS}")
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        die("sample directory contents do not match index")
    total_bytes = total_values = total_zeros = 0
    seen = set()
    selected, _, _, _ = select_tensors(dd)  # re-derive the selection from the source ranges
    for rec, row in zip(selected, rows):
        if row["source_field"] != rec["source_field"] or row["sample_path"] != sample_rel_path(rec):
            die(f"index order/path mismatch at {rec['source_field']}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                     ("float_format", "ieee754"), ("shape", list(SHAPE)), ("value_count", NUMEL)):
            if row.get(k) != v:
                die(f"{row['sample_path']}: index field {k}={row.get(k)!r}")
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != tensor_bytes(dd, rec):
            die(f"{row['sample_path']}: bytes differ from source tensor {rec['source_field']}")
        if len(sample) != row["sample_size_bytes"] or len(sample) != 2 * row["value_count"]:
            die(f"{row['sample_path']}: size mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sha256"] or digest in seen:
            die(f"{row['sample_path']}: hash mismatch or duplicate sample")
        seen.add(digest)
        st = f16_stats(sample)
        check_stats(row["sample_path"], st)
        for k in ("min", "max", "min_abs_nonzero", "max_abs_nonzero", "negative_zero_count",
                  "distinct_codes", "mask_pattern_counts"):
            if st[k] != row[k]:
                die(f"{row['sample_path']}: index {k} drift ({row[k]!r} vs {st[k]!r})")
        total_bytes += len(sample)
        total_values += row["value_count"]
        total_zeros += st["zero_count"]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != "
            f"realized {len(rows)}/{total_bytes}")
    if total_values != EXPECTED_VALUES or total_zeros * 2 != total_values:
        die("total value / zero count drift")
    stats = json.loads(Path(args.stats).read_text())
    if stats["total_size_bytes"] != total_bytes or stats["sample_count"] != len(rows):
        die("ingest stats drift")
    print(f"verified {len(rows)} samples, {total_values} float16 values, {total_bytes} bytes; every sample "
          f"byte-identical to its CRC-checked source storage, exact 2:4 zero lattice, zero fraction 0.5, finite")


def cmd_selftest(args) -> None:
    """Synthetic torch-style ZIP: protocol-2 pickle with HalfStorage tensors,
    data-descriptor members (non-seekable writer), padded local extra fields,
    split into range files exactly like download.sh does, then decoded."""
    import random
    import tempfile
    import zipfile

    def g(module, name):
        return b"c" + module.encode() + b"\n" + name.encode() + b"\n"

    def p2(obj):
        return pickle.dumps(obj, protocol=2)[2:-1]

    def build_pkl(tensors):
        out = io.BytesIO()
        out.write(b"\x80\x02}(")  # EMPTY_DICT MARK
        for key, (skey, numel, off, shape) in tensors.items():
            out.write(p2(key) + g("torch._utils", "_rebuild_tensor_v2") + b"(")
            out.write(b"(" + p2("storage") + g("torch", "HalfStorage") + p2(skey) + p2("cuda:0") + p2(numel) + b"tQ")
            out.write(p2(off) + p2(tuple(shape)) + p2(contiguous_stride(tuple(shape))) + b"\x89")
            out.write(g("collections", "OrderedDict") + b")R" + b"tR")
        out.write(b"u.")  # SETITEMS STOP
        return out.getvalue()

    rows, cols, layers = 4, 8, 2
    rng = random.Random(11)

    def pruned_tensor():
        vals = []
        for _ in range(rows * cols // 4):
            keep = set(rng.sample(range(4), 2))
            for i in range(4):
                vals.append(rng.uniform(-0.1, 0.1) if i in keep else rng.choice((0.0, -0.0)))
        return struct.pack(f"<{len(vals)}e", *vals)

    tensors, blobs = {}, {}
    skey = 0
    for layer in range(layers):
        tensors[f"model.layers.{layer}.mlp.gate_proj.weight"] = (str(skey), cols * rows, 0, (cols, rows))
        blobs[str(skey)] = bytes(range(64))
        skey += 1
        tensors[f"model.layers.{layer}.mlp.down_proj.weight"] = (str(skey), rows * cols, 0, (rows, cols))
        blobs[str(skey)] = pruned_tensor()
        skey += 1
    pkl = build_pkl(tensors)
    sd = load_state_dict(pkl)
    assert sd["model.layers.1.mlp.down_proj.weight"].size == (rows, cols)
    assert sd["model.layers.1.mlp.down_proj.weight"].storage.stype.name == "HalfStorage"

    class NoSeek(io.RawIOBase):
        def __init__(self):
            self.buf = bytearray()

        def writable(self):
            return True

        def write(self, b):
            self.buf += b
            return len(b)

    sink = NoSeek()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as z:
        def put(name, data, pad):
            zi = zipfile.ZipInfo(name)
            zi.extra = struct.pack("<HH", 0x4246, pad) + b"Z" * pad  # 'FB' padding like torch
            with z.open(zi, "w") as f:
                f.write(data)
        put("archive/data.pkl", pkl, 8)
        put("archive/byteorder", b"little", 3)
        for k, blob in blobs.items():
            put(f"archive/data/{k}", blob, 13)
    blob = bytes(sink.buf)
    size = len(blob)
    with tempfile.TemporaryDirectory() as td:
        dd = Path(td)
        (dd / "ranges").mkdir()
        (dd / "ranges" / "zip_tail.bin").write_bytes(blob[-min(TAIL_BYTES, size):])
        entries, _ = load_tail(dd, pins=False, file_size=size)
        assert all(e["flags"] & 0x8 for e in entries.values()), "selftest expects data descriptors"
        prefix = archive_prefix(entries)
        for name, e in entries.items():
            range_file(dd, name[len(prefix):]).write_bytes(blob[e["lho"]:e["end"]])
        selected, _, _, _ = select_tensors(dd, pins=False, file_size=size, num_layers=layers, shape=(rows, cols))
        assert [r["source_field"] for r in selected] == [f"model.layers.{i}.mlp.down_proj.weight" for i in range(layers)]
        for rec in selected:
            raw = tensor_bytes(dd, rec)
            assert raw == blobs[rec["suffix"].split("/")[-1]]
            st = f16_stats(raw, row_len=cols, full=True)
            assert st["bad_2of4_groups"] == 0 and st["zero_count"] * 2 == st["value_count"]
            ref_neg = sum(1 for v in memoryview(raw).cast("H") if v == 0x8000)
            assert st["negative_zero_count"] == ref_neg
        # corruption must be caught by the CRC check
        rec = selected[0]
        p = range_file(dd, rec["suffix"])
        bad = bytearray(p.read_bytes())
        bad[-20] ^= 0x01
        p.write_bytes(bytes(bad))
        try:
            tensor_bytes(dd, rec)
        except SystemExit:
            pass
        else:
            die("selftest: CRC corruption not detected")
    # a 3-zero group must be rejected
    vals = [0.0, 0.0, 0.0, 0.5] + [0.0, 0.25, -0.0, 0.125]
    st = f16_stats(struct.pack("<8e", *vals), row_len=4)
    assert st["bad_2of4_groups"] == 1 and st["negative_zero_count"] == 1
    try:
        f16_stats(struct.pack("<4e", 0.0, 0.0, float("inf"), 1.0), row_len=4)
    except SystemExit:
        pass
    else:
        die("selftest: Inf not rejected")
    evil = b"\x80\x02" + g("os", "system") + b"(X\x04\x00\x00\x00trueo."
    try:
        load_state_dict(evil)
    except pickle.UnpicklingError:
        pass
    else:
        die("restricted unpickler accepted os.system")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan-meta", "plan-tensors", "validate", "build", "verify", "selftest"):
        p = sub.add_parser(name)
        if name != "selftest":
            p.add_argument("--download-dir", required=True)
        if name in ("build", "verify"):
            p.add_argument("--samples-dir", required=True)
            p.add_argument("--index", required=True)
            p.add_argument("--stats", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"plan-meta": cmd_plan_meta, "plan-tensors": cmd_plan_tensors, "validate": cmd_validate,
     "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
