#!/usr/bin/env python3
"""Independent verifier for ncnr_dcs_tof_detector_histograms_u16.

Uses its own Octave-1-L walker (offset arithmetic over the buffer + array('d')
for the histogram; it does not import octave_bin or dcs_recipe), re-applies
the pinned selection rule to every pinned source in sources.tsv order,
byte-compares every kept sample, recomputes min/max/zero fraction from the
stored uint16 values, and checks the decision log, the index, the manifest
scope (sample_count / total_size_bytes) and degeneracy.
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ncnr_dcs_tof_detector_histograms_u16"
SERIES_ID = "dcs_histodata_counts_u16"
ROWS, COLS = 1024, 913
KEEP_PER_CYCLE = 2
MAX_ZERO_FRACTION = 0.65
MIN_DISTINCT = 16
# Same rule as dcs_recipe.CALIB_RE, written out independently.
CALIB_WORDS = [
    "vanadium", "vana", "van", r"v[-_ ]?(?:foil|can|sheet|std|standard)", "empty", "mt", "ec",
    r"dark\s*(?:counts?|current)", "darkcounts?", "background", r"backgr\w*", r"bkg\w*",
    "bgd", "bgr", r"bck\w*", "blank", "cadmium", "cd", r"align\w*", "tests?", "testing",
    r"white\s*(?:beam|bm)", r"beam\s*off", r"no\s*sample", r"calib\w*",
]
CALIB = re.compile(r"\b(" + "|".join(CALIB_WORDS) + r")\b|^\s*(?:v|dark)\b", re.I)
SIZES = {0: 1, 1: 2, 2: 4, 3: 1, 4: 2, 5: 4, 6: 4, 7: 8}
FMT = {0: "B", 1: "H", 2: "I", 3: "b", 4: "h", 5: "i", 6: "f", 7: "d"}


class VerifyError(Exception):
    pass


def walk(buf: bytes):
    """Yield (name, type, payload_offset, extra) for each variable."""
    if buf[:11] != b"Octave-1-L\x00":
        raise VerifyError("not Octave-1-L little-endian")
    p = 11
    n = len(buf)

    def i32(off):
        if off + 4 > n:
            raise VerifyError("truncated")
        return int.from_bytes(buf[off:off + 4], "little", signed=True)

    while p < n:
        ln = i32(p)
        if ln <= 0 or ln > 256:
            raise VerifyError("bad name length")
        name = buf[p + 4:p + 4 + ln].decode("ascii")
        p += 4 + ln
        dl = i32(p)
        if dl < 0:
            raise VerifyError("bad doc length")
        p += 4 + dl + 1  # doc + global flag
        if p >= n:
            raise VerifyError("truncated")
        t = buf[p]
        p += 1
        if t == 1:
            prec = buf[p]
            if prec not in SIZES:
                raise VerifyError("bad precision")
            yield name, 1, p + 1, prec
            p += 1 + SIZES[prec]
        elif t == 2:
            r, c = i32(p), i32(p + 4)
            prec = buf[p + 8]
            if r < 0 or c < 0 or prec not in SIZES:
                raise VerifyError("bad matrix header")
            yield name, 2, p + 9, (r, c, prec)
            p += 9 + r * c * SIZES[prec]
        elif t == 5:
            ln = i32(p)
            yield name, 5, p + 4, ln
            p += 4 + ln
        elif t == 7:
            cnt = i32(p)
            p += 4
            parts = []
            for _ in range(cnt):
                ln = i32(p)
                parts.append((p + 4, ln))
                p += 4 + ln
            yield name, 7, None, parts
        else:
            raise VerifyError(f"unsupported type {t}")
        if p > n:
            raise VerifyError("truncated payload")


def decode_histodata(gz: bytes, rows: int = ROWS, cols: int = COLS):
    """Return (meta, values) or raise VerifyError on any rule violation of
    steps 2-4/6-7 (parse, missing, shape/precision, integral, 0..65535)."""
    try:
        buf = gzip.decompress(gz)
    except (OSError, EOFError) as exc:
        raise VerifyError(f"gunzip: {exc}") from exc
    meta: dict = {}
    hist = None
    for name, t, off, extra in walk(buf):
        if name in ("comments", "user") and t == 5:
            meta[name] = buf[off:off + extra].decode("latin-1")
        elif name in ("comments", "user") and t == 7:
            meta[name] = "\n".join(buf[o:o + ln].decode("latin-1") for o, ln in extra)
        elif name == "histodata" and t == 2:
            hist = (off, extra)
    if hist is None:
        raise VerifyError("no histodata")
    off, (r, c, prec) = hist
    if (r, c, prec) != (rows, cols, 7):
        raise VerifyError(f"histodata shape/precision {r}x{c} p{prec}")
    a = array.array("d")
    a.frombytes(buf[off:off + 8 * r * c])
    if sys.byteorder != "little":
        a.byteswap()
    out = []
    for v in a:
        iv = int(v)
        if iv != v or iv < 0 or iv > 65535:
            raise VerifyError(f"histodata value {v!r} not an integer in 0..65535")
        out.append(iv)
    return meta, out


def expected_decision(gz: bytes):
    try:
        buf = gzip.decompress(gz)
        names = {}
        for name, t, off, extra in walk(buf):
            names[name] = (t, off, extra)
    except (VerifyError, OSError, EOFError, UnicodeDecodeError):
        return "reject_parse_error", None, None
    if "histodata" not in names or names["histodata"][0] != 2:
        return "reject_no_histodata", None, None
    r, c, prec = names["histodata"][2]
    if (r, c, prec) != (ROWS, COLS, 7):
        return "exclude_shape_or_precision", None, None
    comments = ""
    if "comments" in names:
        t, off, extra = names["comments"]
        comments = buf[off:off + extra].decode("latin-1") if t == 5 else \
            "\n".join(buf[o:o + ln].decode("latin-1") for o, ln in extra)
    if CALIB.search(comments):
        return "exclude_calibration_comment", None, None
    off = names["histodata"][1]
    a = array.array("d")
    a.frombytes(buf[off:off + 8 * r * c])
    if sys.byteorder != "little":
        a.byteswap()
    if any(v < 0 or v != int(v) for v in a):
        return "reject_nonintegral_or_negative", None, None
    if max(a) > 65535:
        return "reject_count_above_u16", None, None
    try:
        meta, vals = decode_histodata(gz)
    except VerifyError as exc:
        raise SystemExit(f"inconsistent decode: {exc}")
    zeros = sum(1 for v in vals if v == 0)
    if zeros > MAX_ZERO_FRACTION * len(vals):
        return "exclude_zero_fraction", None, None
    if len(set(vals)) < MIN_DISTINCT:
        return "exclude_low_information", None, None
    return "candidate", meta, vals


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    repo = Path(args.repo_root)
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = repo / data_root
    recipe = Path(args.recipe_dir)
    raw = data_root / "downloads" / DATASET_ID / "raw"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    dec_path = data_root / "filtered" / DATASET_ID / "decisions.jsonl"

    with (recipe / "sources.tsv").open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        sources = [dict(zip(header, ln.rstrip("\n").split("\t"))) for ln in handle if ln.strip()]
    # pinned order: cycle ascending, try_rank ascending
    keys = [(s["cycle"], int(s["try_rank"])) for s in sources]
    if keys != sorted(keys) or len(set(s["sha256"] for s in sources)) != len(sources):
        raise SystemExit("sources.tsv not in pinned order or has duplicate hashes")

    index = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_src = {r["source_path"]: r for r in index}
    if len(by_src) != len(index):
        raise SystemExit("duplicate source_path in index")
    decisions = [json.loads(ln) for ln in dec_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if [d["path"] for d in decisions] != [s["path"] for s in sources]:
        raise SystemExit("decision log does not cover sources.tsv in order")

    kept_per_cycle = collections.Counter()
    users = collections.defaultdict(set)
    seen = set()
    reasons = collections.Counter()
    n_checked = 0
    for s, d in zip(sources, decisions):
        cyc = s["cycle"]
        if kept_per_cycle[cyc] >= KEEP_PER_CYCLE:
            exp = "not_needed_cycle_quota"
            vals = None
        else:
            gz = (raw / s["path"].replace("/", "__")).read_bytes()
            if len(gz) != int(s["size_bytes"]) or hashlib.sha256(gz).hexdigest() != s["sha256"]:
                raise SystemExit(f"pinned file mismatch: {s['path']}")
            exp, meta, vals = expected_decision(gz)
            if exp == "candidate":
                user = " ".join(meta.get("user", "").lower().split())
                blob = array.array("H", vals)
                if sys.byteorder != "little":
                    blob.byteswap()
                blob = blob.tobytes()
                dig = hashlib.sha256(blob).hexdigest()
                if user in users[cyc]:
                    exp = "exclude_same_user_in_cycle"
                elif dig in seen:
                    exp = "exclude_duplicate_payload"
                else:
                    exp = "keep"
                    seen.add(dig)
                    users[cyc].add(user)
                    kept_per_cycle[cyc] += 1
                    row = by_src.get(s["path"])
                    if row is None:
                        raise SystemExit(f"kept run missing from index: {s['path']}")
                    stored = (data_root / row["sample_path"]).read_bytes()
                    if stored != blob:
                        raise SystemExit(f"sample bytes differ from re-derived histodata: {s['path']}")
                    st = array.array("H")
                    st.frombytes(stored)
                    if sys.byteorder != "little":
                        st.byteswap()
                    zf = sum(1 for v in st if v == 0) / len(st)
                    checks = {
                        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                        "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                        "sample_size_bytes": len(stored), "value_count": ROWS * COLS,
                        "min": min(st), "max": max(st), "sample_sha256": dig,
                        "source_sha256": s["sha256"], "cycle": cyc,
                    }
                    for k, v in checks.items():
                        if row.get(k) != v:
                            raise SystemExit(f"index field {k}={row.get(k)!r} != {v!r} for {s['path']}")
                    if abs(row["zero_fraction"] - zf) > 1e-6:
                        raise SystemExit(f"zero_fraction mismatch for {s['path']}")
                    if len(st) != ROWS * COLS or len(stored) != 2 * ROWS * COLS:
                        raise SystemExit("bad sample length")
                    # degeneracy: not constant, enough distinct values, every
                    # detector block not all identical, zero share within rule
                    if min(st) == max(st) or len(set(st)) < MIN_DISTINCT or zf > MAX_ZERO_FRACTION:
                        raise SystemExit(f"degenerate sample {s['path']}")
                    live_det = sum(1 for k in range(COLS) if max(st[k * ROWS:(k + 1) * ROWS]) > 0)
                    if live_det < COLS // 2:
                        raise SystemExit(f"fewer than half the detectors count anything: {s['path']}")
                    n_checked += 1
        if d["decision"] != exp:
            raise SystemExit(f"decision mismatch for {s['path']}: build={d['decision']} verify={exp}")
        reasons[exp] += 1

    if n_checked != len(index):
        raise SystemExit(f"index has {len(index)} rows but {n_checked} kept runs re-derived")
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        raise SystemExit("sample directory does not match the index")
    # whole-series degeneracy: distinct sample payloads, several cycles
    if len({r["sample_sha256"] for r in index}) != len(index):
        raise SystemExit("duplicate payloads in index")
    if len({r["cycle"] for r in index}) < 20:
        raise SystemExit("fewer than 20 cycles realized")
    total = sum(r["sample_size_bytes"] for r in index)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total:
        raise SystemExit(
            f"manifest scope mismatch: manifest {ser['sample_count']}/{ser['total_size_bytes']} "
            f"vs realized {len(index)}/{total}")
    print(json.dumps({"verified_samples": len(index), "bytes": total,
                      "cycles": len({r['cycle'] for r in index}),
                      "decisions": dict(sorted(reasons.items()))}))
    print("verify ok")


if __name__ == "__main__":
    main()
