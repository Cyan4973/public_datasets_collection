#!/usr/bin/env python3
"""Pure-stdlib helpers for the gnomAD v3.1.2 HGDP+1KG FORMAT/DP recipe.

Used by download.sh (payload validation) and build.sh (decode). verify.sh
deliberately re-implements the BGZF walk and DP extraction on its own.

Sub-commands (for download.sh):
  check-plan <windows.tsv> <chromosomes.tsv> <tbi_dir>
                                            re-derive every planned site range from the .tbi
  check-header <header_range.bin> <chrom> <contig_length>
                                            validate the 0-131071 header range
  check-sites <windows.tsv> <sites_dir> <observed.tsv>
                                            validate every downloaded site range (BGZF, line
                                            start, chrom, pinned first_pos and sha256)
  site-config <windows.tsv> <sites_dir> <base_url> <user_agent> <cfg_prefix> <batch>
                                            write curl --config batches for ranges not yet present
  site-finalize <windows.tsv> <sites_dir>   promote complete .part files, drop short ones
  selftest                                  run the synthetic BGZF/VCF self-test
"""
from __future__ import annotations

import gzip
import hashlib
import struct
import sys
import zlib

sys.dont_write_bytecode = True

N_SAMPLES = 4151
N_FIXED = 9
MISSING = 255
SATURATE = 254
# sha256 of the complete '#CHROM ...' header line (no trailing newline); it is
# byte-identical in all 22 autosome VCFs (probed 2026-12-16).
CHROM_LINE_SHA256 = "1bd2f4cba857880dc411938de9778b2992b6daf06a8dfb9154b50e4c1e3a5168"
DP_DEF = (b'##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Approximate read depth '
          b'(reads with MQ=255 or with bad mates are filtered)">')


# Site-range plan (windows.tsv): one tabix linear-index entry every STRIDE
# 16 kb windows, at most one emitted record per range.
TBX_WINDOW = 16384
STRIDE = 8
OFFSET0 = 8
RANGE_BYTES = 98304
MAX_MISSING_SHARE = 0.5
# A record with more than 1% of its values >= 255 (saturated to 254) is a
# collapsed-repeat / pericentromeric pile-up; the cap would flatten it, so skip it.
MAX_SATURATED_SHARE = 0.01
PENDING = "pending"
PLAN_COLUMNS = ("chrom", "tabix_window", "virtual_offset", "compressed_offset", "block_offset",
                "range_bytes", "first_pos", "sha256")


class DPError(Exception):
    pass


# --------------------------------------------------------------------- tabix
def tabix_linear_index(path: str) -> dict[str, tuple[int, ...]]:
    """Return {sequence name: linear-index virtual offsets (16 kb windows)}."""
    with open(path, "rb") as fh:
        data = gzip.decompress(fh.read())
    if data[:4] != b"TBI\x01":
        raise DPError(f"{path}: not a tabix index")
    n_ref, fmt, _cs, _cb, _ce, _meta, _skip, l_nm = struct.unpack_from("<8i", data, 4)
    if fmt != 2:
        raise DPError(f"{path}: tabix format {fmt} is not VCF (2)")
    pos = 36
    names = [n.decode("ascii") for n in data[pos : pos + l_nm].split(b"\0")[:-1]]
    pos += l_nm
    if len(names) != n_ref:
        raise DPError(f"{path}: name count {len(names)} != n_ref {n_ref}")
    out: dict[str, tuple[int, ...]] = {}
    for r in range(n_ref):
        (n_bin,) = struct.unpack_from("<i", data, pos)
        pos += 4
        for _ in range(n_bin):
            _bin, n_chunk = struct.unpack_from("<Ii", data, pos)
            pos += 8 + 16 * n_chunk
        (n_intv,) = struct.unpack_from("<i", data, pos)
        pos += 4
        out[names[r]] = struct.unpack_from(f"<{n_intv}Q", data, pos)
        pos += 8 * n_intv
    return out


