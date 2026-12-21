"""Pure-stdlib BGZF/BAM + MM/ML reader for byte-range prefixes of the ONT
dorado 1.0.0 6mA-only Fiber-seq BAMs (unaligned). Used by download.sh (header
contract, first records) and build.sh; verify.sh has its own independent
decoder.

The BGZF/BAM part is adapted from the accepted recipe
hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8 (scripts/ont_modbam.py, itself adapted
from hprc_revio_fiberseq_hifi_pulse_width_u8): walk BGZF members via the 'BC'
BSIZE subfield, raw-inflate each one and check CRC32/ISIZE, stop at the first
member that does not fit in the prefix (the truncated tail block), then parse
the BAM header and complete records. The truncated final record is dropped.

MM/ML (SAM optional-fields spec, section 1.7): MM:Z is a ';'-terminated list
of blocks "<base><strand><codes>[.?],<skip>,<skip>,...". Each skip counts the
candidate bases of <base> (in SEQ orientation) to pass before the next called
base. These files carry exactly one block, 'A+a.' (6mA on the read strand,
implicit mode: unlisted adenines are implicitly unmodified, i.e. below the
dorado default ~0.05 call threshold). ML holds exactly one uint8 value per
listed position, in MM order; value v encodes probability in [v/256, (v+1)/256).
Only the ML values are emitted; the MM skip counts are never emitted.
"""
from __future__ import annotations

import re
import struct
import zlib
from typing import Iterator

