#!/usr/bin/env python3
"""Pure-stdlib reader for the PK-4 VM1 OpenDML AVI headers and indexes.

Used by download.sh (planning which byte ranges to fetch, validating every
fetched piece) and by build.sh (screening and writing frames). verify.sh has
its own independent parser.

Layout handled (as written by the PK-4 board computer):

  RIFF 'AVI ' { LIST 'hdrl' { avih, LIST 'strl' { strh 'vids' 'DIB ',
  strf BITMAPINFOHEADER + 256-entry palette, indx (AVI_INDEX_OF_INDEXES) },
  LIST 'odml' { dmlh } }, JUNK, LIST 'movi' { ix00, 00db, 00db, ... } }
  RIFF 'AVIX' { LIST 'movi' { ix00, 00db, ... } } ...

The 'indx' super-index lists every 'ix00' standard index chunk (absolute
file offset qwOffset, chunk size dwSize, frame count dwDuration). Each ix00
(AVI_INDEX_OF_CHUNKS, wLongsPerEntry 2) carries qwBaseOffset and per-frame
(dwOffset, dwSize) pairs; the frame payload starts at qwBaseOffset + dwOffset
and is preceded by the 8-byte chunk header '00db' + dwSize.

Subcommands (all output on stdout, failure = non-zero exit):
  header HDR W H            validate the header bytes, print a JSON summary
  plan HDR IXDIR W H N      print 'IX seg offset size' lines for ix00 chunks
                            still missing from IXDIR, else 'FRAME probe
                            frame_index chunk_offset chunk_len' lines
  checkchunk FILE W H       validate a fetched '00db' chunk (header + size)
  selftest                  build a synthetic OpenDML AVI and check the parser
"""
import json
import os
import struct
import sys

AVI_INDEX_OF_INDEXES = 0x00
AVI_INDEX_OF_CHUNKS = 0x01


class AviError(ValueError):
    pass


def _chunks(d, off, end):
    """Yield (fourcc, list_type_or_None, payload_off, size) for chunks in [off, end)."""
    while off + 8 <= end:
        cid = d[off:off + 4]
        (sz,) = struct.unpack_from("<I", d, off + 4)
        if cid in (b"RIFF", b"LIST"):
            if off + 12 > len(d):
                raise AviError("truncated list header at %d" % off)
            yield cid, d[off + 8:off + 12], off + 12, sz - 4
        else:
            yield cid, None, off + 8, sz
        off += 8 + sz + (sz & 1)


