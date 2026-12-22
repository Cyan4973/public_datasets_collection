"""Minimal, schema-exact Cap'n Proto reader for openpilot cereal rlogs.

Pure standard library. Only what the WHEEL_SPEEDS extraction needs:

* the standard Cap'n Proto stream framing (one message after another, each
  with its own segment table), multi-segment messages and far pointers
  (single and double landing pads);
* struct pointers, list pointers (byte lists and composite lists);
* cereal ``Event`` (openpilot ``openpilot/cereal/log.capnp`` at commit
  91a66769c5749449798f226acbb2811414018025):

      struct Event {
        logMonoTime @0 :UInt64;          # data word 0
        valid @67 :Bool = true;
        union { initData @1; ...; can @5 :List(CanData); ...; sendcan @17 ...}
      }

  All 152 union members are pointer types, so every union member shares
  pointer slot 0. The union discriminant is allocated when the union's second
  member (ordinal @2) is laid out, i.e. the first free 16-bit slot after
  logMonoTime: data byte offset 8. Discriminant values follow ordinal order
  among the union members: initData @1 = 0, ... can @5 = 4, sendcan @17 = 16.

* ``struct CanData { address @0 :UInt32; dat @2 :Data; src @3 :UInt8;
  deprecated :group { busTime @1 :UInt16; } }`` -> address = data bytes 0-3,
  busTime = data bytes 4-5, src = data byte 6, dat = pointer slot 0.
"""

import struct

EVENT_DISCRIMINANT_BYTE = 8
EVENT_UNION_POINTER = 0
DISC_INIT_DATA = 0
DISC_CAN = 4
DISC_SENDCAN = 16

_U32 = struct.Struct("<I")
_U64 = struct.Struct("<Q")


class CapnpError(ValueError):
    pass


class Message:
    """One framed Cap'n Proto message: a list of (byte_offset, word_count)."""

    __slots__ = ("buf", "segs")

    def __init__(self, buf, segs):
        self.buf = buf
        self.segs = segs

    def word(self, seg, idx):
        off, nwords = self.segs[seg]
        if idx < 0 or idx >= nwords:
            raise CapnpError(f"word {idx} outside segment {seg} ({nwords} words)")
        return _U64.unpack_from(self.buf, off + 8 * idx)[0]

    def resolve(self, seg, idx):
        """Follow the pointer stored at (seg, idx).

        Returns None for a null pointer, else (seg, content_word, tag) where
        tag is the 64-bit pointer word describing the target (its offset bits
        are meaningless after resolution)."""
        p = self.word(seg, idx)
        if p == 0:
            return None
        kind = p & 3
        if kind == 2:
            double = (p >> 2) & 1
            pad_off = (p >> 3) & 0x1FFFFFFF
            pad_seg = p >> 32
            if pad_seg >= len(self.segs):
                raise CapnpError("far pointer to missing segment")
            if not double:
                q = self.word(pad_seg, pad_off)
                if q & 3 == 2:
                    raise CapnpError("single landing pad holds a far pointer")
                return self._near(pad_seg, pad_off, q)
            far = self.word(pad_seg, pad_off)
            tag = self.word(pad_seg, pad_off + 1)
            if far & 3 != 2 or (far >> 2) & 1:
                raise CapnpError("double landing pad first word is not a single far pointer")
            tseg = far >> 32
            toff = (far >> 3) & 0x1FFFFFFF
            if tseg >= len(self.segs):
                raise CapnpError("double-far pointer to missing segment")
            return (tseg, toff, tag)
        if kind == 3:
            raise CapnpError("capability pointer where data was expected")
        return self._near(seg, idx, p)

    @staticmethod
    def _near(seg, idx, p):
        off = (p >> 2) & 0x3FFFFFFF
        if off & 0x20000000:
            off -= 0x40000000
        return (seg, idx + 1 + off, p)

    def struct_at(self, seg, idx):
        r = self.resolve(seg, idx)
        if r is None:
            return None
        s, w, tag = r
        if tag & 3 != 0:
            raise CapnpError("expected struct pointer")
        dw = (tag >> 32) & 0xFFFF
        pw = tag >> 48
        self._check_range(s, w, dw + pw)
        return (s, w, dw, pw)

    def list_at(self, seg, idx):
        """Returns (seg, first_element_word, elsize_code, count, dw, pw)."""
        r = self.resolve(seg, idx)
        if r is None:
            return None
        s, w, tag = r
        if tag & 3 != 1:
            raise CapnpError("expected list pointer")
        elsize = (tag >> 32) & 7
        count = tag >> 35
        if elsize == 7:
            self._check_range(s, w, 1 + count)
            t = self.word(s, w)
            if t & 3 != 0:
                raise CapnpError("composite list tag is not a struct tag")
            n = (t >> 2) & 0x3FFFFFFF
            dw = (t >> 32) & 0xFFFF
            pw = t >> 48
            if n * (dw + pw) > count:
                raise CapnpError("composite list elements exceed declared words")
            return (s, w + 1, 7, n, dw, pw)
        bits = (0, 1, 8, 16, 32, 64, 64)[elsize]
        nwords = (count * bits + 63) // 64
        self._check_range(s, w, nwords)
        return (s, w, elsize, count, 0, 0)

    def bytes_at(self, seg, idx):
        lst = self.list_at(seg, idx)
        if lst is None:
            return b""
        s, w, elsize, count, _, _ = lst
        if elsize != 2:
            raise CapnpError(f"Data field has list element size code {elsize}, expected 2 (byte)")
        off = self.segs[s][0] + 8 * w
        return bytes(self.buf[off:off + count])

    def _check_range(self, seg, idx, nwords):
        if seg >= len(self.segs):
            raise CapnpError("missing segment")
        if idx < 0 or idx + nwords > self.segs[seg][1]:
            raise CapnpError("object outside its segment")


