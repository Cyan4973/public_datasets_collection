#!/usr/bin/env python3
"""Decode encoder Linear weight tensors from the pinned Intel Prune-OFA
90%-sparse BERT-base PyTorch checkpoint (torch ZIP serialization).

Pure standard library. data.pkl is parsed with a restricted Unpickler whose
find_class whitelists only the handful of names a torch state_dict pickle
needs (OrderedDict, torch._utils._rebuild_tensor_v2, torch.*Storage); every
other global raises. No torch or model code is imported or executed.

Subcommands:
  validate  --download-dir D                       (called by download.sh)
  build     --download-dir D --samples-dir S --index I --stats F
  verify    --download-dir D --samples-dir S --index I --stats F --manifest M
  selftest                                          (synthetic torch-zip round trip)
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

DATASET_ID = "hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32"
SERIES_ID = "bert_base_sparse90_encoder_linear_weight_f32"
MODEL_FILE = "pytorch_model.bin"
MODEL_BYTES = 440512293
MODEL_SHA256 = "5e36a958e929f39ce58132dd48a322690963fe7ab7d779688c615b3faaf517ac"
EXPECTED_ENTRIES = 209
NUM_LAYERS = 12
HIDDEN = 768
FFN = 3072
SUBLAYERS = [
    ("attention.self.query", (HIDDEN, HIDDEN)),
    ("attention.self.key", (HIDDEN, HIDDEN)),
    ("attention.self.value", (HIDDEN, HIDDEN)),
    ("attention.output.dense", (HIDDEN, HIDDEN)),
    ("intermediate.dense", (FFN, HIDDEN)),
    ("output.dense", (HIDDEN, FFN)),
]
KEY_RE = re.compile(
    r"^bert\.encoder\.layer\.(\d+)\.(attention\.self\.(?:query|key|value)|attention\.output\.dense|"
    r"intermediate\.dense|output\.dense)\.weight$"
)
TARGET_SPARSITY = 0.900
SPARSITY_TOL = 0.002
EXPECTED_SAMPLES = NUM_LAYERS * len(SUBLAYERS)
EXPECTED_VALUES = NUM_LAYERS * (4 * HIDDEN * HIDDEN + 2 * FFN * HIDDEN)

assert sys.byteorder == "little", "this script assumes a little-endian host"


def die(msg: str) -> None:
    raise SystemExit(f"ERROR: {msg}")


# ---------------------------------------------------------------- ZIP reader

def read_zip_directory(fh) -> tuple[dict[str, dict], int]:
    """Return {name: {offset, size, crc, method}} from the central directory.

    torch writes local headers with the data-descriptor flag (sizes zero), so
    sizes and CRCs are taken from the central directory; the data offset is
    local_header_offset + 30 + local name length + local extra length.
    """
    fh.seek(0, os.SEEK_END)
    file_size = fh.tell()
    tail_len = min(file_size, 65536 + 22)
    fh.seek(file_size - tail_len)
    tail = fh.read(tail_len)
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0:
        die("ZIP end-of-central-directory record not found")
    (_, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len) = struct.unpack(
        "<4sHHHHIIH", tail[pos:pos + 22])
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        die("multi-disk ZIP not supported")
    if cd_off == 0xFFFFFFFF or n_total == 0xFFFF:
        die("ZIP64 not expected for this checkpoint")
    eocd_off = file_size - tail_len + pos
    if eocd_off + 22 + comment_len != file_size:
        die("trailing bytes after ZIP EOCD")
    gap = eocd_off - (cd_off + cd_size)
    if gap == 76:
        # torch (miniz) always appends a ZIP64 EOCD record (56 B) + locator (20 B)
        fh.seek(cd_off + cd_size)
        z64 = fh.read(76)
        if z64[:4] != b"PK\x06\x06" or z64[56:60] != b"PK\x06\x07":
            die("unexpected bytes between central directory and EOCD")
        (n64_total, cd64_size, cd64_off) = struct.unpack("<QQQ", z64[32:56])
        if (n64_total, cd64_size, cd64_off) != (n_total, cd_size, cd_off):
            die("ZIP64 EOCD disagrees with EOCD")
    elif gap != 0:
        die("ZIP central directory does not end at EOCD")
    fh.seek(cd_off)
    cd = fh.read(cd_size)
    entries: dict[str, dict] = {}
    p = 0
    for _ in range(n_total):
        if cd[p:p + 4] != b"PK\x01\x02":
            die(f"bad central directory signature at {cd_off + p}")
        (_, _, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nlen].decode("utf-8")
        p += 46 + nlen + elen + clen
        if method != 0 or csize != usize:
            die(f"member {name} is not stored uncompressed")
        if flags & 0x1:
            die(f"member {name} is encrypted")
        fh.seek(lho)
        lh = fh.read(30)
        if lh[:4] != b"PK\x03\x04":
            die(f"bad local header for {name}")
        lnlen, lelen = struct.unpack("<HH", lh[26:30])
        lname = fh.read(lnlen).decode("utf-8")
        if lname != name:
            die(f"local/central name mismatch {lname!r} vs {name!r}")
        data_off = lho + 30 + lnlen + lelen
        if data_off + usize > cd_off:
            die(f"member {name} overruns central directory")
        if name in entries:
            die(f"duplicate member {name}")
        entries[name] = {"offset": data_off, "size": usize, "crc": crc}
    if p != cd_size:
        die("central directory size mismatch")
    return entries, file_size


def read_member(fh, entry: dict, check_crc: bool = True) -> bytes:
    fh.seek(entry["offset"])
    data = fh.read(entry["size"])
    if len(data) != entry["size"]:
        die("short read of ZIP member")
    if check_crc and (zlib.crc32(data) & 0xFFFFFFFF) != entry["crc"]:
        die(f"CRC mismatch at offset {entry['offset']}")
    return data


# ------------------------------------------------------- restricted unpickler

STORAGE_TYPES = {
    "FloatStorage": ("float32", 4),
    "DoubleStorage": ("float64", 8),
    "HalfStorage": ("float16", 2),
    "BFloat16Storage": ("bfloat16", 2),
    "LongStorage": ("int64", 8),
    "IntStorage": ("int32", 4),
    "ShortStorage": ("int16", 2),
    "CharStorage": ("int8", 1),
    "ByteStorage": ("uint8", 1),
    "BoolStorage": ("bool", 1),
}


class StorageType:
    def __init__(self, name: str):
        self.name = name
        self.dtype, self.itemsize = STORAGE_TYPES[name]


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
        if module == "torch" and name in STORAGE_TYPES:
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


# --------------------------------------------------------------- selection

def contiguous_stride(shape: tuple) -> tuple:
    stride, acc = [], 1
    for dim in reversed(shape):
        stride.append(acc)
        acc *= dim
    return tuple(reversed(stride))


def select_tensors(fh) -> tuple[list[dict], dict]:
    entries, file_size = read_zip_directory(fh)
    if len(entries) != EXPECTED_ENTRIES:
        die(f"expected {EXPECTED_ENTRIES} ZIP members, found {len(entries)}")
    pkl_names = [n for n in entries if n.endswith("/data.pkl")]
    if len(pkl_names) != 1:
        die("expected exactly one data.pkl")
    prefix = pkl_names[0][: -len("data.pkl")]
    sd = load_state_dict(read_member(fh, entries[pkl_names[0]]))
    order = {name: i for i, (name, _) in enumerate(SUBLAYERS)}
    shapes = dict(SUBLAYERS)
    selected = []
    for key, t in sd.items():
        m = KEY_RE.match(key)
        if not m:
            continue
        layer, sub = int(m.group(1)), m.group(2)
        if not 0 <= layer < NUM_LAYERS:
            die(f"unexpected layer index in {key}")
        if t.storage.stype.name != "FloatStorage":
            die(f"{key}: storage {t.storage.stype.name}, expected FloatStorage")
        if t.size != shapes[sub]:
            die(f"{key}: shape {t.size}, expected {shapes[sub]}")
        if t.stride != contiguous_stride(t.size):
            die(f"{key}: non-contiguous stride {t.stride}")
        count = math.prod(t.size)
        if t.offset < 0 or t.offset + count > t.storage.numel:
            die(f"{key}: tensor exceeds storage")
        member = f"{prefix}data/{t.storage.key}"
        if member not in entries:
            die(f"{key}: storage member {member} missing")
        entry = entries[member]
        if entry["size"] != t.storage.numel * 4:
            die(f"{key}: storage member size {entry['size']} != numel*4")
        selected.append({
            "source_field": key,
            "layer": layer,
            "sublayer": sub,
            "shape": list(t.size),
            "value_count": count,
            "member": member,
            "member_entry": entry,
            "byte_offset": entry["offset"] + t.offset * 4,
            "byte_size": count * 4,
        })
    selected.sort(key=lambda r: (r["layer"], order[r["sublayer"]]))
    if len(selected) != EXPECTED_SAMPLES:
        die(f"expected {EXPECTED_SAMPLES} encoder Linear weights, found {len(selected)}")
    if len({r["member"] for r in selected}) != len(selected):
        die("selected tensors share storage")
    meta = {"zip_members": len(entries), "state_dict_entries": len(sd), "file_size": file_size}
    return selected, meta


def tensor_bytes(fh, rec: dict) -> bytes:
    member = read_member(fh, rec["member_entry"], check_crc=True)
    start = rec["byte_offset"] - rec["member_entry"]["offset"]
    return member[start:start + rec["byte_size"]]


def tensor_stats(raw: bytes) -> dict:
    vals = array.array("f")
    vals.frombytes(raw)
    n = len(vals)
    if not all(map(math.isfinite, vals)):
        die("non-finite value in tensor")
    zeros = vals.count(0.0)
    bits = array.array("I")
    bits.frombytes(raw)
    neg_zeros = bits.count(0x80000000)
    nz = sorted(abs(v) for v in vals if v != 0.0)
    if not nz:
        die("tensor is all zeros")
    return {
        "value_count": n,
        "zero_count": zeros,
        "negative_zero_count": neg_zeros,
        "zero_fraction": zeros / n,
        "nonzero_count": n - zeros,
        "min": min(vals),
        "max": max(vals),
        "min_abs_nonzero": nz[0],
        "median_abs_nonzero": nz[len(nz) // 2],
        "max_abs_nonzero": nz[-1],
        "distinct_nonzero_values_lower_bound": len(set(nz[:: max(1, len(nz) // 4096)])),
    }


def check_stats(name: str, st: dict) -> None:
    if abs(st["zero_fraction"] - TARGET_SPARSITY) > SPARSITY_TOL:
        die(f"{name}: zero fraction {st['zero_fraction']:.6f} outside {TARGET_SPARSITY}+/-{SPARSITY_TOL}")
    if not st["min_abs_nonzero"] > 0.0:
        die(f"{name}: min |nonzero| not positive")
    if st["min"] == st["max"]:
        die(f"{name}: constant tensor")
    if st["distinct_nonzero_values_lower_bound"] < 1000:
        die(f"{name}: degenerate nonzero distribution")


def sample_rel_path(rec: dict) -> str:
    return (f"samples/{DATASET_ID}/{SERIES_ID}/"
            f"layer{rec['layer']:02d}_{rec['sublayer'].replace('.', '_')}_weight.f32le.bin")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def open_model(download_dir: Path, full_hash: bool):
    path = download_dir / MODEL_FILE
    if not path.is_file():
        die(f"missing {path}")
    if path.stat().st_size != MODEL_BYTES:
        die(f"{path} size {path.stat().st_size} != {MODEL_BYTES}")
    if full_hash and sha256_file(path) != MODEL_SHA256:
        die(f"{path} sha256 mismatch")
    return open(path, "rb")


# ---------------------------------------------------------------- commands

def cmd_validate(args) -> None:
    with open_model(Path(args.download_dir), full_hash=True) as fh:
        selected, meta = select_tensors(fh)
        entries, _ = read_zip_directory(fh)
        for name, e in entries.items():  # CRC-check every member, not just selected
            read_member(fh, e, check_crc=True)
        for rec in selected:
            check_stats(rec["source_field"], tensor_stats(tensor_bytes(fh, rec)))
    print(f"validated {MODEL_FILE}: {meta['zip_members']} members CRC-ok, "
          f"{meta['state_dict_entries']} state_dict entries, {len(selected)} encoder Linear weights at 90% sparsity")


def cmd_build(args) -> None:
    data_root = Path(args.samples_dir).resolve().parents[1]
    samples_dir = Path(args.samples_dir) / SERIES_ID
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    rows, totals = [], collections.Counter()
    with open_model(Path(args.download_dir), full_hash=True) as fh:
        selected, meta = select_tensors(fh)
        for rec in selected:
            raw = tensor_bytes(fh, rec)
            st = tensor_stats(raw)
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
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": st["value_count"],
                "source_field": rec["source_field"],
                "shape": rec["shape"],
                "source_member": rec["member"],
                "source_byte_offset": rec["byte_offset"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                "zero_fraction": round(st["zero_fraction"], 9),
                "negative_zero_count": st["negative_zero_count"],
                "min": st["min"],
                "max": st["max"],
                "min_abs_nonzero": st["min_abs_nonzero"],
                "median_abs_nonzero": st["median_abs_nonzero"],
            })
            totals["values"] += st["value_count"]
            totals["bytes"] += len(raw)
            totals["zeros"] += st["zero_count"]
            print(f"{rec['source_field']} shape={rec['shape']} zero_frac={st['zero_fraction']:.6f} "
                  f"min|nz|={st['min_abs_nonzero']:.5f} max|nz|={st['max_abs_nonzero']:.5f}")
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
        "model_sha256": MODEL_SHA256,
        "zip_members": meta["zip_members"],
        "state_dict_entries": meta["state_dict_entries"],
        "sample_count": len(rows),
        "total_values": totals["values"],
        "total_size_bytes": totals["bytes"],
        "total_zero_values": totals["zeros"],
        "overall_zero_fraction": totals["zeros"] / totals["values"],
    }
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


def cmd_verify(args) -> None:
    import tomllib
    data_root = Path(args.samples_dir).resolve().parents[1]
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        die("manifest must declare exactly the one primary series")
    rows = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        die(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        die("sample directory contents do not match index")
    total_bytes = total_values = 0
    seen_hashes = set()
    with open_model(Path(args.download_dir), full_hash=True) as fh:
        selected, _ = select_tensors(fh)  # re-derive selection from the source
        for rec, row in zip(selected, rows):
            if row["source_field"] != rec["source_field"] or row["sample_path"] != sample_rel_path(rec):
                die(f"index order/path mismatch at {rec['source_field']}")
            for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                         ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                         ("float_format", "ieee754")):
                if row.get(k) != v:
                    die(f"{row['sample_path']}: index field {k}={row.get(k)!r}")
            src = tensor_bytes(fh, rec)
            sample = (data_root / row["sample_path"]).read_bytes()
            if sample != src:
                die(f"{row['sample_path']}: bytes differ from source tensor {rec['source_field']}")
            if len(sample) != row["sample_size_bytes"] or len(sample) != 4 * row["value_count"]:
                die(f"{row['sample_path']}: size mismatch")
            if row["value_count"] != math.prod(rec["shape"]) or row["shape"] != rec["shape"]:
                die(f"{row['sample_path']}: shape mismatch")
            digest = hashlib.sha256(sample).hexdigest()
            if digest != row["sha256"] or digest in seen_hashes:
                die(f"{row['sample_path']}: hash mismatch or duplicate sample")
            seen_hashes.add(digest)
            st = tensor_stats(sample)
            check_stats(row["sample_path"], st)
            if st["min"] != row["min"] or st["max"] != row["max"] or st["min_abs_nonzero"] != row["min_abs_nonzero"]:
                die(f"{row['sample_path']}: index min/max drift")
            total_bytes += len(sample)
            total_values += row["value_count"]
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != "
            f"realized {len(rows)}/{total_bytes}")
    if total_values != EXPECTED_VALUES:
        die("total value count drift")
    stats = json.loads(Path(args.stats).read_text())
    if stats["total_size_bytes"] != total_bytes or stats["sample_count"] != len(rows):
        die("ingest stats drift")
    print(f"verified {len(rows)} samples, {total_values} float32 values, {total_bytes} bytes; "
          f"every sample byte-identical to its source tensor and 0.900+/-0.002 sparse")


def cmd_selftest(args) -> None:
    """Build a tiny synthetic torch-style ZIP (protocol-2 pickle, data-descriptor
    local headers, padded extra fields) and check the decoder round-trips it,
    and that a non-whitelisted global is refused."""
    import zipfile

    # Hand-assemble the pickle with protocol-2 opcodes (GLOBAL/BINPERSID/REDUCE).
    def g(module, name):
        return b"c" + module.encode() + b"\n" + name.encode() + b"\n"

    def build_pkl(tensors):
        out = io.BytesIO()
        out.write(b"\x80\x02")
        out.write(g("collections", "OrderedDict") + b")R")  # OrderedDict()
        for key, (skey, numel, off, shape) in tensors.items():
            out.write(pickle.dumps(key, protocol=2)[2:-1])  # BINUNICODE key
            out.write(g("torch._utils", "_rebuild_tensor_v2"))
            out.write(b"(")  # MARK for args tuple
            # persistent id tuple
            out.write(b"(" + pickle.dumps("storage", protocol=2)[2:-1] + g("torch", "FloatStorage")
                      + pickle.dumps(skey, protocol=2)[2:-1] + pickle.dumps("cpu", protocol=2)[2:-1]
                      + pickle.dumps(numel, protocol=2)[2:-1] + b"tQ")
            out.write(pickle.dumps(off, protocol=2)[2:-1])
            out.write(pickle.dumps(tuple(shape), protocol=2)[2:-1])
            out.write(pickle.dumps(contiguous_stride(tuple(shape)), protocol=2)[2:-1])
            out.write(b"\x89")  # NEWFALSE requires_grad
            out.write(g("collections", "OrderedDict") + b")R")
            out.write(b"tR")
            out.write(b"s")  # SETITEM
        out.write(b".")
        return out.getvalue()

    import random
    rng = random.Random(7)
    vals = array.array("f", [0.0 if rng.random() < 0.9 else rng.uniform(0.02, 0.4) * rng.choice((-1, 1))
                             for _ in range(6 * 5)])
    pkl = build_pkl({"w": ("0", 30, 6, (4, 6)), "b": ("1", 4, 0, (4,))})
    sd = load_state_dict(pkl)
    assert set(sd) == {"w", "b"} and sd["w"].size == (4, 6) and sd["w"].offset == 6
    assert sd["w"].storage.key == "0" and sd["w"].storage.stype.name == "FloatStorage"
    assert sd["w"].stride == (6, 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("archive/data.pkl", pkl)
        z.writestr("archive/data/0", vals.tobytes())
        z.writestr("archive/data/1", b"\x00" * 16)
    entries, _ = read_zip_directory(io.BytesIO(buf.getvalue()))
    fh = io.BytesIO(buf.getvalue())
    got = read_member(fh, entries["archive/data/0"])
    assert got == vals.tobytes()
    assert load_state_dict(read_member(fh, entries["archive/data.pkl"]))["w"].size == (4, 6)
    evil = b"\x80\x02" + g("os", "system") + b"(X\x04\x00\x00\x00trueo."
    try:
        load_state_dict(evil)
    except pickle.UnpicklingError:
        pass
    else:
        die("restricted unpickler accepted os.system")
    st = tensor_stats(vals.tobytes())
    assert st["zero_count"] == sum(1 for v in vals if v == 0.0)
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "build", "verify", "selftest"):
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
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
