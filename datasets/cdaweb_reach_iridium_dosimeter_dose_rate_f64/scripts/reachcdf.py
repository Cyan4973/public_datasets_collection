#!/usr/bin/env python3
"""Pure-stdlib walker for a byte *prefix* of an uncompressed single-file NASA
CDF v3 file (the REACH L1C daily all-sensor files on SPDF/CDAWeb).

download.sh keeps only bytes [0, end of the dose_rate VVR] of each daily file,
so the walker must tolerate records that lie beyond the prefix: the zVDR chain
is followed while the next VDR offset is inside the prefix; attribute entries
are followed while they are inside the prefix (entries beyond it are reported,
never guessed). Everything that *is* read is bounds-checked.

Scope: internal format v3 (64-bit offsets), magic2 0x0000FFFF (no whole-file
compression), zVariables only, IBMPC (little-endian) data encoding, plain VVR
leaves only (no per-variable compression, no sparse records).
Internal record headers are big-endian (XDR) whatever the data encoding.

Record layouts (O = 8-byte offset; each record starts RecordSize(O) RecordType(4)):
  CDR  type 1   GDRoffset(O) Version Release Encoding Flags rfuA rfuB Increment
                Identifier rfuE Copyright[256]
  GDR  type 2   rVDRhead(O) zVDRhead(O) ADRhead(O) eof(O) NrVars NumAttr
                rMaxRec rNumDims NzVars UIRhead(O) ...
  ADR  type 4   ADRnext(O) AgrEDRhead(O) Scope Num NgrEntries MAXgrEntry rfuA
                AzEDRhead(O) NzEntries MAXzEntry rfuE Name[256]
  AgrEDR 5 / AzEDR 9  AEDRnext(O) AttrNum DataType Num NumElems NumStrings
                rfuB rfuC rfuD rfuE Value
  VXR  type 6   VXRnext(O) Nentries NusedEntries First[n] Last[n] Offset[n](O)
  VVR  type 7   raw records
  zVDR type 8   VDRnext(O) DataType MaxRec VXRhead(O) VXRtail(O) Flags SRecords
                rfuB rfuC rfuF NumElems Num CPRorSPRoffset(O) BlockingFactor
                Name[256] zNumDims zDimSizes[] DimVarys[] [PadValue]
"""

from __future__ import annotations

import struct

MAGIC_V3 = 0xCDF30001
MAGIC2_UNCOMPRESSED = 0x0000FFFF
HDR = 12
NAME_LEN = 256
IBMPC = 6
CDR_FLAG_ROW_MAJOR = 1
CDR_FLAG_SINGLE_FILE = 2

DATA_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 32: ("d", 8),
    33: ("q", 8), 41: ("b", 1), 44: ("f", 4), 45: ("d", 8),
    51: ("c", 1), 52: ("c", 1),
}


class CDFError(ValueError):
    pass


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


class ZVar:
    __slots__ = ("name", "num", "data_type", "max_rec", "vxr_head", "flags",
                 "s_records", "num_elems", "dims", "dim_varys", "offset", "cpr_offset")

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


