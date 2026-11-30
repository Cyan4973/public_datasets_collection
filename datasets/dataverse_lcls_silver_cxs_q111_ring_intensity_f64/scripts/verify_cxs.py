#!/usr/bin/env python3
"""Independent verifier for dataverse_lcls_silver_cxs_q111_ring_intensity_f64.

Does not import cxs_h5.py. Re-parses every pinned HDF5 file with its own
reader, re-applies the shot policy with array-based code, byte-compares
every emitted sample against its source row, and re-checks the sample index,
manifest totals and degeneracy rules.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "dataverse_lcls_silver_cxs_q111_ring_intensity_f64"
SERIES_ID = "lcls_cxs_silver_q111_ring_intensity_f64"
PHI = 4320
ROW = PHI * 8
MIN_VALID = 432
MASKED_SHARE = 0.5
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


class Mini:
    """Minimal independent HDF5 walker for this deposit's files."""

    def __init__(self, data: bytes):
        self.d = data

    def u(self, fmt: str, off: int):
        if off < 0 or off + struct.calcsize(fmt) > len(self.d):
            fail(f"read beyond file end at {off}")
        return struct.unpack_from(fmt, self.d, off)

    def messages(self, oh: int):
        ver, nmsg, hsize = self.u("<B", oh)[0], self.u("<H", oh + 2)[0], self.u("<I", oh + 8)[0]
        if ver != 1:
            fail(f"object header version {ver}")
        pending = [(oh + 16, oh + 16 + hsize)]
        got = []
        while pending and len(got) < nmsg:
            p, end = pending.pop(0)
            while p + 8 <= end and len(got) < nmsg:
                t, sz, fl = self.u("<HHB", p)
                if fl & 2:
                    fail("shared message")
                body = self.d[p + 8:p + 8 + sz]
                if t == 0x10:
                    a, n = struct.unpack_from("<QQ", body)
                    pending.append((a, a + n))
                got.append((t, body))
                p += 8 + sz
        if len(got) != nmsg:
            fail("object header message count mismatch")
        return got

    def data_object(self):
        if self.d[:8] != b"\x89HDF\r\n\x1a\n" or self.d[8] != 0:
            fail("not an HDF5 superblock v0 file")
        if self.d[13] != 8 or self.d[14] != 8:
            fail("offset/length sizes are not 8")
        eof = self.u("<Q", 40)[0]
        if eof != len(self.d) or self.u("<Q", 24)[0] != 0:
            fail("superblock eof/base mismatch")
        root = self.u("<Q", 64)[0]
        stab = [b for t, b in self.messages(root) if t == 0x11]
        if len(stab) != 1:
            fail("root group has no symbol table")
        tree, heap = struct.unpack_from("<QQ", stab[0])
        if self.d[heap:heap + 4] != b"HEAP":
            fail("no local heap")
        hlen, _, hdat = self.u("<QQQ", heap + 8)
        names = {}
        stack = [tree]
        while stack:
            node = stack.pop()
            if self.d[node:node + 4] != b"TREE" or self.d[node + 4] != 0:
                fail("bad group B-tree node")
            level, used = self.d[node + 5], self.u("<H", node + 6)[0]
            for i in range(used):
                child = self.u("<Q", node + 24 + 8 + 16 * i)[0]
                if level:
                    stack.append(child)
                    continue
                if self.d[child:child + 4] != b"SNOD":
                    fail("bad SNOD")
                for k in range(self.u("<H", child + 6)[0]):
                    noff, oh = self.u("<QQ", child + 8 + 40 * k)
                    raw = self.d[hdat + noff:hdat + hlen]
                    names[raw[:raw.index(b"\x00")].decode()] = oh
        if set(names) != {"data"}:
            fail(f"root links {sorted(names)}")
        dims = addr = size = None
        ftype = None
        for t, b in self.messages(names["data"]):
            if t == 1:
                rank = b[1]
                start = 8 if b[0] == 1 else 4
                dims = struct.unpack_from(f"<{rank}Q", b, start)
            elif t == 3:
                ftype = b[:20]
            elif t == 8:
                if b[0] != 3 or b[1] != 1:
                    fail("layout is not v3 contiguous")
                addr, size = struct.unpack_from("<QQ", b, 2)
            elif t == 0x0B:
                fail("filter pipeline present")
        expected_type = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<IHHBBBBI", 8, 0, 64, 52, 11, 0, 52, 1023)
        if ftype is None or ftype[0] & 0x0F != 1 or ftype[1:] != expected_type[1:]:
            fail(f"datatype {ftype.hex() if ftype else None} is not IEEE LE binary64")
        if dims is None or len(dims) != 2 or dims[1] != PHI:
            fail(f"dims {dims}")
        if addr is None or size != dims[0] * ROW or addr + size > len(self.d):
            fail(f"layout {addr} {size} vs dims {dims}")
        return dims[0], addr


