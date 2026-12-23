"""Extract the three Ultima flow error-model streams (QS, t0:Z, tp:B:c) from one
CRAM 3.0 data container, primary records only (flag & 0x900 == 0), in stored
record order.

Two independent derivations:
  extract_walk(buf)   full CRAM record walk (cram30.SliceDecoder); used by build.sh
  extract_blocks(buf) record-free derivation straight from the BF, QS, tp and t0
                      external blocks (own splitting logic, no feature walk);
                      used by verify.sh to cross-check every emitted byte.
Both apply the same missing-value policy: a primary record whose QUAL is all
0xFF ('*' quality) is dropped and counted; any other inconsistency is fatal.
"""

import struct

import cram30 as c

TAG_TP = (ord("t") << 16) | (ord("p") << 8) | ord("B")
TAG_T0 = (ord("t") << 16) | (ord("0") << 8) | ord("Z")
PHRED_OFFSET = 33
T0_MAX = 60
QS_MAX = 93


def _check_tp(raw, rl, where):
    if len(raw) < 5 or raw[0] != ord("c"):
        raise c.CramError(f"{where}: tp is not a B:c array (subtype {raw[:1]!r})")
    (n,) = struct.unpack_from("<i", raw, 1)
    if len(raw) != 5 + n:
        raise c.CramError(f"{where}: tp framing length {len(raw)} != 5 + count {n}")
    if n != rl:
        raise c.CramError(f"{where}: tp count {n} != read length {rl}")
    return raw[5:]


def _check_t0(raw, rl, where):
    # BYTE_ARRAY_STOP already removed the stop byte; the value is the BAM Z
    # string including its NUL terminator.
    if len(raw) != rl + 1 or raw[-1] != 0:
        raise c.CramError(f"{where}: t0 length {len(raw)} != read length {rl} + NUL")
    body = raw[:-1]
    lo, hi = min(body), max(body)
    if lo < PHRED_OFFSET or hi > PHRED_OFFSET + T0_MAX:
        raise c.CramError(f"{where}: t0 characters outside phred+33 0..{T0_MAX}: {lo}..{hi}")
    return bytes(b - PHRED_OFFSET for b in body)


def _new_stats():
    return {"records": 0, "primary": 0, "secondary": 0, "supplementary": 0,
            "unmapped_primary": 0, "dropped_missing_qual": 0, "kept_reads": 0}


def extract_walk(buf):
    ch, comp, slices, block_info = c.decode_container(buf, {TAG_TP, TAG_T0})
    qs, t0, tp = bytearray(), bytearray(), bytearray()
    st = _new_stats()
    for sh, recs in slices:
        for i, r in enumerate(recs):
            st["records"] += 1
            f = r["flag"]
            if f & 0x100:
                st["secondary"] += 1
            if f & 0x800:
                st["supplementary"] += 1
            if f & 0x900:
                continue
            st["primary"] += 1
            if f & 0x4:
                st["unmapped_primary"] += 1
            where = f"record {i}"
            q = r["qual"]
            if q is None:
                raise c.CramError(f"{where}: primary record without stored QS array (CF={r['cram_flags']})")
            if TAG_TP not in r["tags"] or TAG_T0 not in r["tags"]:
                raise c.CramError(f"{where}: primary record lacks tp:B or t0:Z")
            rl = r["read_length"]
            if len(q) != rl:
                raise c.CramError(f"{where}: QS length {len(q)} != read length {rl}")
            tpv = _check_tp(r["tags"][TAG_TP], rl, where)
            t0v = _check_t0(r["tags"][TAG_T0], rl, where)
            if q.count(0xFF) == rl:
                st["dropped_missing_qual"] += 1
                continue
            if max(q) > QS_MAX:
                raise c.CramError(f"{where}: QS value {max(q)} > {QS_MAX}")
            qs += q
            t0 += t0v
            tp += tpv
            st["kept_reads"] += 1
    if not (len(qs) == len(t0) == len(tp)):
        raise c.CramError("QS/t0/tp value counts differ")
    return ch, block_info, bytes(qs), bytes(t0), bytes(tp), st


def _ext_cid(enc, what):
    if enc is None or enc[0] != c.E_EXTERNAL:
        raise c.CramError(f"{what} is not EXTERNAL-encoded ({enc}); block-level cross-check impossible")
    return enc[1]


