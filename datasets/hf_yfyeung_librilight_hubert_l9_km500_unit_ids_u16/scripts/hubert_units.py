#!/usr/bin/env python3
"""Decode truncated lhotse MonoCut JSONL.gz leading ranges into per-cut uint16
HuBERT-L9-km500 unit-ID samples.  Pure standard library.

Subcommands:
  selftest                    synthetic round trip of the decoder
  build --dl --data-root ...  emit samples, index and ingest stats
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import zlib
from array import array

DATASET_ID = "hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16"
SERIES_ID = "hubert_l9_km500_unit_ids_u16"
RANGE_BYTES = 3145728
K = 500                 # k-means codebook size
MIN_DISTINCT = 100      # cuts with fewer distinct units are excluded
SAMPLE_RATE = 16000
HOP = 320               # HuBERT conv frontend stride (20 ms at 16 kHz)
RECEPTIVE = 400         # HuBERT conv frontend receptive field (25 ms)


def read_ranges_tsv(path: str) -> list[dict]:
    rows = []
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        tag, rel, size, oid, pre, rng = line.rstrip("\n").split("\t")
        rows.append({"tag": tag, "path": rel, "lfs_size": int(size), "lfs_sha256": oid,
                     "prefix_sha256": pre, "range_sha256": rng})
    if len(rows) != 23:
        raise SystemExit(f"expected 23 pinned ranges, got {len(rows)}")
    return rows


def inflate_truncated(raw: bytes) -> bytes:
    """Decompress a (possibly truncated, possibly multi-member) gzip stream."""
    out = []
    data = raw
    while data:
        d = zlib.decompressobj(31)
        out.append(d.decompress(data))
        if not d.eof:
            break           # truncated mid-member: everything decodable is out
        data = d.unused_data
    return b"".join(out)


def complete_lines(text: bytes) -> list[bytes]:
    """Newline-terminated lines only; the trailing partial line is dropped."""
    cut = text.rfind(b"\n")
    if cut < 0:
        return []
    return [ln for ln in text[:cut].split(b"\n")]


def expected_frames(num_samples: int) -> int:
    return (num_samples - RECEPTIVE) // HOP + 1


def parse_cut(line: bytes, split: str) -> dict:
    """Schema-check one MonoCut line; schema violations are fatal (ValueError)."""
    o = json.loads(line)
    if o.get("type") != "MonoCut":
        raise ValueError(f"not a MonoCut: {o.get('type')!r}")
    cid = o["id"]
    if not isinstance(cid, str) or not cid.startswith(split + "/"):
        raise ValueError(f"cut id {cid!r} not in split {split}")
    rec = o["recording"]
    if rec["sampling_rate"] != SAMPLE_RATE:
        raise ValueError(f"{cid}: sampling_rate {rec['sampling_rate']}")
    if float(o["start"]) != 0.0 or abs(float(o["duration"]) - float(rec["duration"])) > 1e-6:
        raise ValueError(f"{cid}: cut is not the whole recording")
    sups = o["supervisions"]
    if len(sups) != 1:
        raise ValueError(f"{cid}: {len(sups)} supervisions")
    toks = o["custom"]["kmeans"].split()
    vals = []
    for t in toks:
        if not t.isdigit():
            raise ValueError(f"{cid}: non-integer unit token {t[:20]!r}")
        v = int(t)
        if v >= K:
            raise ValueError(f"{cid}: unit {v} outside 0..{K - 1}")
        vals.append(v)
    return {"cut_id": cid, "speaker": str(sups[0].get("speaker", "")),
            "duration": float(o["duration"]), "num_samples": int(rec["num_samples"]),
            "values": vals}


def classify(cut: dict) -> str | None:
    """Return an exclusion reason or None when the cut is kept."""
    n = len(cut["values"])
    if n != expected_frames(cut["num_samples"]) or abs(n - cut["duration"] * 50.0) > 2.0:
        return "frame_count_mismatch"
    if len(set(cut["values"])) < MIN_DISTINCT:
        return "fewer_than_100_distinct_units"
    return None


def to_le_u16(vals: list[int]) -> bytes:
    a = array("H", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def selftest() -> None:
    import gzip
    import random
    rng = random.Random(7)
    cuts = []
    for i in range(4):
        ns = 16000 * (30 + 7 * i) + 123 * i
        n = expected_frames(ns)
        vals = [rng.randrange(K) for _ in range(n)]
        if i == 2:
            vals = [469] * n                      # degenerate -> excluded
        cuts.append({"id": f"large/9{i}/book/ch{i}", "start": 0.0, "duration": ns / 16000,
                     "channel": 0,
                     "supervisions": [{"id": f"large/9{i}/book/ch{i}", "speaker": f"9{i}"}],
                     "recording": {"id": "x", "sampling_rate": 16000, "num_samples": ns,
                                   "duration": ns / 16000},
                     "custom": {"kmeans": " ".join(map(str, vals))}, "type": "MonoCut"})
    blob = gzip.compress(b"".join(json.dumps(c).encode() + b"\n" for c in cuts), 6)
    # Truncate inside the 4th line: exactly 3 complete lines must survive.
    plain = gzip.decompress(blob)
    ref = plain.split(b"\n")
    for cut_at in range(16, len(blob), max(1, len(blob) // 40)):
        lines = complete_lines(inflate_truncated(blob[:cut_at]))
        assert lines == ref[:len(lines)], cut_at
    lines = complete_lines(inflate_truncated(blob[:-30]))
    assert len(lines) == 3, len(lines)
    parsed = [parse_cut(ln, "large") for ln in lines]
    assert [classify(p) for p in parsed] == [None, None, "fewer_than_100_distinct_units"]
    assert parsed[0]["values"] == [int(t) for t in cuts[0]["custom"]["kmeans"].split()]
    b = to_le_u16(parsed[1]["values"])
    assert b[0] | (b[1] << 8) == parsed[1]["values"][0]
    # multi-member stream
    two = gzip.compress(b"a\n") + gzip.compress(b"b\nc")
    assert complete_lines(inflate_truncated(two)) == [b"a", b"b"]
    # bad records are fatal
    bad = dict(cuts[0]); bad["custom"] = {"kmeans": "1 2 500"}
    try:
        parse_cut(json.dumps(bad).encode(), "large")
        raise AssertionError("out-of-range unit accepted")
    except ValueError:
        pass
    try:
        parse_cut(json.dumps(cuts[0]).encode(), "medium")
        raise AssertionError("wrong split accepted")
    except ValueError:
        pass
    print("selftest ok")


def build(args: argparse.Namespace) -> None:
    rows = read_ranges_tsv(args.ranges)
    out_root = os.path.join(args.data_root, "samples", DATASET_ID)
    series_dir = os.path.join(out_root, SERIES_ID)
    if os.path.isdir(out_root):
        shutil.rmtree(out_root)
    os.makedirs(series_dir)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    seen: set[str] = set()
    stats = {"dataset_id": DATASET_ID, "range_bytes": RANGE_BYTES, "files": []}
    n_kept = 0
    total_bytes = 0
    total_values = 0
    with open(args.index + ".tmp", "w", encoding="utf-8") as idx:
        for r in rows:
            tag = r["tag"]
            split = tag.split("_")[0]
            fn = os.path.join(args.dl, "ranges", f"{tag}.jsonl.gz.r0-{RANGE_BYTES - 1}")
            raw = open(fn, "rb").read()
            if len(raw) != RANGE_BYTES:
                raise SystemExit(f"{tag}: range length {len(raw)}")
            if hashlib.sha256(raw[:65536]).hexdigest() != r["prefix_sha256"]:
                raise SystemExit(f"{tag}: prefix SHA-256 mismatch")
            if r["range_sha256"] != "-" and hashlib.sha256(raw).hexdigest() != r["range_sha256"]:
                raise SystemExit(f"{tag}: range SHA-256 mismatch")
            lines = complete_lines(inflate_truncated(raw))
            fst = {"tag": tag, "source_path": r["path"], "complete_lines": len(lines),
                   "kept": 0, "excluded": {}}
            os.makedirs(os.path.join(series_dir, tag), exist_ok=True)
            for li, ln in enumerate(lines):
                try:
                    cut = parse_cut(ln, split)
                except (ValueError, KeyError, TypeError) as e:
                    raise SystemExit(f"FATAL {tag} line {li}: {e}")
                reason = "duplicate_cut_id" if cut["cut_id"] in seen else classify(cut)
                if reason:
                    fst["excluded"][reason] = fst["excluded"].get(reason, 0) + 1
                    fst.setdefault("excluded_ids", []).append([li, cut["cut_id"], reason])
                    continue
                seen.add(cut["cut_id"])
                vals = cut["values"]
                payload = to_le_u16(vals)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{tag}/{li:04d}.bin"
                with open(os.path.join(args.data_root, rel), "wb") as f:
                    f.write(payload)
                rep = sum(1 for a, b in zip(vals, vals[1:]) if a == b) / max(1, len(vals) - 1)
                row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                       "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                       "element_size_bytes": 2, "sample_size_bytes": len(payload),
                       "value_count": len(vals), "source_file": r["path"],
                       "source_range": f"0-{RANGE_BYTES - 1}", "line_index": li,
                       "cut_id": cut["cut_id"], "speaker": cut["speaker"],
                       "duration_s": cut["duration"], "num_samples_16k": cut["num_samples"],
                       "min": min(vals), "max": max(vals), "distinct_units": len(set(vals)),
                       "repeat_prev_fraction": round(rep, 6),
                       "sha256": hashlib.sha256(payload).hexdigest()}
                idx.write(json.dumps(row, sort_keys=True) + "\n")
                fst["kept"] += 1
                n_kept += 1
                total_bytes += len(payload)
                total_values += len(vals)
            print(f"{tag}: complete_lines={len(lines)} kept={fst['kept']} excluded={fst['excluded']}")
            stats["files"].append(fst)
    os.replace(args.index + ".tmp", args.index)
    stats.update({"sample_count": n_kept, "total_size_bytes": total_bytes,
                  "total_values": total_values,
                  "speakers": len({c.split('/')[1] for c in seen})})
    with open(args.stats, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print(f"sample_count={n_kept} total_size_bytes={total_bytes} total_values={total_values} "
          f"speakers={stats['speakers']}")
    if n_kept < 20:
        raise SystemExit("too few kept cuts")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--dl", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--ranges", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    else:
        build(a)


if __name__ == "__main__":
    main()
