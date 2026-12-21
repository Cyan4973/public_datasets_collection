"""Pure-stdlib reader for single-file CDF v2.6/v2.7 (magic 0xCDF26002,
network/big-endian encoding, 4-byte offsets, uncompressed file) that works on a
*sparse segment store*: only byte ranges actually fetched from the remote file
are present locally, as files named ``<offset>-<length>.bin``.

Structure walked (CDF Internal Format Description, v2.x layout):
  CDR (type 1) -> GDR (type 2) -> zVDR chain (type 8)
  zVDR -> VXR tree (type 6, arbitrarily nested; next-VXR chains allowed)
       -> VVR (type 7, uncompressed)

Two modes share one walker so the ranges download.sh fetches are exactly the
ranges build.sh later reads:
  * ``plan``: walk as far as the local segments allow and return the list of
    byte ranges still missing (download.sh fetches them with curl and repeats
    until nothing is missing);
  * strict: any missing byte, unknown record type, record gap/overlap,
    compressed variable or size inconsistency raises CDFError.
"""

import os
import re
import struct

MAGIC1_V26 = 0xCDF26002
MAGIC2_UNCOMPRESSED = 0x0000FFFF

# data type -> (struct code, size)
CDF_TYPES = {
    1: ("b", 1), 2: ("h", 2), 4: ("i", 4), 8: ("q", 8),
    11: ("B", 1), 12: ("H", 2), 14: ("I", 4),
    21: ("f", 4), 22: ("d", 8), 31: ("d", 8), 41: ("b", 1),
    44: ("f", 4), 45: ("d", 8), 51: ("s", 1), 52: ("s", 1),
}

HEADER_FETCH = 65536      # first request of every file: CDR/GDR/zVDR chain
PROBE_FETCH = 4096        # unknown record (VXR or zVDR): fetch this much first
DIRECT_LEAF_MAX = 65536   # a child whose implied VVR is <= this is fetched whole

SEG_RE = re.compile(r"^(\d+)-(\d+)\.bin$")


class CDFError(ValueError):
    pass


class Missing(Exception):
    def __init__(self, off, n):
        super().__init__(f"missing bytes {off}+{n}")
        self.off = off
        self.n = n


class SegmentStore:
    """Read-only view over ``<offset>-<length>.bin`` segments of one file."""

    def __init__(self, seg_dir, file_size):
        self.file_size = file_size
        self.segs = []  # (offset, bytes)
        if os.path.isdir(seg_dir):
            for name in os.listdir(seg_dir):
                m = SEG_RE.match(name)
                if not m:
                    continue  # .part files and others are ignored
                off, n = int(m.group(1)), int(m.group(2))
                with open(os.path.join(seg_dir, name), "rb") as fh:
                    data = fh.read()
                if len(data) != n:
                    raise CDFError(f"segment {name} has {len(data)} bytes, name says {n}")
                if off + n > file_size:
                    raise CDFError(f"segment {name} extends past file size {file_size}")
                self.segs.append((off, data))
        self.segs.sort(key=lambda s: (s[0], -len(s[1])))

    def total_bytes(self):
        return sum(len(d) for _, d in self.segs)

    def read(self, off, n):
        if off < 0 or n < 0 or off + n > self.file_size:
            raise CDFError(f"read {off}+{n} outside file of {self.file_size} bytes")
        for so, d in self.segs:
            if so > off:
                break
            if so + len(d) >= off + n:
                return d[off - so:off - so + n]
        raise Missing(off, n)


class ZVar:
    __slots__ = ("name", "num", "data_type", "max_rec", "vxr_head", "flags",
                 "num_elems", "cpr_offset", "dims", "dim_varys", "offset")


