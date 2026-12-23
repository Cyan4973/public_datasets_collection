#!/usr/bin/env python3
"""Independent re-derivation of every MICRO head-marker Z sample.

Own byte-level QTM parser (bytes split, header keyed by name, regex token
check, exact integer decimal parser n/1000, which is correctly rounded like
float()), same keep rule (exclude a marker-session whole if any frame has
Z == 0.000, or if constant), then compares sample bytes, every index field,
ingest stats, manifest totals, stray files, payload uniqueness and floors."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import micro_pins as P  # noqa: E402
import micro_synth as S  # noqa: E402

TOK = re.compile(rb"(-?)([0-9]+)\.([0-9]{3})")
NAME_RE = re.compile(r"^(?:s|S)(?:[1-9]|1[0-2])$")
REF = {"static", "Corner1", "Corner2", "Corner3", "Corner4"}
MIN_VALUES, MIN_BYTES, MIN_MEDIAN = 10_000, 100_000, 1_000
JUMP_MM = 50.0


def dec(tok: bytes) -> float:
    m = TOK.fullmatch(tok)
    if m is None:
        raise ValueError(f"bad token {tok!r}")
    n = int(m.group(2) + m.group(3))
    v = n / 1000
    return -v if m.group(1) else v


def derive(raw: bytes, pin: dict) -> dict:
    lines = raw.split(b"\n")
    lines = [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]
    while lines and not lines[-1]:
        lines.pop()
    hdr = {}
    for ln in lines[:10]:
        k, _, v = ln.decode("ascii").partition("\t")
        hdr[k] = v.split("\t")
    if list(hdr) != P.HEADER_KEYS:
        raise ValueError(f"{pin['file']}: header {list(hdr)}")
    names = [x for x in hdr["MARKER_NAMES"] if x]
    if names != pin["markers"] or int(hdr["NO_OF_MARKERS"][0]) != len(names) or int(hdr["NO_OF_FRAMES"][0]) != pin["frames"]:
        raise ValueError(f"{pin['file']}: header/pin mismatch")
    colrow = lines[10].decode("ascii").rstrip("\t").split("\t")
    where = {c: k for k, c in enumerate(colrow)}
    if len(colrow) != 3 * len(names) or any(f"{n} {a}" not in where for n in names for a in "XYZ"):
        raise ValueError(f"{pin['file']}: column-name row")
    parts = []
    for n in names:
        if NAME_RE.match(n):
            parts.append(n)
        elif n not in REF:
            raise ValueError(f"{pin['file']}: unknown marker {n}")
    body = lines[11:]
    if len(body) != pin["frames"]:
        raise ValueError(f"{pin['file']}: {len(body)} rows vs {pin['frames']}")
    zc = [where[f"{n} Z"] for n in parts]
    out = {n: [] for n in parts}
    ncol = len(colrow)
    for r, ln in enumerate(body):
        toks = ln.rstrip(b"\t").split(b"\t")
        if len(toks) != ncol:
            raise ValueError(f"{pin['file']}: row {r + 1} width {len(toks)}")
        for t in toks:
            if TOK.fullmatch(t) is None:
                raise ValueError(f"{pin['file']}: row {r + 1} token {t!r}")
        for n, c in zip(parts, zc):
            out[n].append(dec(toks[c]))
    return out


def self_test() -> None:
    rng = random.Random(5)
    for _ in range(20000):
        s = f"{rng.uniform(-3000, 3000):.3f}"
        assert dec(s.encode()) == float(s) and struct.pack("<d", dec(s.encode())) == struct.pack("<d", float(s)), s
    for trailing in (False, True):
        text, pin, exp = S.synthetic_tsv(seed=9, frames=1100, year="2012", markers=("static", "s1", "s12"),
                                         gap_marker="s12", trailing_tab_rows=trailing)
        got = derive(text.encode("ascii"), pin)
        assert list(got) == ["s1", "s12"] and got["s1"] == exp["s1"] and got["s12"] == exp["s12"]
        assert sum(1 for v in got["s12"] if v == 0.0) == 20
    lines = text.split("\r\n")
    for bad in ("\r\n".join(lines[:30] + lines[31:]),                       # row count
                "\r\n".join(lines[:30] + [lines[30].replace(".", ",", 1)] + lines[31:]),  # bad token
                text.replace("s1 Z\t", "s1 W\t")):                              # column names
        try:
            derive(bad.encode("ascii"), pin)
        except ValueError:
            continue
        raise AssertionError("malformed TSV accepted")
    try:
        derive(text.replace("\tstatic\t", "\tHead\t").replace("static X\tstatic Y\tstatic Z", "Head X\tHead Y\tHead Z").encode(),
               dict(pin, markers=["Head", "s1", "s12"]))
        raise AssertionError("unknown marker accepted")
    except ValueError:
        pass
    print("verify self-test ok (exact n/1000 decimal parser == float() on 20,000 random 3-decimal tokens, synthetic QTM TSV, unknown-marker rejection)")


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

    index_rows = [json.loads(x) for x in args.index.read_text().splitlines() if x.strip()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        raise SystemExit("duplicate sample_path in index")
    stats = json.loads(args.stats.read_text())
    series_dir = args.samples_root / P.SERIES_ID

    expected_paths = set()
    excluded = []
    payload_sha = {}
    n_part = 0
    for pin in P.tsv_rows():
        raw = (args.download_dir / pin["file"]).read_bytes()
        if len(raw) != pin["size"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
            raise SystemExit(f"{pin['file']}: pin mismatch")
        cols = derive(raw, pin)
        n_part += len(cols)
        for marker, z in cols.items():
            label = f"{pin['year']}_{pin['stem']}_{marker}"
            gaps = sum(1 for v in z if v == 0.0)
            if gaps:
                excluded.append((label, "qtm_gap_frames", gaps))
                continue
            if len(set(z)) < 2:
                excluded.append((label, "constant", None))
                continue
            rel = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{label}.bin"
            expected_paths.add(rel)
            payload = struct.pack(f"<{len(z)}d", *z)
            actual = (args.data_root / rel).read_bytes()
            if actual != payload:
                raise SystemExit(f"{rel}: bytes differ from re-derivation")
            digest = hashlib.sha256(payload).hexdigest()
            if digest in payload_sha:
                raise SystemExit(f"{rel}: identical payload to {payload_sha[digest]}")
            payload_sha[digest] = rel
            row = by_path.get(rel)
            if row is None:
                raise SystemExit(f"{rel}: missing from index")
            stored = struct.unpack(f"<{len(z)}d", actual)
            counts = collections.Counter(stored)
            mode_v, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
            steps = [abs(stored[i + 1] - stored[i]) for i in range(len(stored) - 1)]
            want = {
                "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "float_format": "ieee754",
                "sample_size_bytes": len(actual), "value_count": len(stored), "source_file": pin["file"],
                "source_column": f"{marker} Z", "year": int(pin["year"]), "session": pin["stem"], "marker": marker,
                "sampling_hz": 100, "unit": "mm", "sha256": digest, "min": min(stored), "max": max(stored),
                "distinct_values": len(counts), "mode_value": mode_v, "mode_share": round(mode_n / len(stored), 6),
                "max_abs_step": round(max(steps), 3), "jumps_gt_50mm": sum(1 for s in steps if s > JUMP_MM),
            }
            for k, v in want.items():
                if row.get(k) != v:
                    raise SystemExit(f"{rel}: index field {k} = {row.get(k)!r}, expected {v!r}")
            if not (500.0 < min(stored) and max(stored) < 2500.0):
                raise SystemExit(f"{rel}: Z range {min(stored)}..{max(stored)} mm is not a head height")

    if n_part != P.TOTAL_PARTICIPANT_MARKERS:
        raise SystemExit(f"participant marker-sessions {n_part} != {P.TOTAL_PARTICIPANT_MARKERS}")
    if set(by_path) != expected_paths:
        raise SystemExit(f"index/re-derivation mismatch: extra {sorted(set(by_path) - expected_paths)[:5]} "
                         f"missing {sorted(expected_paths - set(by_path))[:5]}")
    on_disk = {str(p.relative_to(args.data_root)) for p in args.samples_root.rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        raise SystemExit(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    st_excl = [(e["sample"], e["reason"], e.get("gap_frames")) for e in stats["excluded"]]
    if st_excl != excluded:
        raise SystemExit(f"ingest_stats excluded list differs: {st_excl} vs {excluded}")

    counts = sorted(r["value_count"] for r in index_rows)
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    median = counts[len(counts) // 2]
    if stats["sample_count"] != len(index_rows) or stats["total_size_bytes"] != total_bytes or stats["total_values"] != total_values:
        raise SystemExit("ingest_stats totals differ")
    if not (total_values >= MIN_VALUES or total_bytes >= MIN_BYTES) or median < MIN_MEDIAN:
        raise SystemExit("primary floors not met")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary cap exceeded")
    manifest = tomllib.loads(args.manifest.read_text())
    ser = [s for s in manifest["series"] if s["id"] == P.SERIES_ID]
    if len(ser) != 1 or ser[0]["sample_count"] != len(index_rows) or ser[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals differ from realized output: {len(index_rows)} samples, {total_bytes} bytes")
    years = collections.Counter(r["year"] for r in index_rows)
    print(f"verify ok: {len(index_rows)} samples ({dict(sorted(years.items()))}) of {n_part} participant marker-sessions, "
          f"{total_values} values, {total_bytes} bytes, median {median} values; excluded {len(excluded)}: {excluded}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
