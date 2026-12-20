"""Pure-stdlib reader for NAIF DAS files holding DSK type-2 (plate model) segments.

Layout facts used (NAIF das.req, dla.req, dsk.req):

* A DAS file is a sequence of 1024-byte records. Record 1 is the file record:
  IDWORD (8 chars, ``DAS/DSK``), IFNAME (60 chars), then four int32 NRESVR,
  NRESVC, NCOMR, NCOMC at byte 68, then the 8-char binary file format
  identifier (``BIG-IEEE`` or ``LTL-IEEE``) at byte 84. Integers and doubles
  in the whole file use the byte order named by that field.
* The first directory record is record 2 + NRESVR + NCOMR. A directory record
  holds 256 int32: backward pointer, forward pointer (record number of the
  next directory, 0 = none), six address-range words (char, d.p., int
  min/max), then run-length cluster descriptors: a type code (1 = char,
  2 = d.p., 3 = int) and a count for the first cluster, followed by signed
  counts. A positive count means the next type in the cycle char -> d.p. ->
  int -> char, a negative count the previous type; 0 ends the list. The
  clusters of a directory are the records that immediately follow it.
* Data records hold 1024 chars, 128 doubles or 256 int32. Logical addresses
  are 1-based and numbered per type in physical order of that type's records.
* DLA layer: integer address 1 is the DLA format version, 2 and 3 point to
  the first and last DLA descriptor. A descriptor is 8 ints: backward ptr,
  forward ptr, int base, int size, d.p. base, d.p. size, char base, char size.
* DSK type 2: integer component NV, NP, NVXTOT, VGREXT[3], CGRSCL, VOXNPT,
  VOXNPL, VTXNPL, then NP plate triples (1-based vertex ids) ...; d.p.
  component: 24-word DSK descriptor, vertex bounds [xmin,xmax,ymin,ymax,
  zmin,zmax], voxel origin[3], voxel size, then NV vertex triples (x,y,z).

The reader never assumes a segregated file: addresses are resolved through
the directory chain.
"""
from __future__ import annotations

from array import array
import struct
import sys

RECLEN = 1024
CHAR, DP, INT = 1, 2, 3
WORDS = {CHAR: 1024, DP: 128, INT: 256}
WSIZE = {CHAR: 1, DP: 8, INT: 4}
NEXT = {CHAR: DP, DP: INT, INT: CHAR}
PREV = {CHAR: INT, DP: CHAR, INT: DP}
FORMATS = {"BIG-IEEE": ">", "LTL-IEEE": "<"}
DSK_DESCR_SIZE = 24
DSK02_INT_HEADER = 10
DSK02_DP_HEADER = DSK_DESCR_SIZE + 6 + 3 + 1  # = 34


class DasError(ValueError):
    pass


class FileSource:
    """Random-access byte source over a local file."""

    def __init__(self, path):
        self.handle = open(path, "rb")
        self.handle.seek(0, 2)
        self.size = self.handle.tell()

    def read(self, offset: int, length: int) -> bytes:
        if offset < 0 or offset + length > self.size:
            raise DasError(f"read {offset}+{length} beyond file size {self.size}")
        self.handle.seek(offset)
        data = self.handle.read(length)
        if len(data) != length:
            raise DasError("short read")
        return data

    def close(self):
        self.handle.close()


class DasFile:
    def __init__(self, source):
        self.src = source
        fr = source.read(0, RECLEN)
        self.idword = fr[0:8].decode("ascii", "replace").rstrip(" \0")
        if not self.idword.startswith("DAS/"):
            raise DasError(f"not a DAS file (IDWORD {self.idword!r})")
        self.ifname = fr[8:68].decode("ascii", "replace").rstrip(" \0")
        fmt = fr[84:92].decode("ascii", "replace")
        if fmt not in FORMATS:
            raise DasError(f"unsupported binary file format {fmt!r}")
        self.format = fmt
        self.bo = FORMATS[fmt]
        self.nresvr, self.nresvc, self.ncomr, self.ncomc = struct.unpack(self.bo + "4i", fr[68:84])
        if min(self.nresvr, self.nresvc, self.ncomr, self.ncomc) < 0:
            raise DasError("negative file-record counts")
        # extents[type] = list of (first_logical_record, first_physical_record, nrec)
        self.extents = {CHAR: [], DP: [], INT: []}
        self.ranges = {CHAR: [0, 0], DP: [0, 0], INT: [0, 0]}
        self.directories = []
        self._walk_directories()

    def _walk_directories(self):
        nlog = {CHAR: 0, DP: 0, INT: 0}
        rec = 2 + self.nresvr + self.ncomr
        prev_dir = 0
        seen = set()
        while rec:
            if rec in seen or len(seen) > 1_000_000:
                raise DasError("directory chain loops")
            seen.add(rec)
            words = struct.unpack(self.bo + "256i", self.src.read((rec - 1) * RECLEN, RECLEN))
            bwd, fwd = words[0], words[1]
            if bwd != prev_dir:
                raise DasError(f"directory {rec}: backward pointer {bwd} != {prev_dir}")
            for t, k in ((CHAR, 2), (DP, 4), (INT, 6)):
                lo, hi = words[k], words[k + 1]
                if hi:
                    if self.ranges[t][0] == 0:
                        self.ranges[t][0] = lo
                    self.ranges[t][1] = max(self.ranges[t][1], hi)
            ctype = words[8]
            if ctype not in (CHAR, DP, INT):
                raise DasError(f"directory {rec}: bad first cluster type {ctype}")
            phys = rec + 1
            counts = [words[9]]
            for w in words[10:]:
                if w == 0:
                    break
                counts.append(w)
            if counts[0] <= 0:
                raise DasError(f"directory {rec}: bad first cluster count")
            for i, c in enumerate(counts):
                if i > 0:
                    ctype = NEXT[ctype] if c > 0 else PREV[ctype]
                n = abs(c)
                self.extents[ctype].append((nlog[ctype], phys, n))
                nlog[ctype] += n
                phys += n
            self.directories.append((rec, counts))
            if fwd and fwd < phys:
                raise DasError(f"directory {rec}: forward pointer {fwd} inside its clusters")
            prev_dir, rec = rec, fwd
        self.last_record = phys - 1
        self.nlogical = nlog

    def _byte_runs(self, t: int, first: int, count: int):
        """Yield (file_offset, nbytes) runs covering addresses first..first+count-1."""
        if count <= 0:
            return
        if first < 1:
            raise DasError("DAS addresses are 1-based")
        w, sz = WORDS[t], WSIZE[t]
        addr = first
        remaining = count
        for log0, phys0, n in self.extents[t]:
            lo = log0 * w + 1
            hi = (log0 + n) * w
            if addr > hi:
                continue
            if addr < lo:
                raise DasError("address resolution gap")
            take = min(remaining, hi - addr + 1)
            rel = addr - lo
            yield (phys0 - 1) * RECLEN + rel * sz, take * sz
            addr += take
            remaining -= take
            if remaining == 0:
                return
        raise DasError(f"type {t} addresses {first}..{first + count - 1} beyond file data")

    def read_raw(self, t: int, first: int, count: int) -> bytes:
        return b"".join(self.src.read(off, nb) for off, nb in self._byte_runs(t, first, count))

    def read_ints(self, first: int, count: int) -> array:
        arr = array("i")
        if arr.itemsize != 4:
            raise DasError("platform int is not 4 bytes")
        arr.frombytes(self.read_raw(INT, first, count))
        if (self.bo == ">") != (sys.byteorder == "big"):
            arr.byteswap()
        return arr

    def read_dps(self, first: int, count: int) -> array:
        arr = array("d")
        arr.frombytes(self.read_raw(DP, first, count))
        if (self.bo == ">") != (sys.byteorder == "big"):
            arr.byteswap()
        return arr

    def read_comments(self) -> str:
        if self.ncomr == 0:
            return ""
        raw = self.src.read((1 + self.nresvr) * RECLEN, self.ncomr * RECLEN)[: self.ncomc]
        return raw.replace(b"\0", b"\n").decode("ascii", "replace")