def parse_header(d, want_w=None, want_h=None):
    """Validate the AVI header bytes (file prefix) and return a summary dict."""
    if len(d) < 12 or d[0:4] != b"RIFF" or d[8:12] != b"AVI ":
        raise AviError("not a RIFF 'AVI ' file")
    hdrl = None
    for cid, typ, p, sz in _chunks(d, 12, len(d)):
        if cid == b"LIST" and typ == b"hdrl":
            hdrl = (p, p + sz)
            break
    if hdrl is None:
        raise AviError("no LIST hdrl")
    if hdrl[1] > len(d):
        raise AviError("hdrl extends beyond fetched header (%d > %d)" % (hdrl[1], len(d)))
    out = {}
    strl_seen = 0
    for cid, typ, p, sz in _chunks(d, hdrl[0], hdrl[1]):
        if cid == b"avih":
            (us, _mbps, _pad, _flags, tot, _init, nstreams, _buf, w, h) = struct.unpack_from("<10I", d, p)
            out.update(us_per_frame=us, avih_total_frames=tot, streams=nstreams, avih_width=w, avih_height=h)
        elif cid == b"LIST" and typ == b"strl":
            strl_seen += 1
            if strl_seen > 1:
                raise AviError("more than one stream")
            for c2, t2, p2, s2 in _chunks(d, p, p + sz):
                if c2 == b"strh":
                    out["strh_type"] = d[p2:p2 + 4].decode("latin-1")
                    out["strh_handler"] = d[p2 + 4:p2 + 8].decode("latin-1")
                    (out["strh_length"],) = struct.unpack_from("<I", d, p2 + 32)
                elif c2 == b"strf":
                    (bsz, bw, bh, planes, bitc, comp, simg, _xp, _yp, clru, _clri) = struct.unpack_from("<IiiHHIIiiII", d, p2)
                    out.update(bi_size=bsz, bi_width=bw, bi_height=bh, bi_planes=planes,
                               bi_bitcount=bitc, bi_compression=comp, bi_size_image=simg, bi_clr_used=clru)
                    npal = (s2 - bsz) // 4
                    pal = d[p2 + bsz:p2 + bsz + 4 * npal]
                    out["palette_entries"] = npal
                    out["palette_identity"] = npal == 256 and all(
                        pal[4 * i:4 * i + 4] == bytes((i, i, i, 0)) for i in range(256))
                elif c2 == b"indx":
                    (wl, sub, itype, n, ckid) = struct.unpack_from("<HBBI4s", d, p2)
                    if itype != AVI_INDEX_OF_INDEXES or wl != 4:
                        raise AviError("indx is not a super-index (type %d, longs %d)" % (itype, wl))
                    if ckid != b"00db":
                        raise AviError("indx chunk id %r" % ckid)
                    if 24 + 16 * n > s2:
                        raise AviError("indx entries overflow chunk")
                    sup = []
                    for i in range(n):
                        qo, ds, du = struct.unpack_from("<QII", d, p2 + 24 + 16 * i)
                        sup.append((qo, ds, du))
                    out["super"] = sup
        elif cid == b"LIST" and typ == b"odml":
            for c2, t2, p2, s2 in _chunks(d, p, p + sz):
                if c2 == b"dmlh":
                    (out["dmlh_total_frames"],) = struct.unpack_from("<I", d, p2)
    need = ("avih_width", "bi_bitcount", "super", "strh_type")
    for k in need:
        if k not in out:
            raise AviError("missing header field %s" % k)
    if out["strh_type"] != "vids":
        raise AviError("stream type %r" % out["strh_type"])
    if out["bi_bitcount"] != 8 or out["bi_compression"] != 0 or out["bi_planes"] != 1:
        raise AviError("not 8-bit BI_RGB (bitcount %d compression %d)" % (out["bi_bitcount"], out["bi_compression"]))
    if out["bi_clr_used"] not in (0, 256) or not out["palette_identity"]:
        raise AviError("palette is not the 256-entry identity grey ramp")
    if out["bi_width"] != out["avih_width"] or abs(out["bi_height"]) != out["avih_height"]:
        raise AviError("avih/strf geometry disagree")
    if want_w is not None and (out["bi_width"] != want_w or out["bi_height"] != want_h):
        raise AviError("geometry %dx%d, want %dx%d" % (out["bi_width"], out["bi_height"], want_w, want_h))
    if out["bi_width"] % 4:
        raise AviError("row stride would need padding")
    total = sum(du for _, _, du in out["super"])
    out["total_frames"] = total
    if not out["super"] or total <= 0:
        raise AviError("empty super-index")
    if "dmlh_total_frames" in out and out["dmlh_total_frames"] not in (0, total):
        raise AviError("dmlh total %d != super-index total %d" % (out["dmlh_total_frames"], total))
    return out


def parse_ix(d, want_frames=None):
    """Parse one ix00 standard index chunk (including its 8-byte header)."""
    if len(d) < 32 or d[0:4] != b"ix00":
        raise AviError("not an ix00 chunk")
    (sz,) = struct.unpack_from("<I", d, 4)
    (wl, sub, itype, n, ckid, base) = struct.unpack_from("<HBBI4sQ", d, 8)
    if itype != AVI_INDEX_OF_CHUNKS or wl != 2 or sub != 0 or ckid != b"00db":
        raise AviError("ix00 not a frame-chunk index (type %d longs %d id %r)" % (itype, wl, ckid))
    if 8 + sz > len(d) or 24 + 8 * n > sz:
        raise AviError("ix00 entries overflow chunk")
    if want_frames is not None and n != want_frames:
        raise AviError("ix00 has %d entries, super-index says %d" % (n, want_frames))
    ents = [struct.unpack_from("<II", d, 32 + 8 * i) for i in range(n)]
    return base, ents