def plan_rows(chroms: list[dict], tbi_path) -> list[dict]:
    """Planned site ranges for every autosome (see scripts/plan_sites.py)."""
    rows = []
    for c in chroms:
        chrom, vcf_bytes = c["chrom"], int(c["vcf_bytes"])
        lin = tabix_linear_index(str(tbi_path(chrom)))[chrom]
        prev = None
        for w in range(OFFSET0, len(lin), STRIDE):
            v = lin[w]
            if v == 0 or v == prev:
                continue
            prev = v
            coff = v >> 16
            if coff >= vcf_bytes:
                raise DPError(f"{chrom} window {w}: offset beyond object end")
            rows.append({"chrom": chrom, "tabix_window": w, "virtual_offset": v,
                         "compressed_offset": coff, "block_offset": v & 0xFFFF,
                         "range_bytes": min(RANGE_BYTES, vcf_bytes - coff),
                         "first_pos": PENDING, "sha256": PENDING})
    return rows


def read_tsv(path) -> list[dict]:
    with open(path, encoding="ascii") as fh:
        lines = fh.read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def site_name(row: dict) -> str:
    return f"{row['chrom']}_w{int(row['tabix_window']):05d}.bgzf"


# ---------------------------------------------------------------------- BGZF
def bgzf_complete_blocks(data: bytes) -> list[bytes]:
    """Inflate every complete BGZF block from the start of `data`.

    Each block is a gzip member with FEXTRA and a 'BC' subfield holding
    BSIZE-1. The deflate payload is inflated with raw zlib (wbits=-15) and
    checked against the trailer CRC32 and ISIZE. The trailing block cut by
    the byte range is dropped; a corrupt complete block is fatal.
    """
    blocks: list[bytes] = []
    pos = 0
    n = len(data)
    while pos + 18 <= n:
        if data[pos : pos + 4] != b"\x1f\x8b\x08\x04":
            raise DPError(f"bad BGZF magic at range offset {pos}")
        (xlen,) = struct.unpack_from("<H", data, pos + 10)
        if pos + 12 + xlen > n:
            break
        extra = data[pos + 12 : pos + 12 + xlen]
        bsize = None
        i = 0
        while i + 4 <= len(extra):
            si1, si2 = extra[i], extra[i + 1]
            (slen,) = struct.unpack_from("<H", extra, i + 2)
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", extra, i + 4)[0] + 1
            i += 4 + slen
        if bsize is None:
            raise DPError(f"BGZF block at {pos} lacks BC subfield")
        if pos + bsize > n:
            break  # truncated final block of the byte range
        payload = zlib.decompress(data[pos + 12 + xlen : pos + bsize - 8], -15)
        crc, isize = struct.unpack_from("<II", data, pos + bsize - 8)
        if len(payload) != isize or zlib.crc32(payload) != crc:
            raise DPError(f"BGZF CRC/ISIZE mismatch at {pos}")
        blocks.append(payload)
        pos += bsize
    return blocks


def window_lines(data: bytes, block_offset: int) -> list[bytes]:
    """Complete VCF lines starting at virtual offset (0, block_offset)."""
    blocks = bgzf_complete_blocks(data)
    if not blocks:
        raise DPError("no complete BGZF block in range")
    if block_offset >= len(blocks[0]):
        raise DPError("block offset beyond first block")
    if block_offset > 0 and blocks[0][block_offset - 1] != 0x0A:
        raise DPError("virtual offset does not start a line")
    text = blocks[0][block_offset:] + b"".join(blocks[1:])
    cut = text.rfind(b"\n")
    if cut < 0:
        return []
    # Everything after the last newline is the truncated final record.
    return text[:cut].split(b"\n")


def first_record(data: bytes, block_offset: int) -> tuple[bytes, bool]:
    """First record starting at virtual offset (0, block_offset) of a range.

    Returns (bytes, complete). When complete is False the record runs past
    the last complete BGZF block of the range and `bytes` is its prefix.
    """
    blocks = bgzf_complete_blocks(data)
    if not blocks:
        raise DPError("no complete BGZF block in range")
    if block_offset >= len(blocks[0]):
        raise DPError("block offset beyond first block")
    if block_offset > 0 and blocks[0][block_offset - 1] != 0x0A:
        raise DPError("virtual offset does not start a line")
    text = blocks[0][block_offset:] + b"".join(blocks[1:])
    e = text.find(b"\n")
    if e < 0:
        return text, False
    return text[:e], True


def in_tabix_window(pos: int, window: int) -> bool:
    """VCF POS (1-based) lies in 16 kb tabix window `window` (0-based bins)."""
    return window * TBX_WINDOW <= pos - 1 < (window + 1) * TBX_WINDOW