def dla_segments(das: DasFile):
    head = das.read_ints(1, 3)
    version, first, last = head[0], head[1], head[2]
    segs = []
    ptr = first
    prev = -1
    guard = 0
    while ptr > 0:
        guard += 1
        if guard > 100_000:
            raise DasError("DLA list loops")
        d = das.read_ints(ptr, 8)
        if d[0] != prev:
            raise DasError(f"DLA descriptor at {ptr}: backward pointer {d[0]} != {prev}")
        segs.append({
            "addr": ptr,
            "ibase": d[2], "isize": d[3],
            "dbase": d[4], "dsize": d[5],
            "cbase": d[6], "csize": d[7],
        })
        prev, ptr = ptr, d[1]
    if segs and segs[-1]["addr"] != last:
        raise DasError("DLA last-descriptor pointer mismatch")
    return version, segs


class Dsk02Segment:
    """Decoded header of one DSK type-2 segment (bulk arrays read on demand)."""

    def __init__(self, das: DasFile, seg: dict):
        self.das = das
        self.seg = seg
        if seg["dsize"] < DSK02_DP_HEADER or seg["isize"] < DSK02_INT_HEADER:
            raise DasError("segment too small for DSK type 2")
        dsc = das.read_dps(seg["dbase"] + 1, DSK02_DP_HEADER)
        self.descriptor = list(dsc[:DSK_DESCR_SIZE])
        self.surface_id = int(dsc[0])
        self.center_id = int(dsc[1])
        self.data_class = int(dsc[2])
        self.data_type = int(dsc[3])
        self.frame_code = int(dsc[4])
        self.coord_sys = int(dsc[5])
        self.vtxbds = list(dsc[24:30])
        self.voxori = list(dsc[30:33])
        self.voxsiz = dsc[33]
        if self.data_type != 2:
            raise DasError(f"DSK data type {self.data_type} is not 2")
        hdr = das.read_ints(seg["ibase"] + 1, DSK02_INT_HEADER)
        (self.nv, self.np, self.nvxtot, g1, g2, g3, self.cgrscl,
         self.voxnpt, self.voxnpl, self.vtxnpl) = hdr
        self.vgrext = (g1, g2, g3)
        if self.nv < 3 or self.np < 1:
            raise DasError("bad NV/NP")
        if seg["dsize"] < DSK02_DP_HEADER + 3 * self.nv:
            raise DasError("d.p. component shorter than 34 + 3*NV")
        if seg["isize"] < DSK02_INT_HEADER + 3 * self.np:
            raise DasError("integer component shorter than 10 + 3*NP")

    def vertices(self) -> array:
        """All 3*NV vertex doubles in native order (x0,y0,z0,x1,...)."""
        return self.das.read_dps(self.seg["dbase"] + DSK02_DP_HEADER + 1, 3 * self.nv)

    def plates(self) -> array:
        return self.das.read_ints(self.seg["ibase"] + DSK02_INT_HEADER + 1, 3 * self.np)


def open_single_dsk02(source):
    das = DasFile(source)
    if das.idword != "DAS/DSK":
        raise DasError(f"IDWORD {das.idword!r} is not DAS/DSK")
    version, segs = dla_segments(das)
    if len(segs) != 1:
        raise DasError(f"expected exactly one DLA segment, found {len(segs)}")
    return das, version, Dsk02Segment(das, segs[0])