def probe_targets(total, nprobes):
    """Evenly spaced frame positions: centre of each of nprobes equal bins."""
    return [((2 * p + 1) * total) // (2 * nprobes) for p in range(nprobes)]


def plan(hdr, ixdir, w, h, nprobes):
    """Return ('IX', [(seg, off, size)]) for missing index chunks, or ('FRAME', [...])."""
    info = parse_header(hdr, w, h)
    sup = info["super"]
    starts = []
    acc = 0
    for _, _, du in sup:
        starts.append(acc)
        acc += du
    frame_bytes = w * h
    targets = probe_targets(info["total_frames"], nprobes)

    def seg_of(fi):
        for s in range(len(sup) - 1, -1, -1):
            if fi >= starts[s]:
                return s
        return 0

    need = set()
    cache = {}

    def load(s):
        if s in cache:
            return cache[s]
        path = os.path.join(ixdir, "ix_%03d.bin" % s)
        if not os.path.exists(path):
            need.add(s)
            return None
        data = open(path, "rb").read()
        # fetched as qwOffset .. qwOffset + dwSize + 7 (dwSize may or may not
        # include the 8-byte chunk header depending on the writer)
        if len(data) != sup[s][1] + 8:
            raise AviError("ix segment %d fetched %d bytes, want %d" % (s, len(data), sup[s][1] + 8))
        cache[s] = parse_ix(data, sup[s][2])
        return cache[s]

    chosen = []
    used = set()
    for p, t in enumerate(targets):
        fi = t
        s = seg_of(fi)
        pick = None
        while fi < info["total_frames"]:
            s = seg_of(fi)
            ix = load(s)
            if ix is None:
                break
            base, ents = ix
            off, size = ents[fi - starts[s]]
            prev = ents[fi - starts[s] - 1][0] if fi - starts[s] > 0 else None
            absoff = base + off
            # valid: full-size keyframe chunk, not a dropped-frame repeat of the
            # previous entry, not already chosen for another probe
            if size == frame_bytes and off != prev and absoff not in used:
                pick = (p, fi, absoff - 8, frame_bytes + 8)
                break
            fi += 1
        if pick is None and not need:
            raise AviError("no valid frame at or after probe position %d" % t)
        if pick is not None:
            used.add(pick[2] + 8)
            chosen.append(pick)
    if need:
        return "IX", [(s, sup[s][0], sup[s][1]) for s in sorted(need)], info
    return "FRAME", chosen, info


def check_chunk(d, w, h):
    if len(d) != w * h + 8 or d[0:4] != b"00db" or struct.unpack_from("<I", d, 4)[0] != w * h:
        raise AviError("not a %d-byte 00db chunk" % (w * h))
    return d[8:]


# ---------------------------------------------------------------- self-test

def _synthetic_avi(w, h, segs):
    """Build an OpenDML AVI with len(segs) RIFF segments; segs[i] = list of frame bytes or None (dropped)."""
    def chunk(cid, payload):
        pad = b"\0" if len(payload) & 1 else b""
        return cid + struct.pack("<I", len(payload)) + payload + pad

    def lst(kind, typ, payload):
        return kind + struct.pack("<I", len(payload) + 4) + typ + payload

    nseg = len(segs)
    total = sum(len(s) for s in segs)
    pal = b"".join(bytes((i, i, i, 0)) for i in range(256))
    strf = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 8, 0, w * h, 0, 0, 256, 0) + pal
    strh = b"vidsDIB " + struct.pack("<IHHIIIIIIIII", 0, 0, 0, 0, 1000, 71428, 0, total, w * h, 0, 0, 0) + b"\0" * 8
    indx_payload_len = 24 + 16 * nseg

    def build(super_entries):
        indx = struct.pack("<HBBI4s", 4, 0, AVI_INDEX_OF_INDEXES, nseg, b"00db") + b"\0" * 12
        for qo, ds, du in super_entries:
            indx += struct.pack("<QII", qo, ds, du)
        avih = struct.pack("<10I", 14000, 0, 0, 0x10, len(segs[0]), 0, 1, 0, w, h) + b"\0" * 16
        hdrl = lst(b"LIST", b"hdrl", chunk(b"avih", avih) + lst(b"LIST", b"strl", chunk(b"strh", strh) + chunk(b"strf", strf) + chunk(b"indx", indx)) + lst(b"LIST", b"odml", chunk(b"dmlh", struct.pack("<I", total) + b"\0" * 244)))
        return hdrl

    hdrl_len = len(build([(0, 0, 0)] * nseg))
    out = bytearray()
    super_entries = []
    # first pass to compute offsets: RIFF AVI header = 12 + hdrl
    pos = 12 + hdrl_len
    seg_blobs = []
    for si, frames in enumerate(segs):
        n = len(frames)
        ix_len = 8 + 24 + 8 * n
        movi_start = pos + (12 if si == 0 else 24)  # AVIX segs: RIFF hdr(12) + LIST hdr(12)
        ix_off = movi_start
        base = ix_off + ix_len
        body = bytearray()
        ents = []
        last = None
        for fr in frames:
            if fr is None:  # dropped frame -> repeat previous entry
                ents.append(last)
                continue
            off = len(body) + 8
            body += chunk(b"00db", fr)
            last = (off, len(fr))
            ents.append(last)
        ix = struct.pack("<HBBI4sQI", 2, 0, AVI_INDEX_OF_CHUNKS, n, b"00db", base, 0)
        ix += b"".join(struct.pack("<II", *e) for e in ents)
        ixc = b"ix00" + struct.pack("<I", len(ix)) + ix
        movi = lst(b"LIST", b"movi", ixc + bytes(body))
        super_entries.append((ix_off, len(ix), n))
        seg_blobs.append(movi)
        pos = movi_start - 12 + len(movi)
    hdrl = build(super_entries)
    first = b"AVI " + hdrl + seg_blobs[0]
    out += b"RIFF" + struct.pack("<I", len(first)) + first
    for blob in seg_blobs[1:]:
        out += b"RIFF" + struct.pack("<I", len(blob) + 4) + b"AVIX" + blob
    return bytes(out), super_entries