def prefix_pos(prefix: bytes, chrom: str) -> int:
    f = prefix.split(b"\t", 2)
    if len(f) < 3 or f[0] != chrom.encode():
        raise DPError(f"range does not start with a {chrom} record: {prefix[:40]!r}")
    return int(f[1])


# -------------------------------------------------------------------- header
def check_header(data: bytes, chrom: str, contig_length: int) -> dict:
    text = b"".join(bgzf_complete_blocks(data))
    if not text.startswith(b"##fileformat=VCFv4.2\n"):
        raise DPError("header range does not start with ##fileformat=VCFv4.2")
    k = text.find(b"\n#CHROM\t")
    if k < 0:
        raise DPError("no #CHROM line in header range")
    e = text.find(b"\n", k + 1)
    if e < 0:
        raise DPError("#CHROM line truncated in header range")
    line = text[k + 1 : e]
    cols = line.split(b"\t")
    if len(cols) != N_FIXED + N_SAMPLES:
        raise DPError(f"#CHROM has {len(cols) - N_FIXED} samples, expected {N_SAMPLES}")
    if cols[8] != b"FORMAT":
        raise DPError("column 9 is not FORMAT")
    if hashlib.sha256(line).hexdigest() != CHROM_LINE_SHA256:
        raise DPError("#CHROM sample column order differs from the pinned order")
    if f"##contig=<ID={chrom},length={contig_length},".encode() not in text[:k]:
        raise DPError(f"contig {chrom} length {contig_length} not declared")
    if DP_DEF not in text[:k]:
        raise DPError("FORMAT/DP definition missing or changed")
    first = text[e + 1 : e + 64].split(b"\t", 1)[0]
    if first and first != chrom.encode():
        raise DPError(f"first record CHROM {first!r} != {chrom}")
    return {"samples": len(cols) - N_FIXED}


# -------------------------------------------------------------------- record
def parse_record(line: bytes, chrom: str):
    """Return (meta, dp_bytes, counters).

    DP position is looked up in the record's FORMAT key list; a record whose
    FORMAT lacks DP is fatal. Missing DP ('.', './.', '', truncated field,
    DP subfield '.' or '') -> 255. DP >= 255 -> saturated to 254 and counted.
    Any other token is fatal.
    """
    fields = line.split(b"\t")
    if len(fields) != N_FIXED + N_SAMPLES:
        raise DPError(f"record has {len(fields)} columns, expected {N_FIXED + N_SAMPLES}")
    if fields[0] != chrom.encode():
        raise DPError(f"record CHROM {fields[0]!r} != {chrom}")
    pos = int(fields[1])
    fmt = fields[8].split(b":")
    meta = {
        "pos": pos,
        "ref_len": len(fields[3]),
        "n_alt": len(fields[4].split(b",")),
        "filter": fields[6].decode(),
        "format": fields[8].decode(),
    }
    if b"DP" not in fmt:
        raise DPError(f"{chrom}:{pos}: FORMAT {fields[8]!r} lacks DP")
    k = fmt.index(b"DP")
    out = bytearray(N_SAMPLES)
    cnt = {"missing_field": 0, "missing_dp": 0, "saturated": 0}
    for i, s in enumerate(fields[N_FIXED:]):
        parts = s.split(b":", k + 1)
        if len(parts) <= k:
            out[i] = MISSING
            cnt["missing_field"] += 1
            continue
        g = parts[k]
        if g == b"." or g == b"":
            out[i] = MISSING
            cnt["missing_dp"] += 1
        elif g.isdigit():
            v = int(g)
            if v > SATURATE:
                v = SATURATE
                cnt["saturated"] += 1
            out[i] = v
        else:
            raise DPError(f"{chrom}:{pos}: invalid DP token {g!r} in sample column {i}")
    return meta, bytes(out), cnt


# ------------------------------------------------------------------ selftest
def _bgzf_block(payload: bytes) -> bytes:
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = co.compress(payload) + co.flush()
    bsize = 12 + 6 + len(cdata) + 8
    head = b"\x1f\x8b\x08\x04" + b"\0\0\0\0" + b"\0\xff" + struct.pack("<H", 6)
    head += b"BC" + struct.pack("<HH", 2, bsize - 1)
    return head + cdata + struct.pack("<II", zlib.crc32(payload), len(payload))