class CDFPrefix:
    """Parse the headers reachable inside ``data`` (a prefix of a CDF file
    whose full size is ``full_size``)."""

    def __init__(self, data: bytes, full_size: int):
        self.data = data
        self.limit = len(data)
        if self.limit < 8:
            raise CDFError("prefix shorter than CDF magic")
        m1, m2 = struct.unpack(">II", data[:8])
        if m1 != MAGIC_V3:
            raise CDFError(f"bad magic 0x{m1:08x}; expected CDF v3 (0xcdf30001)")
        if m2 != MAGIC2_UNCOMPRESSED:
            raise CDFError(f"whole-file compressed or unknown CDF (magic2=0x{m2:08x})")
        body = self._header(8, 1)
        gdr, ver, rel, enc, flags = struct.unpack(">qiiii", self._read(body, 24))
        if ver != 3:
            raise CDFError(f"CDR version {ver} inconsistent with v3 magic")
        if enc != IBMPC:
            raise CDFError(f"data encoding {enc} not supported (need IBMPC=6)")
        if not flags & CDR_FLAG_SINGLE_FILE:
            raise CDFError("multi-file CDF not supported")
        self.version, self.encoding, self.cdr_flags = (ver, rel), enc, flags
        self.row_major = bool(flags & CDR_FLAG_ROW_MAJOR)
        body = self._header(gdr, 2)
        (_r_head, z_head, adr_head, eof, nr_vars, num_attr, _rmax, _rnd,
         nz_vars) = struct.unpack(">qqqqiiiii", self._read(body, 52))
        if eof > full_size or eof < full_size - 16:
            raise CDFError(f"GDR eof {eof} inconsistent with object size {full_size}")
        if nr_vars != 0:
            raise CDFError(f"rVariables present ({nr_vars}); not supported")
        self.eof, self.num_attr, self.nz_vars = eof, num_attr, nz_vars
        self.zvars: dict[str, ZVar] = {}
        self.by_num: dict[int, ZVar] = {}
        self.vdr_beyond = 0  # first zVDR offset not inside the prefix (0 = chain complete)
        off, seen = z_head, set()
        while off:
            if off in seen:
                raise CDFError("zVDR chain loop")
            if off >= eof:
                raise CDFError(f"zVDR offset {off} beyond eof {eof}")
            if off + HDR > self.limit:
                self.vdr_beyond = off
                break
            seen.add(off)
            v, nxt = self._read_zvdr(off)
            if v.name in self.zvars:
                raise CDFError(f"duplicate zVariable name {v.name}")
            self.zvars[v.name] = v
            self.by_num[v.num] = v
            off = nxt
        if not self.vdr_beyond and len(self.zvars) != nz_vars:
            raise CDFError(f"zVDR chain has {len(self.zvars)} vars, GDR says {nz_vars}")
        self.global_attrs: dict[str, list] = {}
        self.var_attrs: dict[str, dict[str, object]] = {n: {} for n in self.zvars}
        self.attr_entries_beyond = 0
        self.adr_beyond = 0  # first ADR offset not inside the prefix (0 = chain complete)
        self._read_attrs(adr_head)

    # -- helpers ---------------------------------------------------------
    def _read(self, off: int, n: int) -> bytes:
        if off < 0 or n < 0 or off + n > self.limit:
            raise CDFError(f"read {off}+{n} outside prefix of {self.limit} bytes")
        return self.data[off:off + n]

    def _rec(self, off: int) -> tuple[int, int]:
        if off < 8 or off + HDR > self.limit:
            raise CDFError(f"record offset {off} outside prefix")
        rs, rt = struct.unpack(">qi", self.data[off:off + HDR])
        if rs < HDR or off + rs > self.limit:
            raise CDFError(f"record at {off} size {rs} overruns prefix")
        return rs, rt

    def _header(self, off: int, rtype: int) -> int:
        _rs, rt = self._rec(off)
        if rt != rtype:
            raise CDFError(f"record at {off} has type {rt}, expected {rtype}")
        return off + HDR

    def _read_zvdr(self, off: int) -> tuple[ZVar, int]:
        rs = self._rec(off)[0]
        raw = self._read(self._header(off, 8), rs - HDR)
        nxt, dtype, max_rec, vxr_head, _tail, flags, srec = struct.unpack_from(">qiiqqii", raw, 0)
        p = 8 + 4 + 4 + 8 + 8 + 4 + 4 + 12
        num_elems, num, cpr, _blocking = struct.unpack_from(">iiqi", raw, p)
        p += 20
        v = ZVar()
        v.offset, v.data_type, v.max_rec, v.vxr_head = off, dtype, max_rec, vxr_head
        v.flags, v.s_records, v.num_elems, v.num, v.cpr_offset = flags, srec, num_elems, num, cpr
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
        if len(raw) < nelems * size:
            raise CDFError("attribute entry value truncated")
        return list(struct.unpack_from(f"<{nelems}{ch}", raw, 0))

    def _read_attrs(self, adr_head: int) -> None:
        off, count, seen = adr_head, 0, set()
        while off:
            if off in seen:
                raise CDFError("ADR chain loop")
            if off >= self.eof:
                raise CDFError(f"ADR offset {off} beyond eof {self.eof}")
            if off + HDR > self.limit:
                self.adr_beyond = off
                break
            seen.add(off)
            rs = self._rec(off)[0]
            raw = self._read(self._header(off, 4), rs - HDR)
            nxt, agr_head, scope = struct.unpack_from(">qqi", raw, 0)
            (az_head,) = struct.unpack_from(">q", raw, 8 + 8 + 20)
            name = _cstr(raw[8 + 8 + 20 + 8 + 12: 8 + 8 + 20 + 8 + 12 + NAME_LEN])
            count += 1
            for head, rtype in ((agr_head, 5), (az_head, 9)):
                e, eseen = head, set()
                while e:
                    if e in eseen:
                        raise CDFError("AEDR chain loop")
                    if e + HDR > self.limit:
                        self.attr_entries_beyond += 1
                        break
                    eseen.add(e)
                    ers = self._rec(e)[0]
                    eraw = self._read(self._header(e, rtype), ers - HDR)
                    enext, _anum, dtype, enum, nelems = struct.unpack_from(">qiiii", eraw, 0)
                    val = self._decode_value(dtype, nelems, eraw[8 + 16 + 20:])
                    if scope in (1, 3):
                        self.global_attrs.setdefault(name, []).append(val)
                    elif rtype == 9 and enum in self.by_num:
                        self.var_attrs[self.by_num[enum].name][name] = val
                    e = enext
            off = nxt
        self.attrs_read = count
        if not self.adr_beyond and count != self.num_attr:
            raise CDFError(f"ADR chain has {count} attributes, GDR says {self.num_attr}")

    def gattr(self, name: str) -> str:
        vals = self.global_attrs.get(name) or []
        return " ".join(str(v) for v in vals if v is not None)

    # -- data ------------------------------------------------------------
    def leaves(self, name: str) -> list[tuple[int, int, int, int]]:
        """Sorted (first, last, offset, record_size) plain-VVR leaves of a zVar
        covering records 0..MaxRec contiguously. VXRs must be in the prefix;
        leaf headers must be in the prefix too (their bodies are checked by
        read_raw)."""
        v = self.zvars[name]
        if v.flags & 4:
            raise CDFError(f"zVar {name} is compressed (not expected)")
        if v.s_records != 0:
            raise CDFError(f"zVar {name} uses sparse records ({v.s_records})")
        out: list[tuple[int, int, int, int]] = []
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
                raw = self._read(off + HDR, rs - HDR)
                nxt, nent, nused = struct.unpack_from(">qii", raw, 0)
                if not 0 <= nused <= nent or 16 + nent * 16 > rs - HDR:
                    raise CDFError(f"VXR at {off}: bad entry counts {nused}/{nent}")
                firsts = struct.unpack_from(f">{nent}i", raw, 16)
                lasts = struct.unpack_from(f">{nent}i", raw, 16 + 4 * nent)
                offs = struct.unpack_from(f">{nent}q", raw, 16 + 8 * nent)
                for k in range(nused):
                    first, last, child = firsts[k], lasts[k], offs[k]
                    if first < 0 or last < first:
                        raise CDFError(f"VXR at {off}: bad range {first}..{last}")
                    if child + HDR > self.limit:
                        raise CDFError(f"VXR child at {child} beyond prefix")
                    crs, crt = struct.unpack(">qi", self.data[child:child + HDR])
                    if crt == 6:
                        walk(child, depth + 1)
                    elif crt == 7:
                        if crs < HDR or child + crs > self.eof:
                            raise CDFError(f"VVR at {child} size {crs} overruns eof")
                        out.append((first, last, child, crs))
                    else:
                        raise CDFError(f"VXR child at {child} has record type {crt}")
                off = nxt

        if v.max_rec < 0:
            return []
        walk(v.vxr_head, 0)
        out.sort()
        expect = 0
        for first, last, *_ in out:
            if first != expect:
                raise CDFError(f"zVar {name}: leaf coverage gap/overlap at record {expect}")
            expect = last + 1
        if expect < v.max_rec + 1:
            raise CDFError(f"zVar {name}: leaves cover {expect} records, MaxRec+1 = {v.max_rec + 1}")
        return out

    def data_end(self, name: str) -> int:
        """Exclusive end offset of the last byte of the zVar's leaves."""
        return max((off + rs for _f, _l, off, rs in self.leaves(name)), default=0)

    def read_raw(self, name: str) -> bytes:
        """All MaxRec+1 records of a zVar as stored (little-endian) bytes."""
        v = self.zvars[name]
        nrec = v.max_rec + 1
        buf = bytearray()
        for first, last, off, rs in self.leaves(name):
            if first >= nrec:
                continue
            need = (last - first + 1) * v.record_bytes
            if rs - HDR < need:
                raise CDFError(f"VVR at {off}: {rs - HDR} bytes < needed {need}")
            body = self._read(off + HDR, need)
            keep = min(last, nrec - 1) - first + 1
            buf += body[:keep * v.record_bytes]
        if len(buf) != nrec * v.record_bytes:
            raise CDFError(f"zVar {name}: decoded {len(buf)} bytes, expected {nrec * v.record_bytes}")
        return bytes(buf)
