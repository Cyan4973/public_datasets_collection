"""Pure-stdlib strict reader for single-file, uncompressed NASA CDF v3 files
(magic 0xCDF30001 0x0000FFFF; 8-byte offsets), as used by the ISAS/JAXA
DARTS Akebono PWS/SPW sounder files (ak_h1_pws_spw_*_v01.cdf).

Structure walked (CDF Internal Format Description, v3.x layout):
  CDR (type 1) -> GDR (type 2) -> zVDR chain (type 8)
                               -> ADR chain (type 4) -> AzEDR (type 9) / AgrEDR (type 5)
  zVDR -> VXR tree (type 6, nested and next-chained) -> VVR (type 7)

Anything unexpected is an error, never a guess: compressed files, compressed
variables (CVVR type 13, VDR compression flag), sparse records, unknown record
types, record gaps/overlaps, records outside the file, or size inconsistencies
raise CDFError.
"""

import struct

MAGIC1_V3 = 0xCDF30001
MAGIC2_UNCOMPRESSED = 0x0000FFFF
MAGIC2_COMPRESSED = 0xCCCC0001

# CDF data type -> (struct code, element size)
CDF_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 33: ("q", 8), 41: ("b", 1),
    44: ("f", 4), 45: ("d", 8), 51: ("s", 1), 52: ("s", 1),
}

# CDF encodings whose numeric byte order is big-endian / little-endian
BIG_ENDIAN_ENCODINGS = {1, 2, 5, 7, 9, 12}
LITTLE_ENDIAN_ENCODINGS = {3, 4, 6, 8, 13, 14, 15, 16}


class CDFError(ValueError):
    pass


class CDFUnsupported(CDFError):
    """Valid-looking CDF using a feature this reader deliberately refuses
    (compression, sparse records, other version/encoding): skip, never guess."""


def _name(raw):
    return raw.split(b"\x00", 1)[0].decode("ascii", "replace").strip()


