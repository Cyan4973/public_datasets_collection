#!/usr/bin/env python3
"""OPUS-MT SentencePiece unigram piece-score extraction (pure stdlib).

Subcommands:
  selftest                      parse synthetic ModelProto messages (both decoders)
  check-file FILE               semantic check of one downloaded source.spm
  check-readme FILE LICENSE     model-card YAML front matter declares LICENSE
  build   --repo-root --data-dir --pinned --manifest
  verify  --repo-root --data-dir --pinned --manifest

SentencePiece ModelProto (sentencepiece_model.proto):
  1  repeated SentencePiece pieces   (wire type 2)
       1 piece  string   (wire 2)
       2 score  float    (wire 5, fixed32 little-endian)
       3 type   enum     (wire 0) NORMAL=1 UNKNOWN=2 CONTROL=3 USER_DEFINED=4 UNUSED=5 BYTE=6
  2  TrainerSpec   (wire 2)  -> field 3 model_type (UNIGRAM=1 default), field 4 vocab_size
  3  NormalizerSpec, 4 SelfTestData, 5 denormalizer NormalizerSpec  (skipped)
Only field 2 inside a top-level field-1 submessage is ever emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_helsinki_opus_mt_spm_unigram_piece_score_f32"
SERIES_ID = "opus_mt_source_spm_unigram_piece_score_f32"
MIN_PIECES = 1000
LICENSES = ("apache-2.0", "cc-by-4.0")


# --------------------------------------------------------------------------- #
# Decoder A (build path): targeted walk                                        #
# --------------------------------------------------------------------------- #
def _varint(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if pos >= end:
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def _skip(buf: bytes, pos: int, end: int, wt: int) -> int:
    if wt == 0:
        _, pos = _varint(buf, pos, end)
    elif wt == 1:
        pos += 8
    elif wt == 2:
        n, pos = _varint(buf, pos, end)
        pos += n
    elif wt == 5:
        pos += 4
    else:
        raise ValueError(f"unsupported wire type {wt}")
    if pos > end:
        raise ValueError("field overruns message")
    return pos


def parse_model(buf: bytes) -> dict:
    """Return dict with score_bytes (raw LE f32 concatenation), types, model_type, vocab_size."""
    pos, end = 0, len(buf)
    scores = bytearray()
    types: list[int] = []
    missing_score = 0
    model_type = 1  # proto default UNIGRAM
    vocab_size = None
    while pos < end:
        key, pos = _varint(buf, pos, end)
        fn, wt = key >> 3, key & 7
        if fn == 1:
            if wt != 2:
                raise ValueError("pieces field with wrong wire type")
            n, pos = _varint(buf, pos, end)
            sub_end = pos + n
            if sub_end > end:
                raise ValueError("piece overruns model")
            score = None
            ptype = 1
            have_piece = False
            while pos < sub_end:
                k, pos = _varint(buf, pos, sub_end)
                f, w = k >> 3, k & 7
                if f == 2:
                    if w != 5:
                        raise ValueError("score with wrong wire type")
                    if score is not None:
                        raise ValueError("duplicate score in piece")
                    score = bytes(buf[pos:pos + 4])
                    pos += 4
                elif f == 3 and w == 0:
                    ptype, pos = _varint(buf, pos, sub_end)
                elif f == 1 and w == 2:
                    have_piece = True
                    pos = _skip(buf, pos, sub_end, w)
                else:
                    pos = _skip(buf, pos, sub_end, w)
            if pos != sub_end:
                raise ValueError("piece length mismatch")
            if not have_piece:
                raise ValueError("piece without piece string")
            if score is None:
                missing_score += 1
                score = b"\x00\x00\x00\x00"  # proto2 default 0.0
            scores += score
            types.append(ptype)
        elif fn == 2 and wt == 2:
            n, pos = _varint(buf, pos, end)
            sub_end = pos + n
            if sub_end > end:
                raise ValueError("trainer_spec overruns model")
            while pos < sub_end:
                k, pos = _varint(buf, pos, sub_end)
                f, w = k >> 3, k & 7
                if f == 3 and w == 0:
                    model_type, pos = _varint(buf, pos, sub_end)
                elif f == 4 and w == 0:
                    vocab_size, pos = _varint(buf, pos, sub_end)
                else:
                    pos = _skip(buf, pos, sub_end, w)
            if pos != sub_end:
                raise ValueError("trainer_spec length mismatch")
        else:
            pos = _skip(buf, pos, end, wt)
    if pos != end:
        raise ValueError("model length mismatch")
    return {
        "score_bytes": bytes(scores),
        "types": types,
        "missing_score": missing_score,
        "model_type": model_type,
        "vocab_size": vocab_size,
    }


# --------------------------------------------------------------------------- #
# Decoder B (verify path): generic field tree, independent code                #
# --------------------------------------------------------------------------- #
def generic_fields(buf: bytes) -> list[tuple[int, int, object]]:
    out = []
    i = 0
    n = len(buf)

    def rv(i):
        v = s = 0
        while True:
            b = buf[i]
            i += 1
            v |= (b & 127) << s
            s += 7
            if b < 128:
                return v, i

    while i < n:
        key, i = rv(i)
        f, w = key >> 3, key & 7
        if w == 0:
            v, i = rv(i)
        elif w == 1:
            v = buf[i:i + 8]
            i += 8
        elif w == 2:
            ln, i = rv(i)
            v = buf[i:i + ln]
            if len(v) != ln:
                raise ValueError("truncated length-delimited field")
            i += ln
        elif w == 5:
            v = buf[i:i + 4]
            if len(v) != 4:
                raise ValueError("truncated fixed32")
            i += 4
        else:
            raise ValueError("bad wire type")
        out.append((f, w, v))
    if i != n:
        raise ValueError("trailing bytes")
    return out


def scores_generic(buf: bytes) -> tuple[bytes, list[int], int]:
    vals = []
    types = []
    model_type = 1
    for f, w, v in generic_fields(buf):
        if f == 1 and w == 2:
            sub = generic_fields(v)
            sc = [x for (ff, ww, x) in sub if ff == 2 and ww == 5]
            ty = [x for (ff, ww, x) in sub if ff == 3 and ww == 0]
            if len(sc) > 1:
                raise ValueError("duplicate score")
            vals.append(sc[0] if sc else b"\0\0\0\0")
            types.append(ty[-1] if ty else 1)
        elif f == 2 and w == 2:
            for ff, ww, x in generic_fields(v):
                if ff == 3 and ww == 0:
                    model_type = x
    return b"".join(vals), types, model_type


# --------------------------------------------------------------------------- #
# Semantic checks                                                              #
# --------------------------------------------------------------------------- #
def check_model(buf: bytes, label: str) -> dict:
    m = parse_model(buf)
    n = len(m["types"])
    if m["model_type"] != 1:
        raise ValueError(f"{label}: model_type={m['model_type']} is not UNIGRAM")
    if n < MIN_PIECES:
        raise ValueError(f"{label}: only {n} pieces (< {MIN_PIECES})")
    if m["vocab_size"] is not None and m["vocab_size"] != n:
        raise ValueError(f"{label}: trainer vocab_size {m['vocab_size']} != pieces {n}")
    vals = struct.unpack(f"<{n}f", m["score_bytes"])
    if not all(math.isfinite(v) for v in vals):
        raise ValueError(f"{label}: non-finite score")
    normal = [v for v, t in zip(vals, m["types"]) if t == 1]
    if len(normal) < MIN_PIECES:
        raise ValueError(f"{label}: only {len(normal)} NORMAL pieces")
    if max(normal) > 0.0:
        raise ValueError(f"{label}: positive log-probability {max(normal)}")
    if len(set(normal)) < 0.5 * len(normal):
        raise ValueError(f"{label}: degenerate scores ({len(set(normal))} distinct of {len(normal)})")
    nonnormal_nonzero = sum(1 for v, t in zip(vals, m["types"]) if t != 1 and v != 0.0)
    increases = sum(1 for a, b in zip(normal, normal[1:]) if b > a)
    tcount: dict[int, int] = {}
    for t in m["types"]:
        tcount[t] = tcount.get(t, 0) + 1
    return {
        "pieces": n,
        "normal_pieces": len(normal),
        "type_counts": {str(k): v for k, v in sorted(tcount.items())},
        "missing_score_fields": m["missing_score"],
        "nonnormal_nonzero_scores": nonnormal_nonzero,
        "normal_score_increases": increases,
        "score_bytes": m["score_bytes"],
        "min": min(vals),
        "max": max(vals),
        "distinct": len(set(vals)),
    }


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def read_pinned(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["source_spm_bytes"] = int(r["source_spm_bytes"])
    return rows


def local_name(repo_id: str) -> str:
    name = repo_id.split("/", 1)[1]
    if not re.fullmatch(r"opus-mt-[A-Za-z0-9_\-]+", name):
        raise ValueError(f"unexpected repo name {repo_id}")
    return name


def readme_license_ok(text: str, lic: str) -> bool:
    m = re.match(r"---\s*\n(.*?)\n---", text, flags=re.S)
    if not m:
        return False
    return re.search(rf"^license:\s*['\"]?{re.escape(lic)}['\"]?\s*$", m.group(1), flags=re.M) is not None


# --------------------------------------------------------------------------- #
# Self-test on synthetic protobufs                                             #
# --------------------------------------------------------------------------- #
def _enc_varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _ld(field: int, payload: bytes) -> bytes:
    return _enc_varint(field << 3 | 2) + _enc_varint(len(payload)) + payload


def _f32(field: int, v: float) -> bytes:
    return _enc_varint(field << 3 | 5) + struct.pack("<f", v)


def _vi(field: int, v: int) -> bytes:
    return _enc_varint(field << 3 | 0) + _enc_varint(v)


def selftest() -> None:
    n = 1500
    expect = [0.0, 0.0, 0.0] + [-3.0 - 12.0 * i / n for i in range(n)]
    pieces = []
    # control/unknown pieces: <unk> type 2 with explicit 0 score, <s> </s> control, one without score field
    pieces.append(_ld(1, b"<unk>") + _f32(2, 0.0) + _vi(3, 2))
    pieces.append(_ld(1, b"<s>") + _f32(2, 0.0) + _vi(3, 3))
    pieces.append(_ld(1, b"</s>") + _vi(3, 3))  # missing score -> default 0.0
    for i in range(n):
        # vary field order and add an unknown field (99, varint) to exercise skipping
        if i % 2:
            pieces.append(_f32(2, expect[3 + i]) + _ld(1, ("p%d" % i).encode()))
        else:
            pieces.append(_ld(1, ("\u2581w%d" % i).encode()) + _vi(99, 7) + _f32(2, expect[3 + i]) + _vi(3, 1))
    # trainer_spec containing floats that must NOT be read as scores
    trainer = _ld(1, b"input.txt") + _vi(3, 1) + _vi(4, n + 3) + _f32(10, 0.9995) + _f32(11, 0.75)
    normalizer = _ld(1, b"nmt_nfkc") + _vi(3, 1) + _vi(4, 1)
    model = _ld(2, trainer) + b"".join(_ld(1, p) for p in pieces[:10]) + _ld(3, normalizer) + \
        b"".join(_ld(1, p) for p in pieces[10:]) + _ld(4, _ld(1, _ld(1, b"x") + _ld(2, b"y")))
    m = parse_model(model)
    want = struct.pack(f"<{n + 3}f", *expect)
    assert m["score_bytes"] == want, "decoder A score mismatch"
    assert m["missing_score"] == 1 and m["vocab_size"] == n + 3 and m["model_type"] == 1
    assert m["types"][:3] == [2, 3, 3] and all(t == 1 for t in m["types"][3:])
    sb, ty, mt = scores_generic(model)
    assert sb == want and ty == m["types"] and mt == 1, "decoder B mismatch"
    info = check_model(model, "synthetic")
    assert info["pieces"] == n + 3 and info["normal_score_increases"] == 0
    # negative cases
    bad = [
        (_ld(2, _vi(3, 2)) + b"".join(_ld(1, p) for p in pieces), "BPE"),
        (b"".join(_ld(1, p) for p in pieces[:500]), "too few"),
        (model[:-3], "truncated"),
        (model + _ld(1, _ld(1, b"z") + _f32(2, float("nan"))), "nan"),
    ]
    for buf, what in bad:
        try:
            check_model(buf, what)
        except (ValueError, IndexError, struct.error):
            continue
        raise AssertionError(f"negative case not rejected: {what}")
    assert readme_license_ok("---\nlanguage: en\nlicense: apache-2.0\n---\n# x", "apache-2.0")
    assert not readme_license_ok("---\nlicense: cc-by-nc-4.0\n---\n", "cc-by-4.0")
    assert git_blob_sha1(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_sha1(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"
    print("selftest ok")


# --------------------------------------------------------------------------- #
# Build / verify                                                               #
# --------------------------------------------------------------------------- #
def _paths(args):
    root = Path(args.repo_root)
    data = Path(args.data_dir)
    if not data.is_absolute():
        data = root / data
    return data


def build(args) -> None:
    data = _paths(args)
    pinned = read_pinned(Path(args.pinned))
    dl = data / "downloads" / DATASET_ID
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt = data / "filtered" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = []
    stats = []
    agg = hashlib.sha256()
    total = 0
    for r in pinned:
        name = local_name(r["repo_id"])
        src = dl / name / "source.spm"
        buf = src.read_bytes()
        if len(buf) != r["source_spm_bytes"] or git_blob_sha1(buf) != r["source_spm_git_blob_sha1"]:
            raise SystemExit(f"FATAL: {src} does not match pinned size/blob sha1")
        info = check_model(buf, name)
        sb = info.pop("score_bytes")
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{name}.source_spm_score.f32le.bin"
        (data / rel).write_bytes(sb)
        sha = hashlib.sha256(sb).hexdigest()
        agg.update(sha.encode())
        total += len(sb)
        vals = struct.unpack(f"<{len(sb) // 4}f", sb)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 4,
            "sample_size_bytes": len(sb),
            "value_count": len(sb) // 4,
            "min": min(vals),
            "max": max(vals),
            "sha256": sha,
            "source_repo": r["repo_id"],
            "source_revision": r["revision"],
            "source_file": "source.spm",
            "license": r["license"],
        })
        info.update({"repo_id": r["repo_id"], "revision": r["revision"]})
        stats.append(info)
    with open(idx_dir / "samples.jsonl", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "samples": len(rows),
        "total_bytes": total,
        "total_values": total // 4,
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "missing_score_fields": sum(s["missing_score_fields"] for s in stats),
        "nonnormal_nonzero_scores": sum(s["nonnormal_nonzero_scores"] for s in stats),
        "normal_score_increases": sum(s["normal_score_increases"] for s in stats),
        "aggregate_sha256": agg.hexdigest(),
    }
    (filt / "ingest_stats.json").write_text(json.dumps({"summary": summary, "per_model": stats}, indent=1))
    print(json.dumps(summary))
    _check_manifest(args.manifest, len(rows), total, strict=False)


def _check_manifest(manifest: str, count: int, total: int, strict: bool) -> None:
    man = tomllib.loads(Path(manifest).read_text())
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    ok = s["sample_count"] == count and s["total_size_bytes"] == total
    msg = f"manifest sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} realized={count}/{total}"
    if not ok:
        if strict:
            raise SystemExit("FATAL: " + msg)
        print("WARNING: " + msg)
    else:
        print("manifest_match=ok " + msg)


def verify(args) -> None:
    data = _paths(args)
    pinned = read_pinned(Path(args.pinned))
    dl = data / "downloads" / DATASET_ID
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx.read_text().splitlines() if x.strip()]
    if len(rows) != len(pinned):
        raise SystemExit(f"FATAL: index rows {len(rows)} != pinned repos {len(pinned)}")
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if len(on_disk) != len(rows):
        raise SystemExit("FATAL: stray or missing sample files")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    total = 0
    counts = []
    seen_hash = set()
    for r, row in zip(pinned, rows):
        for k in required:
            if k not in row:
                raise SystemExit(f"FATAL: index row missing {k}")
        name = local_name(r["repo_id"])
        if row["source_repo"] != r["repo_id"] or row["source_revision"] != r["revision"]:
            raise SystemExit(f"FATAL: index order/provenance mismatch at {name}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, "ieee754"):
            raise SystemExit(f"FATAL: bad dtype fields in {name}")
        if row["license"] not in LICENSES:
            raise SystemExit(f"FATAL: license {row['license']} not permitted")
        src = (dl / name / "source.spm").read_bytes()
        if git_blob_sha1(src) != r["source_spm_git_blob_sha1"]:
            raise SystemExit(f"FATAL: source blob mismatch {name}")
        readme = (dl / name / "README.md").read_text(encoding="utf-8", errors="replace")
        if not readme_license_ok(readme, r["license"]):
            raise SystemExit(f"FATAL: README license mismatch {name}")
        want, types, mt = scores_generic(src)  # independent decoder
        if mt != 1:
            raise SystemExit(f"FATAL: {name} not unigram")
        got = (data / row["sample_path"]).read_bytes()
        if got != want:
            raise SystemExit(f"FATAL: sample bytes differ from independent decode for {name}")
        n = len(got) // 4
        if len(got) != row["sample_size_bytes"] or n != row["value_count"] or n < MIN_PIECES:
            raise SystemExit(f"FATAL: size mismatch {name}")
        vals = struct.unpack(f"<{n}f", got)
        if not all(math.isfinite(v) for v in vals):
            raise SystemExit(f"FATAL: non-finite value {name}")
        if min(vals) != row["min"] or max(vals) != row["max"]:
            raise SystemExit(f"FATAL: min/max mismatch {name}")
        nv = [v for v, t in zip(vals, types) if t == 1]
        if len(set(nv)) < 0.5 * len(nv) or min(vals) == max(vals):
            raise SystemExit(f"FATAL: degenerate series {name}")
        if any(v > 0 for v in nv):
            raise SystemExit(f"FATAL: positive log-prob {name}")
        h = hashlib.sha256(got).hexdigest()
        if h != row["sha256"]:
            raise SystemExit(f"FATAL: sha256 mismatch {name}")
        if h in seen_hash:
            raise SystemExit(f"FATAL: duplicate sample content {name}")
        seen_hash.add(h)
        total += len(got)
        counts.append(n)
    counts.sort()
    med = counts[len(counts) // 2]
    if med < 1000 or total < 100_000:
        raise SystemExit("FATAL: below acceptance floor")
    print(json.dumps({"verified_samples": len(rows), "total_bytes": total, "total_values": total // 4,
                      "median_values": med, "min_values": counts[0], "max_values": counts[-1]}))
    _check_manifest(args.manifest, len(rows), total, strict=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-file")
    c.add_argument("file")
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--blob-sha1", required=True)
    c2 = sub.add_parser("check-readme")
    c2.add_argument("file")
    c2.add_argument("license")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--pinned", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-file":
        buf = Path(a.file).read_bytes()
        if len(buf) != a.size:
            raise SystemExit(f"size {len(buf)} != pinned {a.size}")
        if git_blob_sha1(buf) != a.blob_sha1:
            raise SystemExit("git blob sha1 mismatch")
        info = check_model(buf, a.file)
        print(f"ok pieces={info['pieces']} normal={info['normal_pieces']} min={info['min']:.4f}")
    elif a.cmd == "check-readme":
        if a.license not in LICENSES:
            raise SystemExit("license not permitted")
        if not readme_license_ok(Path(a.file).read_text(encoding="utf-8", errors="replace"), a.license):
            raise SystemExit(f"README front matter does not declare license: {a.license}")
        print("ok")
    elif a.cmd == "build":
        build(a)
    else:
        verify(a)


if __name__ == "__main__":
    main()
