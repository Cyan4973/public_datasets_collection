#!/usr/bin/env python3
"""Independent verifier for cmu_arctic_bdl_egg_laryngograph_i16.

Does not use zipfile or the builder's RIFF walker: it parses the zip end of
central directory and central directory by hand, checks the pinned SHA-256 of
the central directory, inflates each member from its local header with zlib,
checks CRC-32, decodes the WAV with the stdlib `wave` module, de-interleaves
channel 1 by byte slicing, and byte-compares against the emitted samples. It
re-applies the same channel-identity and degenerate-channel policy, checks
every index field, and checks the manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import struct
import sys
import tomllib
import wave
import zlib
from array import array
from pathlib import Path

DATASET_ID = "cmu_arctic_bdl_egg_laryngograph_i16"
SERIES_ID = "bdl_egg_laryngograph_32khz_i16"
ZIP_NAME = "cmu_us_bdl_arctic-WAVEGG.zip"
ZIP_SIZE = 379_550_478
CD_OFFSET = 379_439_117
CD_TAIL_SHA256 = "7c657cb67be2568e1dbc1d86d377cd0b85588ab6f2f20a0c74f47b011842eb5d"
MEMBER_RE = re.compile(r"cmu_us_bdl_arctic/orig/(arctic_[ab]\d{4})\.wav")
EXPECTED_WAVS = 1131
IDENTITY_FACTOR = 3.0
MAX_SKIPPED = 11
MIN_DISTINCT = 256
MIN_FRAMES = 1000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def central_directory(fh) -> list[dict]:
    fh.seek(CD_OFFSET)
    tail = fh.read()
    if hashlib.sha256(tail).hexdigest() != CD_TAIL_SHA256:
        fail("central directory SHA-256 differs from the pinned value")
    eocd = tail[-22:]
    sig, _, _, n_here, n_total, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0 or cd_off != CD_OFFSET or n_here != n_total:
        fail("unexpected end-of-central-directory record")
    entries = []
    p = 0
    for _ in range(n_total):
        (sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, fnl, exl, cml,
         _dsk, _ia, _ea, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if sig != 0x02014B50:
            fail("bad central directory entry signature")
        name = tail[p + 46:p + 46 + fnl].decode("utf-8")
        entries.append({"name": name, "flags": flags, "method": method, "crc": crc,
                        "csize": csize, "usize": usize, "lho": lho})
        p += 46 + fnl + exl + cml
    if p != cd_size:
        fail("central directory size mismatch")
    return entries


def read_member(fh, e: dict) -> bytes:
    fh.seek(e["lho"])
    hdr = fh.read(30)
    sig, _v, flags, method, _t, _d, _crc, _cs, _us, fnl, exl = struct.unpack("<IHHHHHIIIHH", hdr)
    if sig != 0x04034B50 or method != 8 or flags & 0x9:
        fail(f"{e['name']}: unexpected local header")
    if fh.read(fnl).decode("utf-8") != e["name"]:
        fail(f"{e['name']}: local/central name mismatch")
    fh.seek(exl, 1)
    comp = fh.read(e["csize"])
    d = zlib.decompressobj(-15)
    raw = d.decompress(comp) + d.flush()
    if not d.eof or len(raw) != e["usize"] or zlib.crc32(raw) != e["crc"]:
        fail(f"{e['name']}: inflate/CRC-32 check failed")
    return raw


def rough(vals: array) -> float:
    n = len(vals)
    m = sum(vals) / n
    dev = 0.0
    for v in vals:
        dev += abs(v - m)
    if dev == 0:
        return float("inf")
    tot = 0
    prev = vals[0]
    for v in vals[1:]:
        tot += abs(v - prev)
        prev = v
    return (tot / (n - 1)) / (dev / n)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root.resolve()
    zpath = root / "downloads" / DATASET_ID / ZIP_NAME
    if zpath.stat().st_size != ZIP_SIZE:
        fail("zip size mismatch")

    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one EGG series")
    series = series[0]

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")

    expected_paths = []
    skipped = []
    total_bytes = 0
    total_values = 0
    clips = 0
    with zpath.open("rb") as fh:
        entries = central_directory(fh)
        wavs = sorted((e for e in entries if MEMBER_RE.fullmatch(e["name"])), key=lambda e: e["name"])
        if len(wavs) != EXPECTED_WAVS:
            fail(f"expected {EXPECTED_WAVS} wav members, found {len(wavs)}")
        for k, e in enumerate(wavs):
            utt = MEMBER_RE.fullmatch(e["name"]).group(1)
            raw = read_member(fh, e)
            with wave.open(io.BytesIO(raw), "rb") as w:
                if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype()) != (2, 2, 32000, "NONE"):
                    fail(f"{utt}: unexpected WAV parameters")
                nframes = w.getnframes()
                pcm = w.readframes(nframes)
            if len(pcm) != 4 * nframes:
                fail(f"{utt}: short PCM read")
            ch0 = bytearray(2 * nframes)
            ch1 = bytearray(2 * nframes)
            ch0[0::2] = pcm[0::4]
            ch0[1::2] = pcm[1::4]
            ch1[0::2] = pcm[2::4]
            ch1[1::2] = pcm[3::4]
            a0 = array("h")
            a0.frombytes(bytes(ch0))
            a1 = array("h")
            a1.frombytes(bytes(ch1))
            if sys.byteorder != "little":
                a0.byteswap()
                a1.byteswap()
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{utt}.bin"
            if nframes < MIN_FRAMES:
                skipped.append(utt)
                continue
            if not (rough(a1) * IDENTITY_FACTOR <= rough(a0)):
                skipped.append(utt)
                continue
            counts: dict[int, int] = {}
            for v in a1:
                counts[v] = counts.get(v, 0) + 1
            if len(counts) < MIN_DISTINCT or max(counts.values()) * 2 > nframes:
                skipped.append(utt)
                continue
            expected_paths.append(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"{utt}: missing from index")
            sample = (root / rel).read_bytes()
            if sample != bytes(ch1):
                fail(f"{utt}: sample bytes differ from independently decoded channel 1")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                    "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(sample),
                    "value_count": nframes, "min": min(a1), "max": max(a1), "distinct_values": len(counts),
                    "clip_count_neg32768": counts.get(-32768, 0), "source_member": e["name"],
                    "sha256": hashlib.sha256(sample).hexdigest()}
            for key, val in want.items():
                if row.get(key) != val:
                    fail(f"{utt}: index field {key}={row.get(key)!r}, expected {val!r}")
            total_bytes += len(sample)
            total_values += nframes
            clips += counts.get(-32768, 0)
            if (k + 1) % 100 == 0:
                print(f"verified {k + 1}/{len(wavs)}", flush=True)

    if len(skipped) > MAX_SKIPPED:
        fail(f"{len(skipped)} files fail the identity/quality policy")
    if [r["sample_path"] for r in rows] != expected_paths:
        fail("index rows differ from the independently derived sample set/order")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(p).name for p in expected_paths):
        fail("sample directory holds unexpected files")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals ({series['sample_count']}, {series['total_size_bytes']}) != realized ({len(rows)}, {total_bytes})")
    sizes = sorted(r["value_count"] for r in rows)
    if total_values < 10_000 or sizes[len(sizes) // 2] < 1000:
        fail("below acceptance floor")
    print(f"skipped={skipped}")
    print(f"VERIFY OK samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"median_values={sizes[len(sizes) // 2]} clip_neg32768_total={clips}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
