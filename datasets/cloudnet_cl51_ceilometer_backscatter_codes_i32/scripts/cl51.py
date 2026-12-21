#!/usr/bin/env python3
"""Vaisala CL51 raw data-message decoder for cloudnet_cl51_ceilometer_backscatter_codes_i32.

Pure standard library.  Subcommands:
  selftest                       synthetic file + negative cases, both decoders
  check-meta  --sources --meta   per-uuid API record must match the pin
  check-file  --sources --filename --file   size + md5 + full decode
  build       --sources --downloads --data-root --manifest
  verify      --sources --downloads --data-root --manifest

Message layout (CL51 data message no. 2, subclass 6 = 10 m x 1540 gates), as
written by the Vaisala logging software into the daily raw files:

  -YYYY-MM-DD HH:MM:SS<CR><LF>            timestamp line written by the logger
  <SOH>CLiSSS26<STX><CR><LF>              i = unit id, SSS = software level
  status line<CR><LF>                     2nd char: 0 ok / W warning / A alarm
  sky-condition line<CR><LF>
  SCALE RES LEN ENERGY TEMP WIN TILT BKGND PULSE SUM<CR><LF>
  1540 x 5 hex digits (7,700 chars)<CR><LF>
  <ETX>cccc<EOT>                          CRC-16/CCITT of SOH+1 .. ETX,
                                          init 0xFFFF, final xor 0xFFFF

Each 5-hex-digit group is a 20-bit two's-complement backscatter code (units of
1e-8 1/(sr m) at SCALE=100); it is sign-extended and stored as int32.

Profile policy (identical in both decoders; anything else is dropped and
counted, never repaired):
  * the message must be complete: timestamp line directly before SOH, header
    CL<id><3 digits>26, exactly 4 body lines, ETX + 4 hex CRC + EOT
  * CRC must match
  * parameter line must be exactly 10 single-space-separated fields starting
    with 00100 10 1540 (SCALE 100 %, 10 m resolution, 1540 gates)
  * backscatter line must be exactly 7,700 hex digits
  * status alarm flag ('A' as 2nd status character) -> dropped
  * timestamp date must equal the file's measurement date and the timestamp
    must be strictly later than the previous kept profile
  * constant profiles (all 1540 codes equal) -> dropped
"""
import argparse
import array
import binascii
import collections
import hashlib
import json
import os
import re
import struct
import sys
import tempfile

DATASET_ID = "cloudnet_cl51_ceilometer_backscatter_codes_i32"
SERIES_ID = "cl51_backscatter_codes_i32"
GATES = 1540
HEXLEN = GATES * 5
# SHA-256 of sources.tsv (produced by discover.sh); set at authoring time.
SOURCES_SHA256 = "2a92127968aaaf41e875b072f66c80de0725bc5bf7199ef36801a7ac671b71be"
SITES = {
    "ny-alesund": ("38c84797-7e76-4f16-96cf-6bc31142ac71", "F0520002"),
    "neumayer": ("f9703e0d-f4d1-43ee-9288-1b5d8a9bf98b", "F3460002"),
    "chilbolton": ("1ca2b7d6-323f-486b-9853-e16460ec59d3", "K0150001"),
}
EXPECTED_SAMPLES = 21
MAX_DROP_FRACTION = 0.10
MIN_PROFILES = 1000
MIN_DISTINCT = 500
MAX_MODAL_SHARE = 0.80
HEXDIGITS = b"0123456789abcdefABCDEF"


def die(msg):
    raise SystemExit("FATAL: " + msg)


