#!/usr/bin/env python3
"""Pure-stdlib reader for single-file NASA CDF v2.6 files over a byte source
that may be sparse (cached HTTP byte ranges), with GZIP-compressed zVariables.

Adapted from datasets/spdf_polar_vis_earth_camera_compressed_counts_u8/scripts/
cdfrange.py (a CDF v3 reader). Internal format v2 differs from v3 in that every
file offset is 4 bytes (signed big-endian), the record header is
RecordSize(4) RecordType(4), and variable/attribute names are 64 bytes.

Scope is deliberately narrow: what the DE-1 SAI 'uv_sai_cdaweb' files need.
Magic 0xCDF26002, uncompressed file (magic2 0x0000FFFF), single-file, zVariables
only (rVariables refused), per-variable GZIP compression (CPR cType 5) stored
in CVVR records, plain VVR records also accepted. Anything else raises CDFError.

Internal record headers are always big-endian (XDR). Data and attribute values
use the CDR Encoding: NETWORK (1, big-endian) or IBMPC (6, little-endian).

Record layouts (O = 4-byte offset; each record starts RecordSize(4) RecordType(4)):
  CDR  type 1   GDRoffset(O) Version Release Encoding Flags rfuA rfuB Increment
                rfuD rfuE Copyright[256]
  GDR  type 2   rVDRhead(O) zVDRhead(O) ADRhead(O) eof(O) NrVars NumAttr
                rMaxRec rNumDims NzVars UIRhead(O) rfuC rfuD rfuE rDimSizes[]
  ADR  type 4   ADRnext(O) AgrEDRhead(O) Scope Num NgrEntries MAXgrEntry rfuA
                AzEDRhead(O) NzEntries MAXzEntry rfuE Name[64]
  AgrEDR 5 / AzEDR 9  AEDRnext(O) AttrNum DataType Num NumElems rfuA..rfuE Value
  VXR  type 6   VXRnext(O) Nentries NusedEntries First[n] Last[n] Offset[n](O)
  VVR  type 7   raw records
  zVDR type 8   VDRnext(O) DataType MaxRec VXRhead(O) VXRtail(O) Flags SRecords
                rfuB rfuC rfuF NumElems Num CPRorSPRoffset(O) BlockingFactor
                Name[64] zNumDims zDimSizes[] DimVarys[] [PadValue]
  CPR  type 11  cType rfuA pCount cParms[pCount]
  CVVR type 13  rfuA cSize(O) compressed bytes[cSize]
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

MAGIC_V2 = 0xCDF26002
MAGIC2_UNCOMPRESSED = 0x0000FFFF
HDR = 8  # RecordSize(4) + RecordType(4)
NAME_LEN = 64
ENCODING_BYTE_ORDER = {1: ">", 6: "<"}  # NETWORK (XDR), IBMPC
CPR_GZIP = 5

# CDF data type code -> (struct char, size)
DATA_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 32: ("d", 8),
    33: ("q", 8), 41: ("b", 1), 44: ("f", 4), 45: ("d", 8),
    51: ("c", 1), 52: ("c", 1),
}


class CDFError(ValueError):
    pass


class MissingRange(Exception):
    """Raised by a sparse source when some aligned blocks are not cached."""

    def __init__(self, blocks):
        self.blocks = sorted(set(blocks))
        super().__init__(f"missing {len(self.blocks)} block(s), first {self.blocks[0]}")


# ----------------------------------------------------------------- sources
class BytesSource:
    """A whole file held in memory."""

    def __init__(self, data: bytes):
        self.data = data
        self.size = len(data)

    def missing(self, ranges) -> list[int]:
        return []

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or n < 0 or off + n > self.size:
            raise CDFError(f"read {off}+{n} outside file of {self.size} bytes")
        return self.data[off:off + n]


class SparseSource:
    """Cached aligned block runs of one remote object.

    The object is divided into blocks of `block` bytes (the last one may be
    short). The cache directory holds run files <first>_<count>.bin, each the
    exact bytes of blocks first..first+count-1 (runs never overlap). A read
    touching any uncached block raises MissingRange listing those blocks.
    """

    def __init__(self, root: Path, size: int, block: int):
        self.root = Path(root)
        self.size = size
        self.block = block
        self.nblocks = (size + block - 1) // block
        self._where: dict[int, tuple[Path, int]] = {}
        if self.root.is_dir():
            for p in sorted(self.root.glob("*.bin")):
                try:
                    a, c = (int(x) for x in p.stem.split("_"))
                except ValueError:
                    raise CDFError(f"unexpected file name {p}") from None
                if a < 0 or c <= 0 or a + c > self.nblocks:
                    raise CDFError(f"run file {p} outside object block range")
                want = min((a + c) * block, size) - a * block
                if p.stat().st_size != want:
                    raise CDFError(f"run file {p} has {p.stat().st_size} bytes, expected {want}")
                for i in range(a, a + c):
                    if i in self._where:
                        raise CDFError(f"overlapping run files for block {i}")
                    self._where[i] = (p, (i - a) * block)
        self._cache: dict[Path, bytes] = {}

    def run_files(self) -> list[Path]:
        return sorted({p for p, _ in self._where.values()})

    def missing(self, ranges) -> list[int]:
        out = []
        for off, n in ranges:
            if off < 0 or n <= 0 or off + n > self.size:
                raise CDFError(f"range {off}+{n} outside object of {self.size} bytes")
            for i in range(off // self.block, (off + n - 1) // self.block + 1):
                if i not in self._where:
                    out.append(i)
        return out

    def _data(self, p: Path) -> bytes:
        b = self._cache.get(p)
        if b is None:
            if len(self._cache) > 64:
                self._cache.clear()
            b = self._cache[p] = p.read_bytes()
        return b

    def read(self, off: int, n: int) -> bytes:
        if off < 0 or n < 0 or off + n > self.size:
            raise CDFError(f"read {off}+{n} outside object of {self.size} bytes")
        miss = self.missing([(off, n)]) if n else []
        if miss:
            raise MissingRange(miss)
        out = bytearray()
        pos = off
        while pos < off + n:
            i = pos // self.block
            p, base = self._where[i]
            lo = pos - i * self.block
            take = min(self.block - lo, off + n - pos)
            d = self._data(p)
            out += d[base + lo:base + lo + take]
            pos += take
        return bytes(out)


def coalesce(blocks: list[int]) -> list[tuple[int, int]]:
    """Sorted block indexes -> [(first, count)] contiguous runs."""
    runs: list[tuple[int, int]] = []
    for b in sorted(set(blocks)):
        if runs and runs[-1][0] + runs[-1][1] == b:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((b, 1))
    return runs


# ----------------------------------------------------------------- reader
def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


class ZVar:
    __slots__ = ("name", "num", "data_type", "max_rec", "vxr_head", "flags",
                 "s_records", "num_elems", "dims", "dim_varys", "offset", "cpr_offset",
                 "blocking")

    @property
    def item_size(self) -> int:
        return DATA_TYPES[self.data_type][1]

    @property
    def record_values(self) -> int:
        n = self.num_elems
        for d, v in zip(self.dims, self.dim_varys):
            if v:
                n *= d
        return n

    @property
    def record_bytes(self) -> int:
        return self.record_values * self.item_size

    @property
    def compressed(self) -> bool:
        return bool(self.flags & 4)

    @property
    def record_varying(self) -> bool:
        return bool(self.flags & 1)


class CDF:
    def __init__(self, src, size: int):
        self.src = src
        self.size = size
        m1, m2 = struct.unpack(">II", src.read(0, 8))
        if m1 != MAGIC_V2:
            raise CDFError(f"bad magic 0x{m1:08x}; expected CDF v2.6 (0xcdf26002)")
        if m2 != MAGIC2_UNCOMPRESSED:
            raise CDFError(f"whole-file compressed or unknown CDF (magic2=0x{m2:08x})")
        body = self._header(8, 1)
        gdr, ver, rel, enc, flags = struct.unpack(">iiiii", src.read(body, 20))
        if ver != 2:
            raise CDFError(f"CDR version {ver} inconsistent with v2 magic")
        if enc not in ENCODING_BYTE_ORDER:
            raise CDFError(f"data encoding {enc} not supported (need NETWORK=1 or IBMPC=6)")
        self.byte_order = ENCODING_BYTE_ORDER[enc]
        if not (flags & 2):
            raise CDFError("multi-file CDF not supported")
        self.version = (ver, rel)
        self.encoding = enc
        self.row_major = bool(flags & 1)
        self.gdr_offset = gdr
        body = self._header(gdr, 2)
        (r_head, z_head, adr_head, eof, nr_vars, num_attr, _rmax, _rnd,
         nz_vars) = struct.unpack(">iiiiiiiii", src.read(body, 36))
        if eof != size:
            raise CDFError(f"GDR eof {eof} != object size {size}")
        if nr_vars != 0 or r_head != 0:
            raise CDFError(f"rVariables present ({nr_vars}); not supported")
        self.eof = eof
        self.num_attr = num_attr
        self.nz_vars = nz_vars
        self.zvars: dict[str, ZVar] = {}
        self._zvars_by_num: dict[int, ZVar] = {}
        off, seen = z_head, set()
        while off:
            if off in seen:
                raise CDFError("zVDR chain loop")
            seen.add(off)
            v, nxt = self._read_zvdr(off)
            if v.name in self.zvars:
                raise CDFError(f"duplicate zVariable name {v.name}")
            self.zvars[v.name] = v
            self._zvars_by_num[v.num] = v
            off = nxt
        if len(self.zvars) != nz_vars:
            raise CDFError(f"zVDR chain has {len(self.zvars)} vars, GDR says {nz_vars}")
        self.global_attrs: dict[str, list] = {}
        self.var_attrs: dict[str, dict[str, object]] = {n: {} for n in self.zvars}
        self._read_attrs(adr_head)

    # -- helpers ---------------------------------------------------------
    def _rec(self, off: int) -> tuple[int, int]:
        if off < 8 or off + HDR > self.size:
            raise CDFError(f"record offset {off} outside file")
        rs, rt = struct.unpack(">ii", self.src.read(off, HDR))
        if rs < HDR or off + rs > self.size:
            raise CDFError(f"record at {off} size {rs} overruns file")
        return rs, rt

    def _header(self, off: int, rtype: int) -> int:
        _rs, rt = self._rec(off)
        if rt != rtype:
            raise CDFError(f"record at {off} has type {rt}, expected {rtype}")
        return off + HDR

    def _read_zvdr(self, off: int) -> tuple[ZVar, int]:
        rs = self._rec(off)[0]
        body = self._header(off, 8)
        raw = self.src.read(body, rs - HDR)
        nxt, dtype, max_rec, vxr_head, _tail, flags, srec = struct.unpack_from(">iiiiiii", raw, 0)
        p = 7 * 4 + 12  # + rfuB rfuC rfuF
        num_elems, num, cpr, blocking = struct.unpack_from(">iiii", raw, p)
        p += 16
        v = ZVar()
        v.offset, v.data_type, v.max_rec, v.vxr_head = off, dtype, max_rec, vxr_head
        v.flags, v.s_records, v.num_elems, v.num = flags, srec, num_elems, num
        v.cpr_offset, v.blocking = cpr, blocking
        v.name = _cstr(raw[p:p + NAME_LEN])
        p += NAME_LEN
        (ndims,) = struct.unpack_from(">i", raw, p)
        p += 4
        if not 0 <= ndims <= 10:
            raise CDFError(f"zVar {v.name}: bad zNumDims {ndims}")
        v.dims = list(struct.unpack_from(f">{ndims}i", raw, p))
        p += 4 * ndims
        v.dim_varys = [x != 0 for x in struct.unpack_from(f">{ndims}i", raw, p)]
        if dtype not in DATA_TYPES:
            raise CDFError(f"zVar {v.name}: unsupported data type {dtype}")
        return v, nxt

    def _decode_value(self, dtype: int, nelems: int, raw: bytes):
        if dtype not in DATA_TYPES:
            return None
        ch, size = DATA_TYPES[dtype]
        if ch == "c":
            return _cstr(raw[:nelems])
        return list(struct.unpack_from(f"{self.byte_order}{nelems}{ch}", raw, 0))

    def _read_attrs(self, adr_head: int) -> None:
        off, count, seen = adr_head, 0, set()
        while off:
            if off in seen:
                raise CDFError("ADR chain loop")
            seen.add(off)
            rs = self._rec(off)[0]
            raw = self.src.read(self._header(off, 4), rs - HDR)
            nxt, agr_head, scope = struct.unpack_from(">iii", raw, 0)
            (az_head,) = struct.unpack_from(">i", raw, 4 * 7)
            name = _cstr(raw[4 * 11: 4 * 11 + NAME_LEN])
            count += 1
            for head, rtype in ((agr_head, 5), (az_head, 9)):
                e, eseen = head, set()
                while e:
                    if e in eseen:
                        raise CDFError("AEDR chain loop")
                    eseen.add(e)
                    ers = self._rec(e)[0]
                    eraw = self.src.read(self._header(e, rtype), ers - HDR)
                    enext, _anum, dtype, enum, nelems = struct.unpack_from(">iiiii", eraw, 0)
                    val = self._decode_value(dtype, nelems, eraw[4 * 10:])
                    if scope in (1, 3):
                        self.global_attrs.setdefault(name, []).append(val)
                    elif rtype == 9 and enum in self._zvars_by_num:
                        self.var_attrs[self._zvars_by_num[enum].name][name] = val
                    e = enext
            off = nxt
        if count != self.num_attr:
            raise CDFError(f"ADR chain has {count} attributes, GDR says {self.num_attr}")

    # -- data ------------------------------------------------------------
    def compression(self, name: str) -> tuple[int, list[int]]:
        v = self.zvars[name]
        if not v.compressed:
            return 0, []
        rs = self._rec(v.cpr_offset)[0]
        raw = self.src.read(self._header(v.cpr_offset, 11), rs - HDR)
        ctype, _rfu, pcount = struct.unpack_from(">iii", raw, 0)
        if not 0 <= pcount <= 5:
            raise CDFError(f"CPR of {name}: bad pCount {pcount}")
        parms = list(struct.unpack_from(f">{pcount}i", raw, 12))
        return ctype, parms

    def leaves(self, name: str) -> list[tuple[int, int, int, int, int]]:
        """Sorted (first, last, offset, record_size, record_type) leaf data
        records of a zVar, walking the VXR chain and child VXRs. Checks that
        the leaves cover records 0..MaxRec contiguously (allocated tail beyond
        MaxRec is allowed and clipped later)."""
        v = self.zvars[name]
        if v.s_records != 0:
            raise CDFError(f"zVar {name} uses sparse records ({v.s_records})")
        out: list[tuple[int, int, int, int, int]] = []
        visited: set[int] = set()

        def walk(off: int, depth: int) -> None:
            if depth > 16:
                raise CDFError("VXR tree too deep")
            while off:
                if off in visited:
                    raise CDFError("VXR loop")
                visited.add(off)
                rs, rt = self._rec(off)
                if rt != 6:
                    raise CDFError(f"record at {off} has type {rt}, expected VXR")
                raw = self.src.read(off + HDR, rs - HDR)
                nxt, nent, nused = struct.unpack_from(">iii", raw, 0)
                if not 0 <= nused <= nent or 12 + nent * 12 > rs - HDR:
                    raise CDFError(f"VXR at {off}: bad entry counts {nused}/{nent}")
                firsts = struct.unpack_from(f">{nent}i", raw, 12)
                lasts = struct.unpack_from(f">{nent}i", raw, 12 + 4 * nent)
                offs = struct.unpack_from(f">{nent}i", raw, 12 + 8 * nent)
                for k in range(nused):
                    if not 8 <= offs[k] <= self.size - HDR:
                        raise CDFError(f"VXR at {off}: child offset {offs[k]} outside file")
                miss = self.src.missing([(offs[k], HDR) for k in range(nused)])
                if miss:
                    raise MissingRange(miss)
                for k in range(nused):
                    first, last, child = firsts[k], lasts[k], offs[k]
                    if first < 0 or last < first:
                        raise CDFError(f"VXR at {off}: bad range {first}..{last}")
                    crs, crt = self._rec(child)
                    if crt == 6:
                        walk(child, depth + 1)
                    elif crt in (7, 13):
                        out.append((first, last, child, crs, crt))
                    else:
                        raise CDFError(f"VXR child at {child} has record type {crt}")
                off = nxt

        if v.max_rec >= 0:
            walk(v.vxr_head, 0)
        out.sort()
        expect = 0
        for first, last, *_ in out:
            if first != expect:
                raise CDFError(f"zVar {name}: leaf coverage gap/overlap at record {expect}"
                               f" (leaf starts {first})")
            expect = last + 1
        if expect < v.max_rec + 1:
            raise CDFError(f"zVar {name}: leaves cover {expect} records, MaxRec+1 = {v.max_rec + 1}")
        return out

    def leaf_payload(self, name: str, leaf: tuple[int, int, int, int, int]) -> bytes:
        """Decoded record bytes of one leaf (exactly (last-first+1) records)."""
        v = self.zvars[name]
        first, last, off, rs, rt = leaf
        need = (last - first + 1) * v.record_bytes
        raw = self.src.read(off, rs)
        rs2, rt2 = struct.unpack_from(">ii", raw, 0)
        if (rs2, rt2) != (rs, rt):
            raise CDFError(f"leaf at {off}: header changed ({rs2},{rt2}) vs ({rs},{rt})")
        if rt == 7:
            if rs - HDR < need:
                raise CDFError(f"VVR at {off}: {rs - HDR} bytes < needed {need}")
            return raw[HDR:HDR + need]
        if not v.compressed:
            raise CDFError(f"zVar {name}: CVVR in an uncompressed variable")
        (csize,) = struct.unpack_from(">i", raw, HDR + 4)
        if csize <= 0 or HDR + 8 + csize > rs:
            raise CDFError(f"CVVR at {off}: cSize {csize} inconsistent with record size {rs}")
        comp = raw[HDR + 8:HDR + 8 + csize]
        if comp[:2] != b"\x1f\x8b":
            raise CDFError(f"CVVR at {off}: payload is not a gzip member")
        d = zlib.decompressobj(31)
        try:
            out = d.decompress(comp)
        except zlib.error as exc:
            raise CDFError(f"CVVR at {off}: gzip decode failed: {exc}") from None
        if not d.eof or d.unused_data.strip(b"\x00"):
            raise CDFError(f"CVVR at {off}: gzip stream incomplete or trailing data")
        if len(out) != need:
            raise CDFError(f"CVVR at {off}: inflated {len(out)} bytes, expected {need}")
        return out

    def leaf_ranges(self, name: str) -> list[tuple[int, int]]:
        nrec = self.zvars[name].max_rec + 1
        return [(lf[2], lf[3]) for lf in self.leaves(name) if lf[0] < nrec]

    def read_raw(self, name: str) -> bytes:
        """All MaxRec+1 records of a zVar as stored bytes (data encoding)."""
        v = self.zvars[name]
        nrec = v.max_rec + 1
        buf = bytearray()
        leaves = [lf for lf in self.leaves(name) if lf[0] < nrec]
        miss = self.src.missing([(lf[2], lf[3]) for lf in leaves])
        if miss:
            raise MissingRange(miss)
        for leaf in leaves:
            b = self.leaf_payload(name, leaf)
            keep = min(leaf[1], nrec - 1) - leaf[0] + 1
            buf += b[:keep * v.record_bytes]
        if len(buf) != nrec * v.record_bytes:
            raise CDFError(f"zVar {name}: decoded {len(buf)} bytes, expected {nrec * v.record_bytes}")
        return bytes(buf)

    def values(self, name: str) -> list:
        v = self.zvars[name]
        raw = self.read_raw(name)
        ch, size = DATA_TYPES[v.data_type]
        if ch == "c":
            raise CDFError(f"{name}: character variable")
        return list(struct.unpack(f"{self.byte_order}{len(raw) // size}{ch}", raw))


# --------------------------------------------------------------------------
# Synthetic writer used only by the self-test.
# --------------------------------------------------------------------------
def write_synthetic(variables: list[dict], gattrs: list[tuple[str, str]],
                    vattrs: list[tuple[str, str, int, bytes, int]],
                    encoding: int = 1, cdr_flags: int = 2) -> bytes:
    """Build a small CDF v2.6 file (NETWORK encoding by default; record and
    attribute values must already be in the encoding's byte order).

    variables: [{name, dtype, dims, records (bytes), nrec, split: [counts],
                 gzip: bool, recvary: bool (default True)}]
    Each variable's leaves are written in reverse order (gzip CVVRs or plain
    VVRs, each followed by junk), indexed by a top VXR chain of one-entry VXRs
    whose final member points to a child VXR holding the last two leaves.
    gattrs: [(name, ascii value)] global CDF_CHAR attributes.
    vattrs: [(attr name, var name, dtype, raw value, nelems)].
    """
    import gzip as _gzip

    buf = bytearray(struct.pack(">II", MAGIC_V2, MAGIC2_UNCOMPRESSED))

    def put(fmt, off, *vals):
        struct.pack_into(">" + fmt, buf, off, *vals)

    def rec(rtype: int, fields: list[tuple[str, object]], tail: bytes = b"") -> int:
        body = b"".join(struct.pack(">" + f, val) for f, val in fields) + tail
        o = len(buf)
        buf.extend(struct.pack(">ii", HDR + len(body), rtype) + body)
        return o

    cdr = rec(1, [("i", 0), ("i", 2), ("i", 6), ("i", encoding), ("i", cdr_flags),
                  ("i", 0), ("i", 0), ("i", 7), ("i", -1), ("i", -1)], b"\x00" * 256)
    gdr = rec(2, [("i", 0), ("i", 0), ("i", 0), ("i", 0), ("i", 0), ("i", 0), ("i", -1),
                  ("i", 0), ("i", len(variables)), ("i", 0), ("i", 0), ("i", -1), ("i", -1)])
    put("i", cdr + HDR, gdr)
    gb = gdr + HDR

    names = [v["name"] for v in variables]
    attr_names: list[str] = []
    for n, _ in gattrs:
        attr_names.append(n)
    for a, *_ in vattrs:
        if a not in attr_names:
            attr_names.append(a)
    adr_offs = []
    for ai, an in enumerate(attr_names):
        gr = [rec(5, [("i", 0), ("i", ai), ("i", 51), ("i", 0), ("i", len(val))] + [("i", 0)] * 5,
                  val.encode()) for n, val in gattrs if n == an]
        zr = [rec(9, [("i", 0), ("i", ai), ("i", dt), ("i", names.index(vn)), ("i", ne)]
                  + [("i", 0)] * 5, raw) for a, vn, dt, raw, ne in vattrs if a == an]
        for lst in (gr, zr):
            for x, y in zip(lst, lst[1:]):
                put("i", x + HDR, y)
        scope = 1 if gr else 2
        adr = rec(4, [("i", 0), ("i", gr[0] if gr else 0), ("i", scope), ("i", ai),
                      ("i", len(gr)), ("i", len(gr) - 1), ("i", 0), ("i", zr[0] if zr else 0),
                      ("i", len(zr)), ("i", len(zr) - 1), ("i", 0)],
                  an.encode().ljust(NAME_LEN, b"\x00"))
        adr_offs.append(adr)
    for x, y in zip(adr_offs, adr_offs[1:]):
        put("i", x + HDR, y)
    put("i", gb + 4 * 5, len(attr_names))  # NumAttr

    vdr_offs = []
    for vi, spec in enumerate(variables):
        nrec, gz = spec["nrec"], spec.get("gzip", True)
        rb = len(spec["records"]) // nrec
        bounds, start = [], 0
        for cnt in spec["split"]:
            bounds.append((start, start + cnt - 1))
            start += cnt
        assert start == nrec
        cpr = rec(11, [("i", CPR_GZIP), ("i", 0), ("i", 1), ("i", 6)]) if gz else -1
        leaf_offs = {}
        for first, last in reversed(bounds):
            chunk = spec["records"][first * rb:(last + 1) * rb]
            o = len(buf)
            if gz:
                c = _gzip.compress(chunk, 6)
                buf.extend(struct.pack(">iiii", HDR + 8 + len(c), 13, 0, len(c)) + c)
            else:
                buf.extend(struct.pack(">ii", HDR + len(chunk), 7) + chunk)
            buf.extend(b"\xa5" * 37)  # unrelated bytes between records
            leaf_offs[first] = o

        def emit_vxr(segs, nent, child=None):
            f = [s[0] for s in segs] + [-1] * (nent - len(segs))
            l_ = [s[1] for s in segs] + [-1] * (nent - len(segs))
            of = ([child] if child else [leaf_offs[s[0]] for s in segs]) + [-1] * (nent - len(segs))
            tail = struct.pack(f">{nent}i", *f) + struct.pack(f">{nent}i", *l_) \
                + struct.pack(f">{nent}i", *of)
            return rec(6, [("i", 0), ("i", nent), ("i", len(segs))], tail)

        top = bounds[:-2] if len(bounds) > 2 else bounds[:1]
        rest = bounds[len(top):]
        chain = [emit_vxr([s], 2) for s in top]
        if rest:
            child = emit_vxr(rest, len(rest) + 1)
            chain.append(emit_vxr([(rest[0][0], rest[-1][1])], 1, child))
        for x, y in zip(chain, chain[1:]):
            put("i", x + HDR, y)
        nd = len(spec["dims"])
        tail = spec["name"].encode().ljust(NAME_LEN, b"\x00") + struct.pack(">i", nd) \
            + struct.pack(f">{nd}i", *spec["dims"]) + struct.pack(f">{nd}i", *([-1] * nd))
        vdr = rec(8, [("i", 0), ("i", spec["dtype"]), ("i", nrec - 1), ("i", chain[0]),
                      ("i", chain[-1]),
                      ("i", (1 if spec.get("recvary", True) else 0) | (4 if gz else 0)),
                      ("i", 0), ("i", 0), ("i", 0), ("i", -1), ("i", 1), ("i", vi),
                      ("i", cpr), ("i", 0)], tail)
        vdr_offs.append(vdr)
    for x, y in zip(vdr_offs, vdr_offs[1:]):
        put("i", x + HDR, y)
    put("i", gb + 4, vdr_offs[0])
    put("i", gb + 8, adr_offs[0] if adr_offs else 0)
    put("i", gb + 12, len(buf))
    return bytes(buf)