def iter_messages(buf):
    """Yield Message objects from a concatenated Cap'n Proto stream."""
    pos = 0
    n = len(buf)
    while pos < n:
        if n - pos < 8:
            raise CapnpError(f"truncated segment table at byte {pos}")
        nseg = _U32.unpack_from(buf, pos)[0] + 1
        if nseg > 1024:
            raise CapnpError(f"implausible segment count {nseg} at byte {pos}")
        hdr = 4 * (1 + nseg)
        hdr += (-hdr) % 8
        if pos + hdr > n:
            raise CapnpError("truncated segment table")
        sizes = struct.unpack_from(f"<{nseg}I", buf, pos + 4)
        off = pos + hdr
        segs = []
        for sz in sizes:
            segs.append((off, sz))
            off += 8 * sz
        if off > n:
            raise CapnpError(f"truncated message at byte {pos}: needs {off - n} more bytes")
        yield Message(buf, segs)
        pos = off


def event_root(msg):
    """Return (discriminant, root struct tuple) of a cereal Event message."""
    root = msg.struct_at(0, 0)
    if root is None:
        raise CapnpError("null root pointer")
    s, w, dw, pw = root
    if dw * 8 >= EVENT_DISCRIMINANT_BYTE + 2:
        off = msg.segs[s][0] + 8 * w + EVENT_DISCRIMINANT_BYTE
        disc = msg.buf[off] | (msg.buf[off + 1] << 8)
    else:
        disc = 0
    return disc, root


def iter_can_frames(msg, root, want_address=None):
    """Yield (address, src, dat_bytes) for each CanData of an Event.can list.

    When want_address is given, only frames with that address are decoded
    (the address is read for every element; dat only for matches)."""
    s, w, dw, pw = root
    if pw <= EVENT_UNION_POINTER:
        return
    lst = msg.list_at(s, w + dw + EVENT_UNION_POINTER)
    if lst is None:
        return
    ls, lw, elsize, count, edw, epw = lst
    if elsize != 7:
        raise CapnpError(f"Event.can is not a composite list (element size code {elsize})")
    if edw < 1 or epw < 1:
        raise CapnpError(f"CanData element too small: {edw} data words, {epw} pointers")
    stride = edw + epw
    base = msg.segs[ls][0] + 8 * lw
    buf = msg.buf
    for k in range(count):
        eoff = base + 8 * stride * k
        address = _U32.unpack_from(buf, eoff)[0]
        if want_address is not None and address != want_address:
            continue
        src = buf[eoff + 6]
        dat = msg.bytes_at(ls, lw + stride * k + edw)
        yield address, src, dat


# ---------------------------------------------------------------------------
# Synthetic builder used only by the self-test.


