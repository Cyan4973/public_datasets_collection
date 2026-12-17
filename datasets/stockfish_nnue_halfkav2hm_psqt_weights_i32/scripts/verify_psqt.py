#!/usr/bin/env python3
"""Verify: independently re-derive every PSQT tensor from the downloaded
pieces (own parser, no shared code with build) and check samples, index and
manifest. Local files only."""
import csv
import hashlib
import json
import os
import statistics
import struct
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "stockfish_nnue_halfkav2hm_psqt_weights_i32"
SERIES_ID = "psqt_weights_i32"
N = 22528 * 8
TAG = b"COMPRESSED_LEB128"
NEAR_TOL = 16
NEAR_FRAC = 0.50

data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
pieces = data_root / "downloads" / DATASET_ID / "pieces"
manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
errors = []


def fail(msg):
    errors.append(msg)
    print("FAIL", msg)


def sleb(buf, count):
    """Independent signed LEB128 decoder (two's-complement mask sign extension)."""
    out = array("q")
    pos = 0
    for _ in range(count):
        acc = 0
        sh = 0
        while True:
            byte = buf[pos]
            pos += 1
            acc |= (byte & 0x7F) << sh
            sh += 7
            if byte < 0x80:
                break
        if byte & 0x40:
            acc |= -1 << sh
        out.append(acc)
    if pos != len(buf):
        raise ValueError("trailing LEB128 bytes")
    return out


def within_frac(a, b):
    """Independent near-duplicate measure: share of positions with |a-b| <= NEAR_TOL."""
    lo, hi = -NEAR_TOL, NEAR_TOL
    return sum(1 for x, y in zip(a, b) if lo <= x - y <= hi) / len(a)


def rederive(row):
    hdr = (pieces / f"{row['name']}.header.bin").read_bytes()
    ver, arch, dlen = struct.unpack("<3I", hdr[:12])
    ft = struct.unpack("<I", hdr[12 + dlen:16 + dlen])[0]
    l1 = int(row["l1"])
    assert ver == 0x7AF32F20, "version"
    assert ft == 0x7F234CB8 ^ (2 * l1), "FT hash not HalfKAv2_hm"
    assert f"0x{arch:08x}" == row["arch"] and f"0x{ft:08x}" == row["ft"], "hash pin"
    blob = (pieces / f"{row['name']}.psqt.bin").read_bytes()
    assert struct.unpack("<I", blob[-4:])[0] == arch ^ ft, "trailing stack hash"
    body = blob[:-4]
    if row["fmt"] == "leb128":
        assert body.startswith(TAG), "LEB magic"
        nbytes = struct.unpack("<I", body[17:21])[0]
        assert nbytes == len(body) - 21 == int(row["psqt_bytes"]), "LEB byte count"
        vals = sleb(body[21:], N)
    else:
        assert len(body) == 720896, "raw PSQT length"
        vals = array("q", struct.unpack(f"<{N}i", body))
    assert len(vals) == N
    return array("i", vals), l1, arch, ft  # array('i') raises if outside int32


with open(recipe_dir / "scripts" / "nets.tsv", newline="") as fh:
    nets = list(csv.DictReader(fh, delimiter="\t"))
if len(nets) != 59:
    fail(f"pinned nets {len(nets)} != 59")

index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
idx = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
by_net = {r["source_net"]: r for r in idx}
if len(by_net) != len(idx):
    fail("duplicate source_net in index")

hash_to_kept = {}
for r in idx:
    hash_to_kept[r["sha256"]] = r["source_net"]
if len(hash_to_kept) != len(idx):
    fail("index contains duplicate PSQT hashes")

