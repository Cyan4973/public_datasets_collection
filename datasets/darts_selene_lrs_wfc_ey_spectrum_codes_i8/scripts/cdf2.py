"""Pure-stdlib strict reader for single-file, uncompressed NASA CDF v2.x files
(magic1 0xCDF26002 = CDF 2.6+, 4-byte internal offsets), as written for the
ISAS/JAXA DARTS SELENE (Kaguya) LRS WFC spectrum product
(LRS_WFC_V010_<yyyymmddhh0000>.cdf, CDF 2.7, encoding 6 = IBM-PC).

Structure walked (CDF Internal Format Description, v2.x layout, all integers
and offsets 4-byte big-endian):
  CDR (type 1) -> GDR (type 2) -> zVDR chain (type 8)
                               -> ADR chain (type 4) -> AgrEDR (5) / AzEDR (9)
  zVDR -> VXR tree (type 6, nested and next-chained) -> VVR (type 7)

Records are returned per record number ({recnum: bytes}), never by
concatenation, so variables with record gaps (sparse records or simply
unwritten ranges) can be aligned with each other by record number.
Anything unexpected is an error, never a guess: whole-file compression (CCR),
compressed variables (VDR flag / CVVR type 13), unknown record types,
overlapping records, records outside the file or size inconsistencies raise
CDFError (CDFUnsupported for deliberately refused features).
"""

import struct

MAGIC1_V26 = 0xCDF26002
MAGIC2_UNCOMPRESSED = 0x0000FFFF
MAGIC2_COMPRESSED = 0xCCCC0001

# CDF data type -> (struct code, element size); 32 = CDF_EPOCH16 (2 doubles)
CDF_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 32: ("dd", 16), 33: ("q", 8),
    41: ("b", 1), 44: ("f", 4), 45: ("d", 8), 51: ("s", 1), 52: ("s", 1),
}
BIG_ENDIAN_ENCODINGS = {1, 2, 5, 7, 9, 12}
LITTLE_ENDIAN_ENCODINGS = {3, 4, 6, 8, 13, 14, 15, 16}


class CDFError(ValueError):
    pass


class CDFUnsupported(CDFError):
    """Valid-looking CDF using a feature this reader refuses (skip, never guess)."""


def _name(raw):
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