def selftest() -> None:
    import random

    rnd = random.Random(7)
    global N_SAMPLES
    saved = N_SAMPLES
    N_SAMPLES = 6
    try:
        lines = []
        expect = []
        for r in range(5):
            fmt = b"GT:GQ:DP:AD:MIN_DP:PGT:PID:PL:SB" if r % 2 == 0 else b"GT:DP:GQ"
            samples, vals = [], []
            for j in range(6):
                kind = (r + j) % 6
                if kind == 0:
                    samples.append(b"./.")
                    vals.append(255)
                elif kind == 1:
                    samples.append(b"0/0:.:.:.:.:.:.:.:." if fmt.startswith(b"GT:GQ") else b"0/0:.:.")
                    vals.append(255)
                elif kind == 2:
                    samples.append(b"0/0:30:300" if fmt.startswith(b"GT:GQ") else b"0/0:300:30")
                    vals.append(254)
                else:
                    d = rnd.randint(0, 254)
                    samples.append(b"0/1:20:%d:5,5:.:.:.:0,1,2:1,2,3,4" % d if fmt.startswith(b"GT:GQ")
                                   else b"0/1:%d:20" % d)
                    vals.append(d)
            info = b"AC=1;AN=10;" + b"X" * rnd.randint(1000, 9000)
            line = b"\t".join([b"chr7", str(100 + r).encode(), b".", b"A", b"T", b".", b"PASS",
                               info, fmt] + samples)
            lines.append(line)
            expect.append(bytes(vals))
        text = b"junk-before\n" + b"\n".join(lines) + b"\nchr7\t999\tpartial"
        # split into small blocks
        raw = b""
        chunks = [text[i : i + 4000] for i in range(0, len(text), 4000)]
        for c in chunks:
            raw += _bgzf_block(c)
        raw = raw[:-10]  # cut the final block
        got = window_lines(raw, len(b"junk-before\n"))
        # the cut final block may remove whole records; compare the prefix
        assert 1 <= len(got) <= len(lines), len(got)
        for g, line, ex in zip(got, lines, expect):
            assert g == line
            _m, dp, _c = parse_record(g, "chr7")
            assert dp == ex, (dp, ex)
        rec, ok = first_record(raw, len(b"junk-before\n"))
        assert ok and rec == lines[0]
        rec, ok = first_record(_bgzf_block(lines[0][:500]) + _bgzf_block(lines[0][500:]), 0)
        assert ok is False and rec == lines[0] and prefix_pos(rec, "chr7") == 100
        rec, ok = first_record(_bgzf_block(lines[0][:500]) + _bgzf_block(lines[0][500:] + b"\n")[:-3], 0)
        assert ok is False and rec == lines[0][:500]
        try:
            first_record(_bgzf_block(b"abc\ndef\n"), 2)
            raise AssertionError("mid-line virtual offset accepted")
        except DPError:
            pass
        assert in_tabix_window(1, 0) and in_tabix_window(16384, 0) and not in_tabix_window(16385, 0)
        assert in_tabix_window(16385, 1) and not in_tabix_window(16384, 1)
        try:
            parse_record(lines[0].replace(b"GT:GQ:DP:", b"GT:GQ:XX:"), "chr7")
            raise AssertionError("missing DP accepted")
        except DPError:
            pass
        try:
            parse_record(lines[0].replace(b"0/1:20:", b"0/1:20:-", 1), "chr7")
            raise AssertionError("bad token accepted")
        except DPError:
            pass
    finally:
        N_SAMPLES = saved
    print("selftest_ok")