kept_seen = 0
kept_vals = {}  # source_net -> re-derived values of kept samples
near_absent = {}  # dropped net -> near-duplicate keeper
for row in sorted(nets, key=lambda r: r["name"]):
    try:
        vals, l1, arch, ft = rederive(row)
    except Exception as exc:  # noqa: BLE001
        fail(f"{row['name']}: re-derivation failed: {exc}")
        continue
    raw = vals.tobytes() if struct.pack("=i", 1) == struct.pack("<i", 1) else None
    if raw is None:
        vals.byteswap()
        raw = vals.tobytes()
        vals.byteswap()
    digest = hashlib.sha256(raw).hexdigest()
    rec = by_net.get(row["name"])
    if rec is None:
        keeper = hash_to_kept.get(digest)
        if keeper is not None and keeper < row["name"]:
            print(f"absent {row['name']}: exact duplicate of {keeper}")
            continue
        near = None
        for kname in sorted(kept_vals):
            if kname < row["name"]:
                f = within_frac(vals, kept_vals[kname])
                if f >= NEAR_FRAC:
                    near = (kname, f)
                    break
        if near is None:
            fail(f"{row['name']}: missing from index but neither an exact nor a near "
                 f"duplicate of an earlier kept net")
        else:
            near_absent[row["name"]] = near[0]
            print(f"absent {row['name']}: near duplicate of {near[0]} within16={near[1]:.4f}")
        continue
    kept_vals[row["name"]] = vals
    kept_seen += 1
    path = data_root / rec["sample_path"]
    stored = path.read_bytes()
    if stored != raw:
        fail(f"{row['name']}: sample bytes differ from re-derived PSQT")
        continue
    lo, hi = min(vals), max(vals)
    checks = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
        "numeric_kind": "int", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": 4 * N, "value_count": N,
        "min": lo, "max": hi, "sha256": digest, "aux_l1": l1,
        "aux_arch_hash": f"0x{arch:08x}", "aux_ft_hash": f"0x{ft:08x}",
    }
    for k, v in checks.items():
        if rec.get(k) != v:
            fail(f"{row['name']}: index {k}={rec.get(k)!r} expected {v!r}")
    distinct = len(set(vals))
    wide = sum(1 for v in vals if v > 32767 or v < -32768)
    if distinct < 1000:
        fail(f"{row['name']}: only {distinct} distinct values (degenerate)")
    if wide == 0:
        fail(f"{row['name']}: no value outside int16 range; not a genuine 32-bit stream")
    print(f"ok {row['name']} min={lo} max={hi} distinct={distinct} wide_frac={wide / N:.4f}")

names = sorted(kept_vals)
max_pair = (0.0, None, None)
for i, a in enumerate(names):
    for b in names[i + 1:]:
        f = within_frac(kept_vals[a], kept_vals[b])
        if f > max_pair[0]:
            max_pair = (f, a, b)
        if f >= NEAR_FRAC:
            fail(f"kept pair {a} / {b} is a near duplicate (within16={f:.4f})")
print(f"pairwise near-duplicate check over {len(names)} kept samples: "
      f"max within16={max_pair[0]:.4f} ({max_pair[1]} vs {max_pair[2]})")

for r in idx:
    want = sorted(n for n, k in near_absent.items() if k == r["source_net"])
    if sorted(r.get("near_duplicates_dropped", [])) != want:
        fail(f"{r['source_net']}: index near_duplicates_dropped "
             f"{r.get('near_duplicates_dropped')!r} expected {want!r}")

if kept_seen != len(idx):
    fail(f"index rows {len(idx)} but only {kept_seen} matched pinned nets")

series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
on_disk = sorted(p.name for p in series_dir.glob("*.bin"))
listed = sorted(Path(r["sample_path"]).name for r in idx)
if on_disk != listed:
    fail("sample files on disk differ from index")

total = sum(r["sample_size_bytes"] for r in idx)
sizes = [r["value_count"] for r in idx]
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
    fail("manifest must declare exactly one primary series psqt_weights_i32")
else:
    s = prim[0]
    if s["sample_count"] != len(idx):
        fail(f"manifest sample_count {s['sample_count']} != realized {len(idx)}")
    if s["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {s['total_size_bytes']} != realized {total}")
if len(idx) < 20:
    fail(f"only {len(idx)} unique PSQT tensors")
if total > 1_000_000_000:
    fail("primary bytes exceed 1 GB")
if not sizes or statistics.median(sizes) < 1000:
    fail("median sample below 1000 values")

print(f"samples={len(idx)} total_size_bytes={total} errors={len(errors)}")
if errors:
    raise SystemExit(1)
