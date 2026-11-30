#!/usr/bin/env python3
"""Decode every gaitndd 1.0.0 foot-force signal (format 212) into one raw
little-endian int16 sample per file, with index rows and ingest stats."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import shutil
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitndd_pins as P  # noqa: E402
import gaitndd_synth as S  # noqa: E402

DATASET_ID = "physionet_gaitndd_fsr_foot_force_i16"
SERIES_ID = "gaitndd_fsr_foot_force_i16"
FOOT_NAME = {"let": "left", "rit": "right"}
GROUPS = ("als", "control", "hunt", "park")


def decode_212(raw: bytes) -> list[int]:
    """Byte-wise format-212 decoder with sign extension at 2048."""
    if len(raw) % 3:
        raise ValueError("format-212 payload length is not a multiple of 3")
    out: list[int] = []
    append = out.append
    for i in range(0, len(raw), 3):
        b0, b1, b2 = raw[i], raw[i + 1], raw[i + 2]
        a = b0 | ((b1 & 0x0F) << 8)
        b = b2 | ((b1 & 0xF0) << 4)
        append(a - 4096 if a >= 2048 else a)
        append(b - 4096 if b >= 2048 else b)
    return out


def parse_header(text: str, record: str, frames: int) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]
    head = lines[0].split()
    if head != [record, "2", "300", str(frames)]:
        raise ValueError(f"{record}: bad record line {lines[0]!r}")
    sig = {}
    for line, (ext, desc) in zip(lines[1:3], P.FEET):
        f = line.split()
        if f[0] != f"{record}.{ext}" or f[1] != "212" or f[3] != "12" or f[4] != "0" or f[8] != desc:
            raise ValueError(f"{record}: bad signal line {line!r}")
        sig[ext] = {"gain": int(f[2]), "initial_value": int(f[5]), "checksum": int(f[6])}
    return sig


def wfdb_checksum(values: list[int]) -> int:
    s = sum(values) & 0xFFFF
    return s - 0x10000 if s >= 0x8000 else s


def check_signal(values: list[int], spec: dict, frames: int, label: str) -> None:
    if len(values) != frames:
        raise ValueError(f"{label}: {len(values)} values != {frames}")
    if wfdb_checksum(values) != spec["checksum"]:
        raise ValueError(f"{label}: WFDB checksum mismatch")
    init = spec["initial_value"]
    ok = values[0] == init or (init == P.HEADER_INVALID_INITIAL and values[0] == P.INVALID_CODE)
    if not ok:
        raise ValueError(f"{label}: initial value {values[0]} != header {init}")


def signal_stats(values: list[int]) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_code, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    srt = sorted(values)
    return {
        "value_count": n,
        "min": srt[0],
        "max": srt[-1],
        "p05": srt[(5 * (n - 1)) // 100],
        "p50": srt[(50 * (n - 1)) // 100],
        "p95": srt[(95 * (n - 1)) // 100],
        "distinct_codes": len(counts),
        "invalid_count": counts.get(P.INVALID_CODE, 0),
        "invalid_share": round(counts.get(P.INVALID_CODE, 0) / n, 6),
        "rail_high_count": counts.get(2047, 0),
        "mode_code": mode_code,
        "mode_share": round(mode_n / n, 6),
    }


def keep_reasons(st: dict) -> list[str]:
    reasons = []
    if st["invalid_share"] > P.MAX_INVALID_SHARE:
        reasons.append("invalid_share")
    if st["mode_share"] > P.MAX_MODE_SHARE:
        reasons.append("mode_share")
    if st["distinct_codes"] < P.MIN_DISTINCT_CODES:
        reasons.append("distinct_codes")
    return reasons


def to_le_bytes(values: list[int]) -> bytes:
    arr = array("h", values)
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def self_test() -> None:
    sig = S.synthetic_signals()
    n = len(sig["let"])
    hdr = parse_header(S.synthetic_header("synth1", sig), "synth1", n)
    for ext in ("let", "rit"):
        raw = S.encode_212(sig[ext])
        dec = decode_212(raw)
        assert dec == sig[ext], f"self-test decode mismatch ({ext})"
        check_signal(dec, hdr[ext], n, f"synth.{ext}")
        le = to_le_bytes(dec)
        if ext == "let":
            assert le[:4] == bytes([0x00, 0xF8, 0xFF, 0x07]), "self-test LE packing"
        # Corruptions must be caught.
        bad = bytearray(raw)
        bad[7] ^= 0x10
        try:
            check_signal(decode_212(bytes(bad)), hdr[ext], n, "corrupt")
        except ValueError:
            pass
        else:
            raise AssertionError("self-test: corrupted payload passed the checksum")
        try:
            check_signal(decode_212(raw[:-3]), hdr[ext], n, "truncated")
        except ValueError:
            pass
        else:
            raise AssertionError("self-test: truncated payload passed")
    assert hdr["rit"]["initial_value"] == -32768 and sig["rit"][0] == -2048
    assert decode_212(bytes([0x00, 0x88, 0x00])) == [-2048, -2048]
    assert decode_212(bytes([0xFF, 0x77, 0xFF])) == [2047, 2047]
    assert decode_212(bytes([0x01, 0xF0, 0xFE])) == [1, -2]
    st = signal_stats([5] * 900 + list(range(100)))
    assert keep_reasons(st) == ["mode_share", "distinct_codes"]
    print("build self-test ok (synthetic format 212: edge codes, checksum, initial -32768, corruption, truncation)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    self_test()
    series_dir = args.samples_root / SERIES_ID
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    series_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows, kept, excluded, per_file = [], [], [], []
    for pin in P.record_rows():
        rec = pin["record"]
        hea = args.download_dir / f"{rec}.hea"
        if hashlib.sha256(hea.read_bytes()).hexdigest() != pin["hea_sha256"]:
            raise SystemExit(f"{hea}: SHA-256 mismatch")
        spec = parse_header(hea.read_text(encoding="ascii"), rec, P.FRAMES)
        group = rec.rstrip("0123456789")
        assert group in GROUPS, rec
        for ext, desc in P.FEET:
            path = args.download_dir / f"{rec}.{ext}"
            raw = path.read_bytes()
            if len(raw) != P.SIGNAL_BYTES or hashlib.sha256(raw).hexdigest() != pin[f"{ext}_sha256"]:
                raise SystemExit(f"{path}: size/SHA-256 mismatch")
            values = decode_212(raw)
            check_signal(values, spec[ext], P.FRAMES, f"{rec}.{ext}")
            st = signal_stats(values)
            reasons = keep_reasons(st)
            name = f"{rec}_{FOOT_NAME[ext]}"
            entry = {"sample": name, "record": rec, "foot": FOOT_NAME[ext], "group": group,
                     "header_gain": spec[ext]["gain"], **st, "excluded_reasons": reasons}
            per_file.append(entry)
            if reasons:
                excluded.append(name)
                print(f"exclude {name}: {','.join(reasons)}")
                continue
            payload = to_le_bytes(values)
            out = series_dir / f"{name}.bin"
            out.write_bytes(payload)
            kept.append(name)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": out.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "record": rec,
                "foot": FOOT_NAME[ext],
                "subject_group": group,
                "source_file": f"{rec}.{ext}",
                "header_gain": spec[ext]["gain"],
                "sampling_hz": P.SAMPLING_HZ,
                "min": st["min"],
                "max": st["max"],
                "distinct_codes": st["distinct_codes"],
                "invalid_count": st["invalid_count"],
                "mode_code": st["mode_code"],
                "mode_share": st["mode_share"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })

    if len(kept) < P.MIN_KEPT_FILES:
        raise SystemExit(f"only {len(kept)} files kept (< {P.MIN_KEPT_FILES})")
    with args.index.open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    kept_entries = [e for e in per_file if not e["excluded_reasons"]]
    total_values = sum(e["value_count"] for e in kept_entries)
    by_gain = {}
    for gain in sorted({e["header_gain"] for e in kept_entries}):
        es = [e for e in kept_entries if e["header_gain"] == gain]
        med = lambda k: sorted(x[k] for x in es)[len(es) // 2]  # noqa: E731
        by_gain[str(gain)] = {"files": len(es), "median_min": med("min"), "median_p05": med("p05"),
                              "median_p50": med("p50"), "median_p95": med("p95"), "median_max": med("max"),
                              "median_distinct_codes": med("distinct_codes")}
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "files_total": len(per_file),
        "files_kept": len(kept),
        "files_excluded": len(excluded),
        "kept": kept,
        "excluded": excluded,
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "invalid_values_kept": sum(e["invalid_count"] for e in kept_entries),
        "files_with_invalid": sum(1 for e in kept_entries if e["invalid_count"]),
        "max_invalid_share_kept": max(e["invalid_share"] for e in kept_entries),
        "max_mode_share_kept": max(e["mode_share"] for e in kept_entries),
        "global_min": min(e["min"] for e in kept_entries),
        "global_max": max(e["max"] for e in kept_entries),
        "by_header_gain": by_gain,
        "per_file": per_file,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"kept {len(kept)}/{len(per_file)} files, {total_values} values, {2 * total_values} bytes; "
          f"invalid kept {stats['invalid_values_kept']} in {stats['files_with_invalid']} files "
          f"(max share {stats['max_invalid_share_kept']}); max mode share {stats['max_mode_share_kept']}; "
          f"range {stats['global_min']}..{stats['global_max']}")
    for gain, g in by_gain.items():
        print(f"gain {gain}: {g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
