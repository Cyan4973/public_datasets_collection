"""Minimal pure-stdlib reader for single-file, uncompressed CDF v2.6 files
that store their variables as rVariables (as the IMAGE FUV K0 CDFs on
SPDF/CDAWeb do).

Structure walked (CDF Internal Format Description, v2.x layout, big-endian
network encoding, 4-byte offsets):
  magic1 0xCDF26002, magic2 0x0000FFFF (uncompressed file)
  CDR (type 1)  -> GDR (type 2)
  GDR: rVDRhead@8 zVDRhead@12 ADRhead@16 eof@20 NrVars@24 NumAttr@28
       rMaxRec@32 rNumDims@36 NzVars@40 UIRhead@44 rfu@48..59
       rDimSizes[rNumDims]@60
  rVDR (type 3) chain: VDRnext@8 DataType@12 MaxRec@16 VXRhead@20 VXRtail@24
       Flags@28 sRecords@32 NumElems@48 Num@52 CPRorSPRoffset@56
       BlockingFactor@60 Name[64]@64 DimVarys[rNumDims]@128 PadValue
  VXR (type 6) chains, nested VXRs allowed -> VVR (type 7) data blocks.
  ADR (type 4) -> AgrEDR (type 5) entries hold rVariable attributes.

Compressed variables (CPR flag, CVVR type 13) and sparse records are a hard
error: the files this recipe uses contain neither, and silently accepting
them would hide a format change. Every record range must be covered exactly
once by the VXR tree; a gap (virtual/pad record) is a hard error.
"""

import struct

MAGIC1_V26 = 0xCDF26002
MAGIC2_UNCOMPRESSED = 0x0000FFFF

CDF_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 33: ("q", 8), 41: ("b", 1),
    44: ("f", 4), 45: ("d", 8), 51: ("s", 1), 52: ("s", 1),
}


class CDFError(ValueError):
    pass


def _i32(buf, off, n=1):
    if off < 0 or off + 4 * n > len(buf):
        raise CDFError(f"read past end at offset {off}")
    return struct.unpack_from(">%di" % n, buf, off)


class RVar:
    __slots__ = ("name", "num", "data_type", "max_rec", "vxr_head", "flags",
                 "s_records", "num_elems", "cpr_offset", "blocking",
                 "dim_varys", "pad_value", "offset")


