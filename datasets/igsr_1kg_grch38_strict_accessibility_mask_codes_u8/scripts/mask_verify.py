#!/usr/bin/env python3
"""Independent verifier for igsr_1kg_grch38_strict_accessibility_mask_codes_u8.

Subcommands:
  self-test             check the independent decoder on a synthetic mask FASTA
  verify <data_root>    re-derive every sample and check index and manifest

The re-derivation does not reuse the build code: it inflates each gzip member
with zlib.decompressobj, walks the FASTA line by line (header line, then
fixed 50-column sequence lines with a shorter last line), and compares the
sha256 of the re-derived symbol stream with the stored sample. Counts are then
recomputed from the stored sample bytes and compared with the FASTA header.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
import tempfile
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "igsr_1kg_grch38_strict_accessibility_mask_codes_u8"
SERIES_ID = "strict_mask_status_u8"
SYMBOLS = {ord(c): c for c in "N0LPHZQ"}
LINE_WIDTH = 50
HDR = re.compile(r">(chr\d+) \[(\d+) bases - (\d+) are N, (\d+) are L, (\d+) are H, (\d+) are Z, (\d+) are Q, (\d+) are P\]")
MAX_SYMBOL_SHARE = 0.95  # per-chromosome degeneracy threshold
MIN_DISTINCT = 5


class VerifyError(Exception):
    pass


def iter_gzip_members(path: Path):
    """Yield decompressed bytes across all gzip members of a file."""
    with open(path, "rb") as fh:
        d = zlib.decompressobj(wbits=31)
        while True:
            block = fh.read(1 << 20)
            if not block:
                break
            while block:
                out = d.decompress(block)
                if out:
                    yield out
                if d.eof:
                    block = d.unused_data
                    d = zlib.decompressobj(wbits=31)
                else:
                    block = b""
        tail = d.flush()
        if tail:
            yield tail


def rederive(gz_path: Path) -> dict:
    sha = hashlib.sha256()
    header = None
    carry = b""
    total = 0
    n_lines = 0
    short_seen = False
    for piece in iter_gzip_members(gz_path):
        buf = carry + piece
        lines = buf.split(b"\n")
        carry = lines.pop()
        for line in lines:
            if header is None:
                header = line.decode("ascii")
                continue
            if short_seen:
                raise VerifyError(f"{gz_path.name}: sequence line after a short line (line {n_lines + 2})")
            if len(line) > LINE_WIDTH or len(line) == 0:
                raise VerifyError(f"{gz_path.name}: line {n_lines + 2} has width {len(line)}")
            if len(line) < LINE_WIDTH:
                short_seen = True
            sha.update(line)
            total += len(line)
            n_lines += 1
    if carry:
        raise VerifyError(f"{gz_path.name}: missing final newline")
    if header is None:
        raise VerifyError(f"{gz_path.name}: empty")
    m = HDR.fullmatch(header)
    if not m:
        raise VerifyError(f"{gz_path.name}: bad header {header[:160]!r}")
    vals = [int(x) for x in m.groups()[1:]]
    counts = dict(zip("NLHZQP", vals[1:]))
    counts["0"] = vals[0] - sum(counts.values())
    if counts["0"] < 0:
        raise VerifyError(f"{gz_path.name}: header counts exceed bases")
    return {"chrom": m.group(1), "bases": vals[0], "header_counts": counts, "stream_bases": total,
            "stream_sha256": sha.hexdigest(), "lines": n_lines}


def sample_stats(path: Path) -> dict:
    hist = [0] * 256
    sha = hashlib.sha256()
    n = 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 24), b""):
            sha.update(block)
            n += len(block)
            for b in set(block):
                hist[b] += block.count(bytes([b]))
    return {"hist": hist, "sha256": sha.hexdigest(), "size": n}


def check_one(gz: Path, sample: Path, row: dict | None, pin: dict) -> dict:
    ref = rederive(gz)
    chrom = pin["chrom"]
    if ref["chrom"] != chrom:
        raise VerifyError(f"{chrom}: header chromosome {ref['chrom']}")
    if ref["stream_bases"] != ref["bases"] or ref["bases"] != int(pin["bases"]):
        raise VerifyError(f"{chrom}: base count stream={ref['stream_bases']} header={ref['bases']} pinned={pin['bases']}")
    for k in "NLHZQP":
        if ref["header_counts"][k] != int(pin[k]):
            raise VerifyError(f"{chrom}: header {k} count differs from pin")
    st = sample_stats(sample)
    if st["size"] != ref["bases"]:
        raise VerifyError(f"{chrom}: sample has {st['size']} bytes, header says {ref['bases']}")
    if st["sha256"] != ref["stream_sha256"]:
        raise VerifyError(f"{chrom}: sample bytes differ from the independently re-derived stream")
    outside = [b for b in range(256) if st["hist"][b] and b not in SYMBOLS]
    if outside:
        raise VerifyError(f"{chrom}: bytes outside the 7-symbol alphabet: {outside[:8]}")
    counts = {SYMBOLS[b]: st["hist"][b] for b in SYMBOLS}
    if counts != ref["header_counts"]:
        raise VerifyError(f"{chrom}: class counts {counts} != header {ref['header_counts']}")
    distinct = sum(1 for v in counts.values() if v)
    share = max(counts.values()) / st["size"]
    if distinct < MIN_DISTINCT or share >= MAX_SYMBOL_SHARE:
        raise VerifyError(f"{chrom}: degenerate sample (distinct={distinct}, max share={share:.4f})")
    if row is not None:
        present = [b for b in SYMBOLS if st["hist"][b]]
        exp = {"sample_size_bytes": st["size"], "value_count": st["size"], "element_size_bytes": 1,
               "bit_width": 8, "numeric_kind": "uint", "endianness": "little",
               "min": min(present), "max": max(present), "sample_sha256": st["sha256"],
               "symbol_counts": counts, "source_sha256": pin["gz_sha256"]}
        for k, v in exp.items():
            if row.get(k) != v:
                raise VerifyError(f"{chrom}: index field {k}={row.get(k)!r} expected {v!r}")
    return {"chrom": chrom, "bytes": st["size"], "share": share, "P": counts["P"] / st["size"], "lines": ref["lines"]}


def verify(recipe_dir: Path, data_root: Path) -> None:
    lines = (recipe_dir / "chromosomes.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    pins = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if [p["chrom"] for p in pins] != [f"chr{i}" for i in range(12, 23)]:
        raise VerifyError("chromosomes.tsv must list chr12..chr22")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_path = {}
    for r in rows:
        if r.get("dataset_id") != DATASET_ID or r.get("series_id") != SERIES_ID:
            raise VerifyError(f"unexpected index row ids {r.get('dataset_id')}/{r.get('series_id')}")
        by_path[r["sample_path"]] = r
    expected_paths = {f"samples/{DATASET_ID}/{SERIES_ID}/{p['chrom']}.u8" for p in pins}
    if set(by_path) != expected_paths or len(rows) != len(pins):
        raise VerifyError(f"index paths {sorted(by_path)} != expected chromosome set")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{q.name}" for q in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != expected_paths:
        raise VerifyError(f"unexpected files in sample directory: {sorted(on_disk ^ expected_paths)}")
    total = 0
    for pin in pins:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{pin['chrom']}.u8"
        gz = data_root / "downloads" / DATASET_ID / "StrictMask" / f"20160622.{pin['chrom']}.mask.fasta.gz"
        h = hashlib.sha256(gz.read_bytes()).hexdigest()
        if h != pin["gz_sha256"]:
            raise VerifyError(f"{pin['chrom']}: local gz sha256 mismatch")
        res = check_one(gz, data_root / rel, by_path[rel], pin)
        if by_path[rel].get("chrom") != pin["chrom"]:
            raise VerifyError(f"{pin['chrom']}: index chrom field mismatch")
        total += res["bytes"]
        print(f"verified {res['chrom']} bytes={res['bytes']} lines={res['lines']} P_share={res['P']:.4f} max_share={res['share']:.4f}")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise VerifyError("manifest must declare exactly one strict_mask_status_u8 series")
    s = series[0]
    if s["sample_count"] != len(pins) or s["total_size_bytes"] != total:
        raise VerifyError(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(pins)}/{total}")
    if total > 1_000_000_000:
        raise VerifyError(f"primary bytes {total} exceed the 1 GB cap")
    print(f"verify ok samples={len(pins)} total_bytes={total}")


def self_test() -> None:
    body = b"N" * 75 + b"PPPPPPPPPPLLLHHZZZZQ0" * 9 + b"N" * 12
    c = {ch: body.count(ch.encode()) for ch in "NLHZQP"}
    hdr = (f">chr21 [{len(body)} bases - {c['N']} are N, {c['L']} are L, {c['H']} are H, "
           f"{c['Z']} are Z, {c['Q']} are Q, {c['P']} are P]\n").encode()
    text = hdr + b"".join(body[i:i + 50] + b"\n" for i in range(0, len(body), 50))
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.fa.gz"
        # two gzip members to exercise the member walk
        p.write_bytes(gzip.compress(text[:100]) + gzip.compress(text[100:]))
        r = rederive(p)
        assert r["stream_sha256"] == hashlib.sha256(body).hexdigest(), "sha mismatch"
        assert r["bases"] == len(body) == r["stream_bases"]
        assert r["header_counts"]["0"] == body.count(b"0")
        # wrong line width must fail
        bad = hdr + b"".join(body[i:i + 60] + b"\n" for i in range(0, len(body), 60))
        p.write_bytes(gzip.compress(bad))
        try:
            rederive(p)
            raise AssertionError("bad width accepted")
        except VerifyError:
            pass
    print("mask_verify self-test ok")


def main(argv: list[str]) -> int:
    recipe_dir = Path(__file__).resolve().parent.parent
    try:
        if argv[:1] == ["self-test"]:
            self_test()
        elif argv[:1] == ["verify"] and len(argv) == 2:
            verify(recipe_dir, Path(argv[1]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except VerifyError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
