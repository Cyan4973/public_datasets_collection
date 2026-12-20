"""Independent re-derivation helpers for verify.sh (no code shared with
ambench18_lib.py or mat73.py).

* zip record: local header + raw inflate, CRC32 and size checked;
* MAT v5: inflate the single miCOMPRESSED element and walk the 'Layer' struct
  to the field whose name-table position is 'RadiantTemp';
* MAT v7.3 (HDF5): superblock v0 root symbol-table entry -> v1 object header
  messages -> symbol table (B-tree type 0, SNOD, local heap) to /Layer and
  /Layer/RadiantTemp -> dataspace, datatype, chunked layout v3, deflate-only
  filter pipeline -> chunk B-tree (type 1) leaves -> inflate and scatter each
  chunk into a (N, C, R) row-major buffer.
Frames are returned as bytes with the row index fastest.
"""
from __future__ import annotations

import array
import struct
import zlib

COLS = 360
ROWS_OK = (126, 127)
UNDEF = (1 << 64) - 1


def inflate_record(raw: bytes, name: str, csize: int, usize: int, crc: int) -> bytes:
    if raw[:4] != b"PK\x03\x04":
        raise ValueError("no local file header")
    nlen, xlen = struct.unpack("<HH", raw[26:30])
    if raw[30:30 + nlen].decode("cp437") != name or struct.unpack("<H", raw[8:10])[0] != 8:
        raise ValueError(f"{name}: local header mismatch")
    out = zlib.decompress(raw[30 + nlen + xlen:30 + nlen + xlen + csize], -15)
    if len(out) != usize or zlib.crc32(out) & 0xFFFFFFFF != crc:
        raise ValueError(f"{name}: CRC/size mismatch")
    return out


# ------------------------------------------------------------- MAT v5 ----