class CDF:
    def __init__(self, data):
        self.data = data
        if len(data) < 8 + 4 * 12:
            raise CDFError("file too short")
        m1, m2 = struct.unpack_from(">II", data, 0)
        if m1 != MAGIC1_V26:
            raise CDFError(f"unexpected magic1 {m1:#010x}")
        if m2 != MAGIC2_UNCOMPRESSED:
            raise CDFError(f"unexpected magic2 {m2:#010x} (compressed-file CDFs unsupported)")
        rs, rt, gdr, ver, rel, enc, flags = _i32(data, 8, 7)
        if rt != 1:
            raise CDFError(f"CDR record type {rt}")
        if (ver, rel) != (2, 6):
            raise CDFError(f"CDF version {ver}.{rel} unsupported")
        if enc != 1:
            raise CDFError(f"encoding {enc} is not network (big-endian)")
        if not flags & 2:
            raise CDFError("CDR flags: not a single-file CDF")
        self.row_major = bool(flags & 1)
        g = _i32(data, gdr, 12)
        if g[1] != 2:
            raise CDFError(f"GDR record type {g[1]}")
        _, _, rvdr, zvdr, adr, eof, nr, na, rmax, rnd, nz, _uir = g
        if eof != len(data):
            raise CDFError(f"GDR eof {eof} != file length {len(data)} (truncated?)")
        if nz != 0 or zvdr != 0:
            raise CDFError(f"unexpected zVariables: {nz}")
        if not 0 <= rnd <= 10:
            raise CDFError(f"bad rNumDims {rnd}")
        self.r_num_dims = rnd
        self.r_dim_sizes = _i32(data, gdr + 60, rnd) if rnd else ()
        if any(s <= 0 for s in self.r_dim_sizes):
            raise CDFError(f"bad rDimSizes {self.r_dim_sizes}")
        self.r_max_rec = rmax
        self.adr_head = adr
        self.num_attr = na
        self.rvars = {}
        self.rvars_by_num = {}
        off = rvdr
        seen = 0
        while off:
            v = self._read_rvdr(off)
            if v.name in self.rvars:
                raise CDFError(f"duplicate rVariable {v.name}")
            self.rvars[v.name] = v
            self.rvars_by_num[v.num] = v
            off = self._next
            seen += 1
            if seen > nr:
                raise CDFError("rVDR chain longer than GDR NrVars")
        if seen != nr:
            raise CDFError(f"rVDR chain has {seen} entries, GDR says {nr}")

    def _read_rvdr(self, off):
        d = self.data
        f = _i32(d, off, 16)
        rs, rt, nxt, dt, maxrec, vxh, vxt, flags, srec, _, _, _, ne, num, cpr, bf = f
        if rt != 3:
            raise CDFError(f"rVDR record type {rt} at {off}")
        if dt not in CDF_TYPES:
            raise CDFError(f"unknown data type {dt} in rVDR at {off}")
        v = RVar()
        v.offset = off
        v.name = d[off + 64:off + 128].split(b"\0", 1)[0].decode("ascii")
        nd = self.r_num_dims
        v.dim_varys = _i32(d, off + 128, nd) if nd else ()
        v.data_type, v.max_rec, v.vxr_head, v.flags = dt, maxrec, vxh, flags
        v.s_records, v.num_elems, v.num, v.cpr_offset, v.blocking = srec, ne, num, cpr, bf
        v.pad_value = None
        if flags & 2:
            size = CDF_TYPES[dt][1] * ne
            p = off + 128 + 4 * nd
            v.pad_value = d[p:p + size]
        self._next = nxt
        return v

    def record_size(self, v):
        n = CDF_TYPES[v.data_type][1] * v.num_elems
        for size, vary in zip(self.r_dim_sizes, v.dim_varys):
            if vary:
                n *= size
        return n

    def _collect_entries(self, vxr_off, out, depth=0):
        d = self.data
        if depth > 8:
            raise CDFError("VXR nesting too deep")
        guard = 0
        while vxr_off:
            rs, rt, nxt, nent, nused = _i32(d, vxr_off, 5)
            if rt != 6:
                raise CDFError(f"VXR record type {rt} at {vxr_off}")
            if not 0 <= nused <= nent:
                raise CDFError("VXR NusedEntries out of range")
            if 20 + 12 * nent > rs:
                raise CDFError("VXR entries exceed record size")
            first = _i32(d, vxr_off + 20, nent) if nent else ()
            last = _i32(d, vxr_off + 20 + 4 * nent, nent) if nent else ()
            offs = _i32(d, vxr_off + 20 + 8 * nent, nent) if nent else ()
            for i in range(nused):
                sub_rt = _i32(d, offs[i] + 4)[0]
                if sub_rt == 6:
                    self._collect_entries(offs[i], out, depth + 1)
                elif sub_rt == 7:
                    out.append((first[i], last[i], offs[i]))
                elif sub_rt == 13:
                    raise CDFError("compressed CVVR found (unsupported by this recipe)")
                else:
                    raise CDFError(f"VXR entry points to record type {sub_rt}")
            vxr_off = nxt
            guard += 1
            if guard > 100000:
                raise CDFError("VXR chain loop")

    def check_plain(self, v):
        if v.flags & 4:
            raise CDFError(f"{v.name}: compressed variable (CPR) unsupported")
        if v.s_records != 0:
            raise CDFError(f"{v.name}: sparse records ({v.s_records}) unsupported")

    def iter_blocks(self, name):
        """Yield (first_rec, last_rec, byte_offset_of_data) for every VVR of
        an rVariable in record order, checking exact 0..MaxRec coverage."""
        v = self.rvars.get(name)
        if v is None:
            raise CDFError(f"no rVariable {name!r}")
        self.check_plain(v)
        rsize = self.record_size(v)
        nrec = v.max_rec + 1
        if nrec <= 0:
            return
        entries = []
        self._collect_entries(v.vxr_head, entries)
        entries.sort()
        expect = 0
        d = self.data
        for first, last, off in entries:
            if last < first:
                raise CDFError(f"{name}: inverted VXR entry")
            if first > v.max_rec:
                # Pre-allocated block entirely beyond the last written record.
                continue
            if first != expect:
                raise CDFError(f"{name}: record gap/overlap at {expect} (entry starts {first})")
            # The CDF library pre-allocates whole blocks (e.g. records 0..255
            # for a 12-record file); the VVR holds the full allocation but only
            # records 0..MaxRec are written.
            alloc = (last - first + 1) * rsize
            rs = _i32(d, off)[0]
            if rs - 8 < alloc or off + 8 + alloc > len(d):
                raise CDFError(f"{name}: VVR too short for its VXR entry")
            last = min(last, v.max_rec)
            yield first, last, off + 8
            expect = last + 1
        if expect != nrec:
            raise CDFError(f"{name}: VXR covers {expect} records, MaxRec+1 = {nrec}")

    def read_raw(self, name):
        """All records of an rVariable as stored (big-endian), in record order."""
        v = self.rvars[name]
        rsize = self.record_size(v)
        parts = []
        nrec = 0
        for first, last, off in self.iter_blocks(name):
            n = last - first + 1
            parts.append(self.data[off:off + n * rsize])
            nrec += n
        out = b"".join(parts)
        if len(out) != nrec * rsize:
            raise CDFError(f"{name}: assembled {len(out)} bytes, expected {nrec * rsize}")
        return out, nrec

    def record_offsets(self, name):
        """List of byte offsets (into self.data) of each record, in order."""
        v = self.rvars[name]
        rsize = self.record_size(v)
        offs = []
        for first, last, off in self.iter_blocks(name):
            for i in range(last - first + 1):
                offs.append(off + i * rsize)
        return offs

    def read_values(self, name):
        v = self.rvars[name]
        raw, _ = self.read_raw(name)
        code, size = CDF_TYPES[v.data_type]
        if code == "s":
            return raw
        n = len(raw) // size
        return list(struct.unpack(">%d%s" % (n, code), raw))

    def rattr(self, attr_name, var_name):
        """(data_type, raw bytes) of a variable-scope attribute entry for an
        rVariable (AgrEDR chain), or None."""
        v = self.rvars[var_name]
        d = self.data
        off = self.adr_head
        guard = 0
        while off:
            f = _i32(d, off, 13)
            rs, rt, nxt, agr, scope, num, ngr, maxgr, _, az, nze, maxz, _ = f
            if rt != 4:
                raise CDFError(f"ADR record type {rt}")
            name = d[off + 52:off + 116].split(b"\0", 1)[0].decode("ascii")
            if name == attr_name:
                e = agr
                g2 = 0
                while e:
                    ers, ert, enext, anum, dt, enum, nelem = _i32(d, e, 7)
                    if ert != 5:
                        raise CDFError(f"AgrEDR record type {ert}")
                    if enum == v.num:
                        if dt not in CDF_TYPES:
                            raise CDFError(f"attribute data type {dt}")
                        size = CDF_TYPES[dt][1] * nelem
                        return dt, d[e + 48:e + 48 + size]
                    e = enext
                    g2 += 1
                    if g2 > 100000:
                        raise CDFError("AgrEDR chain loop")
                return None
            off = nxt
            guard += 1
            if guard > self.num_attr + 1:
                raise CDFError("ADR chain loop")
        return None

    def rattr_value(self, attr_name, var_name):
        r = self.rattr(attr_name, var_name)
        if r is None:
            return None
        dt, raw = r
        code, size = CDF_TYPES[dt]
        if code == "s":
            return raw.decode("ascii", "replace")
        vals = struct.unpack(">%d%s" % (len(raw) // size, code), raw)
        return vals[0] if len(vals) == 1 else list(vals)

    def global_attrs(self):
        """{name: [values...]} for global-scope attributes (gEntries)."""
        d = self.data
        out = {}
        off = self.adr_head
        guard = 0
        while off:
            f = _i32(d, off, 13)
            rs, rt, nxt, agr, scope, num, ngr, maxgr, _, az, nze, maxz, _ = f
            if rt != 4:
                raise CDFError(f"ADR record type {rt}")
            name = d[off + 52:off + 116].split(b"\0", 1)[0].decode("ascii")
            if scope in (1, 3):
                vals = []
                e = agr
                while e:
                    ers, ert, enext, anum, dt, enum, nelem = _i32(d, e, 7)
                    code, size = CDF_TYPES.get(dt, ("s", 1))
                    raw = d[e + 48:e + 48 + size * nelem]
                    if code == "s":
                        vals.append(raw.decode("ascii", "replace"))
                    else:
                        vals.append(struct.unpack(">%d%s" % (nelem, code), raw))
                    e = enext
                out[name] = vals
            off = nxt
            guard += 1
            if guard > self.num_attr + 1:
                raise CDFError("ADR chain loop")
        return out
