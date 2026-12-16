#!/usr/bin/env python3
"""BioSemi 24-bit BDF decoder for OpenNeuro ds002778 resting-state EEG.

Pure standard library. Subcommands:
  selftest                         decode a synthetic BDF and compare against
                                   per-sample int.from_bytes
  check-description --path P       require the CC0 dataset_description.json
  check-bdf --path P --nrec N      strict header/layout check of one BDF
  build --recipe-dir R --data-dir D
                                   emit one channel-major LE int32 sample per
                                   kept recording plus samples.jsonl

Layout facts (pinned, any deviation is fatal):
  header = 256 + 41*256 = 10,752 bytes; ns = 41 (Fp1..Cz, EXG1..EXG8, Status);
  each data record lasts 1 s and holds, signal after signal, 512 samples of
  3-byte little-endian two's-complement integers, so one record is
  41*512*3 = 62,976 bytes and the scalp block of channel c in record r starts
  at 10752 + r*62976 + c*1536.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
from array import array
from pathlib import Path

DATASET_ID = "openneuro_ds002778_biosemi_rest_eeg_counts_i32"
SERIES_ID = "biosemi_scalp_eeg_counts_i32"
NS = 41
N_SCALP = 32
SPR = 512
HEADER_BYTES = 256 * (NS + 1)
RECORD_BYTES = NS * SPR * 3
CHANNEL_BLOCK = SPR * 3
DIG_MIN = -8388608
DIG_MAX = 8388607
LABELS = [
    "Fp1", "AF3", "F7", "F3", "FC1", "FC5", "T7", "C3", "CP1", "CP5", "P7", "P3",
    "Pz", "PO3", "O1", "Oz", "O2", "PO4", "P4", "P8", "CP6", "CP2", "C4", "T8",
    "FC6", "FC2", "F4", "F8", "AF4", "Fp2", "Fz", "Cz",
    "EXG1", "EXG2", "EXG3", "EXG4", "EXG5", "EXG6", "EXG7", "EXG8", "Status",
]
# Sign byte for the most significant source byte: 0x00 for 0..127, 0xFF otherwise.
SIGN_TABLE = bytes([0] * 128 + [255] * 128)
EXPECTED_DESCRIPTION_NAME = "UC San Diego Resting State EEG Data from Patients with Parkinson's Disease"
EXPECTED_DOI = "10.18112/openneuro.ds002778.v1.0.4"


class LayoutError(Exception):
    pass


def parse_header(h: bytes) -> dict:
    if len(h) < HEADER_BYTES:
        raise LayoutError(f"header too short: {len(h)}")
    if h[0] != 0xFF or h[1:8] != b"BIOSEMI":
        raise LayoutError(f"bad BDF magic {h[:8]!r}")
    def field(a: int, b: int) -> str:
        return h[a:b].decode("latin-1").strip()
    out = {
        "version": field(192, 236),
        "header_bytes": field(184, 192),
        "n_records": field(236, 244),
        "duration": field(244, 252),
        "ns": field(252, 256),
    }
    try:
        ns = int(out["ns"])
    except ValueError as exc:
        raise LayoutError(f"bad ns field {out['ns']!r}") from exc
    if ns != NS:
        raise LayoutError(f"ns={ns}, expected {NS}")
    off = 256
    for name, width in [("labels", 16), ("transducer", 80), ("phys_dim", 8), ("phys_min", 8),
                        ("phys_max", 8), ("dig_min", 8), ("dig_max", 8), ("prefilter", 80),
                        ("spr", 8), ("reserved", 32)]:
        out[name] = [h[off + i * width: off + (i + 1) * width].decode("latin-1").strip() for i in range(ns)]
        off += width * ns
    if off != HEADER_BYTES:
        raise LayoutError("header arithmetic mismatch")
    return out


def check_header(h: bytes, expected_nrec: int | None, file_size: int | None) -> int:
    """Return n_records; raise LayoutError on any deviation from the pinned layout."""
    p = parse_header(h)
    if p["version"] != "24BIT":
        raise LayoutError(f"version field {p['version']!r} != '24BIT'")
    if p["header_bytes"] != str(HEADER_BYTES):
        raise LayoutError(f"header bytes {p['header_bytes']!r}")
    if p["duration"] != "1":
        raise LayoutError(f"record duration {p['duration']!r} != '1'")
    try:
        nrec = int(p["n_records"])
    except ValueError as exc:
        raise LayoutError(f"bad n_records {p['n_records']!r}") from exc
    if nrec <= 0:
        raise LayoutError(f"n_records={nrec} (unknown or empty recording)")
    if p["labels"] != LABELS:
        raise LayoutError(f"channel labels differ: {p['labels']}")
    if any(s != str(SPR) for s in p["spr"]):
        raise LayoutError(f"samples per record differ: {sorted(set(p['spr']))}")
    for c in range(N_SCALP):
        want = {
            "transducer": "Active Electrode", "phys_dim": "uV", "phys_min": "-262144",
            "phys_max": "262143", "dig_min": str(DIG_MIN), "dig_max": str(DIG_MAX),
            "prefilter": "HP: DC; LP: 104 Hz", "reserved": "MON",
        }
        for k, v in want.items():
            if p[k][c] != v:
                raise LayoutError(f"channel {LABELS[c]} {k}={p[k][c]!r}, expected {v!r}")
    if expected_nrec is not None and nrec != expected_nrec:
        raise LayoutError(f"n_records={nrec}, pinned {expected_nrec}")
    if file_size is not None and file_size != HEADER_BYTES + nrec * RECORD_BYTES:
        raise LayoutError(f"size {file_size} != {HEADER_BYTES} + {nrec}*{RECORD_BYTES}")
    return nrec


def int24_to_int32_le(raw) -> bytes:
    """Sign-extend packed 3-byte LE two's-complement values to 4-byte LE int32."""
    if len(raw) % 3:
        raise ValueError("length not a multiple of 3")
    n = len(raw) // 3
    out = bytearray(4 * n)
    out[0::4] = raw[0::3]
    out[1::4] = raw[1::3]
    hi = bytes(raw[2::3])
    out[2::4] = hi
    out[3::4] = hi.translate(SIGN_TABLE)
    return bytes(out)