class CDFWalker:
    def __init__(self, store, plan=False):
        self.s = store
        self.plan = plan
        self.need = []      # (offset, length) still missing (plan mode)
        self.zvars = {}
        self.complete_header = False

    # -- helpers -------------------------------------------------------
    def _i32(self, off, n=1):
        return struct.unpack(">%di" % n, self.s.read(off, 4 * n))

    def _want(self, off, n):
        n = min(n, self.s.file_size - off)
        if n <= 0:
            raise CDFError(f"request at {off} outside file")
        self.need.append((off, n))

    def _try(self, fn, off, n):
        """Run fn(); in plan mode convert a Missing into a fetch request."""
        try:
            return fn()
        except Missing as exc:
            if not self.plan:
                raise CDFError(f"segment store lacks bytes {exc.off}+{exc.n}") from None
            self._want(off, max(n, exc.off + exc.n - off))
            return None

    # -- header --------------------------------------------------------
    def read_header(self):
        def hdr():
            m1, m2 = struct.unpack(">II", self.s.read(0, 8))
            if m1 != MAGIC1_V26:
                raise CDFError(f"unexpected magic1 {m1:#010x}")
            if m2 != MAGIC2_UNCOMPRESSED:
                raise CDFError(f"unexpected magic2 {m2:#010x}")
            rs, rt, gdr, ver, rel, enc, flags = self._i32(8, 7)
            if rt != 1:
                raise CDFError(f"CDR record type {rt}")
            if ver != 2 or rel not in (6, 7):
                raise CDFError(f"CDF version {ver}.{rel} unsupported")
            if enc != 1:
                raise CDFError(f"encoding {enc} is not network (big-endian)")
            if not flags & 1:
                raise CDFError("CDR flags: column-major CDF unsupported")
            if not flags & 2:
                raise CDFError("CDR flags: not a single-file CDF")
            self.version = (ver, rel)
            g = self._i32(gdr, 12)
            if g[1] != 2:
                raise CDFError(f"GDR record type {g[1]}")
            _, _, _rvdr, zvdr, adr, eof, nr, na, _rmax, _rnd, nz, _uir = g
            if eof != self.s.file_size:
                raise CDFError(f"GDR eof {eof} != pinned file size {self.s.file_size}")
            if nr != 0:
                raise CDFError(f"unexpected rVariables: {nr}")
            return zvdr, nz
        r = self._try(hdr, 0, HEADER_FETCH)
        if r is None:
            return False
        off, nz = r
        seen = 0
        while off:
            v = self._try(lambda: self._read_zvdr(off), off, PROBE_FETCH)
            if v is None:
                return False
            if v.name in self.zvars:
                raise CDFError(f"duplicate zVariable {v.name}")
            self.zvars[v.name] = v
            off = self._next
            seen += 1
            if seen > nz:
                raise CDFError("zVDR chain longer than GDR NzVars")
        if seen != nz:
            raise CDFError(f"zVDR chain has {seen} entries, GDR says {nz}")
        self.complete_header = True
        return True

    def _read_zvdr(self, off):
        rs = self._i32(off)[0]
        if rs < 132 or rs > 4096:
            raise CDFError(f"implausible zVDR size {rs} at {off}")
        raw = self.s.read(off, rs)  # whole record must be present
        f = struct.unpack_from(">16i", raw, 0)
        rs, rt, nxt, dt, maxrec, vxh, _vxt, flags, _srec, _, _, _, ne, num, cpr, _bf = f
        if rt != 8:
            raise CDFError(f"zVDR record type {rt} at {off}")
        v = ZVar()
        v.offset = off
        v.name = raw[64:128].split(b"\0", 1)[0].decode("ascii")
        nd = struct.unpack_from(">i", raw, 128)[0]
        if not 0 <= nd <= 10:
            raise CDFError(f"bad zNumDims {nd} for {v.name}")
        v.dims = struct.unpack_from(">%di" % nd, raw, 132) if nd else ()
        v.dim_varys = struct.unpack_from(">%di" % nd, raw, 132 + 4 * nd) if nd else ()
        v.data_type, v.max_rec, v.vxr_head, v.flags = dt, maxrec, vxh, flags
        v.num_elems, v.num, v.cpr_offset = ne, num, cpr
        self._next = nxt
        return v

    def record_size(self, v):
        if v.data_type not in CDF_TYPES:
            raise CDFError(f"unknown data type {v.data_type} for {v.name}")
        n = CDF_TYPES[v.data_type][1] * v.num_elems
        for size, vary in zip(v.dims, v.dim_varys):
            if vary:
                n *= size
        return n

    # -- VXR tree ------------------------------------------------------
    def _vxr_entries(self, vxr_off, rsize, out, depth):
        """Collect leaf (first, last, vvr_offset). Returns False if incomplete."""
        if depth > 12:
            raise CDFError("VXR nesting too deep")
        complete = True
        guard = 0
        while vxr_off:
            rec = self._try(lambda: self._read_vxr(vxr_off), vxr_off, PROBE_FETCH)
            if rec is None:
                return False
            nxt, first, last, offs = rec
            for f, l, o in zip(first, last, offs):
                if l < f:
                    raise CDFError("inverted VXR entry")
                want = (l - f + 1) * rsize + 8
                # Unknown child: a VVR of `want` bytes or a nested VXR. Small
                # leaves are fetched whole in one go; otherwise probe first.
                fetch = want if want <= DIRECT_LEAF_MAX else PROBE_FETCH
                sub_rt = self._try(lambda: self._i32(o, 2), o, fetch)
                if sub_rt is None:
                    complete = False
                    continue
                rs, rt = sub_rt
                if rt == 6:
                    if not self._vxr_entries(o, rsize, out, depth + 1):
                        complete = False
                elif rt == 7:
                    if rs < want:
                        raise CDFError(f"VVR at {o} has size {rs} < needed {want}")
                    out.append((f, l, o))
                else:
                    raise CDFError(f"VXR entry points to record type {rt} at {o}")
            vxr_off = nxt
            guard += 1
            if guard > 100000:
                raise CDFError("VXR chain loop")
        return complete

    def _read_vxr(self, off):
        rs, rt, nxt, nent, nused = self._i32(off, 5)
        if rt != 6:
            raise CDFError(f"VXR record type {rt} at {off}")
        if not 0 <= nused <= nent or 20 + 12 * nent > rs:
            raise CDFError(f"bad VXR counts at {off}")
        raw = self.s.read(off + 20, 12 * nent)
        first = struct.unpack_from(">%di" % nent, raw, 0)
        last = struct.unpack_from(">%di" % nent, raw, 4 * nent)
        offs = struct.unpack_from(">%di" % nent, raw, 8 * nent)
        return nxt, first[:nused], last[:nused], offs[:nused]

    def leaves(self, name):
        v = self.zvars.get(name)
        if v is None:
            raise CDFError(f"no zVariable {name!r}")
        if v.flags & 4:
            raise CDFError(f"{name}: compressed variable unsupported")
        if not v.flags & 1:
            raise CDFError(f"{name}: not record-variant")
        rsize = self.record_size(v)
        out = []
        if v.max_rec < 0:
            return out, rsize, True
        ok = self._vxr_entries(v.vxr_head, rsize, out, 0)
        out.sort()
        return out, rsize, ok

    def plan_variable(self, name):
        """Plan mode: request every VVR byte range of the variable."""
        out, rsize, ok = self.leaves(name)
        v = self.zvars[name]
        for f, l, o in out:
            if f > v.max_rec:
                continue
            want = (min(l, v.max_rec) - f + 1) * rsize + 8
            try:
                self.s.read(o, want)
            except Missing:
                self._want(o, want)
        return ok

    def read_raw(self, name):
        """Strict: (bytes, n_records) of all records, as stored (big-endian)."""
        v = self.zvars[name]
        out, rsize, ok = self.leaves(name)
        if not ok:
            raise CDFError(f"{name}: incomplete VXR tree")
        nrec = v.max_rec + 1
        parts = []
        expect = 0
        for f, l, o in out:
            if f > v.max_rec:
                # Blocking: the writer pre-allocates VVRs past MaxRec; those
                # records do not exist and are ignored.
                continue
            if f != expect:
                raise CDFError(f"{name}: record gap/overlap at {expect} (entry starts {f})")
            l = min(l, v.max_rec)
            want = (l - f + 1) * rsize
            try:
                parts.append(self.s.read(o + 8, want))
            except Missing as exc:
                raise CDFError(f"{name}: VVR bytes missing at {exc.off}") from None
            expect = l + 1
        if expect != nrec:
            raise CDFError(f"{name}: VXR covers {expect} records, MaxRec+1 = {nrec}")
        raw = b"".join(parts)
        if len(raw) != nrec * rsize:
            raise CDFError(f"{name}: assembled {len(raw)} bytes, expected {nrec * rsize}")
        return raw, nrec

    def read_values(self, name):
        v = self.zvars[name]
        raw, _ = self.read_raw(name)
        code, size = CDF_TYPES[v.data_type]
        if code == "s":
            return raw
        return list(struct.unpack(">%d%s" % (len(raw) // size, code), raw))


def merge_ranges(ranges):
    """Merge overlapping/adjacent (offset, length) requests."""
    out = []
    for off, n in sorted(set(ranges)):
        if out and off <= out[-1][0] + out[-1][1]:
            po, pn = out[-1]
            out[-1] = (po, max(po + pn, off + n) - po)
        else:
            out.append((off, n))
    return out


def plan_missing(seg_dir, file_size, variables):
    """Return merged list of missing ranges needed to read `variables`."""
    store = SegmentStore(seg_dir, file_size)
    w = CDFWalker(store, plan=True)
    if w.read_header():
        for name in variables:
            w.plan_variable(name)
    return merge_ranges(w.need)