# ----------------------------------------------------------------------- CLI
def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "check-plan":
            plan = read_tsv(argv[2])
            chroms = read_tsv(argv[3])
            tbi_dir = argv[4]
            want = plan_rows(chroms, lambda c: f"{tbi_dir}/{c}.vcf.bgz.tbi")
            if len(want) != len(plan):
                raise DPError(f"plan has {len(plan)} rows, .tbi rule gives {len(want)}")
            for p, q in zip(plan, want):
                for k in PLAN_COLUMNS[:6]:
                    if str(q[k]) != p[k]:
                        raise DPError(f"{p['chrom']} window {p['tabix_window']}: {k} {p[k]} != .tbi {q[k]}")
            print(f"plan_ok rows={len(plan)} range_bytes={sum(int(p['range_bytes']) for p in plan)}")
        elif cmd == "check-header":
            with open(argv[2], "rb") as fh:
                info = check_header(fh.read(), argv[3], int(argv[4]))
            print(f"header_ok chrom={argv[3]} samples={info['samples']}")
        elif cmd == "check-sites":
            plan, sites_dir, observed = read_tsv(argv[2]), argv[3], argv[4]
            n_pending = n_incomplete = 0
            with open(observed + ".tmp", "w", encoding="ascii") as fh:
                fh.write("\t".join(PLAN_COLUMNS) + "\n")
                for p in plan:
                    path = f"{sites_dir}/{site_name(p)}"
                    with open(path, "rb") as f:
                        data = f.read()
                    if len(data) != int(p["range_bytes"]):
                        raise DPError(f"{path}: {len(data)} bytes, expected {p['range_bytes']}")
                    rec, ok = first_record(data, int(p["block_offset"]))
                    pos = prefix_pos(rec, p["chrom"])
                    sha = hashlib.sha256(data).hexdigest()
                    n_incomplete += not ok
                    for k, got in (("first_pos", str(pos)), ("sha256", sha)):
                        if p[k] == PENDING:
                            n_pending += 1
                        elif p[k] != got:
                            raise DPError(f"{path}: {k} {got} != pinned {p[k]}")
                    row = dict(p, first_pos=pos, sha256=sha)
                    fh.write("\t".join(str(row[k]) for k in PLAN_COLUMNS) + "\n")
            import os
            os.replace(observed + ".tmp", observed)
            print(f"sites_ok ranges={len(plan)} first_record_incomplete={n_incomplete} "
                  f"pending_pins={n_pending} observed={observed}")
        elif cmd == "site-config":
            import os
            plan, sites_dir, base, ua, prefix, batch = (read_tsv(argv[2]), argv[3], argv[4],
                                                        argv[5], argv[6], int(argv[7]))
            todo = []
            for p in plan:
                out = f"{sites_dir}/{site_name(p)}"
                if os.path.exists(out) and os.path.getsize(out) == int(p["range_bytes"]):
                    continue
                if os.path.exists(out + ".part"):
                    os.remove(out + ".part")
                todo.append((p, out))
            n_cfg = 0
            for b in range(0, len(todo), batch):
                with open(f"{prefix}{n_cfg:04d}.cfg", "w", encoding="ascii") as fh:
                    for j, (p, out) in enumerate(todo[b : b + batch]):
                        start, n = int(p["compressed_offset"]), int(p["range_bytes"])
                        if j:
                            fh.write("next\n")
                        fh.write(f'url = "{base}/gnomad.genomes.v3.1.2.hgdp_tgp.{p["chrom"]}.vcf.bgz"\n'
                                 f'range = "{start}-{start + n - 1}"\n'
                                 f'output = "{out}.part"\n'
                                 f'max-filesize = {n}\n'
                                 f'user-agent = "{ua}"\n'
                                 "fail\ngloboff\nconnect-timeout = 60\nspeed-limit = 1024\n"
                                 "speed-time = 120\nretry = 3\nretry-delay = 3\nretry-all-errors\n")
                n_cfg += 1
            print(f"{len(todo)} {n_cfg}")
        elif cmd == "site-prune":
            # Remove range files that are no longer in the plan (e.g. rows
            # dropped when the stride changed); they are never read.
            import os
            plan, sites_dir = read_tsv(argv[2]), argv[3]
            keep = {site_name(p) for p in plan}
            n = nbytes = 0
            for name in sorted(os.listdir(sites_dir)):
                if name.endswith(".bgzf") and name not in keep:
                    nbytes += os.path.getsize(f"{sites_dir}/{name}")
                    os.remove(f"{sites_dir}/{name}")
                    n += 1
            print(f"pruned_unplanned_ranges={n} bytes={nbytes}")
        elif cmd == "site-finalize":
            import os
            plan, sites_dir = read_tsv(argv[2]), argv[3]
            done = short = 0
            for p in plan:
                out = f"{sites_dir}/{site_name(p)}"
                if os.path.exists(out + ".part"):
                    if os.path.getsize(out + ".part") == int(p["range_bytes"]):
                        os.replace(out + ".part", out)
                        done += 1
                    else:
                        os.remove(out + ".part")
                        short += 1
            print(f"finalized={done} dropped_short={short}")
        elif cmd == "selftest":
            selftest()
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (DPError, OSError, ValueError, KeyError, IndexError, zlib.error) as exc:
        print(f"FATAL: {cmd}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