class _Builder:
    """Tiny writer producing valid Cap'n Proto messages for tests."""

    def __init__(self, nseg=1):
        self.segs = [[] for _ in range(nseg)]

    def alloc(self, seg, nwords):
        start = len(self.segs[seg])
        self.segs[seg].extend([0] * nwords)
        return start

    def set_word(self, seg, idx, val):
        self.segs[seg][idx] = val & 0xFFFFFFFFFFFFFFFF

    @staticmethod
    def struct_ptr(from_idx, to_idx, dw, pw):
        off = (to_idx - from_idx - 1) & 0x3FFFFFFF
        return (off << 2) | (dw << 32) | (pw << 48)

    @staticmethod
    def list_ptr(from_idx, to_idx, elsize, count):
        off = (to_idx - from_idx - 1) & 0x3FFFFFFF
        return 1 | (off << 2) | (elsize << 32) | (count << 35)

    @staticmethod
    def far_ptr(seg, idx, double=False):
        return 2 | (int(double) << 2) | (idx << 3) | (seg << 32)

    def serialize(self):
        out = bytearray(struct.pack("<I", len(self.segs) - 1))
        out += struct.pack(f"<{len(self.segs)}I", *[len(s) for s in self.segs])
        if len(out) % 8:
            out += b"\0" * (8 - len(out) % 8)
        for s in self.segs:
            out += struct.pack(f"<{len(s)}Q", *s)
        return bytes(out)


def build_synthetic_event(frames, disc=DISC_CAN, mode="near", extra_dw=0):
    """Build one Event message with an Event.can-style list.

    mode: 'near' (single segment), 'far' (list in segment 1 via single landing
    pad, one dat via double-far), used by the self-test only."""
    nseg = 1 if mode == "near" else 3
    b = _Builder(nseg)
    root_ptr = b.alloc(0, 1)
    ev_dw, ev_pw = 2, 1
    ev = b.alloc(0, ev_dw + ev_pw)
    b.set_word(0, root_ptr, b.struct_ptr(root_ptr, ev, ev_dw, ev_pw))
    b.set_word(0, ev, 123456789)  # logMonoTime
    b.set_word(0, ev + 1, disc)  # discriminant in bytes 8-9
    edw, epw = 1 + extra_dw, 1
    lseg = 0 if mode == "near" else 1
    tag_idx = b.alloc(lseg, 1 + len(frames) * (edw + epw))
    b.set_word(lseg, tag_idx, (len(frames) << 2) | (edw << 32) | (epw << 48))
    union_ptr = ev + ev_dw
    if mode == "near":
        b.set_word(0, union_ptr, b.list_ptr(union_ptr, tag_idx, 7, len(frames) * (edw + epw)))
    else:
        pad = b.alloc(1, 1)
        b.set_word(1, pad, b.list_ptr(pad, tag_idx, 7, len(frames) * (edw + epw)))
        b.set_word(0, union_ptr, b.far_ptr(1, pad))
    for k, (addr, src, dat) in enumerate(frames):
        e = tag_idx + 1 + k * (edw + epw)
        b.set_word(lseg, e, addr | (0xBEEF << 32) | (src << 48))
        nwords = (len(dat) + 7) // 8
        dptr_idx = e + edw
        if mode == "far" and k % 2 == 1:
            # double-far: content in segment 2, landing pad in segment 0
            cidx = b.alloc(2, nwords)
            words = dat + b"\0" * (8 * nwords - len(dat))
            for j in range(nwords):
                b.set_word(2, cidx + j, struct.unpack_from("<Q", words, 8 * j)[0])
            pad = b.alloc(0, 2)
            b.set_word(0, pad, b.far_ptr(2, cidx))
            b.set_word(0, pad + 1, 1 | (2 << 32) | (len(dat) << 35))
            b.set_word(lseg, dptr_idx, b.far_ptr(0, pad, double=True))
        else:
            cidx = b.alloc(lseg, nwords)
            words = dat + b"\0" * (8 * nwords - len(dat))
            for j in range(nwords):
                b.set_word(lseg, cidx + j, struct.unpack_from("<Q", words, 8 * j)[0])
            b.set_word(lseg, dptr_idx, b.list_ptr(dptr_idx, cidx, 2, len(dat)))
    return b.serialize()
