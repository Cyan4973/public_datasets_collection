#!/usr/bin/env python3
"""Independent re-derivation and check of the BITalino EDA float64 samples.

Implementation deliberately differs from spider_build.py:
  - rows are split on b'\\r\\n' at the byte level (any stray CR/LF inside a row
    is malformed), fields via bytes.partition;
  - decimal tokens are converted by an exact rational decoder
    (Fraction(int digits, 10**scale) -> float, correctly rounded) instead of
    float(); the decoder is self-tested bit-equal to float() first;
  - the lattice test is done in exact rational arithmetic on the decimal text
    ((token - BASE) / (50 / 962.56)), not on doubles;
  - float32-exactness is decided from as_integer_ratio() (odd mantissa <= 24
    bits, exponent in float32 range), not a struct round-trip.
Then it compares sample bytes, every index field, the exclusion list, ingest
stats totals, manifest totals, floors, stray files and payload uniqueness.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
import sys
import tomllib
from fractions import Fraction
from pathlib import Path

DATASET_ID = "physionet_ecg_spider_clip_bitalino_skin_conductance_lattice_f64"
SERIES_ID = "bitalino_eda_skin_conductance_us_f64"
STEP_Q = Fraction(5000, 96256)  # 50 / (0.94 * 1024)
BASE_Q = Fraction("-12.5689449347195")
TOL_Q = Fraction(1, 10**6)
CODE_MAX = 1023
LATTICE_MIN = Fraction(999, 1000)
F32_MAX = Fraction(1, 100)
RANGE_LO, RANGE_HI = Fraction(-20), Fraction(60)
MIN_ROWS = 1000
DIGITS = b"0123456789"


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    raise SystemExit(1)


def decode_decimal(tok: bytes) -> Fraction | None:
    """Exact value of a plain decimal token [-]d+[.d+][(e|E)[+-]d+], or None."""
    s = tok
    neg = s.startswith(b"-")
    if neg:
        s = s[1:]
    exp = 0
    for marker in (b"e", b"E"):
        if marker in s:
            s, _, e = s.partition(marker)
            sign = 1
            if e[:1] in (b"+", b"-"):
                sign = -1 if e[:1] == b"-" else 1
                e = e[1:]
            if not e or any(c not in DIGITS for c in e):
                return None
            exp = sign * int(e)
            break
    ip, dot, fp = s.partition(b".")
    if not ip or any(c not in DIGITS for c in ip):
        return None
    if dot and (not fp or any(c not in DIGITS for c in fp)):
        return None
    q = Fraction(int(ip + fp), 10 ** len(fp))
    q *= Fraction(10) ** exp
    return -q if neg else q


def to_double(q: Fraction) -> float:
    if q == 0:
        return 0.0  # publisher never prints '-0'; a '-0' token would map to +0 and fail the byte compare
    return q.numerator / q.denominator  # int/int true division is correctly rounded


def is_f32_exact(v: float) -> bool:
    if v == 0.0:
        return True
    num, den = abs(v).as_integer_ratio()
    e = -(den.bit_length() - 1)
    while num % 2 == 0:
        num //= 2
        e += 1
    if num.bit_length() > 24:
        return False
    top = e + num.bit_length() - 1  # floor(log2 |v|)
    return -126 <= top <= 127 and e >= -149


def self_test() -> None:
    rng = random.Random(20261225)
    toks = [b"0", b"-0.5", b"2.23532700676983", b"-12.5689449347195", b"40.3628203578337", b"1e-05", b"-3.5E+2", b"0.000123456789012345"]
    for _ in range(20000):
        v = rng.uniform(-20, 60) if rng.random() < 0.8 else rng.uniform(-1e-3, 1e-3)
        toks.append((f"%.{rng.randint(1, 17)}g" % v).encode())
    for t in toks:
        q = decode_decimal(t)
        assert q is not None, t
        a, b = to_double(q), float(t)
        assert struct.pack("<d", a) == struct.pack("<d", b) or (a == 0 and b == 0), (t, a, b)
    for bad in (b"", b"-", b"1.", b".5", b"1e", b"nan", b"inf", b"1,5", b"--1"):
        assert decode_decimal(bad) is None, bad
    for v in (0.5, -8.10546875, 0.1, 2.23532700676983, 1e-40, 3.4e38, 1e39):
        ref = False
        try:
            ref = struct.unpack("<f", struct.pack("<f", v))[0] == v
        except OverflowError:
            ref = False
        assert is_f32_exact(v) == ref, v


def rederive(path: Path) -> tuple[list[float] | None, str, dict]:
    data = path.read_bytes()
    pieces = data.split(b"\r\n")
    if pieces[-1] != b"":
        return None, "malformed_row", {}
    pieces.pop()
    cache: dict[bytes, tuple[float, bool, int | None]] = {}
    values: list[float] = []
    lattice = 0
    oor = 0
    for row in pieces:
        if b"\r" in row or b"\n" in row:
            return None, "malformed_row", {}
        tok, t1, rest = row.partition(b"\t")
        ts, t2, label = rest.partition(b"\t")
        if not t1 or not t2 or label != b"Raw" or not ts:
            return None, "malformed_row", {}
        hit = cache.get(tok)
        if hit is None:
            q = decode_decimal(tok)
            if q is None:
                return None, "malformed_row", {}
            k = (q - BASE_Q) / STEP_Q
            r = round(k)
            code = r if abs(k - r) <= TOL_Q and 0 <= r <= CODE_MAX else None
            hit = (to_double(q), RANGE_LO <= q <= RANGE_HI, code)
            cache[tok] = hit
        values.append(hit[0])
        if not hit[1]:
            oor += 1
        if hit[2] is not None:
            lattice += 1
    codes = [c for (_, _, c) in cache.values() if c is not None]
    return values, "", {"lattice": lattice, "oor": oor, "code_min": min(codes) if codes else None, "code_max": max(codes) if codes else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--pins-dir", type=Path)
    ap.add_argument("--min-kept", type=int, default=50)
    args = ap.parse_args()

    self_test()
    print("decimal decoder / float32 test self-test ok")

    inventory = json.loads((args.download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    if args.pins_dir is not None:
        sys.path.insert(0, str(args.pins_dir))
        import spider_pins as p  # noqa: E402
        pinned = [(vp, f"{vp}/BitalinoGSR.txt", size, sha) for vp, size, sha in p.GSR_PINS]
        got = [(e["subject"], e["path"], e["size_bytes"], e["sha256"]) for e in inventory["files"]]
        if pinned != got:
            fail("download_inventory.json disagrees with scripts/spider_pins.py")

    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_subject = {r["subject"]: r for r in index_rows}
    if len(by_subject) != len(index_rows):
        fail("duplicate subject in index")
    stats = json.loads(args.stats.read_text(encoding="utf-8"))

    expected_kept: list[str] = []
    expected_excluded: dict[str, str] = {}
    payload_hashes: set[str] = set()
    total_values = total_bytes = negatives = 0
    out_dir = args.samples_root / SERIES_ID
    for entry in inventory["files"]:
        subject = entry["subject"]
        src = args.download_dir / entry["path"]
        raw = src.read_bytes()
        if len(raw) != entry["size_bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            fail(f"{subject}: source file changed since download")
        del raw
        values, reason, info = rederive(src)
        if values is None:
            expected_excluded[subject] = reason
            continue
        n = len(values)
        packed = struct.pack(f"<{n}d", *values)
        f32 = sum(1 for v in values if is_f32_exact(v))
        distinct = len({packed[i:i + 8] for i in range(0, len(packed), 8)})
        if n < MIN_ROWS:
            expected_excluded[subject] = "too_few_rows"
        elif info["oor"]:
            expected_excluded[subject] = "out_of_sanity_range"
        elif Fraction(info["lattice"], n) < LATTICE_MIN:
            expected_excluded[subject] = "off_bitalino_eda_lattice"
        elif Fraction(f32, n) > F32_MAX:
            expected_excluded[subject] = "float32_exact_transfer"
        elif distinct < 2:
            expected_excluded[subject] = "bit_constant"
        if subject in expected_excluded:
            print(f"{subject}: expected exclusion {expected_excluded[subject]} (lattice {info['lattice']}/{n}, f32 {f32}/{n})")
            continue
        expected_kept.append(subject)
        row = by_subject.get(subject)
        if row is None:
            fail(f"{subject}: kept by the rule but missing from index")
        sample = args.data_root / row["sample_path"]
        if sample != out_dir / f"{subject}.bin":
            fail(f"{subject}: unexpected sample path {row['sample_path']}")
        if sample.read_bytes() != packed:
            fail(f"{subject}: sample bytes differ from independent re-derivation")
        holds = sum(1 for i in range(8, len(packed), 8) if packed[i:i + 8] == packed[i - 8:i])
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(packed), "value_count": n, "sha256": hashlib.sha256(packed).hexdigest(),
            "source_path": entry["path"], "source_sha256": entry["sha256"],
            "min": min(values), "max": max(values),
            "negative_count": sum(1 for v in values if v < 0), "zero_count": sum(1 for v in values if v == 0),
            "distinct_values": distinct, "hold_fraction": round(holds / (n - 1), 6),
            "lattice_fraction": round(info["lattice"] / n, 6), "code_min": info["code_min"], "code_max": info["code_max"],
            "float32_exact_fraction": round(f32 / n, 6),
        }
        for key, val in expect.items():
            if row.get(key) != val:
                fail(f"{subject}: index field {key}={row.get(key)!r}, expected {val!r}")
        if expect["sha256"] in payload_hashes:
            fail(f"{subject}: duplicate payload")
        payload_hashes.add(expect["sha256"])
        total_values += n
        total_bytes += len(packed)
        negatives += expect["negative_count"]
        print(f"{subject}: ok n={n} codes={info['code_min']}..{info['code_max']} lattice={info['lattice'] / n:.6f} f32={f32 / n:.4f} hold={holds / (n - 1):.3f}")

    if sorted(by_subject) != sorted(expected_kept):
        fail(f"index subjects {sorted(set(by_subject) ^ set(expected_kept))} disagree with the keep rule")
    built_excluded = {e["subject"]: e["reason"] for e in stats["excluded"]}
    if built_excluded != expected_excluded:
        fail(f"build exclusions {built_excluded} != re-derived {expected_excluded}")
    t = stats["totals"]
    if (t["subjects_kept"], t["values"], t["bytes"], t["negative_values"]) != (len(expected_kept), total_values, total_bytes, negatives):
        fail("ingest_stats totals disagree with re-derivation")
    if len(expected_kept) < args.min_kept:
        fail(f"only {len(expected_kept)} subjects kept")
    stray = {p.name for p in out_dir.iterdir()} - {f"{s}.bin" for s in expected_kept}
    if stray:
        fail(f"stray files in sample dir: {sorted(stray)}")
    counts = sorted(by_subject[s]["value_count"] for s in expected_kept)
    m = len(counts) // 2
    median = counts[m] if len(counts) % 2 else (counts[m - 1] + counts[m]) / 2
    if not (total_values >= 10000 or total_bytes >= 100_000) or median < 1000:
        fail(f"below floor: values={total_values} bytes={total_bytes} median={median}")
    if args.manifest is not None:
        manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
        series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest series missing")
        s = series[0]
        if s["sample_count"] != len(expected_kept) or s["total_size_bytes"] != total_bytes:
            fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(expected_kept)}/{total_bytes}")
        if s.get("role") != "primary" or s.get("bit_width") != 64 or s.get("numeric_kind") != "float":
            fail("manifest series role/kind/width wrong")
    print(f"verify ok: {len(expected_kept)} subjects kept, excluded {expected_excluded}, {total_values} values, "
          f"{total_bytes} bytes, median {median}, negatives {negatives}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