BAM_MAGIC = b"BAM\x01"
CORE = struct.Struct("<iiBBHHHiiii")  # 32 bytes after block_size
AUX_FIXED = {"A": 1, "c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
B_SUBTYPE_SIZE = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
MAX_RECORD_BYTES = 64 * 1024 * 1024
SEQ_ALPHABET = "=ACMGRSVTWYHKDBN"

# Map each packed SEQ byte (two 4-bit codes) to its number of 'A' (code 1).
A_COUNT_TABLE = bytes(((b >> 4) == 1) + ((b & 15) == 1) for b in range(256))


def iter_bgzf_payloads(data: bytes | memoryview) -> Iterator[tuple[int, bytes]]:
    """Yield (member_offset, inflated_payload) for each complete BGZF member."""
    mv = memoryview(data)
    n = len(mv)
    off = 0
    while off + 18 <= n:
        if mv[off] != 0x1F or mv[off + 1] != 0x8B or mv[off + 2] != 8 or not (mv[off + 3] & 4):
            raise ValueError(f"bad BGZF member header at offset {off}")
        xlen = struct.unpack_from("<H", mv, off + 10)[0]
        if off + 12 + xlen > n:
            return
        bsize = None
        x = off + 12
        xend = x + xlen
        while x + 4 <= xend:
            si1, si2, slen = mv[x], mv[x + 1], struct.unpack_from("<H", mv, x + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", mv, x + 4)[0]
            x += 4 + slen
        if bsize is None:
            raise ValueError(f"BGZF member at {off} lacks BC subfield")
        total = bsize + 1
        if off + total > n:
            return  # truncated final member of the prefix
        cdata = mv[off + 12 + xlen : off + total - 8]
        crc, isize = struct.unpack_from("<II", mv, off + total - 8)
        payload = zlib.decompress(cdata, -15)
        if len(payload) != isize or (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
            raise ValueError(f"BGZF member at {off} failed CRC/ISIZE check")
        yield off, payload
        off += total


def parse_aux(aux: bytes | memoryview) -> dict[str, tuple[str, object]]:
    """Parse BAM aux fields into {tag: (type, value)}.

    B arrays are returned as ("B" + subtype, raw little-endian bytes)."""
    mv = memoryview(aux)
    n = len(mv)
    out: dict[str, tuple[str, object]] = {}
    p = 0
    while p < n:
        if p + 3 > n:
            raise ValueError("truncated aux tag header")
        tag = bytes(mv[p : p + 2]).decode("ascii")
        typ = chr(mv[p + 2])
        p += 3
        if typ in AUX_FIXED:
            size = AUX_FIXED[typ]
            if p + size > n:
                raise ValueError(f"truncated aux value {tag}:{typ}")
            raw = bytes(mv[p : p + size])
            if typ == "A":
                val: object = raw.decode("ascii")
            elif typ == "f":
                val = struct.unpack("<f", raw)[0]
            else:
                val = int.from_bytes(raw, "little", signed=typ in "csi")
            p += size
        elif typ in ("Z", "H"):
            end = bytes(mv[p:]).find(b"\x00")
            if end < 0:
                raise ValueError(f"unterminated aux string {tag}:{typ}")
            val = bytes(mv[p : p + end]).decode("ascii")
            p += end + 1
        elif typ == "B":
            if p + 5 > n:
                raise ValueError(f"truncated aux array header {tag}")
            sub = chr(mv[p])
            if sub not in B_SUBTYPE_SIZE:
                raise ValueError(f"bad B subtype {sub!r} for {tag}")
            count = struct.unpack_from("<I", mv, p + 1)[0]
            p += 5
            size = count * B_SUBTYPE_SIZE[sub]
            if p + size > n:
                raise ValueError(f"truncated aux array {tag}")
            val = bytes(mv[p : p + size])
            typ = "B" + sub
            p += size
        else:
            raise ValueError(f"unknown aux type {typ!r} for tag {tag}")
        if tag in out:
            raise ValueError(f"duplicate aux tag {tag}")
        out[tag] = (typ, val)
    return out


class BamPrefixReader:
    """Streams header and complete records from a BAM byte-range prefix."""

    def __init__(self, data: bytes | memoryview):
        self._members = iter_bgzf_payloads(data)
        self._buf = bytearray()
        self._pos = 0
        self.members_used = 0
        self.header_text = ""
        self.references: list[tuple[str, int]] = []
        self.leftover_bytes = 0

    def _fill(self, need: int) -> bool:
        while len(self._buf) - self._pos < need:
            try:
                _, payload = next(self._members)
            except StopIteration:
                return False
            self.members_used += 1
            if self._pos > (1 << 22):
                del self._buf[: self._pos]
                self._pos = 0
            self._buf += payload
        return True

    def _take(self, size: int) -> bytes:
        if not self._fill(size):
            raise ValueError("BAM header truncated inside prefix")
        out = bytes(self._buf[self._pos : self._pos + size])
        self._pos += size
        return out

    def read_header(self) -> str:
        if self._take(4) != BAM_MAGIC:
            raise ValueError("not a BAM stream (bad magic)")
        l_text = struct.unpack("<i", self._take(4))[0]
        self.header_text = self._take(l_text).split(b"\x00", 1)[0].decode("ascii")
        n_ref = struct.unpack("<i", self._take(4))[0]
        for _ in range(n_ref):
            l_name = struct.unpack("<i", self._take(4))[0]
            name = self._take(l_name).rstrip(b"\x00").decode("ascii")
            l_ref = struct.unpack("<i", self._take(4))[0]
            self.references.append((name, l_ref))
        return self.header_text

    def records(self) -> Iterator[dict]:
        """Yield complete records: flag, ref_id, l_seq, seq (packed 4-bit), aux."""
        while True:
            if not self._fill(4):
                break
            block_size = struct.unpack_from("<i", self._buf, self._pos)[0]
            if block_size < 32 or block_size > MAX_RECORD_BYTES:
                raise ValueError(f"implausible BAM block_size {block_size}")
            if not self._fill(4 + block_size):
                break  # truncated final record of the prefix
            start = self._pos + 4
            body = memoryview(self._buf)[start : start + block_size]
            (ref_id, _pos, l_name, _mapq, _bin, n_cigar, flag, l_seq, _nref, _npos, _tlen) = CORE.unpack_from(body, 0)
            p = 32 + l_name + 4 * n_cigar
            seq = bytes(body[p : p + (l_seq + 1) // 2])
            p += (l_seq + 1) // 2 + l_seq
            if p > block_size:
                body.release()
                raise ValueError("record overruns its block")
            aux = parse_aux(body[p:])
            body.release()
            self._pos = start + block_size
            yield {"flag": flag, "ref_id": ref_id, "l_seq": l_seq, "seq": seq, "aux": aux}
        self.leftover_bytes = len(self._buf) - self._pos


def count_a(seq_packed: bytes) -> int:
    """Number of 'A' bases in a packed 4-bit SEQ (padding nibble is 0 '=')."""
    t = seq_packed.translate(A_COUNT_TABLE)
    return t.count(1) + 2 * t.count(2)


MM_BLOCK = re.compile(r"^([ACGTUN])([-+])([a-z]+|[0-9]+)([.?]?)$")


class MMError(ValueError):
    """Raised for a structurally invalid MM/ML pair (read skipped)."""


class ForeignBlockError(RuntimeError):
    """Raised when an MM block other than A+a appears (wrong model: build aborts)."""


def split_mm_ml(mm: str, ml: bytes) -> list[dict]:
    """Split ML by MM blocks, in MM order.

    Returns [{"base","strand","codes","mode","skips","ml"}]; raises MMError if
    the MM string is malformed or len(ML) != total MM entries x codes."""
    if mm and not mm.endswith(";"):
        raise MMError("MM does not end with ';'")
    blocks = []
    pos = 0
    for raw in mm.split(";")[:-1] if mm else []:
        fields = raw.split(",")
        m = MM_BLOCK.match(fields[0])
        if not m:
            raise MMError(f"bad MM block head {fields[0]!r}")
        base, strand, codes, mode = m.groups()
        codes_list = [codes] if codes.isdigit() else list(codes)
        if not all(x.isascii() and x.isdigit() for x in fields[1:]):
            raise MMError("non-integer MM skip")
        skips = [int(x) for x in fields[1:]]
        n = len(skips) * len(codes_list)
        if pos + n > len(ml):
            raise MMError(f"ML shorter than MM entries ({len(ml)} < {pos + n})")
        blocks.append({"base": base, "strand": strand, "codes": codes_list, "mode": mode, "skips": skips, "ml": ml[pos : pos + n]})
        pos += n
    if pos != len(ml):
        raise MMError(f"len(ML) != MM entries ({len(ml)} vs {pos})")
    return blocks


def ml_6ma(rec: dict) -> bytes:
    """Return the ML values of the single 'A+a.' block of one record.

    Raises ForeignBlockError if any block other than A+a is present (a 5mC/5hmC
    or other model leaked in: the file is not the pinned 6mA-only product), and
    MMError for a structurally invalid read (skipped and counted): missing
    MM/ML, wrong types, MN != l_seq, not exactly one A+a block, a mode other
    than '.', len(ML) != comma count of the block, or listed positions beyond
    the A count of SEQ."""
    aux = rec["aux"]
    if "MM" not in aux or "ML" not in aux:
        raise MMError("missing MM or ML")
    mmt, mm = aux["MM"]
    mlt, ml = aux["ML"]
    if mmt != "Z" or mlt != "BC":
        raise MMError(f"MM/ML types {mmt}/{mlt}")
    if "MN" in aux and aux["MN"][1] != rec["l_seq"]:
        raise MMError("MN != l_seq")
    for raw in mm.split(";"):
        head = raw.split(",", 1)[0]
        if head and not head.startswith("A+a"):
            raise ForeignBlockError(f"foreign MM block {head!r}")
    blocks = split_mm_ml(mm, ml)
    if len(blocks) != 1:
        raise MMError(f"not exactly one MM block ({len(blocks)})")
    b = blocks[0]
    if (b["base"], b["strand"], tuple(b["codes"]), b["mode"]) != ("A", "+", ("a",), "."):
        raise MMError(f"unexpected MM block head ({b['base']}{b['strand']}{''.join(b['codes'])}{b['mode']})")
    skips = b["skips"]
    if len(skips) != len(ml):
        raise MMError("ML length differs from the A+a comma count")
    if sum(skips) + len(skips) > count_a(rec["seq"]):
        raise MMError("MM positions exceed the A count of SEQ")
    return b["ml"]


# ---------------------------------------------------------------- header ----

PG_DORADO = re.compile(r'^@PG\tID:basecaller\tPN:dorado\tVN:1\.0\.0\+4a76f8aa\tCL:dorado "basecaller" "sup@v5\.2\.0,6mA" ')
RG_DS = "DS:basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.2.0 modbase_models=dna_r10.4.1_e8.2_400bps_sup@v5.2.0_6mA@v1 runid="


def header_problems(text: str, individual: str, run: str) -> list[str]:
    """Contract: one dorado 1.0.0+4a76f8aa @PG ('sup@v5.2.0,6mA'), >=1 @RG all
    declaring the sup@v5.2.0 basecall model and the 6mA@v1 modbase model (and
    nothing else), PL:ONT, ID ending in _dna_r10.4.1_e8.2_400bps_sup@v5.2.0,
    and SM == LB == '<run date>_R1041_..._<individual>[_<n>]'. The flowcell
    suffix of SM/LB is not checked: upstream omits or adds it for 5 of 26
    files (see README)."""
    problems = []
    lines = text.splitlines()
    pgs = [l for l in lines if l.startswith("@PG")]
    rgs = [l for l in lines if l.startswith("@RG")]
    if len(pgs) != 1 or not PG_DORADO.match(pgs[0]):
        problems.append(f"@PG lines differ from the dorado 1.0.0 sup@v5.2.0,6mA contract: {[p[:120] for p in pgs]}")
    if not rgs:
        problems.append("no @RG line")
    sm_pat = re.compile(
        r"^" + re.escape(run[:8]) + r"_R1041_(?:UL_HPRCFiberSeq|FiberSeq_HPRC)_" + re.escape(individual) + r"(?:_\d)?$"
    )
    for rg in rgs:
        f = dict(item.split(":", 1) for item in rg.split("\t")[1:] if ":" in item)
        if f.get("PL") != "ONT":
            problems.append(f"@RG PL={f.get('PL')!r}")
        if "\t" + RG_DS not in rg:
            problems.append("@RG DS lacks the sup@v5.2.0 / 6mA@v1 model pair")
        if not f.get("ID", "").endswith("_dna_r10.4.1_e8.2_400bps_sup@v5.2.0"):
            problems.append(f"@RG ID {f.get('ID')!r}")
        if f.get("SM") != f.get("LB") or not sm_pat.match(f.get("SM", "")):
            problems.append(f"@RG SM={f.get('SM')!r} LB={f.get('LB')!r} do not name {individual} on {run[:8]}")
    return problems


def rg_ids(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        if line.startswith("@RG\t"):
            for item in line.split("\t")[1:]:
                if item.startswith("ID:"):
                    out.add(item[3:])
    return out


# --- synthetic encoders used only by the self-test -------------------------


def encode_aux(fields: list[tuple[str, str, object]]) -> bytes:
    out = bytearray()
    for tag, typ, val in fields:
        out += tag.encode("ascii")
        if typ.startswith("B"):
            sub = typ[1]
            vals = list(val)  # type: ignore[arg-type]
            out += b"B" + sub.encode() + struct.pack("<I", len(vals))
            fmt = {"c": "b", "C": "B", "s": "h", "S": "H", "i": "i", "I": "I", "f": "f"}[sub]
            out += struct.pack("<" + fmt * len(vals), *vals)
            continue
        out += typ.encode("ascii")
        if typ == "A":
            out += str(val).encode("ascii")
        elif typ in ("Z", "H"):
            out += str(val).encode("ascii") + b"\x00"
        elif typ == "f":
            out += struct.pack("<f", val)
        else:
            fmt = {"c": "b", "C": "B", "s": "h", "S": "H", "i": "i", "I": "I"}[typ]
            out += struct.pack("<" + fmt, val)
    return bytes(out)


def pack_seq(seq: str) -> bytes:
    codes = [SEQ_ALPHABET.index(c) for c in seq]
    if len(codes) % 2:
        codes.append(0)
    return bytes((codes[i] << 4) | codes[i + 1] for i in range(0, len(codes), 2))


def encode_record(name: str, seq: str, aux: bytes, flag: int = 4) -> bytes:
    rn = name.encode("ascii") + b"\x00"
    body = CORE.pack(-1, -1, len(rn), 0, 4680, 0, flag, len(seq), -1, -1, 0)
    body += rn + pack_seq(seq) + bytes([20]) * len(seq) + aux
    return struct.pack("<i", len(body)) + body


def encode_header(text: str) -> bytes:
    raw = text.encode("ascii")
    return BAM_MAGIC + struct.pack("<i", len(raw)) + raw + struct.pack("<i", 0)


def bgzf_compress(payload: bytes, block: int = 65280) -> bytes:
    out = bytearray()
    for i in range(0, max(1, len(payload)), block):
        chunk = payload[i : i + block]
        co = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = co.compress(chunk) + co.flush()
        bsize = 12 + 6 + len(cdata) + 8 - 1
        out += b"\x1f\x8b\x08\x04" + bytes(4) + b"\x00\xff" + struct.pack("<H", 6)
        out += b"BC" + struct.pack("<HH", 2, bsize) + cdata
        out += struct.pack("<II", zlib.crc32(chunk) & 0xFFFFFFFF, len(chunk))
    return bytes(out)