# ---------------------------------------------------------------- sources
def load_sources(path, check_sha=True):
    raw = open(path, "rb").read()
    if check_sha and hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        die(f"sources.tsv sha256 mismatch: {hashlib.sha256(raw).hexdigest()}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != ["site", "nominal", "date", "uuid", "filename", "size", "md5"]:
        die("unexpected sources.tsv header")
    rows = []
    for ln in lines[1:]:
        site, nominal, date, uuid, filename, size, md5 = ln.split("\t")
        if site not in SITES:
            die("unknown site " + site)
        rows.append(dict(site=site, nominal=nominal, date=date, uuid=uuid,
                         filename=filename, size=int(size), md5=md5))
    if len(rows) != EXPECTED_SAMPLES:
        die(f"sources.tsv lists {len(rows)} files, expected {EXPECTED_SAMPLES}")
    if len({r["filename"] for r in rows}) != len(rows):
        die("duplicate filename in sources.tsv")
    return rows


def sample_name(row):
    return f"{row['site']}_{row['date']}"


# ---------------------------------------------------------- build decoder
def _crc(buf):
    return binascii.crc_hqx(buf, 0xFFFF) ^ 0xFFFF


def decode_build(data, date_iso):
    """Byte-scanning decoder.  Returns (array('i'), stats dict)."""
    reasons = collections.Counter()
    out = array.array("i")
    n_msg = data.count(b"\x01")
    prev_ts = None
    first_ts = None
    kept = 0
    datebytes = date_iso.encode("ascii")
    pos = 0
    while True:
        s = data.find(b"\x01", pos)
        if s < 0:
            break
        nxt = data.find(b"\x01", s + 1)
        end = data.find(b"\x04", s)
        if end < 0 or (nxt >= 0 and end > nxt):
            reasons["bad_layout"] += 1
            pos = s + 1
            continue
        pos = end + 1
        msg = data[s:end + 1]
        tsl = data[s - 22:s] if s >= 22 else b""
        if not (len(tsl) == 22 and tsl[:1] == b"-" and tsl[-2:] == b"\r\n"
                and re.fullmatch(rb"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", tsl[1:20])
                and (s == 22 or data[s - 23:s - 22] == b"\n")):
            reasons["bad_layout"] += 1
            continue
        hdr = msg[1:9]
        if not (len(msg) > 18 and msg[9:12] == b"\x02\r\n"
                and hdr[:2] == b"CL" and hdr[2:3].isalnum() and hdr[3:6].isdigit()
                and hdr[6:8] == b"26"):
            reasons["bad_layout"] += 1
            continue
        etx = len(msg) - 6
        if msg[etx:etx + 1] != b"\x03":
            reasons["bad_layout"] += 1
            continue
        crc_txt = msg[etx + 1:etx + 5]
        if len(crc_txt.translate(None, HEXDIGITS)) != 0:
            reasons["bad_layout"] += 1
            continue
        body = msg[12:etx]
        parts = body.split(b"\r\n")
        if len(parts) != 5 or parts[4] != b"" or any(b"\r" in p or b"\n" in p for p in parts):
            reasons["bad_layout"] += 1
            continue
        status, _sky, param, hexline = parts[:4]
        if _crc(msg[1:etx + 1]) != int(crc_txt, 16):
            reasons["crc_mismatch"] += 1
            continue
        f = param.split(b" ")
        if not (len(f) == 10 and all(f) and f[0] == b"00100" and f[1] == b"10" and f[2] == b"1540"):
            reasons["wrong_parameters"] += 1
            continue
        if len(hexline) != HEXLEN or len(hexline.translate(None, HEXDIGITS)) != 0:
            reasons["bad_hex"] += 1
            continue
        if status[1:2] == b"A":
            reasons["alarm"] += 1
            continue
        ts = tsl[1:20]
        if ts[:10] != datebytes:
            reasons["wrong_date"] += 1
            continue
        if prev_ts is not None and ts <= prev_ts:
            reasons["non_increasing_time"] += 1
            continue
        vals = [int(hexline[i:i + 5], 16) for i in range(0, HEXLEN, 5)]
        vals = [v - 0x100000 if v >= 0x80000 else v for v in vals]
        if min(vals) == max(vals):
            reasons["constant_profile"] += 1
            continue
        prev_ts = ts
        if first_ts is None:
            first_ts = ts
        out.extend(vals)
        kept += 1
    dropped = n_msg - kept
    if sum(reasons.values()) != dropped:
        die(f"internal: reason counts {sum(reasons.values())} != dropped {dropped}")
    return out, dict(messages=n_msg, profiles=kept, dropped=dropped,
                     drop_reasons=dict(sorted(reasons.items())),
                     first_time=first_ts.decode() if first_ts else None, last_time=prev_ts.decode() if prev_ts else None)


# --------------------------------------------------------- verify decoder
MSG_RE = re.compile(
    rb"(?:^|\n)-(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\r\n"
    rb"\x01(CL[0-9A-Za-z][0-9]{3}26)\x02\r\n"
    rb"([^\r\n\x01\x04]*)\r\n([^\r\n\x01\x04]*)\r\n([^\r\n\x01\x04]*)\r\n([^\r\n\x01\x04]*)\r\n"
    rb"\x03([0-9A-Fa-f]{4})\x04")
PARAM_RE = re.compile(rb"00100 10 1540( [^ ]+){7}")
HEX_RE = re.compile(rb"[0-9A-Fa-f]{5}")


def _crc_table():
    t = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
        t.append(c)
    return t


def decode_verify(data, date_iso):
    """Regex decoder (independent of decode_build).  Returns (bytes, stats)."""
    n_msg = data.count(b"\x01")
    chunks = []
    kept = 0
    prev = None
    for m in MSG_RE.finditer(data):
        d, t, _hdr, status, _sky, param, hexline, crc_txt = m.groups()
        # CRC over SOH+1 .. ETX inclusive: recover the span from the match.
        soh = data.index(b"\x01", m.start())
        etx = m.end() - 6
        if binascii.crc_hqx(data[soh + 1:etx + 1], 0xFFFF) != int(crc_txt, 16) ^ 0xFFFF:
            continue
        if not PARAM_RE.fullmatch(param):
            continue
        groups = HEX_RE.findall(hexline)
        if len(groups) != GATES or len(hexline) != HEXLEN:
            continue
        if re.match(rb".A", status):
            continue
        if d.decode() != date_iso:
            continue
        stamp = d + b" " + t
        if prev is not None and not stamp > prev:
            continue
        vals = [((int.from_bytes(bytes.fromhex("0" + g.decode()), "big") ^ 0x80000) - 0x80000)
                for g in groups]
        if len(set(vals)) == 1:
            continue
        prev = stamp
        chunks.append(struct.pack("<%di" % GATES, *vals))
        kept += 1
    return b"".join(chunks), dict(messages=n_msg, profiles=kept, dropped=n_msg - kept,
                                  last_time=prev.decode() if prev else None)


# ------------------------------------------------------------- statistics
def stats_of(arr):
    c = collections.Counter(arr)
    mode, mode_n = c.most_common(1)[0]
    n = len(arr)
    return dict(
        value_count=n,
        min=min(c), max=max(c),
        distinct_values=len(c),
        modal_value=mode, modal_share=round(mode_n / n, 6),
        negative_fraction=round(sum(v for k, v in c.items() if k < 0) / n, 6),
        beyond_int16_count=sum(v for k, v in c.items() if k > 32767 or k < -32768),
        beyond_int16_fraction=round(sum(v for k, v in c.items() if k > 32767 or k < -32768) / n, 8),
    )


def check_sample(name, arr, st, n_profiles, messages):
    if n_profiles < MIN_PROFILES:
        die(f"{name}: only {n_profiles} valid profiles")
    if messages and (messages - n_profiles) / messages > MAX_DROP_FRACTION:
        die(f"{name}: dropped {(messages - n_profiles)}/{messages} messages (> {MAX_DROP_FRACTION:.0%})")
    if st["min"] == st["max"]:
        die(f"{name}: constant sample")
    if st["distinct_values"] < MIN_DISTINCT:
        die(f"{name}: only {st['distinct_values']} distinct values")
    if st["modal_share"] >= MAX_MODAL_SHARE:
        die(f"{name}: modal share {st['modal_share']}")
    if arr[:GATES] == arr[-GATES:]:
        die(f"{name}: first and last profile identical")


# ---------------------------------------------------------------- selftest
def _synth_msg(ts, vals, *, hdr=b"CL010326", status=b"0W ///// ///// ///// 000004800080",
               param=b"00100 10 1540 100 +25 100 05 0004 L0032HN15 004", badcrc=False,
               hexline=None):
    if hexline is None:
        hexline = b"".join(b"%05x" % (v & 0xFFFFF) for v in vals)
    sky = b"  0 ////  0 ////  0 ////  0 ////  0 ////"
    inner = hdr + b"\x02\r\n" + status + b"\r\n" + sky + b"\r\n" + param + b"\r\n" + hexline + b"\r\n\x03"
    crc = _crc(inner)
    if badcrc:
        crc ^= 1
    return b"\r\n-" + ts + b"\r\n\x01" + inner + b"%04x" % crc + b"\x04\r\n"


def selftest():
    # 1. sign extension of 20-bit two's complement.
    cases = {"fffff": -1, "ffff3": -13, "80000": -524288, "7ffff": 524287, "00000": 0, "0004c": 76}
    for g, want in cases.items():
        v = int(g, 16)
        v = v - 0x100000 if v >= 0x80000 else v
        w = (int.from_bytes(bytes.fromhex("0" + g), "big") ^ 0x80000) - 0x80000
        if v != want or w != want or struct.unpack("<i", struct.pack("<i", v))[0] != want:
            die(f"selftest sign extension {g}: {v} {w} != {want}")
    if struct.pack("<i", -13) != b"\xf3\xff\xff\xff":
        die("selftest pack")
    # 2. table CRC equals binascii.crc_hqx (CRC-16/CCITT, poly 0x1021).
    tab = _crc_table()
    probe = bytes(range(256)) * 7 + b"CL010326"
    c = 0xFFFF
    for b in probe:
        c = ((c << 8) & 0xFFFF) ^ tab[((c >> 8) ^ b) & 0xFF]
    if c != binascii.crc_hqx(probe, 0xFFFF):
        die("selftest crc table")
    import random
    date = "2024-06-01"

    def prof(seed):
        r = random.Random(seed)
        v = [r.randint(-3000, 3000) for _ in range(GATES)]
        v[0], v[1], v[2], v[3] = -1, -13, -524288, 524287
        v[100] = 0x4c
        return v

    good = [prof(i) for i in range(8)]
    parts = [b"-Ceilometer Logfile \r\n-File created: 01/06/2024 00:00:00"]
    parts.append(_synth_msg(b"2024-06-01 00:00:02", good[0]))
    parts.append(_synth_msg(b"2024-06-01 00:00:32", good[1], hdr=b"CL221026"))
    parts.append(_synth_msg(b"2024-06-01 00:01:02", prof(100), badcrc=True))          # crc
    parts.append(_synth_msg(b"2024-06-01 00:01:32", prof(101),
                            param=b"00050 10 1540 100 +25 100 05 0004 L0032HN15 004"))  # scale
    parts.append(_synth_msg(b"2024-06-01 00:02:02", prof(102)[:770],
                            param=b"00100 20 0770 100 +25 100 05 0004 L0032HN15 004"))  # 770 gates
    parts.append(_synth_msg(b"2024-06-01 00:02:32", good[2]))
    parts.append(_synth_msg(b"2024-06-01 00:03:02", prof(103),
                            status=b"0A ///// ///// ///// 000004800080"))              # alarm
    parts.append(_synth_msg(b"2024-05-31 23:59:59", prof(104)))                        # wrong date
    parts.append(_synth_msg(b"2024-06-01 00:02:32", prof(105)))                        # repeated time
    parts.append(_synth_msg(b"2024-06-01 00:03:32", [7] * GATES))                      # constant
    parts.append(_synth_msg(b"2024-06-01 00:04:02", prof(106), hdr=b"CL010316"))       # msg 1 header
    bad_hex = b"".join(b"%05x" % (v & 0xFFFFF) for v in prof(107))
    bad_hex = bad_hex[:50] + b"g" + bad_hex[51:]
    parts.append(_synth_msg(b"2024-06-01 00:04:32", None, hexline=bad_hex))           # non-hex
    parts.append(_synth_msg(b"2024-06-01 00:05:02", prof(108), hexline=bad_hex[:7695])) # short line
    trunc = _synth_msg(b"2024-06-01 00:05:32", prof(109))
    parts.append(trunc[: len(trunc) // 2])                                             # truncated
    parts.append(_synth_msg(b"2024-06-01 00:06:02", good[3], hdr=b"CLk10326"))
    parts.append(_synth_msg(b"2024-06-01 00:06:32", good[4]).upper())                 # corrupted case
    data = b"".join(parts)
    # The upper-cased message: hex digits upper-case, CRC computed on the
    # lower-case text -> must be dropped as crc_mismatch (it is a corrupted
    # message for both decoders).
    a, st = decode_build(data, date)
    b, st2 = decode_verify(data, date)
    want = []
    for v in (good[0], good[1], good[2], good[3]):
        want.extend(v)
    if list(a) != want:
        die(f"selftest build decode mismatch: profiles={st['profiles']} reasons={st['drop_reasons']}")
    if b != struct.pack("<%di" % len(want), *want):
        die(f"selftest verify decode mismatch: profiles={st2['profiles']}")
    if st["messages"] != st2["messages"] or st["dropped"] != st2["dropped"]:
        die(f"selftest stats mismatch {st} {st2}")
    exp = {"crc_mismatch": 2, "wrong_parameters": 2, "alarm": 1, "wrong_date": 1,
           "non_increasing_time": 1, "constant_profile": 1, "bad_layout": 2, "bad_hex": 2}
    if st["drop_reasons"] != exp:
        die(f"selftest reasons {st['drop_reasons']} != {exp}")
    # upper-case hex with a correct CRC must decode identically.
    up = _synth_msg(b"2024-06-01 00:00:02", good[5],
                    hexline=b"".join(b"%05X" % (v & 0xFFFFF) for v in good[5]))
    a, _ = decode_build(up, date)
    b, _ = decode_verify(up, date)
    if list(a) != good[5] or b != struct.pack("<%di" % GATES, *good[5]):
        die("selftest upper-case hex")
    print(f"selftest ok: {st['messages']} messages, {st['profiles']} kept, reasons {st['drop_reasons']}")


# ------------------------------------------------------------------ checks
def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def row_for(rows, filename):
    for r in rows:
        if r["filename"] == filename:
            return r
    die("not pinned: " + filename)


def cmd_check_meta(a):
    rows = load_sources(a.sources)
    meta = json.load(open(a.meta))
    r = row_for(rows, meta.get("filename"))
    inst, serial = SITES[r["site"]]
    checks = [
        (meta["uuid"], r["uuid"]), (meta["measurementDate"], r["date"]),
        (int(meta["size"]), r["size"]), (meta["checksum"], r["md5"]),
        (meta["status"], "processed"), (meta["site"]["id"], r["site"]),
        (meta["instrument"]["uuid"], inst), (meta["instrument"]["serialNumber"], serial),
        (meta["instrument"]["instrumentId"], "cl51"),
    ]
    for got, want in checks:
        if got != want:
            die(f"{r['filename']}: API record {got!r} != pinned {want!r}")
    print(f"meta ok {r['filename']}")


def cmd_check_file(a):
    rows = load_sources(a.sources)
    r = row_for(rows, a.filename)
    if os.path.getsize(a.file) != r["size"]:
        print(f"size mismatch {a.filename}: {os.path.getsize(a.file)} != {r['size']}", file=sys.stderr)
        return 1
    if md5_of(a.file) != r["md5"]:
        print(f"md5 mismatch {a.filename}", file=sys.stderr)
        return 1
    arr, st = decode_build(open(a.file, "rb").read(), r["date"])
    s = stats_of(arr)
    try:
        check_sample(a.filename, arr, s, st["profiles"], st["messages"])
    except SystemExit as e:
        print(f"decode check failed {a.filename}: {e}", file=sys.stderr)
        return 1
    print(f"file ok {a.filename}: {st['profiles']}/{st['messages']} profiles, drops {st['drop_reasons']}, "
          f"min {s['min']} max {s['max']} beyond_int16 {s['beyond_int16_count']}")
    return 0


def manifest_totals(path):
    txt = open(path).read()
    m1 = re.search(r"^sample_count\s*=\s*(\d+)", txt, re.M)
    m2 = re.search(r"^total_size_bytes\s*=\s*(\d+)", txt, re.M)
    return int(m1.group(1)), int(m2.group(1))


def cmd_build(a):
    rows = load_sources(a.sources)
    root = a.data_root
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sdir, fn))
    index, ingest = [], []
    digests = set()
    for r in rows:
        src = os.path.join(a.downloads, "raw", r["filename"])
        if not os.path.isfile(src) or os.path.getsize(src) != r["size"] or md5_of(src) != r["md5"]:
            die("missing or invalid local file " + src)
        arr, st = decode_build(open(src, "rb").read(), r["date"])
        s = stats_of(arr)
        name = sample_name(r)
        check_sample(name, arr, s, st["profiles"], st["messages"])
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        dg = hashlib.sha256(blob).hexdigest()
        if dg in digests:
            die("duplicate sample " + name)
        digests.add(dg)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".bin")
        with open(os.path.join(root, rel), "wb") as f:
            f.write(blob)
        row = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
                   numeric_kind="int", bit_width=32, endianness="little",
                   element_size_bytes=4, sample_size_bytes=len(blob),
                   value_count=len(arr), shape=[st["profiles"], GATES],
                   site=r["site"], date=r["date"], source_filename=r["filename"],
                   source_uuid=r["uuid"], source_md5=r["md5"],
                   messages=st["messages"], profiles=st["profiles"], dropped=st["dropped"],
                   drop_reasons=st["drop_reasons"], sha256=dg)
        row.update({k: v for k, v in s.items() if k != "value_count"})
        index.append(row)
        ingest.append(dict(sample=name, **st))
        print(f"{name}: {st['profiles']}/{st['messages']} profiles, drops {st['drop_reasons']}, "
              f"min {s['min']} max {s['max']} distinct {s['distinct_values']} modal {s['modal_value']}"
              f"@{s['modal_share']} neg {s['negative_fraction']} beyond_int16 {s['beyond_int16_count']}")
    with open(os.path.join(idir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    tot_bytes = sum(r["sample_size_bytes"] for r in index)
    tot_vals = sum(r["value_count"] for r in index)
    beyond = sum(r["beyond_int16_count"] for r in index)
    summary = dict(samples=len(index), total_bytes=tot_bytes, total_values=tot_vals,
                   beyond_int16_values=beyond,
                   samples_beyond_int16=sum(1 for r in index if r["beyond_int16_count"]),
                   dropped_messages=sum(r["dropped"] for r in index),
                   messages=sum(r["messages"] for r in index), files=ingest)
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print(f"build: {len(index)} samples, {tot_vals} values, {tot_bytes} bytes, "
          f"beyond-int16 values {beyond}, dropped messages {summary['dropped_messages']}/{summary['messages']}")
    mc, mb = manifest_totals(a.manifest)
    if (mc, mb) != (len(index), tot_bytes):
        print(f"WARNING: manifest sample_count/total_size_bytes {mc}/{mb} != realized {len(index)}/{tot_bytes}")


def cmd_verify(a):
    rows = load_sources(a.sources)
    root = a.data_root
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    if len(index) != len(rows):
        die(f"index has {len(index)} rows, expected {len(rows)}")
    by_name = {}
    for row in index:
        by_name[os.path.basename(row["sample_path"])[:-4]] = row
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir))
    if on_disk != sorted(sample_name(r) + ".bin" for r in rows):
        die("unexpected files in sample directory")
    seen = set()
    tot_bytes = 0
    beyond = 0
    for r in rows:
        name = sample_name(r)
        row = by_name.get(name) or die("index row missing for " + name)
        src = os.path.join(a.downloads, "raw", r["filename"])
        if os.path.getsize(src) != r["size"] or md5_of(src) != r["md5"]:
            die("source mismatch " + src)
        blob, st = decode_verify(open(src, "rb").read(), r["date"])
        sample = open(os.path.join(root, row["sample_path"]), "rb").read()
        if blob != sample:
            die(f"{name}: independent decode differs from sample")
        n = len(blob) // 4
        vals = struct.unpack("<%di" % n, blob)
        s = stats_of(vals)
        check_sample(name, vals, s, st["profiles"], st["messages"])
        expect = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="int", bit_width=32,
                      endianness="little", element_size_bytes=4, sample_size_bytes=len(blob),
                      value_count=n, shape=[st["profiles"], GATES], messages=st["messages"],
                      profiles=st["profiles"], dropped=st["dropped"], site=r["site"],
                      date=r["date"], source_md5=r["md5"], source_uuid=r["uuid"],
                      sha256=hashlib.sha256(blob).hexdigest())
        expect.update({k: v for k, v in s.items() if k != "value_count"})
        for k, v in expect.items():
            if row.get(k) != v:
                die(f"{name}: index {k}={row.get(k)!r} != recomputed {v!r}")
        if sum(row["drop_reasons"].values()) != st["dropped"]:
            die(f"{name}: drop reasons do not sum to dropped")
        if row["sha256"] in seen:
            die("duplicate sample " + name)
        seen.add(row["sha256"])
        tot_bytes += len(blob)
        beyond += s["beyond_int16_count"]
        print(f"verified {name}: {st['profiles']} profiles, min {s['min']} max {s['max']}, "
              f"beyond_int16 {s['beyond_int16_count']}")
    if beyond == 0:
        die("no value leaves the int16 range: hollow 32-bit family")
    mc, mb = manifest_totals(a.manifest)
    if (mc, mb) != (len(rows), tot_bytes):
        die(f"manifest sample_count/total_size_bytes {mc}/{mb} != realized {len(rows)}/{tot_bytes}")
    print(f"verify ok: {len(rows)} samples, {tot_bytes} bytes, beyond-int16 values {beyond}")


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    q = sp.add_parser("check-meta"); q.add_argument("--sources", required=True); q.add_argument("--meta", required=True)
    q = sp.add_parser("check-file"); q.add_argument("--sources", required=True)
    q.add_argument("--filename", required=True); q.add_argument("--file", required=True)
    for c in ("build", "verify"):
        q = sp.add_parser(c)
        for k in ("--sources", "--downloads", "--data-root", "--manifest"):
            q.add_argument(k, required=True)
    a = p.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-meta":
        cmd_check_meta(a)
    elif a.cmd == "check-file":
        return cmd_check_file(a)
    elif a.cmd == "build":
        selftest(); cmd_build(a)
    elif a.cmd == "verify":
        selftest(); cmd_verify(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
