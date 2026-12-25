#!/usr/bin/env python3
"""pairinteraction database-sqdt v2.0 electric-dipole matrix elements -> raw LE float64.

Subcommands
  check-cd      validate a range-fetched zip tail (EOCD + central directory)
                against the pinned member row of resources.tsv
  check-member  validate a range-fetched zip member (local header + deflate
                data): raw inflate, CRC32, uncompressed size, PAR1 at both ends,
                parquet footer, schema has an optional DOUBLE column `val`
  build         decode column `val` of every species table with the repository
                parquet reader (datasets/hf_guitarset_.../scripts/gsparquet.py)
                and write one little-endian float64 sample per species
  verify        independently re-derive every sample with a separate page walker
                that copies the PLAIN DOUBLE page bytes (no float round trip),
                compare byte-for-byte, and run degeneracy / index / manifest checks

Pure standard library; ZSTD pages are decoded with the `zstd` CLI.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "pairinteraction_sqdt_v20_rydberg_electric_dipole_matrix_element_f64"
SERIES_ID = "sqdt_electric_dipole_matrix_element_au_f64"
GSPARQUET_DIR = "datasets/hf_guitarset_hexpickup_string_f0_contour_hz_f64/scripts"
PARQUET_TYPE_DOUBLE = 5


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def load_gsparquet(repo_root: Path):
    path = repo_root / GSPARQUET_DIR
    if not (path / "gsparquet.py").is_file():
        die(f"repository parquet reader not found at {path}/gsparquet.py")
    sys.path.insert(0, str(path))
    import gsparquet  # noqa: E402

    return gsparquet


def read_resources(path: Path):
    rows = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            for k in (
                "zip_bytes",
                "local_header_offset",
                "local_name_len",
                "local_extra_len",
                "compressed_size",
                "uncompressed_size",
                "cd_offset",
                "cd_size",
            ):
                r[k] = int(r[k])
            r["crc32"] = int(r["crc32"], 16)
            rows.append(r)
    if len(rows) != 8 or len({r["species"] for r in rows}) != 8:
        die("resources.tsv must list 8 distinct species")
    return rows


def member_range_len(r) -> int:
    return 30 + r["local_name_len"] + r["local_extra_len"] + r["compressed_size"]


def cd_range_len(r) -> int:
    return r["cd_size"] + 22


# ----------------------------------------------------------- zip handling --


def check_cd(r, blob: bytes) -> None:
    if len(blob) != cd_range_len(r):
        die(f"{r['species']}: central directory range is {len(blob)} bytes, expected {cd_range_len(r)}")
    eocd = blob[r["cd_size"] :]
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", eocd)
    if sig != 0x06054B50 or clen != 0:
        die(f"{r['species']}: no end-of-central-directory record at the pinned position")
    if (cd_size, cd_off) != (r["cd_size"], r["cd_offset"]) or disk or cd_disk or n_disk != n_total:
        die(f"{r['species']}: EOCD does not match pinned central directory size/offset")
    if 0xFFFF in (n_total,) or 0xFFFFFFFF in (cd_size, cd_off):
        die(f"{r['species']}: Zip64 markers present; recipe assumes classic zip")
    pos = 0
    found = None
    names = []
    for _ in range(n_total):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", blob, pos)
        if f[0] != 0x02014B50:
            die(f"{r['species']}: bad central directory entry signature")
        n, e, c = f[10], f[11], f[12]
        name = blob[pos + 46 : pos + 46 + n].decode("utf-8")
        names.append(name)
        if name == r["member_name"]:
            found = f
        pos += 46 + n + e + c
    if pos != r["cd_size"]:
        die(f"{r['species']}: central directory entries do not fill the pinned size")
    if found is None:
        die(f"{r['species']}: {r['member_name']} missing from central directory ({names})")
    _, _, _, flags, method, _, _, crc, comp, unc, *_rest = found
    off = found[16]
    if method != 8 or flags & 0x0009:
        die(f"{r['species']}: member is not plain deflate (method={method} flags={flags:#x})")
    if (crc, comp, unc, off) != (r["crc32"], r["compressed_size"], r["uncompressed_size"], r["local_header_offset"]):
        die(f"{r['species']}: central directory entry differs from pinned crc/size/offset")


def inflate_member(r, blob: bytes) -> bytes:
    """Validate the local header and return the inflated parquet bytes."""
    if len(blob) != member_range_len(r):
        die(f"{r['species']}: member range is {len(blob)} bytes, expected {member_range_len(r)}")
    sig, _ver, flags, method, _t, _d, crc, comp, unc, n, e = struct.unpack_from("<IHHHHHIIIHH", blob, 0)
    if sig != 0x04034B50:
        die(f"{r['species']}: no local file header at pinned offset")
    name = blob[30 : 30 + n].decode("utf-8", errors="replace")
    if name != r["member_name"] or n != r["local_name_len"] or e != r["local_extra_len"]:
        die(f"{r['species']}: local header names {name!r} (n={n}, extra={e})")
    if method != 8 or flags & 0x0009:
        die(f"{r['species']}: local header method={method} flags={flags:#x}")
    if (crc, comp, unc) != (r["crc32"], r["compressed_size"], r["uncompressed_size"]):
        die(f"{r['species']}: local header crc/sizes differ from pinned values")
    start = 30 + n + e
    d = zlib.decompressobj(-15)
    out = d.decompress(blob[start:]) + d.flush()
    if not d.eof or d.unused_data:
        die(f"{r['species']}: deflate stream does not end exactly at the member end")
    if len(out) != r["uncompressed_size"]:
        die(f"{r['species']}: inflated {len(out)} bytes != {r['uncompressed_size']}")
    if zlib.crc32(out) & 0xFFFFFFFF != r["crc32"]:
        die(f"{r['species']}: CRC32 mismatch after inflate")
    if out[:4] != b"PAR1" or out[-4:] != b"PAR1":
        die(f"{r['species']}: inflated member lacks PAR1 magic at both ends")
    return out


def footer_info(gp, r, pq: bytes):
    meta, _ = gp.read_footer(pq)
    levels = gp.leaf_levels(meta[2])
    if set(levels) != {"id_initial", "id_final", "val"}:
        die(f"{r['species']}: unexpected parquet columns {sorted(levels)}")
    ptype, max_rep, max_def = levels["val"]
    if ptype != PARQUET_TYPE_DOUBLE or max_rep != 0 or max_def > 1:
        die(f"{r['species']}: column val is not a flat DOUBLE (type={ptype} rep={max_rep} def={max_def})")
    num_rows = meta[3]
    rg_rows = sum(rg[3] for rg in meta[4])
    if num_rows <= 0 or rg_rows != num_rows:
        die(f"{r['species']}: footer num_rows={num_rows} but row groups sum to {rg_rows}")
    return meta, max_def, num_rows


# ------------------------------------------------------------------ build --


def cmd_check_cd(args) -> None:
    rows = {r["species"]: r for r in read_resources(Path(args.resources))}
    r = rows[args.species]
    check_cd(r, Path(args.file).read_bytes())
    print(f"cd_ok species={r['species']} member={r['member_name']} crc={r['crc32']:08x}")


def cmd_check_member(args) -> None:
    gp = load_gsparquet(Path(args.repo_root))
    rows = {r["species"]: r for r in read_resources(Path(args.resources))}
    r = rows[args.species]
    pq = inflate_member(r, Path(args.file).read_bytes())
    meta, _max_def, num_rows = footer_info(gp, r, pq)
    print(f"member_ok species={r['species']} parquet_bytes={len(pq)} num_rows={num_rows} row_groups={len(meta[4])}")


def cmd_build(args) -> None:
    gp = load_gsparquet(Path(args.repo_root))
    if shutil.which("zstd") is None:
        die("zstd CLI is required")
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "species": {}}
    for r in read_resources(Path(args.resources)):
        sp = r["species"]
        pq = inflate_member(r, (downloads / f"{sp}_matrix_elements_d.zipmember").read_bytes())
        meta, max_def, num_rows = footer_info(gp, r, pq)
        values = []
        page_stats = {"dictionary": 0, "data_v1": 0, "data_v2": 0, "dictionary_entries": 0}
        for ch in gp.column_chunks(meta, "val"):
            if ch["type"] != PARQUET_TYPE_DOUBLE or ch["num_values"] != ch["num_rows"]:
                die(f"{sp}: row group {ch['row_group']} chunk type/num_values mismatch")
            st = {}
            _reps, defs, vals = gp.decode_chunk(
                pq[ch["start"] : ch["end"]], ch["type"], ch["codec"], ch["num_values"], 0, max_def, st
            )
            if max_def and any(d != max_def for d in defs):
                die(f"{sp}: null val entries in row group {ch['row_group']} (missing values are fatal)")
            if len(vals) != ch["num_rows"]:
                die(f"{sp}: row group {ch['row_group']} decoded {len(vals)} != {ch['num_rows']}")
            for k in page_stats:
                page_stats[k] += st.get(k, 0)
            values.extend(vals)
        if len(values) != num_rows:
            die(f"{sp}: decoded {len(values)} values != footer num_rows {num_rows}")
        bad = sum(1 for v in values if not math.isfinite(v))
        if bad:
            die(f"{sp}: {bad} non-finite values (fatal)")
        raw = struct.pack(f"<{len(values)}d", *values)
        stored = struct.unpack(f"<{len(values)}d", raw)
        path = out_dir / f"{sp}.f64"
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, path)
        rel = path.relative_to(data_root).as_posix()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "species": sp,
            "source_release": "v2.0",
            "source_member": r["member_name"],
            "source_member_crc32": f"{r['crc32']:08x}",
            "row_groups": len(meta[4]),
            "min": min(stored),
            "max": max(stored),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        index_rows.append(row)
        stats["species"][sp] = {
            "rows": num_rows,
            "row_groups": len(meta[4]),
            "codecs": sorted({c["codec"] for c in gp.column_chunks(meta, "val")}),
            "pages": page_stats,
            "zeros": sum(1 for v in stored if v == 0.0),
            "min": row["min"],
            "max": row["max"],
        }
        print(
            f"sample species={sp} values={len(values)} bytes={len(raw)} row_groups={len(meta[4])} "
            f"pages={page_stats} min={row['min']!r} max={row['max']!r}"
        )
        del values, raw, stored, pq
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index, "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(index_rows)
    stats["total_values"] = sum(r["value_count"] for r in index_rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    sp_path = Path(args.stats)
    sp_path.parent.mkdir(parents=True, exist_ok=True)
    sp_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(
        f"build_ok samples={stats['sample_count']} values={stats['total_values']} bytes={stats['total_size_bytes']}"
    )


# ------------------------------------------------- independent verifier --


class Thrift:
    """Tiny independent Thrift compact reader (structs -> {field_id: value})."""

    def __init__(self, buf, pos):
        self.b, self.p = buf, pos

    def varint(self):
        out = shift = 0
        while True:
            x = self.b[self.p]
            self.p += 1
            out |= (x & 0x7F) << shift
            if x < 0x80:
                return out
            shift += 7

    def val(self, t):
        if t in (1, 2):
            return t == 1
        if t == 3:
            self.p += 1
            return self.b[self.p - 1]
        if t in (4, 5, 6):
            v = self.varint()
            return (v >> 1) ^ -(v & 1)
        if t == 7:
            self.p += 8
            return None
        if t == 8:
            n = self.varint()
            self.p += n
            return self.b[self.p - n : self.p]
        if t in (9, 10):
            h = self.b[self.p]
            self.p += 1
            n, et = h >> 4, h & 15
            if n == 15:
                n = self.varint()
            return [self.val(et) for _ in range(n)]
        if t == 11:
            n = self.varint()
            if n:
                kv = self.b[self.p]
                self.p += 1
                return {self.val(kv >> 4): self.val(kv & 15) for _ in range(n)}
            return {}
        if t == 12:
            return self.struct()
        die(f"verify: unknown thrift type {t}")

    def struct(self):
        out, last = {}, 0
        while True:
            h = self.b[self.p]
            self.p += 1
            if h == 0:
                return out
            d = h >> 4
            if d:
                fid = last + d
            else:
                v = self.varint()
                fid = (v >> 1) ^ -(v & 1)
            out[fid] = self.val(h & 15)
            last = fid


def hybrid_values(buf, pos, end, width, count):
    out = []
    bw = (width + 7) // 8
    mask = (1 << width) - 1
    while len(out) < count:
        h = shift = 0
        while True:
            x = buf[pos]
            pos += 1
            h |= (x & 0x7F) << shift
            if x < 0x80:
                break
            shift += 7
        if h & 1:
            n = (h >> 1) * 8
            nb = n * width // 8
            acc = int.from_bytes(buf[pos : pos + nb], "little")
            out.extend((acc >> (i * width)) & mask for i in range(n))
            pos += nb
        else:
            out.extend([int.from_bytes(buf[pos : pos + bw], "little")] * (h >> 1))
            pos += bw
        if pos > end:
            die("verify: RLE/bit-packed run overruns its section")
    return out[:count]


def unzstd(payload: bytes, size: int) -> bytes:
    p = subprocess.run(["zstd", "-d", "-q", "-c"], input=payload, capture_output=True)
    if p.returncode or len(p.stdout) != size:
        die("verify: zstd page decode failed or size mismatch")
    return p.stdout


def verify_rederive(pq: bytes) -> tuple[bytes, int]:
    """Return the concatenated little-endian DOUBLE bytes of column `val`."""
    meta_len = struct.unpack_from("<I", pq, len(pq) - 8)[0]
    meta = Thrift(pq, len(pq) - 8 - meta_len).struct()
    schema = meta[2]
    names = [el[4].decode() for el in schema[1:]]
    col = names.index("val")
    optional = schema[1 + col].get(3, 0) == 1
    out = bytearray()
    for rg in meta[4]:
        md = rg[1][col][3]
        if [p.decode() for p in md[3]] != ["val"] or md[1] != PARQUET_TYPE_DOUBLE:
            die("verify: column order/type mismatch")
        codec = md[4]
        start = md.get(11) if md.get(11) is not None else md[9]
        start = min(start, md[9])
        end = start + md[7]
        pos = start
        dictionary = None
        got = 0
        while pos < end:
            t = Thrift(pq, pos)
            ph = t.struct()
            body = pq[t.p : t.p + ph[3]]
            pos = t.p + ph[3]
            if ph[1] == 2:
                data = body if codec == 0 else unzstd(body, ph[2])
                dictionary = data
                continue
            if ph[1] == 0:
                nv, enc = ph[5][1], ph[5][2]
                data = body if codec == 0 else unzstd(body, ph[2])
                p = 0
                if optional:
                    ln = struct.unpack_from("<I", data, 0)[0]
                    defs = hybrid_values(data, 4, 4 + ln, 1, nv)
                    if any(d != 1 for d in defs):
                        die("verify: null entries in val (fatal)")
                    p = 4 + ln
            elif ph[1] == 3:
                h = ph[8]
                nv, enc, dl, rl = h[1], h[4], h[5], h[6]
                if optional:
                    defs = hybrid_values(body, rl, rl + dl, 1, nv)
                    if any(d != 1 for d in defs):
                        die("verify: null entries in val (fatal)")
                rest = body[rl + dl :]
                data = unzstd(rest, ph[2] - rl - dl) if (codec and h.get(7, True)) else rest
                p = 0
            else:
                die(f"verify: unexpected page type {ph[1]}")
            if enc == 0:
                if len(data) - p != 8 * nv:
                    die("verify: PLAIN page size mismatch")
                out += data[p:]
            elif enc in (2, 8):
                if dictionary is None:
                    die("verify: dictionary page missing")
                width = data[p]
                for i in hybrid_values(data, p + 1, len(data), width, nv):
                    if 8 * i + 8 > len(dictionary):
                        die("verify: dictionary index out of range")
                    out += dictionary[8 * i : 8 * i + 8]
            else:
                die(f"verify: unsupported encoding {enc}")
            got += nv
        if got != rg[3]:
            die("verify: row group value count mismatch")
    return bytes(out), meta[3]


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    resources = read_resources(Path(args.resources))
    manifest = tomllib.loads(Path(args.manifest).read_text())
    if manifest.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id mismatch")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        die("manifest must declare exactly one primary series")
    series = series[0]
    rows = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    by_species = {r["species"]: r for r in rows}
    if len(rows) != len(resources) or set(by_species) != {r["species"] for r in resources}:
        die("index does not list exactly one sample per pinned species")
    expected_files = {f"{r['species']}.f64" for r in resources}
    actual_files = {p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if actual_files != expected_files:
        die(f"sample directory contents {sorted(actual_files)} != expected {sorted(expected_files)}")
    total_bytes = 0
    hashes = set()
    medians = []
    for r in resources:
        sp = r["species"]
        row = by_species[sp]
        blob = (downloads / f"{sp}_matrix_elements_d.zipmember").read_bytes()
        if len(blob) != member_range_len(r):
            die(f"{sp}: downloaded member size mismatch")
        n, e = struct.unpack_from("<HH", blob, 26)
        d = zlib.decompressobj(-15)
        pq = d.decompress(blob[30 + n + e :]) + d.flush()
        if zlib.crc32(pq) & 0xFFFFFFFF != r["crc32"] or len(pq) != r["uncompressed_size"]:
            die(f"{sp}: inflated member CRC/size mismatch")
        expect, num_rows = verify_rederive(pq)
        sample_path = data_root / row["sample_path"]
        got = sample_path.read_bytes()
        if got != expect:
            die(f"{sp}: sample bytes differ from independently re-derived column val")
        nvals = len(got) // 8
        if nvals != num_rows or row["value_count"] != nvals or row["sample_size_bytes"] != len(got):
            die(f"{sp}: value counts disagree (sample={nvals} footer={num_rows} index={row['value_count']})")
        for k, v in {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
        }.items():
            if row.get(k) != v:
                die(f"{sp}: index field {k}={row.get(k)!r} != {v!r}")
        if row["sha256"] != hashlib.sha256(got).hexdigest():
            die(f"{sp}: sha256 mismatch")
        vals = struct.unpack(f"<{nvals}d", got)
        if any(not math.isfinite(v) for v in vals):
            die(f"{sp}: non-finite stored values")
        lo, hi = min(vals), max(vals)
        if row["min"] != lo or row["max"] != hi:
            die(f"{sp}: index min/max differ from stored values")
        if nvals < 1000 or lo == hi:
            die(f"{sp}: degenerate sample (n={nvals}, min=max={lo == hi})")
        # Structural invariant: the source stores the full Hermitian sparse
        # matrix of reduced elements with every row (i,f) immediately followed
        # by its transpose (f,i), val(f,i) = (-1)^(j-j') * val(i,f).
        if nvals % 2:
            die(f"{sp}: odd value count {nvals}; transpose-pair structure broken")
        n_eq = n_flip = n_bad = 0
        for k in range(0, nvals, 2):
            a, b = vals[k], vals[k + 1]
            if b == a:
                n_eq += 1
            elif b == -a:
                n_flip += 1
            else:
                n_bad += 1
        if n_bad:
            die(f"{sp}: {n_bad} of {nvals // 2} (2k,2k+1) pairs violate |v[2k+1]| == |v[2k]|")
        print(
            f"verify species={sp} transpose_pairs={nvals // 2} equal={n_eq / (nvals // 2):.4f} "
            f"sign_flipped={n_flip / (nvals // 2):.4f} violations=0"
        )
        distinct = len(set(vals)) / nvals
        pos_frac = sum(1 for v in vals if v > 0) / nvals
        zeros = sum(1 for v in vals if v == 0.0) / nvals
        if distinct < 0.5 or not 0.2 < pos_frac < 0.8 or zeros > 0.05:
            die(f"{sp}: structurally degenerate (distinct={distinct:.3f} pos={pos_frac:.3f} zeros={zeros:.3f})")
        mags = sorted(abs(v) for v in vals)
        med = mags[nvals // 2]
        medians.append(med)
        e_lo, e_hi = math.frexp(mags[nvals // 1000])[1], math.frexp(mags[-1])[1]
        if e_hi - e_lo < 10:
            die(f"{sp}: implausibly narrow magnitude range")
        hashes.add(row["sha256"])
        total_bytes += len(got)
        print(
            f"verify species={sp} values={nvals} distinct={distinct:.3f} pos_frac={pos_frac:.3f} "
            f"zeros={zeros:.4f} median_abs={med:.4g} max_abs={mags[-1]:.6g} binades_p0.1_to_max={e_hi - e_lo}"
        )
    if len(hashes) != len(resources):
        die("duplicate samples across species")
    if max(medians) / min(medians) > 8:
        die("species median magnitudes span more than 8x; regime check failed")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        die(
            f"manifest sample_count/total_size_bytes ({series['sample_count']}, {series['total_size_bytes']}) "
            f"!= realized ({len(rows)}, {total_bytes})"
        )
    print(f"verify_ok samples={len(rows)} bytes={total_bytes}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-cd")
    p.add_argument("--resources", required=True)
    p.add_argument("--species", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("check-member")
    p.add_argument("--repo-root", required=True)
    p.add_argument("--resources", required=True)
    p.add_argument("--species", required=True)
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"check-cd": cmd_check_cd, "check-member": cmd_check_member, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
