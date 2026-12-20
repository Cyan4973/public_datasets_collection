#!/usr/bin/env python3
"""Digisonde DPS-4D compressed ionogram (.MMM) reader for the pinned BC840 2023
1.00-18.95 MHz program, pure standard library.

Layout validated on the pinned program (49,152-byte files):
  12 blocks of 4096 bytes. Each block:
    bytes [0, 60)      preface, one decimal digit (or hex nibble) per byte:
                       byte 0 = 9 in block 0 and 8 in later blocks, byte 1 = 0x3C
                       (preface length 60), bytes 3-4 = YY, 5-7 = DDD,
                       8-9 = HH, 10-11 = MM, 12-13 = SS (time of the block),
                       bytes 38-39 = 1, 9 (upper sweep frequency 19 MHz)
    30 frequency groups of 134 bytes from offset 60:
                       6-byte group header: byte 0 = 0x01, bytes 1-2 = BCD
                       frequency in 10 kHz (01 00 = 1.00 MHz ... 18 95 = 18.95 MHz),
                       bytes 3-4 group status (kept as auxiliary knowledge
                       only), byte 5 = 0; then 128 height bytes
    bytes [4080, 4096) block tail: 0x0E followed by 15 zero bytes
  Height byte: high nibble (bits 7-4) = 4-bit echo amplitude code (0-15, the
  instrument's 16 logarithmic amplitude levels); low nibble (bits 3-0) = 4-bit
  echo status code (O/X polarisation + Doppler line number, DPS System Manual
  Section 4, Table 4-2: even = X, odd = O). Only the high nibble is emitted.
  Frequencies rise by 0.05 MHz across the 360 groups (block-major).

Commands:
  selftest
  preface-check --file F --name NAME     (first 64 bytes; used by discover.sh)
  validate --file F --name NAME [--sha256 HEX]
  build --sources TSV --downloads DIR --samples-dir DIR --index JSONL
        --stats JSON --data-root DIR --dataset-id ID --series-id SID
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

FILE_SIZE = 49152
BLOCK = 4096
NBLOCKS = 12
PREFACE = 60
NGROUPS = 30
GROUP = 134
GHDR = 6
NHEIGHTS = 128
TAIL_OFF = PREFACE + NGROUPS * GROUP  # 4080
TAIL = bytes([0x0E]) + bytes(15)
VALUES = NBLOCKS * NGROUPS * NHEIGHTS  # 46080
FIRST_FREQ = 100  # 10 kHz units
FREQ_STEP = 5
# Preface bytes that are constant for the pinned program in every block and
# every file (reference: BC840_2023130120005.MMM block 0); the time digits
# (3-13), block counters and status digits (0, 17, 22-24, 51, 54, 55, 59) vary.
PREFACE_PINNED = {
    1: 0x3C, 2: 0, 14: 1, 15: 1, 16: 5, 18: 0, 19: 0, 20: 0, 21: 0,
    25: 0, 26: 0, 27: 0, 28: 6, 29: 0, 30: 0x0C, 31: 3, 32: 1, 33: 0,
    34: 0, 35: 0, 36: 1, 37: 2, 38: 1, 39: 9, 40: 3, 41: 2, 42: 0,
    43: 1, 44: 4, 45: 0, 46: 4, 47: 1, 48: 5, 49: 1, 50: 5, 52: 4,
    53: 0, 56: 1, 57: 2, 58: 3,
}
NAME_RE = re.compile(r"^BC840_(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})\.MMM$")


class LayoutError(ValueError):
    pass


def bcd(byte: int) -> int:
    hi, lo = byte >> 4, byte & 0x0F
    if hi > 9 or lo > 9:
        raise LayoutError(f"non-BCD byte 0x{byte:02x}")
    return hi * 10 + lo


def digits(seq: bytes) -> int:
    value = 0
    for d in seq:
        if d > 9:
            raise LayoutError(f"preface digit {d} > 9")
        value = value * 10 + d
    return value


def check_preface(pre: bytes, block: int, name: str) -> int:
    """Validate one 60-byte preface; return block time in seconds of day."""
    m = NAME_RE.match(name)
    if not m:
        raise LayoutError(f"bad file name {name}")
    year, doy, hh, mm, ss = (int(x) for x in m.groups())
    if pre[0] != (9 if block == 0 else 8):
        raise LayoutError(f"block {block}: preface byte0 {pre[0]}")
    for pos, want in PREFACE_PINNED.items():
        if pre[pos] != want:
            raise LayoutError(f"block {block}: preface byte {pos} = {pre[pos]} (program pin {want})")
    if digits(pre[3:5]) != year % 100 or digits(pre[5:8]) != doy:
        raise LayoutError(f"block {block}: preface date {bytes(pre[3:8]).hex()} != {name}")
    t = digits(pre[8:10]) * 3600 + digits(pre[10:12]) * 60 + digits(pre[12:14])
    start = hh * 3600 + mm * 60 + ss
    if not (start <= t <= start + 900):
        raise LayoutError(f"block {block}: preface time {t} outside [{start}, {start + 900}]")
    return t


def parse(data: bytes, name: str) -> bytearray:
    """Validate the whole file; return the 46,080 4-bit amplitude codes (byte >> 4)."""
    if len(data) != FILE_SIZE:
        raise LayoutError(f"size {len(data)} != {FILE_SIZE}")
    out = bytearray(VALUES)
    prev_t = -1
    n = 0
    for b in range(NBLOCKS):
        blk = data[b * BLOCK:(b + 1) * BLOCK]
        t = check_preface(blk[:PREFACE], b, name)
        if t < prev_t:
            raise LayoutError(f"block {b}: preface time decreases")
        prev_t = t
        if blk[TAIL_OFF:] != TAIL:
            raise LayoutError(f"block {b}: tail {blk[TAIL_OFF:].hex()}")
        for g in range(NGROUPS):
            off = PREFACE + g * GROUP
            hdr = blk[off:off + GHDR]
            want = FIRST_FREQ + FREQ_STEP * (b * NGROUPS + g)
            if hdr[0] != 1 or hdr[5] != 0:
                raise LayoutError(f"block {b} group {g}: header {hdr.hex()}")
            freq = bcd(hdr[1]) * 100 + bcd(hdr[2])
            if freq != want:
                raise LayoutError(f"block {b} group {g}: frequency {freq} != {want} (x10 kHz)")
            for x in blk[off + GHDR:off + GROUP]:
                out[n] = x >> 4
                n += 1
    return out


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def degeneracy(values: bytes) -> dict:
    hist = [0] * 16
    for v in values:
        hist[v] += 1
    mode = max(hist)
    return {
        "distinct": sum(1 for h in hist if h),
        "mode_share": mode / len(values),
        "min": min(i for i, h in enumerate(hist) if h),
        "max": max(i for i, h in enumerate(hist) if h),
        "zero_share": hist[0] / len(values),
        "hist": hist,
    }


def check_degenerate(stats: dict, name: str) -> None:
    if stats["distinct"] < 5:
        raise LayoutError(f"{name}: only {stats['distinct']} distinct amplitude codes")
    if stats["mode_share"] > 0.6:
        raise LayoutError(f"{name}: mode share {stats['mode_share']:.3f} > 0.6")
    if stats["zero_share"] > 0.05:
        raise LayoutError(f"{name}: amplitude-0 share {stats['zero_share']:.3f} > 0.05 (blank groups)")


# ---------------------------------------------------------------- selftest

def synth(name: str, seed: int = 7) -> tuple[bytes, bytes]:
    m = NAME_RE.match(name)
    year, doy, hh, mm, ss = (int(x) for x in m.groups())
    data = bytearray()
    expect = bytearray()
    state = seed
    for b in range(NBLOCKS):
        pre = bytearray(PREFACE)
        pre[0] = 9 if b == 0 else 8
        for pos, want in PREFACE_PINNED.items():
            pre[pos] = want
        t = hh * 3600 + mm * 60 + ss + 20 * b
        stamp = f"{year % 100:02d}{doy:03d}{t // 3600:02d}{t % 3600 // 60:02d}{t % 60:02d}"
        pre[3:14] = bytes(int(c) for c in stamp)
        blk = bytearray(pre)
        for g in range(NGROUPS):
            f = FIRST_FREQ + FREQ_STEP * (b * NGROUPS + g)
            blk += bytes([1, int(str(f // 100), 16), int(f"{f % 100:02d}", 16), 0x12, 0x34, 0])
            for _ in range(NHEIGHTS):
                state = (state * 1103515245 + 12345) & 0x7FFFFFFF
                byte = (state >> 16) & 0xFF
                blk.append(byte)
                expect.append(byte >> 4)
        blk += TAIL
        assert len(blk) == BLOCK
        data += blk
    return bytes(data), bytes(expect)


def selftest() -> None:
    name = "BC840_2023150120005.MMM"
    data, expect = synth(name)
    got = parse(data, name)
    assert bytes(got) == expect, "amplitude extraction mismatch"
    assert bcd(0x18) * 100 + bcd(0x95) == 1895
    # corruptions must be rejected
    cases = {
        "size": data[:-1],
        "freq": data[:60 + 134 * 5 + 2] + bytes([0x99]) + data[60 + 134 * 5 + 3:],
        "tail": data[:TAIL_OFF] + bytes(16) + data[BLOCK:],
        "upper18": data[:39] + bytes([8]) + data[40:],
        "date": data[:7] + bytes([9]) + data[8:],
        "byte0": data[:BLOCK] + bytes([9]) + data[BLOCK + 1:],
    }
    for label, bad in cases.items():
        try:
            parse(bad, name)
        except LayoutError:
            continue
        raise AssertionError(f"corruption '{label}' not rejected")
    try:
        parse(data, "BC840_2023151120005.MMM")
    except LayoutError:
        pass
    else:
        raise AssertionError("date mismatch with file name not rejected")
    print("selftest ok: synthetic 12-block MMM decoded byte-exact; 7 corruptions rejected")


# ---------------------------------------------------------------- commands

def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append({k: ("" if v == "-" else v) for k, v in zip(header, line.rstrip("\n").split("\t"))})
    return rows


def cmd_preface_check(args) -> int:
    data = Path(args.file).read_bytes()
    if len(data) < 64:
        print(f"short preface read {len(data)}")
        return 1
    try:
        check_preface(data[:PREFACE], 0, args.name)
        hdr = data[PREFACE:PREFACE + 4]
        if hdr[0] != 1 or hdr[1] != 0x01 or hdr[2] != 0x00:
            raise LayoutError(f"first group header {hdr.hex()}")
    except LayoutError as exc:
        print(f"reject {exc}")
        return 1
    print("ok")
    return 0


def cmd_validate(args) -> int:
    data = Path(args.file).read_bytes()
    try:
        if args.sha256 and sha256_hex(data) != args.sha256:
            raise LayoutError("sha256 mismatch with pin")
        values = parse(data, args.name)
        check_degenerate(degeneracy(values), args.name)
    except LayoutError as exc:
        print(f"INVALID {args.name}: {exc}")
        return 1
    return 0


def cmd_validate_all(args) -> int:
    """download.sh post-pass: validate every selected file. A pinned SHA-256
    mismatch is fatal; an unpinned file that fails the layout is removed and
    recorded in rejected.tsv (skipped, listed); valid files go to sha256.tsv."""
    rows = [r for r in read_sources(Path(args.sources)) if r["status"] == "selected"]
    downloads = Path(args.downloads)
    good, bad = [], []
    for r in rows:
        fname = r["filename"]
        path = downloads / r["doy"] / fname
        if not path.exists():
            raise SystemExit(f"FATAL: {fname} missing after download")
        data = path.read_bytes()
        sha = sha256_hex(data)
        if r.get("sha256"):
            if sha != r["sha256"]:
                path.unlink()
                raise SystemExit(f"FATAL: {fname} sha256 {sha} != pinned {r['sha256']} (removed; rerun to refetch)")
        try:
            values = parse(data, fname)
            check_degenerate(degeneracy(values), fname)
        except LayoutError as exc:
            if r.get("sha256"):
                raise SystemExit(f"FATAL: pinned file {fname} fails layout: {exc}")
            print(f"reject {fname}: {exc}")
            bad.append((fname, str(exc).replace("\t", " ")))
            path.unlink()
            continue
        good.append((sha, fname))
    limit = max(5, len(rows) // 20)
    if len(bad) > limit:
        raise SystemExit(f"FATAL: {len(bad)} of {len(rows)} files fail layout validation (> {limit}); program pin is stale")
    (downloads / "sha256.tsv").write_text("".join(f"{s}\t{f}\n" for s, f in good), encoding="utf-8")
    (downloads / "rejected.tsv").write_text("".join(f"{f}\t{why}\n" for f, why in bad), encoding="utf-8")
    print(f"validated {len(good)} files; rejected {len(bad)}")
    return 0


def cmd_build(args) -> int:
    rows = [r for r in read_sources(Path(args.sources)) if r["status"] == "selected"]
    downloads = Path(args.downloads)
    sha_tsv = downloads / "sha256.tsv"
    recorded = {}
    for line in sha_tsv.read_text(encoding="utf-8").splitlines():
        sha, fname = line.split("\t")
        recorded[fname] = sha
    rejected = {}
    rej_tsv = downloads / "rejected.tsv"
    if rej_tsv.exists():
        for line in rej_tsv.read_text(encoding="utf-8").splitlines():
            fname, reason = line.split("\t", 1)
            rejected[fname] = reason
    out_dir = Path(args.samples_dir) / args.series_id
    if out_dir.exists():
        for old in out_dir.glob("*.u8"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_root = Path(args.data_root)
    index_rows = []
    totals = [0] * 16
    flagged = []
    skipped = []
    for r in rows:
        fname = r["filename"]
        path = downloads / r["doy"] / fname
        if fname in rejected:
            skipped.append({"file": fname, "reason": "download validation: " + rejected[fname]})
            continue
        if fname not in recorded:
            raise SystemExit(f"FATAL: {fname} neither validated nor rejected by download.sh")
        data = path.read_bytes()
        sha = sha256_hex(data)
        if sha != recorded[fname] or (r.get("sha256") and sha != r["sha256"]):
            raise SystemExit(f"FATAL: {fname} sha256 differs from download record/pin")
        values = parse(data, fname)
        st = degeneracy(values)
        check_degenerate(st, fname)
        if st["mode_share"] > 0.40:
            flagged.append({"file": fname, "mode_share": round(st["mode_share"], 4)})
        for i, h in enumerate(st["hist"]):
            totals[i] += h
        sample = out_dir / (fname[:-4] + ".u8")
        sample.write_bytes(values)
        index_rows.append({
            "dataset_id": args.dataset_id,
            "series_id": args.series_id,
            "sample_path": os.path.relpath(sample, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(values),
            "value_count": len(values),
            "source_file": fname,
            "source_sha256": sha,
            "min": st["min"],
            "max": st["max"],
        })
    index_rows.sort(key=lambda x: x["sample_path"])
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with index.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "samples": len(index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "skipped_selected_files": skipped,
        "amplitude_histogram": totals,
        "mode_share_over_0_40": flagged,
    }
    sp = Path(args.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"built {len(index_rows)} samples, {stats['total_bytes']} bytes; skipped {len(skipped)}; flagged {len(flagged)}")
    print("amplitude histogram:", totals)
    if not index_rows:
        raise SystemExit("FATAL: no samples")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("preface-check")
    p.add_argument("--file", required=True)
    p.add_argument("--name", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--sha256", default="")
    p = sub.add_parser("validate-all")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    for opt in ("sources", "downloads", "samples-dir", "index", "stats", "data-root", "dataset-id", "series-id"):
        p.add_argument("--" + opt, required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
        return 0
    return {"preface-check": cmd_preface_check, "validate": cmd_validate,
            "validate-all": cmd_validate_all, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
