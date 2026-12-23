#!/usr/bin/env python3
"""Independent verifier for igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64.

Shares no code with omni_map.py: walks the tar by raw 512-byte ustar headers,
inflates members with zlib (gzip wrapper, multi-member aware), splits rows on
tabs, re-applies the missing-value policy (drop Filtered=1 rows whose rate
must be exactly 0.0; drop the terminal row), and compares the re-derived
binary64 stream byte-for-byte with each stored sample. Also checks the index
rows, the 20 x 22 scope, degeneracy, duplicates and the manifest totals.

Subcommands: self-test | verify <data_root>
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64"
SERIES_ID = "rate_cm_per_mb_f64"
N_POPS = 20
N_CHROMS = 22


def recipe_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def populations() -> list[str]:
    lines = (recipe_dir() / "scripts" / "populations.tsv").read_text(encoding="utf-8").splitlines()
    return [ln.split("\t")[0] for ln in lines[1:] if ln.strip()]


def octal(field: bytes) -> int:
    s = field.split(b"\0", 1)[0].strip()
    return int(s, 8) if s else 0


def walk_tar(data: bytes):
    """Yield (name, typeflag, payload) from a ustar/gnu tar byte string."""
    off = 0
    zero_blocks = 0
    while off + 512 <= len(data):
        hdr = data[off:off + 512]
        if hdr == b"\0" * 512:
            zero_blocks += 1
            off += 512
            if zero_blocks == 2:
                return
            continue
        zero_blocks = 0
        stored = octal(hdr[148:156])
        calc = sum(hdr[:148]) + 8 * 32 + sum(hdr[156:])
        if stored != calc:
            raise ValueError(f"tar header checksum mismatch at offset {off}")
        name = hdr[0:100].split(b"\0", 1)[0].decode("utf-8")
        if hdr[257:262] == b"ustar":
            prefix = hdr[345:500].split(b"\0", 1)[0].decode("utf-8")
            if prefix:
                name = prefix + "/" + name
        size = octal(hdr[124:136])
        tflag = hdr[156:157]
        payload = data[off + 512: off + 512 + size]
        if len(payload) != size:
            raise ValueError(f"truncated tar member {name!r}")
        yield name, tflag, payload
        off += 512 + ((size + 511) // 512) * 512
    raise ValueError("tar ended without end-of-archive blocks")


def inflate_gzip(raw: bytes) -> bytes:
    out = []
    while raw:
        d = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
        out.append(d.decompress(raw))
        out.append(d.flush())
        if not d.eof:
            raise ValueError("truncated gzip stream")
        raw = d.unused_data
    return b"".join(out)


def rederive(text: str) -> tuple[list[float], int, int]:
    """Return (kept rates, source rows, filtered rows)."""
    lines = text.splitlines()
    if [c.strip() for c in lines[0].split("\t")] != ["Position(bp)", "Rate(cM/Mb)", "Map(cM)", "Filtered"]:
        raise ValueError(f"bad header {lines[0]!r}")
    rows = [ln.split("\t") for ln in lines[1:] if ln != ""]
    kept = []
    filtered = 0
    prev_pos = -1
    for i, f in enumerate(rows):
        if len(f) != 4:
            raise ValueError(f"row {i}: {len(f)} fields")
        pos = int(f[0].strip())
        if pos <= prev_pos:
            raise ValueError(f"row {i}: positions not increasing")
        prev_pos = pos
        rate = float(f[1])
        if not (math.isfinite(rate) and rate >= 0.0):
            raise ValueError(f"row {i}: bad rate {f[1]!r}")
        flag = f[3].strip()
        if flag == "1":
            filtered += 1
            if rate != 0.0:
                raise ValueError(f"row {i}: Filtered=1 with rate {f[1]!r}")
            continue
        if flag != "0":
            raise ValueError(f"row {i}: bad Filtered {f[3]!r}")
        if i == len(rows) - 1:
            continue  # terminal SNP: no following interval
        kept.append(rate)
    return kept, len(rows), filtered


def verify(data_root: Path) -> None:
    manifest = tomllib.loads((recipe_dir() / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise ValueError("manifest must declare exactly one primary series rate_cm_per_mb_f64")
    if len(manifest["series"]) != 1:
        raise ValueError("unexpected extra series in manifest")
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {}
    for r in rows:
        key = (r["population"], int(r["chromosome"]))
        if key in by_key:
            raise ValueError(f"duplicate index row {key}")
        by_key[key] = r
    pops = populations()
    if len(pops) != N_POPS:
        raise ValueError(f"expected {N_POPS} populations, got {len(pops)}")
    expected_keys = {(p, c) for p in pops for c in range(1, N_CHROMS + 1)}
    if set(by_key) != expected_keys:
        raise ValueError(f"index scope mismatch: missing={sorted(expected_keys - set(by_key))[:5]} extra={sorted(set(by_key) - expected_keys)[:5]}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*")}
    indexed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != indexed:
        raise ValueError(f"sample directory has unindexed or missing files: {sorted(on_disk ^ indexed)[:5]}")
    total_bytes = 0
    hashes = set()
    rx = re.compile(r"^(?:\./)?([A-Z]{3})/([A-Z]{3})-(\d+)-final\.txt\.gz$")
    for pop in pops:
        tar_path = data_root / "downloads" / DATASET_ID / f"{pop}_omni_recombination_20130507.tar"
        data = tar_path.read_bytes()
        seen = set()
        for name, tflag, payload in walk_tar(data):
            if tflag == b"5":
                continue
            if tflag not in (b"0", b"\0"):
                raise ValueError(f"{pop}: unexpected member type {tflag!r} {name!r}")
            mo = rx.match(name)
            if not mo or mo.group(1) != pop or mo.group(2) != pop:
                raise ValueError(f"{pop}: unexpected member {name!r}")
            chrom = int(mo.group(3))
            if not 1 <= chrom <= N_CHROMS or chrom in seen:
                raise ValueError(f"{pop}: bad or duplicate chromosome member {name!r}")
            seen.add(chrom)
            kept, n_rows, n_filt = rederive(inflate_gzip(payload).decode("ascii"))
            r = by_key[(pop, chrom)]
            expect = struct.pack(f"<{len(kept)}d", *kept)
            sample_path = data_root / r["sample_path"]
            got = sample_path.read_bytes()
            if got != expect:
                raise ValueError(f"{pop} chr{chrom}: stored sample differs from re-derived stream")
            vals = struct.unpack(f"<{len(got) // 8}d", got)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(got), "value_count": len(vals), "source_rows": n_rows,
                "filtered_rows_dropped": n_filt, "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(got).hexdigest(),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    raise ValueError(f"{pop} chr{chrom}: index {k}={r.get(k)!r} expected {v!r}")
            if len(vals) < 1000:
                raise ValueError(f"{pop} chr{chrom}: {len(vals)} values < 1000")
            counts: dict[float, int] = {}
            for v in vals:
                counts[v] = counts.get(v, 0) + 1
            if len(counts) < 100 or max(counts.values()) / len(vals) >= 0.5:
                raise ValueError(f"{pop} chr{chrom}: degenerate series (distinct={len(counts)})")
            if r["distinct_values"] != len(counts):
                raise ValueError(f"{pop} chr{chrom}: distinct_values mismatch")
            if checks["sha256"] in hashes:
                raise ValueError(f"{pop} chr{chrom}: byte-identical duplicate sample")
            hashes.add(checks["sha256"])
            total_bytes += len(got)
        if seen != set(range(1, N_CHROMS + 1)):
            raise ValueError(f"{pop}: autosome members {sorted(seen)}")
        print(f"verified pop={pop} chromosomes=22")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        raise ValueError(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise ValueError("primary bytes exceed 1 GB cap")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_bytes // 8}")


def self_test() -> None:
    import gzip
    import tarfile
    text = "Position(bp)\tRate(cM/Mb)\tMap(cM)\tFiltered\n" \
        "   100\t1.5\t0.0\t0\n   200\t0.0\t0.00015\t1\n   300\t2.25e-05\t0.00015\t0\n   400\t0.0\t0.000150002\t0\n"
    kept, n, nf = rederive(text)
    assert kept == [1.5, 2.25e-05] and n == 4 and nf == 1, (kept, n, nf)
    bad = text.replace("0.0\t0.00015\t1", "0.3\t0.00015\t1")
    try:
        rederive(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("non-zero filtered rate accepted")
    gz = gzip.compress(text.encode()) + gzip.compress(b"")
    assert inflate_gzip(gz).decode() == text
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        d = tarfile.TarInfo("./ABC"); d.type = tarfile.DIRTYPE; tf.addfile(d)
        for name in ("./ABC/ABC-2-final.txt.gz", "./ABC/ABC-1-final.txt.gz"):
            ti = tarfile.TarInfo(name); ti.size = len(gz); tf.addfile(ti, io.BytesIO(gz))
    got = [(n, t, len(p)) for n, t, p in walk_tar(buf.getvalue())]
    assert got == [("./ABC/", b"5", 0), ("./ABC/ABC-2-final.txt.gz", b"0", len(gz)), ("./ABC/ABC-1-final.txt.gz", b"0", len(gz))], got
    print("omni_verify self-test ok")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "self-test":
        self_test()
        return 0
    if len(argv) >= 3 and argv[1] == "verify":
        verify(Path(argv[2]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (ValueError, KeyError, OSError) as exc:
        print(f"FATAL: {exc!r}", file=sys.stderr)
        sys.exit(1)