class CDF2:
    def __init__(self, data):
        self.d = data
        n = len(data)
        if n < 8 + 56:
            raise CDFError(f"file too short ({n} bytes)")
        m1, m2 = struct.unpack(">II", data[0:8])
        if m1 != MAGIC1_V26:
            raise CDFError(f"bad magic1 {m1:08x} (not a CDF 2.6+ v2 file)")
        if m2 == MAGIC2_COMPRESSED:
            raise CDFUnsupported("whole-file compressed CDF (CCR) not supported")
        if m2 != MAGIC2_UNCOMPRESSED:
            raise CDFError(f"bad magic2 {m2:08x}")
        size, rtype = self._hdr(8)
        if rtype != 1:
            raise CDFError(f"CDR type {rtype}")
        (self.gdr_off, self.version, self.release, self.encoding,
         self.flags) = struct.unpack(">iiiii", data[16:36])
        if self.version != 2:
            raise CDFUnsupported(f"CDR version {self.version}")
        if self.encoding in BIG_ENDIAN_ENCODINGS:
            self.bo = ">"
        elif self.encoding in LITTLE_ENDIAN_ENCODINGS:
            self.bo = "<"
        else:
            raise CDFUnsupported(f"unsupported encoding {self.encoding}")
        self.row_major = bool(self.flags & 1)
        if not (self.flags & 2):
            raise CDFUnsupported("multi-file CDF not supported")
        g = self.gdr_off
        size, rtype = self._hdr(g)
        if rtype != 2:
            raise CDFError(f"GDR type {rtype}")
        (self.rvdr_head, self.zvdr_head, self.adr_head, self.eof, self.nr_vars,
         self.num_attr, self.r_maxrec, self.r_numdims, self.nz_vars) = struct.unpack(
            ">iiiiiiiii", data[g + 8:g + 44])
        if self.eof > n:
            raise CDFError(f"GDR eof {self.eof} beyond file size {n}")
        if self.nr_vars != 0:
            raise CDFUnsupported(f"{self.nr_vars} rVariables (only zVariables supported)")
        self.zvars = self._walk_zvdrs()
        self.attrs = self._walk_adrs()

    def _hdr(self, off):
        if off < 8 or off + 8 > len(self.d):
            raise CDFError(f"record offset {off} outside file")
        size, rtype = struct.unpack(">ii", self.d[off:off + 8])
        if size < 8 or off + size > len(self.d):
            raise CDFError(f"record at {off}: bad size {size}")
        return size, rtype

    # -- variables -------------------------------------------------------
    def _walk_zvdrs(self):
        out = {}
        off = self.zvdr_head
        seen = set()
        while off:
            if off in seen:
                raise CDFError("zVDR chain loop")
            seen.add(off)
            size, rtype = self._hdr(off)
            if rtype != 8:
                raise CDFError(f"zVDR at {off}: type {rtype}")
            d = self.d
            (nxt, dtype, maxrec, vxr_head, vxr_tail, flags, srecords) = struct.unpack(
                ">iiiiiii", d[off + 8:off + 36])
            (num_elems, num, cpr_off, blocking) = struct.unpack(">iiii", d[off + 48:off + 64])
            name = _name(d[off + 64:off + 128])
            (ndims,) = struct.unpack(">i", d[off + 128:off + 132])
            if not 0 <= ndims <= 10 or 132 + 8 * ndims > size:
                raise CDFError(f"zVDR {name}: bad zNumDims {ndims}")
            dims = list(struct.unpack(f">{ndims}i", d[off + 132:off + 132 + 4 * ndims]))
            varys = list(struct.unpack(
                f">{ndims}i", d[off + 132 + 4 * ndims:off + 132 + 8 * ndims]))
            if name in out:
                raise CDFError(f"duplicate zVariable {name}")
            out[name] = {
                "name": name, "offset": off, "dtype": dtype, "maxrec": maxrec,
                "vxr_head": vxr_head, "flags": flags, "srecords": srecords,
                "num_elems": num_elems, "num": num, "dims": dims, "varys": varys,
                "rec_vary": bool(flags & 1),
            }
            off = nxt
        if len(out) != self.nz_vars:
            raise CDFError(f"walked {len(out)} zVDRs, GDR says {self.nz_vars}")
        return out

    def var_record_bytes(self, v):
        if v["dtype"] not in CDF_TYPES:
            raise CDFError(f"{v['name']}: unsupported data type {v['dtype']}")
        cnt = 1
        for dsz, vy in zip(v["dims"], v["varys"]):
            if vy:
                cnt *= dsz
        return CDF_TYPES[v["dtype"]][1] * v["num_elems"] * cnt

    def records(self, name):
        """Return ({record number: raw bytes}, record size) for physically stored
        records 0..MaxRec. Unwritten record numbers are simply absent."""
        if name not in self.zvars:
            raise CDFError(f"variable {name!r} not found")
        v = self.zvars[name]
        if v["flags"] & 4:
            raise CDFUnsupported(f"{name}: compressed variable (VDR flag) not supported")
        rec = self.var_record_bytes(v)
        out = {}
        if v["maxrec"] < 0:
            return out, rec
        self._walk_vxr(v["vxr_head"], name, rec, v["maxrec"], out, set())
        return out, rec

    def _walk_vxr(self, off, name, rec, maxrec, out, seen):
        while off:
            if off in seen:
                raise CDFError(f"{name}: VXR loop")
            seen.add(off)
            size, rtype = self._hdr(off)
            if rtype != 6:
                raise CDFError(f"{name}: VXR at {off} has type {rtype}")
            d = self.d
            nxt, nent, nused = struct.unpack(">iii", d[off + 8:off + 20])
            if not 0 <= nused <= nent or 20 + 12 * nent > size:
                raise CDFError(f"{name}: bad VXR entry counts {nused}/{nent}")
            base = off + 20
            firsts = struct.unpack(f">{nent}i", d[base:base + 4 * nent])
            lasts = struct.unpack(f">{nent}i", d[base + 4 * nent:base + 8 * nent])
            offs = struct.unpack(f">{nent}i", d[base + 8 * nent:base + 12 * nent])
            for i in range(nused):
                f, l, o = firsts[i], lasts[i], offs[i]
                if f < 0 or l < f:
                    raise CDFError(f"{name}: bad VXR entry {f}..{l}")
                csize, ctype = self._hdr(o)
                if ctype == 6:
                    self._walk_vxr(o, name, rec, maxrec, out, seen)
                elif ctype == 7:
                    need = (l - f + 1) * rec
                    if csize - 8 < need:
                        raise CDFError(f"{name}: VVR at {o} holds {csize - 8} bytes, needs {need}")
                    for r in range(f, min(l, maxrec) + 1):
                        if r in out:
                            raise CDFError(f"{name}: record {r} stored twice")
                        a = o + 8 + (r - f) * rec
                        out[r] = bytes(d[a:a + rec])
                elif ctype == 13:
                    raise CDFUnsupported(f"{name}: compressed CVVR at {o} not supported")
                else:
                    raise CDFError(f"{name}: unexpected record type {ctype} at {o}")
            off = nxt

    def unpack(self, name, raw):
        v = self.zvars[name]
        code, es = CDF_TYPES[v["dtype"]]
        if code == "s":
            raise CDFError(f"{name}: character variable")
        if code == "dd":
            return list(struct.unpack(f"{self.bo}{len(raw) // 8}d", raw))
        n = len(raw) // es
        return list(struct.unpack(f"{'>' if es == 1 else self.bo}{n}{code}", raw))

    def scalar_records(self, name):
        """{record number: first value} for a 0-d (scalar per record) variable."""
        recs, _ = self.records(name)
        return {r: self.unpack(name, b)[0] for r, b in recs.items()}

    # -- attributes ------------------------------------------------------
    def _walk_adrs(self):
        out = {}
        off = self.adr_head
        seen = set()
        while off:
            if off in seen:
                raise CDFError("ADR loop")
            seen.add(off)
            size, rtype = self._hdr(off)
            if rtype != 4:
                raise CDFError(f"ADR at {off}: type {rtype}")
            d = self.d
            nxt, agr_head, scope, num, ngr, maxgr = struct.unpack(">iiiiii", d[off + 8:off + 32])
            az_head, nz = struct.unpack(">ii", d[off + 36:off + 44])
            name = _name(d[off + 52:off + 116])
            entry = {"scope": scope, "num": num, "g": {}, "z": {}}
            for head, key, want in ((agr_head, "g", 5), (az_head, "z", 9)):
                e = head
                eseen = set()
                while e:
                    if e in eseen:
                        raise CDFError("AEDR loop")
                    eseen.add(e)
                    esize, etype = self._hdr(e)
                    if etype != want:
                        raise CDFError(f"AEDR at {e}: type {etype}, expected {want}")
                    enext, anum, dtype, vnum, nelem = struct.unpack(">iiiii", d[e + 8:e + 28])
                    entry[key][vnum] = self._aedr_value(e + 48, dtype, nelem, e + esize)
                    e = enext
            out[name] = entry
            off = nxt
        return out

    def _aedr_value(self, at, dtype, nelem, end):
        if dtype not in CDF_TYPES:
            return None
        code, es = CDF_TYPES[dtype]
        if at + es * nelem > end:
            raise CDFError("AEDR value overruns record")
        raw = self.d[at:at + es * nelem]
        if code == "s":
            return raw.split(b"\x00", 1)[0].decode("latin-1")
        if code == "dd":
            return list(struct.unpack(f"{self.bo}{2 * nelem}d", raw))
        vals = struct.unpack(f"{'>' if es == 1 else self.bo}{nelem}{code}", raw)
        return vals[0] if nelem == 1 else list(vals)

    def var_attrs(self, name):
        num = self.zvars[name]["num"]
        return {a: e["z"][num] for a, e in self.attrs.items() if num in e["z"]}

    def global_attrs(self):
        return {a: e["g"] for a, e in self.attrs.items() if e["g"]}
