#!/usr/bin/env python3
"""Independent re-derivation and checks of the gaitndd foot-force samples.

Uses its own header tokenizer (regex) and its own format-212 decoder (each
3-byte group read as a 24-bit little-endian integer v: sample A = v & 0xFFF,
sample B = bits 16-23 of v as its low byte plus bits 12-15 of v as its high
nibble), recomputes per-file statistics from a code
histogram, re-applies the keep rule, and compares sample bytes, every index
field, ingest stats, manifest totals, stray files and payload uniqueness.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitndd_pins as P  # noqa: E402
import gaitndd_synth as S  # noqa: E402

DATASET_ID = "physionet_gaitndd_fsr_foot_force_i16"
SERIES_ID = "gaitndd_fsr_foot_force_i16"
SIG_RE = re.compile(
    r"^(?P<file>\S+)\s+212\s+(?P<gain>\d+)\s+12\s+0\s+(?P<init>-?\d+)\s+(?P<cks>-?\d+)\s+0\s+(?P<desc>left-foot|right-foot)\s*$"
)


def sx12(x: int) -> int:
    return (x ^ 0x800) - 0x800


def decode(raw: bytes) -> list[int]:
    if len(raw) % 3:
        raise ValueError("length not a multiple of 3")
    out = [0] * (2 * (len(raw) // 3))
    j = 0
    for i in range(0, len(raw), 3):
        v = int.from_bytes(raw[i:i + 3], "little")
        out[j] = sx12(v & 0xFFF)
        out[j + 1] = sx12(((v >> 16) & 0xFF) | ((v >> 4) & 0xF00))
        j += 2
    return out


def header_specs(text: str, record: str, frames: int) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    if not re.fullmatch(rf"{re.escape(record)}\s+2\s+300\s+{frames}\s*", lines[0]):
        raise ValueError(f"{record}: record line {lines[0]!r}")
    specs = {}
    for line in lines[1:]:
        m = SIG_RE.match(line)
        if not m:
            raise ValueError(f"{record}: signal line {line!r}")
        ext = m["file"].rsplit(".", 1)[1]
        want = {"let": "left-foot", "rit": "right-foot"}[ext]
        if m["file"] != f"{record}.{ext}" or m["desc"] != want:
            raise ValueError(f"{record}: signal line {line!r}")
        specs[ext] = (int(m["gain"]), int(m["init"]), int(m["cks"]))
    if set(specs) != {"let", "rit"}:
        raise ValueError(f"{record}: signals {sorted(specs)}")
    return specs


def validate(values: list[int], spec: tuple[int, int, int], frames: int) -> None:
    _, init, cks = spec
    if len(values) != frames:
        raise ValueError("frame count")
    if struct.unpack("<h", struct.pack("<H", sum(values) % 65536))[0] != cks:
        raise ValueError("checksum")
    if not (values[0] == init or (init == -32768 and values[0] == -2048)):
        raise ValueError("initial value")


def histogram_stats(values: list[int]) -> dict:
    hist = [0] * 4096
    for v in values:
        hist[v + 2048] += 1
    n = len(values)
    nz = [i for i, c in enumerate(hist) if c]
    best = max(hist)
    mode_idx = hist.index(best)  # lowest code among ties

    def pct(p: int) -> int:
        rank = (p * (n - 1)) // 100
        acc = 0
        for i, c in enumerate(hist):
            acc += c
            if acc > rank:
                return i - 2048
        raise AssertionError

    return {
        "value_count": n, "min": nz[0] - 2048, "max": nz[-1] - 2048,
        "p05": pct(5), "p50": pct(50), "p95": pct(95), "distinct_codes": len(nz),
        "invalid_count": hist[0], "invalid_share": round(hist[0] / n, 6),
        "rail_high_count": hist[4095], "mode_code": mode_idx - 2048, "mode_share": round(best / n, 6),
    }


def excluded_by(st: dict) -> list[str]:
    r = []
    if st["invalid_count"] / st["value_count"] > P.MAX_INVALID_SHARE:
        r.append("invalid_share")
    if st["mode_share"] > P.MAX_MODE_SHARE:
        r.append("mode_share")
    if st["distinct_codes"] < P.MIN_DISTINCT_CODES:
        r.append("distinct_codes")
    return r


def self_test() -> None:
    sig = S.synthetic_signals(seed=7, n=4000)
    n = len(sig["let"])
    specs = header_specs(S.synthetic_header("synthv", sig, gain=1000), "synthv", n)
    for ext in ("let", "rit"):
        raw = S.encode_212(sig[ext])
        vals = decode(raw)
        assert vals == sig[ext], "verify self-test decode"
        validate(vals, specs[ext], n)
        for bad in (raw[:-3], raw[:5] + bytes([raw[5] ^ 0x01]) + raw[6:]):
            try:
                validate(decode(bad), specs[ext], n)
            except ValueError:
                continue
            raise AssertionError("verify self-test: bad payload accepted")
    assert decode(bytes([0x00, 0x88, 0x00, 0xFF, 0x77, 0xFF])) == [-2048, -2048, 2047, 2047]
    st = histogram_stats([-2048] * 600 + list(range(-200, 200)))
    assert excluded_by(st) == ["invalid_share", "mode_share"], excluded_by(st)
    print("verify self-test ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    self_test()

    errors: list[str] = []
    rows = [json.loads(ln) for ln in args.index.read_text().splitlines() if ln.strip()]
    rows_by_path = {r["sample_path"]: r for r in rows}
    if len(rows_by_path) != len(rows):
        errors.append("duplicate sample_path in index")
    stats = json.loads(args.stats.read_text())
    series_dir = args.samples_root / SERIES_ID

    expected_paths, kept, excluded, seen_hashes = [], [], [], set()
    per_file_stats = {e["sample"]: e for e in stats["per_file"]}
    total_values = 0
    for pin in P.record_rows():
        rec = pin["record"]
        hea = (args.download_dir / f"{rec}.hea").read_bytes()
        if hashlib.sha256(hea).hexdigest() != pin["hea_sha256"]:
            errors.append(f"{rec}.hea hash")
            continue
        specs = header_specs(hea.decode("ascii"), rec, P.FRAMES)
        for ext, foot in (("let", "left"), ("rit", "right")):
            raw = (args.download_dir / f"{rec}.{ext}").read_bytes()
            if hashlib.sha256(raw).hexdigest() != pin[f"{ext}_sha256"]:
                errors.append(f"{rec}.{ext} hash")
                continue
            vals = decode(raw)
            try:
                validate(vals, specs[ext], P.FRAMES)
            except ValueError as exc:
                errors.append(f"{rec}.{ext}: {exc}")
                continue
            st = histogram_stats(vals)
            reasons = excluded_by(st)
            name = f"{rec}_{foot}"
            ps = per_file_stats.get(name)
            if ps is None:
                errors.append(f"{name} missing from ingest stats")
            else:
                for k, v in st.items():
                    if ps.get(k) != v:
                        errors.append(f"{name} stats {k}: {ps.get(k)} != {v}")
                if ps.get("excluded_reasons") != reasons or ps.get("header_gain") != specs[ext][0]:
                    errors.append(f"{name} stats exclusion/gain mismatch")
            if reasons:
                excluded.append(name)
                continue
            kept.append(name)
            path = series_dir / f"{name}.bin"
            rel = path.relative_to(args.data_root).as_posix()
            expected_paths.append(rel)
            payload = struct.pack(f"<{len(vals)}h", *vals)
            digest = hashlib.sha256(payload).hexdigest()
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                errors.append(f"{rel}: sample bytes differ from re-derivation")
            if digest in seen_hashes:
                errors.append(f"{rel}: duplicate payload")
            seen_hashes.add(digest)
            if st["max"] == st["min"]:
                errors.append(f"{rel}: constant")
            total_values += len(vals)
            row = rows_by_path.get(rel)
            want = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": 2 * len(vals), "value_count": len(vals),
                "record": rec, "foot": foot, "subject_group": rec.rstrip("0123456789"),
                "source_file": f"{rec}.{ext}", "header_gain": specs[ext][0], "sampling_hz": 300,
                "min": st["min"], "max": st["max"], "distinct_codes": st["distinct_codes"],
                "invalid_count": st["invalid_count"], "mode_code": st["mode_code"],
                "mode_share": st["mode_share"], "sha256": digest,
            }
            if row != want:
                errors.append(f"{rel}: index row mismatch")

    if len(kept) < P.MIN_KEPT_FILES:
        errors.append(f"only {len(kept)} kept")
    if set(rows_by_path) != set(expected_paths):
        errors.append("index rows do not match expected sample set")
    on_disk = sorted(p.relative_to(args.data_root).as_posix() for p in args.samples_root.rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        errors.append("stray or missing files under samples root")
    if stats.get("kept") != kept or stats.get("excluded") != excluded:
        errors.append("ingest stats keep/exclude lists differ")
    if stats.get("total_values") != total_values:
        errors.append("ingest stats total_values differs")

    manifest = tomllib.loads(args.manifest.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest series missing")
    else:
        s = series[0]
        if s["sample_count"] != len(kept) or s["total_size_bytes"] != 2 * total_values:
            errors.append(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(kept)}/{2 * total_values}")
    sizes = sorted(r["value_count"] for r in rows)
    if not (total_values >= 10_000 and sizes and sizes[len(sizes) // 2] >= 1_000):
        errors.append("acceptance floors not met")

    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        print(f"verify FAILED with {len(errors)} errors")
        return 1
    print(f"verify ok: {len(kept)} samples kept, {len(excluded)} excluded, {total_values} values, {2 * total_values} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
