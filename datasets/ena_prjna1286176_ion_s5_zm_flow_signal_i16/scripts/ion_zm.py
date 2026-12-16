#!/usr/bin/env python3
"""Extract Ion Torrent per-flow signals (BAM aux tag ZM:B:s) from Torrent Suite BAMs.

Each pinned file is an original submitted, unaligned Torrent Suite BaseCaller
BAM (one barcode / sample of an Ion 530 chip on an Ion GeneStudio S5 Plus).
Every read carries ``ZM:B:s``: the normalised per-nucleotide-flow
incorporation signal, stored as signed int16 = round(256 x estimated
homopolymer length).  This module keeps exactly that array.  Read names,
bases, qualities and every other tag (ZP/ZA/ZF/ZB/ZC/ZG/RG/PG) are parsed for
structural validation only and never emitted.

Strict streaming BGZF decoder (pure stdlib): every block must be a gzip
member with FEXTRA and a single BC subfield, inflate to exactly ISIZE bytes
with a matching CRC32, and the stream must end with the 28-byte BGZF EOF
block.

Subcommands:
  selftest   round-trip synthetic BAMs covering every aux tag type
  build      decode the pinned downloads into samples + samples.jsonl
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import re
import struct
import sys
import tempfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "ena_prjna1286176_ion_s5_zm_flow_signal_i16"
SERIES_ID = "ion_zm_flow_signal_i16"
AUX_SERIES_ID = "ion_zm_read_flow_count_u16"

# Pinned run-level invariants (all probed files share them).
FLOW_ORDER_LEN = 850
FLOW_ORDER_SHA256 = "1eb3ad99f70d51c90482d921129f925860bb28d464ef5685549d5c60dec039ee"
BASECALLER_VN = "5.16-6/2ccc1088"
PU_PREFIX = "s5/530/"
KS_RE = re.compile(r"^TCAG[ACGT]{8,16}GAT$")  # library key TCAG + IonCode barcode + adapter tail

BGZF_EOF = bytes.fromhex("1f8b08040000000000ff0600424302001b0003000000000000000000")
AUX_FIXED = {"A": 1, "c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
B_SUB = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
REC_FIXED = struct.Struct("<iiBBHHHiiii")  # 32 bytes after block_size


class FormatError(ValueError):
    pass


# ---------------------------------------------------------------- BGZF
def bgzf_blocks(handle):
    """Yield decompressed payloads of every BGZF block; enforce EOF marker."""
    saw_eof = False
    nblocks = 0
    while True:
        head = handle.read(12)
        if not head:
            break
        if saw_eof:
            # An empty block may appear mid-stream (legal), but the final one must be EOF.
            saw_eof = False
        if len(head) < 12 or head[:4] != b"\x1f\x8b\x08\x04":
            raise FormatError(f"block {nblocks}: not a BGZF/gzip FEXTRA member")
        xlen = struct.unpack_from("<H", head, 10)[0]
        extra = handle.read(xlen)
        if len(extra) != xlen:
            raise FormatError(f"block {nblocks}: truncated extra field")
        bsize = None
        q = 0
        while q + 4 <= xlen:
            si1, si2, slen = extra[q], extra[q + 1], struct.unpack_from("<H", extra, q + 2)[0]
            if si1 == 66 and si2 == 67:
                if slen != 2 or bsize is not None:
                    raise FormatError(f"block {nblocks}: bad BC subfield")
                bsize = struct.unpack_from("<H", extra, q + 4)[0]
            q += 4 + slen
        if q != xlen or bsize is None:
            raise FormatError(f"block {nblocks}: missing/garbled BC subfield")
        clen = bsize - xlen - 19
        if clen < 0:
            raise FormatError(f"block {nblocks}: BSIZE too small")
        cdata = handle.read(clen)
        trailer = handle.read(8)
        if len(cdata) != clen or len(trailer) != 8:
            raise FormatError(f"block {nblocks}: truncated block")
        crc, isize = struct.unpack("<II", trailer)
        d = zlib.decompressobj(-15)
        try:
            payload = d.decompress(cdata)
        except zlib.error as exc:
            raise FormatError(f"block {nblocks}: corrupt deflate data ({exc})")
        if not d.eof or d.unused_data:
            raise FormatError(f"block {nblocks}: deflate stream does not end at block end")
        if len(payload) != isize or (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
            raise FormatError(f"block {nblocks}: ISIZE/CRC32 mismatch")
        nblocks += 1
        if isize == 0:
            saw_eof = head + extra + cdata + trailer == BGZF_EOF
            continue
        yield payload
    if not saw_eof:
        raise FormatError("stream does not end with the BGZF EOF block")


class ByteStream:
    """Buffered reader over the concatenated BGZF payloads."""

    def __init__(self, blocks):
        self._blocks = blocks
        self._buf = bytearray()
        self._pos = 0

    def read(self, n: int) -> bytes:
        while len(self._buf) - self._pos < n:
            try:
                nxt = next(self._blocks)
            except StopIteration:
                break
            if self._pos:
                del self._buf[: self._pos]
                self._pos = 0
            self._buf += nxt
        out = bytes(self._buf[self._pos:self._pos + n])
        self._pos += len(out)
        return out


# ---------------------------------------------------------------- aux tags
def walk_aux(rec: bytes, start: int):
    """Yield (tag, type, subtype, count, value_start, value_end) for every aux field.

    Raises FormatError on unknown types or if the fields do not end exactly at
    the record end, so a mis-skip can never silently realign ZM.
    """
    t = start
    n = len(rec)
    while t < n:
        if t + 3 > n:
            raise FormatError("truncated aux tag header")
        tag = rec[t:t + 2].decode("ascii")
        typ = chr(rec[t + 2])
        t += 3
        if typ in AUX_FIXED:
            sz = AUX_FIXED[typ]
            if t + sz > n:
                raise FormatError(f"fixed tag {tag} overruns record")
            yield tag, typ, "", 1, t, t + sz
            t += sz
        elif typ in ("Z", "H"):
            e = rec.find(b"\x00", t)
            if e < 0:
                raise FormatError(f"unterminated {typ} tag {tag}")
            yield tag, typ, "", e - t, t, e
            t = e + 1
        elif typ == "B":
            if t + 5 > n:
                raise FormatError("truncated B tag header")
            sub = chr(rec[t])
            if sub not in B_SUB:
                raise FormatError(f"unknown B subtype {sub!r} in tag {tag}")
            cnt = struct.unpack_from("<I", rec, t + 1)[0]
            vs = t + 5
            ve = vs + cnt * B_SUB[sub]
            if ve > n:
                raise FormatError(f"B array {tag} overruns record")
            yield tag, typ, sub, cnt, vs, ve
            t = ve
        else:
            raise FormatError(f"unknown aux type {typ!r} in tag {tag}")
    if t != n:
        raise FormatError("aux fields overrun record end")


# ---------------------------------------------------------------- BAM
def parse_header_text(text: str) -> dict:
    rgs, pgs = {}, []
    for line in text.splitlines():
        fields = line.split("\t")
        kv = {}
        for f in fields[1:]:
            if len(f) > 3 and f[2] == ":":
                kv[f[:2]] = f[3:]
        if fields[0] == "@RG":
            rgs[kv.get("ID", "")] = kv
        elif fields[0] == "@PG":
            pgs.append(kv)
    return {"rg": rgs, "pg": pgs}


def check_header(hdr: dict) -> dict:
    rgs, pgs = hdr["rg"], hdr["pg"]
    if not rgs or "" in rgs:
        raise FormatError("no @RG lines (or @RG without ID)")
    if not pgs:
        raise FormatError("no @PG lines")
    for pg in pgs:
        if not pg.get("CL", "").startswith("BaseCaller ") or pg.get("VN") != BASECALLER_VN:
            raise FormatError(f"unexpected @PG {pg.get('ID')} VN={pg.get('VN')}")
    ks = {rg.get("KS") for rg in rgs.values()}
    pu = {rg.get("PU") for rg in rgs.values()}
    fo = {rg.get("FO") for rg in rgs.values()}
    pl = {rg.get("PL") for rg in rgs.values()}
    if len(fo) != 1:
        raise FormatError("flow order differs between read groups")
    fo1 = fo.pop() or ""
    if len(fo1) != FLOW_ORDER_LEN or hashlib.sha256(fo1.encode()).hexdigest() != FLOW_ORDER_SHA256:
        raise FormatError(f"flow order is not the pinned 850-flow S5 order (len {len(fo1)})")
    if len(ks) != 1 or not KS_RE.match(next(iter(ks)) or ""):
        raise FormatError(f"key sequence not uniform TCAG+barcode+GAT: {sorted(map(str, ks))[:3]}")
    if len(pu) != 1 or not (next(iter(pu)) or "").startswith(PU_PREFIX):
        raise FormatError(f"platform unit not a single s5/530 barcode: {sorted(map(str, pu))[:3]}")
    if pl != {"IONTORRENT"}:
        raise FormatError(f"platform is not IONTORRENT: {pl}")
    return {"read_groups": len(rgs), "key_sequence": next(iter(ks)), "platform_unit": next(iter(pu)),
            "basecaller_vn": BASECALLER_VN, "flow_order_len": len(fo1), "flow_order_head": fo1[:32]}


def decode_bam(handle, sink=None) -> dict:
    """Stream a BGZF BAM; append each read's ZM int16 bytes (LE) to sink.

    sink.write(bytes) receives the ZM payload of every read in file order; a
    per-read ZM length list is returned in the info dict.
    """
    s = ByteStream(bgzf_blocks(handle))
    if s.read(4) != b"BAM\x01":
        raise FormatError("missing BAM magic")
    l_text = struct.unpack("<i", s.read(4))[0]
    text_raw = s.read(l_text)
    if len(text_raw) != l_text:
        raise FormatError("truncated header text")
    text = text_raw.rstrip(b"\x00").decode("ascii")
    hdr = parse_header_text(text)
    info = check_header(hdr)
    n_ref = struct.unpack("<i", s.read(4))[0]
    if n_ref != 0:
        raise FormatError(f"expected unaligned BAM with n_ref=0, got {n_ref}")
    rg_ids = set(hdr["rg"])
    name_prefix = {rid.split(".")[0] + ":" for rid in rg_ids}
    lengths = array("H")
    vmin, vmax = 32767, -32768
    nreads = 0
    while True:
        bs_raw = s.read(4)
        if not bs_raw:
            break
        if len(bs_raw) != 4:
            raise FormatError("truncated record length")
        block_size = struct.unpack("<i", bs_raw)[0]
        rec = s.read(block_size)
        if block_size < 32 or len(rec) != block_size:
            raise FormatError(f"truncated record {nreads}")
        ref_id, pos, l_rn, mapq, _bin, n_cig, flag, l_seq, nref, npos, tlen = REC_FIXED.unpack_from(rec, 0)
        if ref_id != -1 or pos != -1 or nref != -1 or npos != -1 or tlen != 0 or n_cig != 0:
            raise FormatError(f"record {nreads}: not an unaligned read")
        if not flag & 4:
            raise FormatError(f"record {nreads}: unmapped flag not set")
        name = rec[32:32 + l_rn]
        if l_rn < 2 or name[-1] != 0:
            raise FormatError(f"record {nreads}: bad read name")
        name_s = name[:-1].decode("ascii")
        if not any(name_s.startswith(p) for p in name_prefix):
            raise FormatError(f"record {nreads}: read name {name_s} does not match a read-group run id")
        aux = 32 + l_rn + 4 * n_cig + (l_seq + 1) // 2 + l_seq
        if aux > block_size:
            raise FormatError(f"record {nreads}: fixed fields overrun record")
        zm = None
        rg = None
        for tag, typ, sub, cnt, vs, ve in walk_aux(rec, aux):
            if tag == "ZM":
                if zm is not None:
                    raise FormatError(f"record {nreads}: duplicate ZM")
                if typ != "B" or sub != "s":
                    raise FormatError(f"record {nreads}: ZM is {typ}{sub}, expected B:s")
                zm = (vs, ve, cnt)
            elif tag == "RG":
                if typ != "Z":
                    raise FormatError(f"record {nreads}: RG not a string")
                rg = rec[vs:ve].decode("ascii")
        if zm is None:
            raise FormatError(f"record {nreads}: read {name_s} lacks ZM:B:s")
        if rg not in rg_ids:
            raise FormatError(f"record {nreads}: RG {rg!r} not declared in header")
        vs, ve, cnt = zm
        if cnt == 0 or cnt > 65535:
            raise FormatError(f"record {nreads}: ZM length {cnt}")
        payload = rec[vs:ve]
        vals = array("h")
        vals.frombytes(payload)
        if sys.byteorder == "big":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        vmin = lo if lo < vmin else vmin
        vmax = hi if hi > vmax else vmax
        lengths.append(cnt)
        if sink is not None:
            sink.write(payload)  # BAM arrays are little-endian already
        nreads += 1
    info.update({"reads": nreads, "zm_lengths": lengths, "min": vmin, "max": vmax,
                 "values": sum(lengths)})
    return info


# ---------------------------------------------------------------- self-test
def bgzf_compress(raw: bytes, block: int) -> bytes:
    out = bytearray()
    for i in range(0, len(raw), block):
        chunk = raw[i:i + block]
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = c.compress(chunk) + c.flush()
        total = 12 + 6 + len(cdata) + 8
        out += b"\x1f\x8b\x08\x04\x00\x00\x00\x00\x00\xff\x06\x00BC\x02\x00"
        out += struct.pack("<H", total - 1) + cdata
        out += struct.pack("<II", zlib.crc32(chunk) & 0xFFFFFFFF, len(chunk))
    return bytes(out) + BGZF_EOF


def synth_header(fo: str, ks: str = "TCAGTCTAGAGGTCGGTGAT") -> bytes:
    lines = ["@HD\tVN:1.4\tGO:none\tSO:coordinate"]
    for rid in ("SYN1.IonCode_0101", "SYN1.IonCode_0101.1"):
        lines.append(f"@RG\tID:{rid}\tPU:s5/530/X/12/CHIP/IonCode_0101\tKS:{ks}\tFO:{fo}\tSM:s\tPL:IONTORRENT")
    lines.append(f"@PG\tID:bc\tVN:{BASECALLER_VN}\tCL:BaseCaller --synthetic")
    lines.append("@CO\t{\"comment\":1}")
    text = ("\n".join(lines) + "\n").encode()
    return b"BAM\x01" + struct.pack("<i", len(text)) + text + struct.pack("<i", 0)


def synth_record(name: str, seq_len: int, tags: list[bytes]) -> bytes:
    nm = name.encode() + b"\x00"
    body = REC_FIXED.pack(-1, -1, len(nm), 0, 4680, 0, 4, seq_len, -1, -1, 0)
    body += nm + bytes((seq_len + 1) // 2) + bytes([30]) * seq_len + b"".join(tags)
    return struct.pack("<i", len(body)) + body


def tag_b(tag: str, sub: str, vals) -> bytes:
    code = {"c": "b", "C": "B", "s": "h", "S": "H", "i": "i", "I": "I", "f": "f"}[sub]
    return tag.encode() + b"B" + sub.encode() + struct.pack("<I", len(vals)) + struct.pack(f"<{len(vals)}{code}", *vals)


def selftest() -> None:
    rng = random.Random(20261216)
    fo = ("TACGTACGTCTGAGCATCGATCGATGTACAGC" * 27)[:FLOW_ORDER_LEN]
    global FLOW_ORDER_SHA256
    pinned = FLOW_ORDER_SHA256
    FLOW_ORDER_SHA256 = hashlib.sha256(fo.encode()).hexdigest()
    try:
        expected = bytearray()
        recs = bytearray()
        lens = []
        for i in range(300):
            n = rng.randint(1, 900)
            zm = [rng.choice([-272, -2, 0, 4, 256, 254, 512, 1450, 32767, -32768]) + 2 * rng.randint(-8, 8) for _ in range(n)]
            zm = [max(-32768, min(32767, v)) for v in zm]
            expected += struct.pack(f"<{n}h", *zm)
            lens.append(n)
            others = [
                b"XAA" + b"Q",
                b"Xcc" + struct.pack("<b", -5),
                b"XCC" + struct.pack("<B", 250),
                b"Xss" + struct.pack("<h", -300),
                b"XSS" + struct.pack("<H", 60000),
                b"Xii" + struct.pack("<i", -70000),
                b"XII" + struct.pack("<I", 4000000000),
                b"Xff" + struct.pack("<f", 1.5),
                b"XZZ" + b"ZM:B:s,fake\x00",  # a string containing 'ZM' must not confuse the walker
                b"XHH" + b"1AE301\x00",
                tag_b("ZP", "f", [0.1, 0.2, 0.3]),
                tag_b("ZC", "i", [531, 530, 2, 0]),
                tag_b("Xb", "c", [-1, 2, -3]),
                tag_b("XB", "C", [1, 2, 255]),
                tag_b("XS", "S", [65535, 0]),
                tag_b("XI", "I", [1, 2**32 - 1]),
                tag_b("Xe", "s", []),
                b"ZA" + b"i" + struct.pack("<i", 288),
            ]
            rng.shuffle(others)
            k = rng.randint(0, len(others))
            rg = rng.choice(["SYN1.IonCode_0101", "SYN1.IonCode_0101.1"])
            tags = others[:k] + [tag_b("ZM", "s", zm)] + others[k:] + [b"RGZ" + rg.encode() + b"\x00"]
            recs += synth_record(f"SYN1:{i:05d}:{i:05d}", rng.randint(0, 600), tags)
        raw = synth_header(fo) + bytes(recs)
        for block in (65280, 1000, 77):
            blob = bgzf_compress(raw, block)
            with tempfile.TemporaryFile() as tf:
                tf.write(blob)
                tf.seek(0)
                sink = bytearray()

                class W:
                    def write(self, b):
                        sink.extend(b)

                info = decode_bam(tf, W())
            if bytes(sink) != bytes(expected) or list(info["zm_lengths"]) != lens or info["reads"] != 300:
                raise SystemExit(f"selftest: ZM round trip mismatch (block={block})")

        def must_fail(raw_bytes: bytes, label: str, blob: bytes | None = None) -> None:
            data = blob if blob is not None else bgzf_compress(raw_bytes, 4096)
            with tempfile.TemporaryFile() as tf:
                tf.write(data)
                tf.seek(0)
                try:
                    decode_bam(tf)
                except FormatError:
                    return
            raise SystemExit(f"selftest: {label} was not rejected")

        hdr = synth_header(fo)
        good_tail = [b"RGZSYN1.IonCode_0101\x00"]
        must_fail(hdr + synth_record("SYN1:1:1", 10, [tag_b("ZP", "f", [0.1])] + good_tail), "missing ZM")
        must_fail(hdr + synth_record("SYN1:1:1", 10, [tag_b("ZM", "S", [1, 2])] + good_tail), "ZM wrong subtype")
        must_fail(hdr + synth_record("SYN1:1:1", 10, [b"XQq\x01", tag_b("ZM", "s", [1])] + good_tail), "unknown aux type")
        must_fail(hdr + synth_record("SYN1:1:1", 10, [tag_b("ZM", "s", [1]), tag_b("ZM", "s", [2])] + good_tail), "duplicate ZM")
        must_fail(hdr + synth_record("SYN1:1:1", 10, [tag_b("ZM", "s", [1]), b"RGZbogus\x00"]), "undeclared RG")
        must_fail(synth_header(fo, ks="TCAGXXXX") + synth_record("SYN1:1:1", 1, [tag_b("ZM", "s", [1])] + good_tail), "bad KS")
        must_fail(synth_header(fo[:-1] + "A") + synth_record("SYN1:1:1", 1, [tag_b("ZM", "s", [1])] + good_tail), "bad FO")
        trunc = hdr + synth_record("SYN1:1:1", 10, [tag_b("ZM", "s", [1, 2, 3])] + good_tail)
        must_fail(b"", "missing EOF block", bgzf_compress(trunc, 4096)[: -len(BGZF_EOF)])
        bad = bytearray(bgzf_compress(trunc, 4096))
        bad[30] ^= 0x01
        must_fail(b"", "corrupt deflate/CRC", bytes(bad))
        # aux overrun: B count larger than the remaining record (ZM is the last tag)
        rec = bytearray(synth_record("SYN1:1:1", 4, good_tail + [tag_b("ZM", "s", [1, 2])]))
        rec[-9:-5] = struct.pack("<I", 9)
        must_fail(hdr + bytes(rec), "B overrun")
        rec = bytearray(synth_record("SYN1:1:1", 4, good_tail + [tag_b("ZM", "s", [1, 2])]))
        rec[-9:-5] = struct.pack("<I", 1)
        must_fail(hdr + bytes(rec), "B underrun (trailing garbage)")
    finally:
        FLOW_ORDER_SHA256 = pinned
    print("selftest ok: 300 synthetic reads x 3 BGZF block sizes, all aux types A/c/C/s/S/i/I/f/Z/H/B(c,C,s,S,i,I,f), 12 rejection cases")


# ---------------------------------------------------------------- build
def load_sources(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


class HashingWriter:
    def __init__(self, handle):
        self.handle = handle
        self.sha = hashlib.sha256()
        self.n = 0

    def write(self, b: bytes) -> None:
        self.handle.write(b)
        self.sha.update(b)
        self.n += len(b)


def build(data_root: Path, sources_path: Path) -> None:
    sources = load_sources(sources_path)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    aux_dir = data_root / "samples" / DATASET_ID / AUX_SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, aux_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
        for pattern in ("*.bin", "*.part"):
            for stale in d.glob(pattern):
                stale.unlink()
    rows, stats = [], []
    flow_orders = set()
    for i, src in enumerate(sources, 1):
        path = download_dir / src["bam_file"]
        if not path.is_file() or path.stat().st_size != int(src["submitted_bytes"]):
            raise SystemExit(f"{src['bam_file']}: missing or wrong size; rerun download.sh")
        if md5_file(path) != src["submitted_md5"]:
            raise SystemExit(f"{src['bam_file']}: md5 mismatch; rerun download.sh")
        stem = f"{src['run_accession']}_{src['bam_file'][:-4]}"
        out = sample_dir / f"{stem}.bin"
        tmp = out.with_suffix(".bin.part")
        with path.open("rb") as fin, tmp.open("wb") as fout:
            w = HashingWriter(fout)
            try:
                info = decode_bam(fin, w)
            except FormatError as exc:
                raise SystemExit(f"{src['bam_file']}: {exc}")
        tmp.replace(out)
        if info["reads"] != int(src["ena_read_count"]):
            raise SystemExit(f"{stem}: BAM has {info['reads']} reads, ENA read_count {src['ena_read_count']}")
        if info["min"] == info["max"]:
            raise SystemExit(f"{stem}: constant ZM signal")
        flow_orders.add(info["flow_order_head"])
        lens = info.pop("zm_lengths")
        if w.n != 2 * info["values"]:
            raise SystemExit(f"{stem}: byte count mismatch")
        common = {"dataset_id": DATASET_ID, "endianness": "little", "run_accession": src["run_accession"],
                  "source_file": src["bam_file"], "source_md5": src["submitted_md5"],
                  "amplicon": src["amplicon"], "chip_platform_unit": info["platform_unit"],
                  "reads": info["reads"]}
        rows.append({**common, "series_id": SERIES_ID, "sample_path": out.relative_to(data_root).as_posix(),
                     "numeric_kind": "int", "bit_width": 16, "element_size_bytes": 2,
                     "sample_size_bytes": w.n, "value_count": info["values"],
                     "min": info["min"], "max": info["max"], "sha256": w.sha.hexdigest(),
                     "axes": ["read", "flow"], "ragged": True})
        lens_le = array("H", lens)
        if sys.byteorder == "big":
            lens_le.byteswap()
        aux_bytes = lens_le.tobytes()
        aux_out = aux_dir / f"{stem}.bin"
        aux_out.write_bytes(aux_bytes)
        rows.append({**common, "series_id": AUX_SERIES_ID, "sample_path": aux_out.relative_to(data_root).as_posix(),
                     "numeric_kind": "uint", "bit_width": 16, "element_size_bytes": 2,
                     "sample_size_bytes": len(aux_bytes), "value_count": len(lens),
                     "min": min(lens), "max": max(lens), "sha256": hashlib.sha256(aux_bytes).hexdigest()})
        stats.append({**info, "bam_file": src["bam_file"], "run_accession": src["run_accession"],
                      "zm_len_min": min(lens), "zm_len_max": max(lens),
                      "zm_len_median": sorted(lens)[len(lens) // 2]})
        print(f"[{i}/{len(sources)}] {stem}: reads={info['reads']} values={info['values']} "
              f"range={info['min']}..{info['max']} zm_len={min(lens)}..{max(lens)} pu={info['platform_unit']}")
    if len(flow_orders) != 1:
        raise SystemExit("flow order differs between files")
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [r for r in rows if r["series_id"] == SERIES_ID]
    total = sum(r["sample_size_bytes"] for r in prim)
    (filtered_dir / "build_stats.json").write_text(json.dumps(
        {"samples": len(prim), "total_size_bytes": total, "total_values": total // 2,
         "aux_total_size_bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == AUX_SERIES_ID),
         "files": stats}, indent=2) + "\n")
    print(f"build complete samples={len(prim)} primary_bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", type=Path, required=True)
    b.add_argument("--sources", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    else:
        selftest()
        build(args.data_root, args.sources)


if __name__ == "__main__":
    main()
