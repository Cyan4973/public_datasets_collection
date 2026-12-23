#!/usr/bin/env python3
"""Helpers for olmo_pes2o_dolma2_token_ids_u32 (pure standard library).

Subcommands:
  selftest                                  synthetic round-trip of the EOS splitter
  check-config --config F                   pinned OLMo2-7B-stage1.yaml lists 26 pes2o parts, dolma2/uint32
  check-cards --mix F --pes2o F             license / subset evidence in the pinned HF dataset cards
  check-prefix --prefix F --part NN         semantic check of one downloaded 10 MiB prefix
  build --data-root D --recipe R            emit samples, index and ingest stats

The upstream part-NN-00000.npy files have no NumPy header: they are flat
little-endian uint32 memmaps (OLMo `memmap_dtype: uint32`) of dolma2 token ids,
each document terminated by EOS 100257.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from array import array
from pathlib import Path

DATASET_ID = "olmo_pes2o_dolma2_token_ids_u32"
SERIES_ID = "pes2o_s2orc_dolma2_token_ids_u32"
VOCAB_SIZE = 100278
EOS_ID = 100257
SPECIAL_MIN = 100256
PREFIX_BYTES = 10 * 1024 * 1024
HEAD_BYTES = 65536
MIN_DOC_TOKENS = 1000
URL_FMT = "http://olmo-data.org/preprocessed/pes2o/allenai/dolma2-tokenizer/part-{part}-00000.npy"
ALL_PARTS = [f"{i:02d}" for i in range(26)]


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_parts(recipe: Path) -> list[dict]:
    rows = []
    for line in (recipe / "parts.tsv").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        part, length, etag, head_sha, modified = line.split("\t")
        rows.append({"part": part, "content_length": int(length), "etag": etag,
                     "head_sha256": head_sha, "last_modified": modified})
    if len(rows) != 18 or len({r["part"] for r in rows}) != 18:
        die("parts.tsv must list 18 distinct full-text parts")
    return rows


def load_ids(blob: bytes) -> array:
    if len(blob) % 4:
        die("token payload length is not a multiple of 4")
    ids = array("I")
    if ids.itemsize != 4:
        die("array('I') is not 4 bytes on this platform")
    ids.frombytes(blob)
    if sys.byteorder != "little":
        ids.byteswap()
    return ids


def split_documents(ids: array) -> tuple[list[tuple[int, int, int]], int]:
    """Return ([(doc_ordinal, start, end_exclusive_of_eos)], trailing_partial_tokens)."""
    docs = []
    start = 0
    ordinal = 0
    pos = 0
    n = len(ids)
    while True:
        try:
            eos = ids.index(EOS_ID, pos)
        except ValueError:
            break
        docs.append((ordinal, start, eos))
        ordinal += 1
        start = pos = eos + 1
        if pos >= n:
            break
    return docs, n - start


def selftest() -> None:
    lengths = [5, 0, 1200, 3, 1500]
    rng = 12345
    ids = array("I")
    expect = []
    for ln in lengths:
        start = len(ids)
        for _ in range(ln):
            rng = (rng * 1103515245 + 12345) & 0x7FFFFFFF
            v = rng % VOCAB_SIZE
            if v == EOS_ID:
                v = 70000
            ids.append(v)
        expect.append((start, len(ids)))
        ids.append(EOS_ID)
    ids.extend([1, 2, 3, 70001])  # trailing partial document
    blob = ids.tobytes() if sys.byteorder == "little" else (lambda a: (a.byteswap(), a.tobytes())[1])(array("I", ids))
    back = load_ids(blob)
    if back != ids:
        die("selftest: load_ids round-trip failed")
    docs, trailing = split_documents(back)
    if [(s, e) for _, s, e in docs] != expect or trailing != 4:
        die(f"selftest: splitter mismatch {docs} trailing={trailing}")
    if [o for o, _, _ in docs] != list(range(5)):
        die("selftest: ordinals wrong")
    kept = [o for o, s, e in docs if e - s >= MIN_DOC_TOKENS]
    if kept != [2, 4]:
        die(f"selftest: length filter wrong {kept}")
    # an exact EOS at the very end leaves no trailing tokens
    docs2, trailing2 = split_documents(array("I", [7, 8, EOS_ID]))
    if docs2 != [(0, 0, 2)] or trailing2 != 0:
        die("selftest: terminal EOS case failed")
    print("selftest_ok")


def check_config(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pat = re.compile(r"^\s*-\s*(http://olmo-data\.org/preprocessed/pes2o/allenai/dolma2-tokenizer/part-(\d\d)-00000\.npy)\s*$", re.M)
    parts = [m.group(2) for m in pat.finditer(text)]
    if sorted(parts) != ALL_PARTS:
        die(f"config pes2o part list is not exactly part-00..part-25: {parts}")
    for needle in (r"^\s*vocab_size:\s*100278\s*$", r"^\s*eos_token_id:\s*100257\s*$",
                   r"^\s*memmap_dtype:\s*uint32\s*$", r"^\s*identifier:\s*tokenizers/allenai_dolma2\.json\s*$"):
        if not re.search(needle, text, re.M):
            die(f"config lacks {needle}")
    print("config_ok pes2o_parts=26 vocab_size=100278 eos=100257 memmap_dtype=uint32")


def check_cards(mix: Path, pes2o: Path) -> None:
    m = mix.read_text(encoding="utf-8")
    p = pes2o.read_text(encoding="utf-8")
    for needle in ("license: odc-by", "Open Data Commons Attribution License (ODC-By) v1.0"):
        if needle not in m:
            die(f"olmo-mix-1124 card lacks {needle!r}")
    if not re.search(r"^\|\s*pes2o\s*\|.*\|\s*ODC-BY\s*\|\s*$", m, re.M):
        die("olmo-mix-1124 card lacks the pes2o ODC-BY row")
    for needle in ("- odc-by", "creative open-access academic papers",
                   "`s2orc`: collection of full-text papers", "`s2ag`: collection of title and abstracts"):
        if needle not in p:
            die(f"peS2o card lacks {needle!r}")
    print("cards_ok license=ODC-By-1.0")


def prefix_stats(ids: array) -> dict:
    hi = 0
    bad = 0
    mx = 0
    for v in ids:
        if v > 65535:
            hi += 1
            if v >= VOCAB_SIZE:
                bad += 1
            if v > mx:
                mx = v
    docs, trailing = split_documents(ids)
    return {"tokens": len(ids), "above_65535": hi, "out_of_vocab": bad, "max": mx,
            "documents": len(docs), "trailing_partial_tokens": trailing,
            "docs_ge_min": sum(1 for _, s, e in docs if e - s >= MIN_DOC_TOKENS)}


def check_prefix(path: Path, part: str) -> None:
    blob = path.read_bytes()
    if len(blob) != PREFIX_BYTES:
        die(f"part-{part} prefix is {len(blob)} bytes, expected {PREFIX_BYTES}")
    st = prefix_stats(load_ids(blob))
    if st["out_of_vocab"]:
        die(f"part-{part}: {st['out_of_vocab']} ids >= {VOCAB_SIZE}")
    frac = st["above_65535"] / st["tokens"]
    if not (0.005 <= frac <= 0.10):
        die(f"part-{part}: fraction of ids above 65535 = {frac:.4f}, outside 0.005..0.10 (not dolma2 cl100k ids?)")
    if st["documents"] < 100 or st["docs_ge_min"] < 100:
        die(f"part-{part}: only {st['documents']} documents / {st['docs_ge_min']} >= {MIN_DOC_TOKENS} tokens "
            "(expected full-text peS2o s2orc papers)")
    print(f"prefix_ok part={part} tokens={st['tokens']} documents={st['documents']} "
          f"docs_ge_{MIN_DOC_TOKENS}={st['docs_ge_min']} above_65535={frac:.4f} max={st['max']}")


def build(data_root: Path, recipe: Path) -> None:
    parts = read_parts(recipe)
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    if out_dir.parent.exists():
        shutil.rmtree(out_dir.parent)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    seen: dict[str, str] = {}
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "min_doc_tokens": MIN_DOC_TOKENS,
             "eos_id": EOS_ID, "eos_kept": False, "prefix_bytes": PREFIX_BYTES, "parts": []}
    special_total: dict[int, int] = {}
    for meta in parts:
        part = meta["part"]
        path = dl / f"part-{part}-00000.prefix.bin"
        if not path.is_file():
            die(f"missing local prefix {path}")
        blob = path.read_bytes()
        if len(blob) != PREFIX_BYTES:
            die(f"{path} is {len(blob)} bytes, expected {PREFIX_BYTES}")
        if hashlib.sha256(blob[:HEAD_BYTES]).hexdigest() != meta["head_sha256"]:
            die(f"{path}: first {HEAD_BYTES} bytes do not match the pinned SHA-256")
        ids = load_ids(blob)
        docs, trailing = split_documents(ids)
        pst = {"part": part, "tokens": len(ids), "documents": len(docs), "trailing_partial_tokens": trailing,
               "dropped_empty": 0, "dropped_short": 0, "dropped_duplicate": 0, "kept": 0,
               "kept_tokens": 0, "short_lengths": []}
        for ordinal, s, e in docs:
            n = e - s
            if n == 0:
                pst["dropped_empty"] += 1
                continue
            doc = ids[s:e]
            if n < MIN_DOC_TOKENS:
                pst["dropped_short"] += 1
                pst["short_lengths"].append(n)
                continue
            mx = max(doc)
            if mx >= VOCAB_SIZE:
                die(f"part-{part} doc {ordinal}: id {mx} >= {VOCAB_SIZE}")
            if EOS_ID in doc:
                die("internal: EOS inside a document")
            out = doc.tobytes() if sys.byteorder == "little" else (lambda a: (a.byteswap(), a.tobytes())[1])(array("I", doc))
            digest = hashlib.sha256(out).hexdigest()
            if digest in seen:
                pst["dropped_duplicate"] += 1
                continue
            name = f"part-{part}_doc-{ordinal:05d}.bin"
            seen[digest] = name
            tmp = out_dir / (name + ".tmp")
            tmp.write_bytes(out)
            os.replace(tmp, out_dir / name)
            above = 0
            for v in doc:
                if v > 65535:
                    above += 1
                if v >= SPECIAL_MIN:
                    special_total[v] = special_total.get(v, 0) + 1
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(out),
                "value_count": n,
                "source_part": part,
                "source_url": URL_FMT.format(part=part),
                "doc_ordinal": ordinal,
                "token_offset": s,
                "min": min(doc),
                "max": mx,
                "distinct_ids": len(set(doc)),
                "ids_above_65535": above,
                "sha256": digest,
            })
            pst["kept"] += 1
            pst["kept_tokens"] += n
        stats["parts"].append(pst)
        print(f"part={part} tokens={len(ids)} documents={len(docs)} kept={pst['kept']} "
              f"short={pst['dropped_short']} dup={pst['dropped_duplicate']} empty={pst['dropped_empty']} trailing={trailing}")

    if not rows:
        die("no samples emitted")
    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    counts = sorted(r["value_count"] for r in rows)
    total_values = sum(counts)
    stats.update({
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": 4 * total_values,
        "median_value_count": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_value_count": counts[0],
        "max_value_count": counts[-1],
        "ids_above_65535_fraction": sum(r["ids_above_65535"] for r in rows) / total_values,
        "global_max_id": max(r["max"] for r in rows),
        "special_id_counts_in_kept_docs": {str(k): v for k, v in sorted(special_total.items())},
    })
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(rows)} values={total_values} bytes={4 * total_values} "
          f"median={stats['median_value_count']} above_65535={stats['ids_above_65535_fraction']:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-config")
    c.add_argument("--config", type=Path, required=True)
    c = sub.add_parser("check-cards")
    c.add_argument("--mix", type=Path, required=True)
    c.add_argument("--pes2o", type=Path, required=True)
    c = sub.add_parser("check-prefix")
    c.add_argument("--prefix", type=Path, required=True)
    c.add_argument("--part", required=True)
    c = sub.add_parser("build")
    c.add_argument("--data-root", type=Path, required=True)
    c.add_argument("--recipe", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-config":
        check_config(a.config)
    elif a.cmd == "check-cards":
        check_cards(a.mix, a.pes2o)
    elif a.cmd == "check-prefix":
        check_prefix(a.prefix, a.part)
    elif a.cmd == "build":
        build(a.data_root, a.recipe)


if __name__ == "__main__":
    main()
