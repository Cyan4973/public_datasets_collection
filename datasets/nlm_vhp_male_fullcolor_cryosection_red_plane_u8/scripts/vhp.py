#!/usr/bin/env python3
"""NLM Visible Human Male full-colour cryosections -> red-plane uint8 samples.

Subcommands
  check-listing  parse fullbody/index.html, check the 1,878-file a_vm1001..a_vm2878
                 population, the every-15th selection and the pinned sizes
  validate       semantic check of the downloaded .raw.Z files (size, magic, sha256,
                 pure-stdlib LZW decode to exactly 3*2048*1216 bytes); records sha256
  selftest       LZW decoder self-test on synthetic streams (no gzip needed)
  build          decode every pinned slice, keep the red plane, write samples + index
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import unlzw  # noqa: E402

DATASET_ID = "nlm_vhp_male_fullcolor_cryosection_red_plane_u8"
SERIES_ID = "cryosection_red_plane_u8"
WIDTH, HEIGHT = 2048, 1216
PLANE = WIDTH * HEIGHT  # 2,490,368
DECODED = 3 * PLANE  # 7,471,104 (planar R, G, B; no header)
FIRST, LAST, STEP = 1001, 2878, 15
# Upstream blank placeholders: a_vm2424..a_vm2435 are 5,454-byte files that decode to an
# all-zero 7,471,104-byte image (no photograph). The every-15th selection hits a_vm2426;
# it is downloaded and validated but skipped (not emitted) after confirming it is all zero.
BLANK = frozenset(range(2424, 2436))
BLANK_SIZE = 5454
LISTING_RE = re.compile(
    r"<a href='([^']+)'>[^<]*</a></td><td class='size'>(\d+)</td><td class='date'>([^<]*)</td>")
NAME_RE = re.compile(r"a_vm(\d{4})\.raw\.Z")


def read_table(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["file", "size_bytes", "sha256"]:
            raise SystemExit(f"FATAL: bad table header {header}")
        for line in fh:
            name, size, sha = line.rstrip("\n").split("\t")
            rows.append((name, int(size), sha))
    return rows


def read_sha_record(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("file\t"):
                continue
            name, sha = line.rstrip("\n").split("\t")
            out[name] = sha
    return out


def degeneracy(plane: bytes) -> dict:
    counts = collections.Counter(plane)
    value, top = counts.most_common(1)[0]
    stats = {
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "mode_value": value, "mode_share": round(top / len(plane), 6),
        "mean": round(sum(v * c for v, c in counts.items()) / len(plane), 4),
    }
    problems = []
    if stats["mode_share"] >= 0.80:
        problems.append(f"one value ({value}) covers {stats['mode_share']:.1%} of pixels")
    if stats["distinct"] < 64:
        problems.append(f"only {stats['distinct']} distinct values")
    centre = b"".join(plane[y * WIDTH + 512:y * WIDTH + 1536] for y in range(352, 864))
    ccounts = collections.Counter(centre)
    if ccounts.most_common(1)[0][1] / len(centre) >= 0.50 or len(ccounts) < 32:
        problems.append("flat central 1024x512 region")
    return {"stats": stats, "problems": problems}


def cmd_check_listing(args) -> int:
    text = Path(args.listing).read_text(encoding="utf-8", errors="replace")
    rows = LISTING_RE.findall(text)
    sizes = {name: int(size) for name, size, _ in rows}
    numbers = []
    for name in sizes:
        m = NAME_RE.fullmatch(name)
        if not m:
            raise SystemExit(f"FATAL: unexpected listing entry {name!r}")
        numbers.append(int(m.group(1)))
    numbers.sort()
    if numbers != list(range(FIRST, LAST + 1)):
        raise SystemExit(f"FATAL: listing is not the contiguous a_vm{FIRST}..a_vm{LAST} population "
                         f"({len(numbers)} files, {numbers[:1]}..{numbers[-1:]})")
    blanks = sorted(int(NAME_RE.fullmatch(n).group(1)) for n, sz in sizes.items() if sz < 1_000_000)
    if set(blanks) != BLANK or any(sizes[f"a_vm{n:04d}.raw.Z"] != BLANK_SIZE for n in blanks):
        raise SystemExit(f"FATAL: blank-placeholder set changed upstream: {blanks}")
    selection = [f"a_vm{n:04d}.raw.Z" for n in numbers[::STEP]]
    table = read_table(Path(args.table))
    if [r[0] for r in table] != selection:
        raise SystemExit("FATAL: pinned table differs from the every-15th selection of the listing")
    for name, size, _ in table:
        if sizes[name] != size:
            raise SystemExit(f"FATAL: {name} listed at {sizes[name]} B, pinned {size} B (upstream changed)")
    print(f"listing_ok files={len(numbers)} range=a_vm{numbers[0]}..a_vm{numbers[-1]} "
          f"selected={len(selection)} selected_bytes={sum(r[1] for r in table)}")
    return 0


def cmd_validate(args) -> int:
    table = read_table(Path(args.table))
    dl = Path(args.dl)
    record_path = Path(args.sha_record)
    record = read_sha_record(record_path)
    new_record = {}
    for name, size, pinned in table:
        path = dl / name
        data = path.read_bytes()
        if len(data) != size:
            raise SystemExit(f"FATAL: {name} is {len(data)} B, pinned {size} B")
        if data[:3] != b"\x1f\x9d\x90":
            raise SystemExit(f"FATAL: {name} lacks the 1f 9d 90 compress header (block mode, 16 bits)")
        sha = hashlib.sha256(data).hexdigest()
        if pinned and sha != pinned:
            raise SystemExit(f"FATAL: {name} sha256 {sha} != pinned {pinned}")
        if name in record and record[name] != sha:
            raise SystemExit(f"FATAL: {name} sha256 changed since first download ({record[name]} -> {sha})")
        decoded = unlzw.decompress(data)
        if len(decoded) != DECODED:
            raise SystemExit(f"FATAL: {name} decodes to {len(decoded)} B, expected {DECODED}")
        new_record[name] = sha
    tmp = record_path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("file\tsha256\n")
        for name, _, _ in table:
            fh.write(f"{name}\t{new_record[name]}\n")
    os.replace(tmp, record_path)
    print(f"validate_ok files={len(table)} decoded_each={DECODED} sha_record={record_path}")
    return 0


def cmd_selftest(args) -> int:
    # Hand-built streams: header 1f 9d 90, codes packed LSB-first in 9-bit groups.
    def pack(codes, n_bits, pad_group):
        v = 0
        for i, c in enumerate(codes):
            v |= c << (i * n_bits)
        nbytes = n_bits if pad_group else (len(codes) * n_bits + 7) // 8
        return v.to_bytes(n_bits, "little")[:nbytes]

    # "ABABABA": A=65 B=66 -> codes 65 66 257(AB) 259(ABA, KwKwK case)
    stream = b"\x1f\x9d\x90" + pack([65, 66, 257, 259], 9, False)
    assert unlzw.decompress(stream) == b"ABABABA", unlzw.decompress(stream)
    # CLEAR handling: "AB", CLEAR (group padded to 9 bytes), then "BA"
    stream = b"\x1f\x9d\x90" + pack([65, 66, 256], 9, True) + pack([66, 65], 9, False)
    assert unlzw.decompress(stream) == b"ABBA"
    # width growth 9 -> 10 bits with group padding: 256 distinct literals then more
    data = bytes(range(256)) + bytes(range(256))
    codes = list(data[:256])
    # after 256 literals free_ent = 257 + 255 = 512 > 511 -> next code is 10 bits; the
    # 256 nine-bit codes fill exactly 32 groups, so no padding at this boundary
    stream = b"\x1f\x9d\x90" + b"".join(pack(codes[i:i + 8], 9, True) for i in range(0, 256, 8))
    stream += pack([256 + 1], 10, False)  # entry 257 = bytes 0,1
    assert unlzw.decompress(stream) == bytes(range(256)) + b"\x00\x01"
    # CLEAR mid-group after growth: 9-bit era of 256 codes, 10-bit CLEAR in slot 0 of a
    # 10-byte group, rest of that group discarded, then a fresh 9-bit era
    stream = b"\x1f\x9d\x90" + b"".join(pack(codes[i:i + 8], 9, True) for i in range(0, 256, 8))
    stream += pack([256], 10, True) + pack([67, 68], 9, False)
    assert unlzw.decompress(stream) == bytes(range(256)) + b"CD"
    # invalid code must fail
    try:
        unlzw.decompress(b"\x1f\x9d\x90" + pack([65, 300], 9, False))
    except unlzw.LZWError:
        pass
    else:
        raise AssertionError("invalid code accepted")
    print("selftest_ok unlzw (KwKwK, CLEAR group padding, 9->10 bit growth, invalid code)")
    return 0


def cmd_build(args) -> int:
    table = read_table(Path(args.table))
    dl = Path(args.dl)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    record = read_sha_record(Path(args.sha_record))
    rows, slices, skipped = [], [], []
    for name, size, pinned in table:
        data = (dl / name).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        expected = pinned or record.get(name)
        if len(data) != size or not expected or sha != expected:
            raise SystemExit(f"FATAL: {name} does not match its pinned/recorded size and sha256")
        decoded = unlzw.decompress(data)
        if len(decoded) != DECODED:
            raise SystemExit(f"FATAL: {name} decodes to {len(decoded)} B")
        stem = name[:-len(".raw.Z")]
        slice_no = int(stem[4:])
        if slice_no in BLANK:
            if size != BLANK_SIZE or decoded.count(0) != DECODED:
                raise SystemExit(f"FATAL: {name} is in the blank range but is not an all-zero placeholder")
            skipped.append(name)
            print(f"{name} skipped: upstream blank placeholder (all {DECODED} bytes zero)", flush=True)
            continue
        red = decoded[:PLANE]
        check = degeneracy(red)
        if check["problems"]:
            raise SystemExit(f"FATAL: degenerate red plane in {name}: {check['problems']}")
        out = out_dir / f"{stem}.bin"
        out.write_bytes(red)
        rel = out.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": PLANE, "value_count": PLANE,
            "shape": [HEIGHT, WIDTH], "axes": ["row", "column"],
            "source_file": name, "source_sha256": sha, "slice_number": slice_no,
            "sha256": hashlib.sha256(red).hexdigest(),
            **check["stats"],
        }
        rows.append(row)
        slices.append(slice_no)
        print(f"{name} -> {rel} min={row['min']} max={row['max']} distinct={row['distinct']} "
              f"mode_share={row['mode_share']} mean={row['mean']}", flush=True)
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate red planes")
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "samples": len(rows), "skipped_blank_placeholders": skipped, "total_bytes": PLANE * len(rows),
        "first_slice": min(slices), "last_slice": max(slices),
        "mode_share_max": max(r["mode_share"] for r in rows),
        "distinct_min": min(r["distinct"] for r in rows),
    }
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print("build_ok " + json.dumps(stats, sort_keys=True))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--listing", required=True)
    p.add_argument("--table", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--table", required=True)
    p.add_argument("--dl", required=True)
    p.add_argument("--sha-record", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("build")
    p.add_argument("--table", required=True)
    p.add_argument("--dl", required=True)
    p.add_argument("--sha-record", required=True)
    p.add_argument("--data-root", required=True)
    args = parser.parse_args()
    return {"check-listing": cmd_check_listing, "validate": cmd_validate,
            "selftest": cmd_selftest, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