def selftest():
    import random
    rnd = random.Random(7)
    w, h = 16, 6
    frames = [bytes(rnd.randrange(256) for _ in range(w * h)) for _ in range(23)]
    segs = [frames[0:9] + [None], frames[9:16], frames[16:23]]  # 10 + 7 + 7 entries
    avi, sup = _synthetic_avi(w, h, segs)
    info = parse_header(avi[:4096], w, h)
    assert info["total_frames"] == 24, info
    assert [s[2] for s in info["super"]] == [10, 7, 7]
    # walk the real file structure: RIFF AVI + 2 AVIX
    pos, kinds = 0, []
    while pos < len(avi):
        kinds.append(avi[pos + 8:pos + 12])
        pos += 8 + struct.unpack_from("<I", avi, pos + 4)[0]
    assert kinds == [b"AVI ", b"AVIX", b"AVIX"], kinds
    flat = []
    for s, (qo, ds, du) in enumerate(info["super"]):
        base, ents = parse_ix(avi[qo:qo + 8 + ds], du)
        for off, size in ents:
            flat.append(avi[base + off:base + off + size])
    expect = frames[0:9] + [frames[8]] + frames[9:]
    assert flat == expect
    # planner with on-disk ix segments and a dropped-frame entry at index 9
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        kind, items, _ = plan(avi[:4096], td, w, h, 8)
        assert kind == "IX" and [i[0] for i in items] == [0, 1, 2]
        for s, qo, ds in items:
            open(os.path.join(td, "ix_%03d.bin" % s), "wb").write((avi + b"\0" * 8)[qo:qo + ds + 8])
        kind, items, _ = plan(avi[:4096], td, w, h, 8)
        assert kind == "FRAME", kind
        # targets for 24 frames, 8 probes: 1,4,7,10,13,16,19,22 ; index 9 is a
        # dropped repeat but is not a target; check payloads
        got = [check_chunk(avi[o:o + n], w, h) for _, fi, o, n in items]
        assert [fi for _, fi, _, _ in items] == [1, 4, 7, 10, 13, 16, 19, 22], items
        assert got == [expect[fi] for _, fi, _, _ in items]
        kind, items, _ = plan(avi[:4096], td, w, h, 12)  # targets include 9 -> must skip to 10
        fis = [fi for _, fi, _, _ in items]
        assert 9 not in fis and len(set(fis)) == len(fis), fis
    # rejections
    bad = bytearray(avi[:4096])
    i = bad.find(b"strf") + 8 + 14
    bad[i] = 24
    try:
        parse_header(bytes(bad), w, h)
        raise AssertionError("bitcount 24 accepted")
    except AviError:
        pass
    try:
        parse_header(avi[:4096], w, h + 1)
        raise AssertionError("wrong geometry accepted")
    except AviError:
        pass
    bad = bytearray(avi[:4096])
    j = bad.find(b"strf") + 8 + 40 + 4 * 5
    bad[j] = 99
    try:
        parse_header(bytes(bad), w, h)
        raise AssertionError("non-identity palette accepted")
    except AviError:
        pass
    print("pk4avi selftest ok")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "header":
            info = parse_header(open(argv[2], "rb").read(), int(argv[3]), int(argv[4]))
            info.pop("super")
            print(json.dumps(info, sort_keys=True))
        elif cmd == "plan":
            kind, items, info = plan(open(argv[2], "rb").read(), argv[3], int(argv[4]), int(argv[5]), int(argv[6]))
            for it in items:
                print(kind, *it)
        elif cmd == "checkchunk":
            check_chunk(open(argv[2], "rb").read(), int(argv[3]), int(argv[4]))
        elif cmd == "selftest":
            selftest()
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except AviError as e:
        print("AVI_ERROR %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