def extract_blocks(buf):
    """Record-free derivation. Requires: BF and QS EXTERNAL, CF a constant
    HUFFMAN with the 'QS stored' bit set, tp:B BYTE_ARRAY_LEN(EXTERNAL x,
    EXTERNAL x), t0:Z BYTE_ARRAY_STOP, every TD line carrying both tags and no
    read feature drawing from the QS stream (checked by exact length)."""
    ch = c.parse_container_header(buf, 0)
    p = ch["header_size"]
    blocks = []
    for _ in range(ch["n_blocks"]):
        b = c.parse_block(buf, p)
        blocks.append(b)
        p = b["end"]
    if p != len(buf):
        raise c.CramError("container length mismatch")
    comp = c.parse_compression_header(c.block_payload(blocks[0]))
    ds, tags, td = comp["data_series"], comp["tags"], comp["preservation"]["TD"]
    if len(ch["landmarks"]) != 1:
        raise c.CramError(f"{len(ch['landmarks'])} slices; block-level cross-check expects one")
    for line in td:
        if TAG_TP not in line or TAG_T0 not in line:
            raise c.CramError("a TD line lacks tp:B or t0:Z")
    cf = ds.get("CF")
    if not (cf and cf[0] == c.E_HUFFMAN and len(cf[1]) == 1 and cf[2][0] == 0 and cf[1][0] & 1):
        raise c.CramError(f"CF encoding {cf} is not a constant with QS-stored bit")
    bf_cid = _ext_cid(ds.get("BF"), "BF")
    qs_cid = _ext_cid(ds.get("QS"), "QS")
    tp_enc = tags.get(TAG_TP)
    if not (tp_enc and tp_enc[0] == c.E_BYTE_ARRAY_LEN and tp_enc[1][0] == c.E_EXTERNAL
            and tp_enc[2][0] == c.E_EXTERNAL and tp_enc[1][1] == tp_enc[2][1]):
        raise c.CramError(f"tp:B encoding {tp_enc} unexpected")
    tp_cid = tp_enc[1][1]
    t0_enc = tags.get(TAG_T0)
    if not (t0_enc and t0_enc[0] == c.E_BYTE_ARRAY_STOP):
        raise c.CramError(f"t0:Z encoding {t0_enc} unexpected")
    t0_stop, t0_cid = t0_enc[1], t0_enc[2]
    payload = {}
    for b in blocks:
        if b["content_type"] == 4 and b["content_id"] in (bf_cid, qs_cid, tp_cid, t0_cid):
            payload[b["content_id"]] = c.block_payload(b)
    for cid in (bf_cid, qs_cid, tp_cid, t0_cid):
        if cid not in payload:
            raise c.CramError(f"external block {cid} missing")
    n = ch["n_records"]
    bf_buf = payload[bf_cid]
    flags = []
    q = 0
    for _ in range(n):
        v, q = c.itf8(bf_buf, q)
        flags.append(v)
    if q != len(bf_buf):
        raise c.CramError("BF stream not exhausted by n_records values")
    # tp block: per record ITF8 length + value bytes.
    tp_buf = payload[tp_cid]
    tps = []
    q = 0
    for _ in range(n):
        ln, q = c.itf8(tp_buf, q)
        tps.append(tp_buf[q:q + ln])
        q += ln
    if q != len(tp_buf):
        raise c.CramError("tp stream not exhausted by n_records arrays")
    # t0 block: values separated by the stop byte.
    t0_parts = payload[t0_cid].split(bytes([t0_stop]))
    if len(t0_parts) != n + 1 or t0_parts[-1] != b"":
        raise c.CramError(f"t0 stream has {len(t0_parts) - 1} stop-terminated values, expected {n}")
    lengths = []
    for i, raw in enumerate(tps):
        if len(raw) < 5 or raw[0] != ord("c"):
            raise c.CramError(f"record {i}: tp is not B:c")
        lengths.append(struct.unpack_from("<i", raw, 1)[0])
    qs_buf = payload[qs_cid]
    if sum(lengths) != len(qs_buf):
        raise c.CramError(f"QS block {len(qs_buf)} bytes != sum of read lengths {sum(lengths)}")
    qs, t0, tp = bytearray(), bytearray(), bytearray()
    st = _new_stats()
    pos = 0
    for i in range(n):
        rl = lengths[i]
        qual = qs_buf[pos:pos + rl]
        pos += rl
        f = flags[i]
        st["records"] += 1
        if f & 0x100:
            st["secondary"] += 1
        if f & 0x800:
            st["supplementary"] += 1
        if f & 0x900:
            continue
        st["primary"] += 1
        if f & 0x4:
            st["unmapped_primary"] += 1
        where = f"record {i}"
        tpv = _check_tp(tps[i], rl, where)
        t0v = _check_t0(t0_parts[i], rl, where)
        if qual.count(0xFF) == rl:
            st["dropped_missing_qual"] += 1
            continue
        if max(qual) > QS_MAX:
            raise c.CramError(f"{where}: QS value {max(qual)} > {QS_MAX}")
        qs += qual
        t0 += t0v
        tp += tpv
        st["kept_reads"] += 1
    return ch, bytes(qs), bytes(t0), bytes(tp), st