class CDF:
    def __init__(self, data):
        self.d = data
        n = len(data)
        if n < 8 + 312:
            raise CDFError(f"file too short ({n} bytes)")
        m1, m2 = struct.unpack(">II", data[0:8])
        if m1 != MAGIC1_V3:
            raise CDFError(f"bad magic1 {m1:08x} (not a CDF v3 file)")
        if m2 == MAGIC2_COMPRESSED:
            raise CDFUnsupported("whole-file compressed CDF (CCR) not supported")
        if m2 != MAGIC2_UNCOMPRESSED:
            raise CDFError(f"bad magic2 {m2:08x}")
        size, rtype = self._hdr(8)
        if rtype != 1:
            raise CDFError(f"CDR type {rtype}")
        (self.gdr_off, self.version, self.release, self.encoding,
         self.flags) = struct.unpack(">qiiii", data[20:44])
        if self.version != 3:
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
        (self.rvdr_head, self.zvdr_head, self.adr_head, self.eof) = struct.unpack(
            ">qqqq", data[g + 12:g + 44])
        (self.nr_vars, self.num_attr, self.r_maxrec, self.r_numdims,
         self.nz_vars) = struct.unpack(">iiiii", data[g + 44:g + 64])
        if self.eof > n:
            raise CDFError(f"GDR eof {self.eof} beyond file size {n}")
        self.zvars = self._walk_zvdrs()
        self.attrs = self._walk_adrs()

    # -- helpers ---------------------------------------------------------
    def _hdr(self, off):
        if off < 8 or off + 12 > len(self.d):
            raise CDFError(f"record offset {off} outside file")
        size, rtype = struct.unpack(">qi", self.d[off:off + 12])
        if size < 12 or off + size > len(self.d):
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
                ">qiiqqii", d[off + 12:off + 52])
            (num_elems, num) = struct.unpack(">ii", d[off + 64:off + 72])
            (cpr_off, blocking) = struct.unpack(">qi", d[off + 72:off + 84])
            name = _name(d[off + 84:off + 340])
            (ndims,) = struct.unpack(">i", d[off + 340:off + 344])
            if not 0 <= ndims <= 10:
                raise CDFError(f"zVDR {name}: bad zNumDims {ndims}")
            dims = list(struct.unpack(f">{ndims}i", d[off + 344:off + 344 + 4 * ndims]))
            varys = list(struct.unpack(
                f">{ndims}i", d[off + 344 + 4 * ndims:off + 344 + 8 * ndims]))
            out[name] = {
                "name": name, "offset": off, "dtype": dtype, "maxrec": maxrec,
                "vxr_head": vxr_head, "flags": flags, "srecords": srecords,
                "num_elems": num_elems, "num": num, "cpr_off": cpr_off,
                "dims": dims, "varys": varys,
            }
            off = nxt
        if len(out) != self.nz_vars:
            raise CDFError(f"walked {len(out)} zVDRs, GDR says {self.nz_vars}")
        return out

    def var_record_bytes(self, v):
        if v["dtype"] not in CDF_TYPES:
            raise CDFError(f"{v['name']}: unsupported data type {v['dtype']}")
        es = CDF_TYPES[v["dtype"]][1] * v["num_elems"]
        cnt = 1
        for dsz, vy in zip(v["dims"], v["varys"]):
            if vy:
                cnt *= dsz
        return es * cnt

    def read_var(self, name):
        """Return (raw bytes of records 0..maxrec concatenated, record size)."""
        if name not in self.zvars:
            raise CDFError(f"variable {name!r} not found")
        v = self.zvars[name]
        if v["flags"] & 4:
            raise CDFUnsupported(f"{name}: compressed variable (VDR flag) not supported")
        if v["srecords"] != 0:
            raise CDFUnsupported(f"{name}: sparse records ({v['srecords']}) not supported")
        rec = self.var_record_bytes(v)
        nrec = v["maxrec"] + 1
        if nrec <= 0:
            return b"", rec
        pieces = []  # (first, last, bytes)
        self._walk_vxr(v["vxr_head"], name, rec, pieces, set())
        pieces.sort(key=lambda p: p[0])
        nxt = 0
        out = []
        for first, last, blob in pieces:
            if first != nxt:
                raise CDFError(f"{name}: record gap/overlap at {nxt} (piece starts {first})")
            out.append(blob)
            nxt = last + 1
        # VXR entries may describe records allocated beyond MaxRec (e.g. a
        # 512-record pre-allocated VVR for a 256-record variable). Records
        # 0..MaxRec must be covered contiguously; allocated-but-unwritten
        # records past MaxRec are dropped.
        if nxt < nrec:
            raise CDFError(f"{name}: VXR covers {nxt} records, MaxRec+1 = {nrec}")
        return b"".join(out)[:nrec * rec], rec

    def _walk_vxr(self, off, name, rec, pieces, seen):
        while off:
            if off in seen:
                raise CDFError(f"{name}: VXR loop")
            seen.add(off)
            size, rtype = self._hdr(off)
            if rtype != 6:
                raise CDFError(f"{name}: VXR at {off} has type {rtype}")
            d = self.d
            nxt, nent, nused = struct.unpack(">qii", d[off + 12:off + 28])
            if not 0 <= nused <= nent or 28 + 16 * nent > size:
                raise CDFError(f"{name}: bad VXR entry counts {nused}/{nent}")
            base = off + 28
            firsts = struct.unpack(f">{nent}i", d[base:base + 4 * nent])
            lasts = struct.unpack(f">{nent}i", d[base + 4 * nent:base + 8 * nent])
            offs = struct.unpack(f">{nent}q", d[base + 8 * nent:base + 16 * nent])
            for i in range(nused):
                f, l, o = firsts[i], lasts[i], offs[i]
                if f < 0 or l < f:
                    raise CDFError(f"{name}: bad VXR entry {f}..{l}")
                csize, ctype = self._hdr(o)
                if ctype == 6:
                    sub = []
                    self._walk_vxr(o, name, rec, sub, seen)
                    pieces.extend(p for p in sub)
                elif ctype == 7:
                    need = (l - f + 1) * rec
                    if csize - 12 < need:
                        raise CDFError(f"{name}: VVR at {o} holds {csize - 12} bytes, needs {need}")
                    pieces.append((f, l, bytes(d[o + 12:o + 12 + need])))
                elif ctype == 13:
                    raise CDFUnsupported(f"{name}: compressed CVVR at {o} not supported")
                else:
                    raise CDFError(f"{name}: unexpected record type {ctype} at {o}")
            off = nxt

    def values(self, name):
        raw, rec = self.read_var(name)
        v = self.zvars[name]
        code, es = CDF_TYPES[v["dtype"]]
        if code == "s":
            raise CDFError(f"{name}: character variable")
        n = len(raw) // es
        bo = "" if es == 1 else self.bo
        return list(struct.unpack(f"{bo or '>'}{n}{code}", raw))

    # -- attributes ------------------------------------------------------
    def _walk_adrs(self):
        """Return {attr_name: {"scope": int, "g": [values...], "z": {var_num: value}}}."""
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
            nxt, agr_head, scope, num, ngr, maxgr = struct.unpack(">qqiiii", d[off + 12:off + 44])
            az_head, nz = struct.unpack(">qi", d[off + 48:off + 60])
            name = _name(d[off + 68:off + 324])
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
                    enext, anum, dtype, vnum, nelem = struct.unpack(">qiiii", d[e + 12:e + 36])
                    entry[key][vnum] = self._aedr_value(e + 56, dtype, nelem, e + esize)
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
        bo = ">" if es == 1 else self.bo
        vals = struct.unpack(f"{bo}{nelem}{code}", raw)
        return vals[0] if nelem == 1 else list(vals)

    def var_number(self, name):
        """zVariable number = position in the zVDR chain."""
        return list(self.zvars).index(name)

    def var_attrs(self, name):
        num = self.var_number(name)
        return {a: e["z"][num] for a, e in self.attrs.items() if num in e["z"]}

    def global_attrs(self):
        return {a: e["g"] for a, e in self.attrs.items() if e["g"]}