def shot_policy(row: bytes) -> dict:
    a = array.array("d")
    a.frombytes(row)
    if sys.byteorder != "little":
        a.byteswap()
    sent = a.count(-1.0)
    finite = [v for v in a if v == v and v not in (math.inf, -math.inf)]
    nonfinite = PHI - len(finite)
    valid = [v for v in finite if v != -1.0]
    reasons = []
    if nonfinite:
        reasons.append("nonfinite")
    if len(valid) < MIN_VALID:
        reasons.append("too_few_valid")
    elif max(valid) == min(valid):
        reasons.append("constant_valid")
    flags = []
    if sent / PHI > MASKED_SHARE:
        flags.append("mostly_masked")
    neg = sum(1 for v in valid if v < 0)
    if neg:
        flags.append("other_negative")
    return {"sent": sent, "neg": neg, "reasons": reasons, "flags": flags,
            "min": min(a) if not nonfinite else None, "max": max(a) if not nonfinite else None,
            "vmin": min(valid) if valid else None, "vmax": max(valid) if valid else None,
            "distinct_valid": len(set(valid))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest primary series missing")
    ser = series[0]
    if ser["numeric_kind"] != "float" or ser["bit_width"] != 64 or ser["endianness"] != "little":
        fail("manifest series type mismatch")

    lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if len(sources) != 11:
        fail(f"expected 11 source files, got {len(sources)}")

    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    for ln in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(ln)
        missing = REQUIRED - set(row)
        if missing:
            fail(f"index row missing {missing}")
        if row["sample_path"] in index:
            fail(f"duplicate index row {row['sample_path']}")
        index[row["sample_path"]] = row

    dl = data / "downloads" / DATASET_ID
    readme = dl / "README"
    if not readme.is_file() or hashlib.md5(readme.read_bytes()).hexdigest() != "23f408a5f8892854a904cc4d4126874c":
        fail("deposit README missing or MD5 mismatch")

    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    expected_paths = set()
    seen_hash = {}
    total = kept = dropped = flagged = 0
    sent_shares = []
    next_shot = 0
    for src in sources:
        start, end, nrows = int(src["shot_start"]), int(src["shot_end"]), int(src["rows"])
        if start != next_shot or end - start + 1 != nrows:
            fail(f"non-contiguous shot ranges at {src['filename']}")
        next_shot = end + 1
        blob = (dl / src["filename"]).read_bytes()
        if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["md5"]:
            fail(f"size/MD5 mismatch {src['filename']}")
        rows, addr = Mini(blob).data_object()
        if rows != nrows:
            fail(f"{src['filename']} rows {rows} != {nrows}")
        for r in range(rows):
            shot = start + r
            raw = blob[addr + r * ROW: addr + (r + 1) * ROW]
            pol = shot_policy(raw)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/shot_{shot:05d}.f64"
            path = data / rel
            if pol["reasons"]:
                dropped += 1
                if rel in index or path.exists():
                    fail(f"shot {shot} should be dropped ({pol['reasons']}) but was emitted")
                continue
            if pol["distinct_valid"] < 2:
                fail(f"shot {shot} degenerate")
            expected_paths.add(rel)
            row = index.get(rel)
            if row is None:
                fail(f"index lacks {rel}")
            got = path.read_bytes()
            if got != raw:
                fail(f"{rel} differs from source row {r} of {src['filename']}")
            digest = hashlib.sha256(got).hexdigest()
            if digest in seen_hash:
                fail(f"duplicate sample content {rel} == {seen_hash[digest]}")
            seen_hash[digest] = rel
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": ROW, "value_count": PHI, "shot": shot, "source_row": r,
                "source_file": src["filename"], "source_file_id": int(src["file_id"]),
                "sentinel_count": pol["sent"], "other_negative_count": pol["neg"],
                "min": pol["min"], "max": pol["max"], "valid_min": pol["vmin"], "valid_max": pol["vmax"],
                "flags": pol["flags"], "sha256": digest, "sentinel_value": -1.0,
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            kept += 1
            total += len(got)
            flagged += bool(pol["flags"])
            sent_shares.append(pol["sent"] / PHI)
    if set(index) != expected_paths:
        fail(f"index has {len(set(index) - expected_paths)} unexpected rows")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != expected_paths:
        fail(f"sample dir has {len(on_disk - expected_paths)} extra / {len(expected_paths - on_disk)} missing files")
    if kept != ser["sample_count"] or total != ser["total_size_bytes"]:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {kept}/{total}")
    if kept < 1000:
        fail(f"only {kept} shots kept")
    if dropped > 0.05 * (kept + dropped):
        fail(f"{dropped} shots dropped (>5%); policy needs review")
    sent_shares.sort()
    print(f"sentinel_share min={sent_shares[0]:.4f} median={sent_shares[len(sent_shares) // 2]:.4f} max={sent_shares[-1]:.4f}")
    print(f"verify_ok samples={kept} dropped={dropped} flagged={flagged} bytes={total}")


if __name__ == "__main__":
    main()