def to_array(le_bytes: bytes) -> array:
    a = array("i")
    a.frombytes(le_bytes)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def channel_raw(data, nrec: int, c: int) -> bytes:
    mv = memoryview(data)
    return b"".join(
        mv[HEADER_BYTES + r * RECORD_BYTES + c * CHANNEL_BLOCK: HEADER_BYTES + r * RECORD_BYTES + (c + 1) * CHANNEL_BLOCK]
        for r in range(nrec)
    )


def longest_flat_run(a: array) -> int:
    best = run = 1 if len(a) else 0
    prev = None
    for v in a:
        if v == prev:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
        prev = v
    return best


def channel_stats(a: array) -> dict:
    n = len(a)
    mn, mx = min(a), max(a)
    return {
        "min": mn,
        "max": mx,
        "mean": round(sum(a) / n, 3),
        "railed_count": a.count(DIG_MAX) + a.count(DIG_MIN),
        "flat": mn == mx,
        "outside_int16": sum(1 for v in a if v < -32768 or v > 32767),
    }


def read_selection(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "selection.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def kept_rows(recipe_dir: Path) -> list[dict]:
    rows = [r for r in read_selection(recipe_dir) if r["decision"] == "keep"]
    if len(rows) != 44:
        raise SystemExit(f"selection.tsv must keep 44 recordings, found {len(rows)}")
    return rows


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- commands

def make_synthetic_bdf(nrec: int, seed: int) -> tuple[bytes, list[list[int]]]:
    rng = random.Random(seed)
    h = bytearray(b" " * HEADER_BYTES)
    def put(off: int, width: int, text: str) -> None:
        enc = text.encode("latin-1")
        h[off:off + width] = enc + b" " * (width - len(enc))
    h[0] = 0xFF
    h[1:8] = b"BIOSEMI"
    put(184, 8, str(HEADER_BYTES)); put(192, 44, "24BIT"); put(236, 8, str(nrec))
    put(244, 8, "1"); put(252, 4, str(NS))
    off = 256
    per = {
        "labels": (16, LABELS),
        "transducer": (80, ["Active Electrode"] * 40 + ["Triggers and Status"]),
        "phys_dim": (8, ["uV"] * 40 + ["Boolean"]),
        "phys_min": (8, ["-262144"] * 40 + ["-8388608"]),
        "phys_max": (8, ["262143"] * 40 + ["8388607"]),
        "dig_min": (8, [str(DIG_MIN)] * NS),
        "dig_max": (8, [str(DIG_MAX)] * NS),
        "prefilter": (80, ["HP: DC; LP: 104 Hz"] * 40 + ["No filtering"]),
        "spr": (8, [str(SPR)] * NS),
        "reserved": (32, ["MON"] * 32 + ["BIP"] * 8 + ["TRI"]),
    }
    for name in ["labels", "transducer", "phys_dim", "phys_min", "phys_max", "dig_min",
                 "dig_max", "prefilter", "spr", "reserved"]:
        width, vals = per[name]
        for i, v in enumerate(vals):
            put(off + i * width, width, v)
        off += width * NS
    values = [[0] * (nrec * SPR) for _ in range(NS)]
    special = [DIG_MIN, DIG_MAX, -1, 0, 1, -128, 127, 128, -129, 65535, -65536, 8388480, -8388480]
    body = bytearray()
    for r in range(nrec):
        for c in range(NS):
            for i in range(SPR):
                k = r * SPR + i
                if c == 3 and k < len(special):
                    v = special[k]
                elif c == 5:
                    v = DIG_MAX  # railed channel
                elif c == 7:
                    v = -424242  # flat channel
                else:
                    v = rng.randint(DIG_MIN, DIG_MAX) if c % 2 else -600000 + rng.randint(-3000, 3000)
                values[c][k] = v
                body += (v & 0xFFFFFF).to_bytes(3, "little")
    return bytes(h) + bytes(body), values


def cmd_selftest(_: argparse.Namespace) -> None:
    for nrec in (1, 3):
        blob, values = make_synthetic_bdf(nrec, seed=nrec)
        got = check_header(blob[:HEADER_BYTES], nrec, len(blob))
        assert got == nrec
        for c in range(N_SCALP):
            le = int24_to_int32_le(channel_raw(blob, nrec, c))
            a = to_array(le)
            assert list(a) == values[c], f"decode mismatch channel {c}"
            # cross-check against per-sample int.from_bytes on the source bytes
            for k in (0, 1, len(a) - 1):
                r, i = divmod(k, SPR)
                o = HEADER_BYTES + r * RECORD_BYTES + c * CHANNEL_BLOCK + 3 * i
                assert a[k] == int.from_bytes(blob[o:o + 3], "little", signed=True)
        st = channel_stats(to_array(int24_to_int32_le(channel_raw(blob, nrec, 5))))
        assert st["railed_count"] == nrec * SPR and st["flat"]
        st = channel_stats(to_array(int24_to_int32_le(channel_raw(blob, nrec, 7))))
        assert st["flat"] and st["railed_count"] == 0 and st["min"] == -424242
    # negative tests: each must raise LayoutError
    blob, _ = make_synthetic_bdf(2, seed=9)
    bad = []
    b = bytearray(blob); b[192:197] = b"16BIT"; bad.append((bytes(b), 2, len(b)))
    b = bytearray(blob); b[236:244] = b"-1      "; bad.append((bytes(b), None, None))
    b = bytearray(blob); off = 256 + NS * (16 + 80 + 8 + 8 + 8); b[off:off + 8] = b"-32768  "; bad.append((bytes(b), 2, len(b)))
    b = bytearray(blob); b[256:272] = b"Fp2             "; bad.append((bytes(b), 2, len(b)))
    bad.append((blob, 3, len(blob)))
    bad.append((blob, 2, len(blob) - 3))
    for hb, nr, sz in bad:
        try:
            check_header(hb[:HEADER_BYTES], nr, sz)
        except LayoutError:
            continue
        raise AssertionError("deviation was not rejected")
    print("selftest ok: synthetic BDF decode, sign extension, railed/flat flags, layout rejections")


def cmd_check_description(args: argparse.Namespace) -> None:
    d = json.loads(Path(args.path).read_text(encoding="utf-8"))
    if d.get("License") != "CC0":
        raise SystemExit(f"License is {d.get('License')!r}, expected CC0")
    if d.get("DatasetDOI") != EXPECTED_DOI or d.get("Name") != EXPECTED_DESCRIPTION_NAME:
        raise SystemExit("dataset_description.json Name/DOI changed")
    print("dataset_description ok: License=CC0", d["DatasetDOI"])


def cmd_check_bdf(args: argparse.Namespace) -> None:
    path = Path(args.path)
    with open(path, "rb") as fh:
        h = fh.read(HEADER_BYTES)
    try:
        nrec = check_header(h, args.nrec, path.stat().st_size)
    except LayoutError as exc:
        raise SystemExit(f"{path.name}: layout check failed: {exc}")
    print(f"bdf ok {path.name} n_records={nrec}")


def cmd_build(args: argparse.Namespace) -> None:
    recipe_dir = Path(args.recipe_dir)
    data_dir = Path(args.data_dir)
    dl = data_dir / "downloads" / DATASET_ID / "bdf"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = kept_rows(recipe_dir)
    index_rows = []
    seen_sha: dict[str, str] = {}
    totals = {"samples": 0, "values": 0, "bytes": 0, "railed_channels": 0, "flat_channels": 0,
              "values_outside_int16": 0}
    all_min, all_max = None, None
    dc_all = []
    for row in rows:
        src = dl / Path(row["key"]).name
        if not src.is_file():
            raise SystemExit(f"missing local download {src}")
        size = src.stat().st_size
        if size != int(row["size_bytes"]) or md5_file(src) != row["md5"]:
            raise SystemExit(f"{src.name}: size/MD5 differs from selection.tsv")
        data = src.read_bytes()
        nrec = check_header(data[:HEADER_BYTES], int(row["n_records"]), size)
        n_per = nrec * SPR
        stem = f"{row['subject']}_{row['session']}_task-rest_eeg_32ch_i32le"
        dst = out_dir / f"{stem}.bin"
        tmp = dst.with_suffix(".bin.part")
        sha = hashlib.sha256()
        ch_stats = []
        with open(tmp, "wb") as fo:
            for c in range(N_SCALP):
                le = int24_to_int32_le(channel_raw(data, nrec, c))
                a = to_array(le)
                st = channel_stats(a)
                st["longest_flat_run"] = longest_flat_run(a)
                st["distinct"] = len(set(a))
                ch_stats.append(st)
                fo.write(le)
                sha.update(le)
        tmp.replace(dst)
        digest = sha.hexdigest()
        if digest in seen_sha:
            raise SystemExit(f"duplicate payload {stem} == {seen_sha[digest]}")
        seen_sha[digest] = stem
        flat = [LABELS[c] for c, s in enumerate(ch_stats) if s["flat"]]
        railed = [LABELS[c] for c, s in enumerate(ch_stats) if s["railed_count"]]
        if len(flat) == N_SCALP:
            raise SystemExit(f"{stem}: every scalp channel is constant")
        if sum(1 for s in ch_stats if s["max"] - s["min"] >= 200) < N_SCALP // 2:
            raise SystemExit(f"{stem}: fewer than half the channels span >=200 counts (degenerate)")
        smin = min(s["min"] for s in ch_stats)
        smax = max(s["max"] for s in ch_stats)
        nbytes = 4 * N_SCALP * n_per
        if dst.stat().st_size != nbytes:
            raise SystemExit(f"{stem}: wrote {dst.stat().st_size} bytes, expected {nbytes}")
        all_min = smin if all_min is None else min(all_min, smin)
        all_max = smax if all_max is None else max(all_max, smax)
        dc_all.extend(s["mean"] for s in ch_stats)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dst.relative_to(data_dir)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": nbytes,
            "value_count": N_SCALP * n_per,
            "sha256": digest,
            "min": smin,
            "max": smax,
            "layout": "channel_major",
            "shape": [N_SCALP, n_per],
            "axes": ["channel", "time_sample"],
            "channel_labels": LABELS[:N_SCALP],
            "samples_per_channel": n_per,
            "sample_rate_hz": 512,
            "n_records": nrec,
            "subject": row["subject"],
            "session": row["session"],
            "source_key": row["key"],
            "source_version_id": row["version_id"],
            "source_md5": row["md5"],
            "channel_min": [s["min"] for s in ch_stats],
            "channel_max": [s["max"] for s in ch_stats],
            "channel_dc_offset_counts": [s["mean"] for s in ch_stats],
            "channel_distinct_values": [s["distinct"] for s in ch_stats],
            "channel_longest_flat_run": [s["longest_flat_run"] for s in ch_stats],
            "channel_railed_count": [s["railed_count"] for s in ch_stats],
            "railed_channels": railed,
            "flat_channels": flat,
        })
        totals["samples"] += 1
        totals["values"] += N_SCALP * n_per
        totals["bytes"] += nbytes
        totals["railed_channels"] += len(railed)
        totals["flat_channels"] += len(flat)
        totals["values_outside_int16"] += sum(s["outside_int16"] for s in ch_stats)
        print(f"sample {stem} records={nrec} values={N_SCALP * n_per} min={smin} max={smax} "
              f"railed={railed or '-'} flat={flat or '-'}")
    with open(idx_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.part", idx_dir / "samples.jsonl")
    dc_sorted = sorted(dc_all)
    stats = dict(totals)
    stats.update({
        "min": all_min, "max": all_max,
        "channel_dc_offset_min": dc_sorted[0], "channel_dc_offset_max": dc_sorted[-1],
        "channel_dc_offset_median": dc_sorted[len(dc_sorted) // 2],
        "fraction_outside_int16": round(totals["values_outside_int16"] / totals["values"], 6),
    })
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("build totals", json.dumps(stats, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-description"); p.add_argument("--path", required=True)
    p = sub.add_parser("check-bdf"); p.add_argument("--path", required=True); p.add_argument("--nrec", type=int, required=True)
    p = sub.add_parser("build"); p.add_argument("--recipe-dir", required=True); p.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check-description": cmd_check_description,
     "check-bdf": cmd_check_bdf, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