def _el(b, p):
    w0, w1 = struct.unpack_from("<II", b, p)
    if w0 & 0xFFFF0000:
        return w0 & 0xFFFF, w0 >> 16, p + 4, p + 8
    return w0, w1, p + 8, p + 8 + ((w1 + 7) // 8) * 8


def _v5_radiant_temp(mat: bytes) -> tuple[bytes, list[int]]:
    t, n = struct.unpack_from("<II", mat, 128)
    if t != 15 or 136 + n != len(mat):
        raise ValueError("expected exactly one miCOMPRESSED variable")
    b = zlib.decompress(mat[136:136 + n])
    t, n, p, _ = _el(b, 0)
    if t != 14:
        raise ValueError("not miMATRIX")
    _, _, q, p = _el(b, p)          # array flags
    if b[q] != 2:
        raise ValueError("Layer is not a struct")
    _, _, _, p = _el(b, p)          # dims
    _, nn, q, p = _el(b, p)         # name
    if b[q:q + nn] != b"Layer":
        raise ValueError("variable is not named Layer")
    _, _, q, p = _el(b, p)
    flen = struct.unpack_from("<i", b, q)[0]
    _, fnn, q, p = _el(b, p)
    names = [b[q + i:q + i + flen].rstrip(b"\x00").decode() for i in range(0, fnn, flen)]
    target = names.index("RadiantTemp")
    for i in range(len(names)):
        t, n, body, nxt = _el(b, p)
        if t != 14:
            raise ValueError("struct field is not miMATRIX")
        if i == target:
            _, _, q, r = _el(b, body)
            cls = b[q]
            _, dn, q, r = _el(b, r)
            dims = list(struct.unpack_from(f"<{dn // 4}i", b, q))
            _, _, _, r = _el(b, r)  # empty field name
            dt, dlen, q, _ = _el(b, r)
            if cls != 11 or dt != 4:
                raise ValueError(f"RadiantTemp class {cls} type {dt}, expected uint16/miUINT16")
            if len(dims) != 3 or dims[0] not in ROWS_OK or dims[1] != COLS or dlen != 2 * dims[0] * dims[1] * dims[2]:
                raise ValueError(f"RadiantTemp dims {dims} / bytes {dlen} unexpected")
            return b[q:q + dlen], dims
        p = nxt
    raise ValueError("RadiantTemp not found")


# ------------------------------------------------------------ MAT 7.3 ----

class _H5:
    def __init__(self, f: bytes):
        self.f = f
        if f[512:520] != b"\x89HDF\r\n\x1a\n" or f[520] != 0:
            raise ValueError("no HDF5 superblock v0 at 512")
        self.base = struct.unpack_from("<Q", f, 536)[0]
        if self.base != 512:
            raise ValueError("unexpected HDF5 base address")
        # root group symbol table entry starts at superblock offset 56
        self.root = struct.unpack_from("<Q", f, 512 + 56 + 8)[0]

    def at(self, addr, n):
        a = self.base + addr
        return self.f[a:a + n]

    def msgs(self, addr):
        ver, _, nm, _, size = struct.unpack_from("<BBHII", self.at(addr, 12))
        if ver != 1:
            raise ValueError("object header not v1")
        todo, out = [(addr + 16, size)], {}
        while todo:
            a, size = todo.pop()
            blk = self.at(a, size)
            p = 0
            while p + 8 <= size:
                mt, ms = struct.unpack_from("<HH", blk, p)
                body = blk[p + 8:p + 8 + ms]
                if mt == 0x10:
                    todo.append(struct.unpack_from("<QQ", body))
                elif mt:
                    out.setdefault(mt, []).append(body)
                p += 8 + ms
        return out

    def child(self, addr, name):
        st = self.msgs(addr).get(0x11)
        if not st:
            raise ValueError("not a group")
        tree, heap = struct.unpack_from("<QQ", st[0])
        hdr = self.at(heap, 32)
        if hdr[:4] != b"HEAP":
            raise ValueError("bad heap")
        hsize, _, hdata = struct.unpack_from("<QQQ", hdr, 8)
        names = self.at(hdata, hsize)
        stack = [tree]
        while stack:
            na = stack.pop()
            node = self.at(na, 24)
            if node[:4] != b"TREE" or node[4] != 0:
                raise ValueError("bad group tree")
            lvl, ent = node[5], struct.unpack_from("<H", node, 6)[0]
            body = self.at(na + 24, (2 * ent + 1) * 8)
            kids = [struct.unpack_from("<Q", body, (2 * i + 1) * 8)[0] for i in range(ent)]
            if lvl:
                stack.extend(kids)
                continue
            for k in kids:
                sn = self.at(k, 8)
                if sn[:4] != b"SNOD":
                    raise ValueError("bad SNOD")
                cnt = struct.unpack_from("<H", sn, 6)[0]
                ents = self.at(k + 8, 40 * cnt)
                for j in range(cnt):
                    lo, oh = struct.unpack_from("<QQ", ents, 40 * j)
                    if names[lo:names.index(b"\0", lo)].decode() == name:
                        return oh
        raise ValueError(f"member {name} not found")

    def radiant_temp(self) -> tuple[bytes, list[int]]:
        layer = self.child(self.root, "Layer")
        ms = self.msgs(self.child(layer, "RadiantTemp"))
        sp = ms[0x01][0]
        rank = sp[1]
        shape = struct.unpack_from(f"<{rank}Q", sp, 8 if sp[0] == 1 else 4)
        dt = ms[0x03][0]
        if dt[0] & 0x0F != 0 or struct.unpack_from("<I", dt, 4)[0] != 2 or dt[1] & 0x09:
            raise ValueError("RadiantTemp is not little-endian unsigned 16-bit")
        lay = ms[0x08][0]
        if lay[0] != 3 or lay[1] != 2 or lay[2] != 4:
            raise ValueError("RadiantTemp layout is not 3-D chunked v3")
        btree = struct.unpack_from("<Q", lay, 3)[0]
        cdim = struct.unpack_from("<4I", lay, 11)
        fp = ms[0x0B][0]
        fid = struct.unpack_from("<H", fp, 8 if fp[0] == 1 else 2)[0]
        if fp[1] != 1 or fid != 1:
            raise ValueError("RadiantTemp filter pipeline is not deflate-only")
        n, c, r = shape
        if rank != 3 or c != COLS or r not in ROWS_OK or cdim[3] != 2:
            raise ValueError(f"RadiantTemp shape {shape} chunk {cdim}")
        ca, cb, cc = cdim[:3]
        out = bytearray(2 * n * c * r)
        covered = 0
        stack = [btree]
        keysz = 8 + 8 * 4
        while stack:
            a = stack.pop()
            node = self.at(a, 24)
            if node[:4] != b"TREE" or node[4] != 1:
                raise ValueError("bad chunk tree")
            lvl, ent = node[5], struct.unpack_from("<H", node, 6)[0]
            body = self.at(a + 24, ent * (keysz + 8) + keysz)
            for i in range(ent):
                o = i * (keysz + 8)
                csz, mask, k0, c0, r0, _e = struct.unpack_from("<IIQQQQ", body, o)
                ptr = struct.unpack_from("<Q", body, o + keysz)[0]
                if lvl:
                    stack.append(ptr)
                    continue
                if mask:
                    raise ValueError("chunk filter mask set")
                data = zlib.decompress(self.at(ptr, csz))
                if len(data) != 2 * ca * cb * cc:
                    raise ValueError("chunk size mismatch")
                for ii in range(ca):
                    if k0 + ii >= n:
                        break
                    for jj in range(cb):
                        if c0 + jj >= c:
                            break
                        m = min(cc, r - r0)
                        s = 2 * ((ii * cb + jj) * cc)
                        d = 2 * (((k0 + ii) * c + c0 + jj) * r + r0)
                        out[d:d + 2 * m] = data[s:s + 2 * m]
                        covered += m
        if covered != n * c * r:
            raise ValueError(f"chunks cover {covered} of {n * c * r} values")
        return bytes(out), [r, c, n]


# ------------------------------------------------------------- public ----

def find_radiant_temp(mat: bytes) -> tuple[bytes, list[int], str]:
    """Return (frames bytes, MATLAB dims [R, C, N], format tag)."""
    if mat[126:128] != b"IM":
        raise ValueError("not a little-endian MAT file")
    if mat[:19] == b"MATLAB 5.0 MAT-file":
        b, dims = _v5_radiant_temp(mat)
        return b, dims, "mat_v5"
    if mat[:19] == b"MATLAB 7.3 MAT-file":
        b, dims = _H5(mat).radiant_temp()
        return b, dims, "mat_v7.3_hdf5"
    raise ValueError("unknown MAT header")


def active_frames(rt: bytes, rows: int, n: int) -> list[int]:
    fv = rows * COLS
    need = -(-fv // 100)
    out = []
    for k in range(n):
        a = array.array("H")
        a.frombytes(rt[k * 2 * fv:(k + 1) * 2 * fv])
        if fv - a.count(0) >= need:
            out.append(k)
    return out


def select(active: list[int], k: int) -> list[int]:
    n = len(active)
    if n <= k:
        return active[:]
    return [active[int((j + 0.5) * n / k)] for j in range(k)]
