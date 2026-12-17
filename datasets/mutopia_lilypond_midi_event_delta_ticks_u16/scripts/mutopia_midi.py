#!/usr/bin/env python3
"""Build / verify / selftest for mutopia_lilypond_midi_event_delta_ticks_u16.

Pure standard library.  Two independent Standard MIDI File parsers:
  * parse_smf_build  - offset-walking state machine (used by `build`)
  * parse_smf_verify - stream-object parser written separately (used by `verify`)
Both return the header fields and one delta-time list per MTrk chunk (track
order, event order), or raise SMFError.  The emitted sample is the
concatenation of the track lists (all MTrk chunks, track 0 included).

Record policy (identical in build and verify):
  natural record = one MIDI file: the piece's single .mid, or each *.mid
  member of the piece's -mids.zip (sorted by member name).
  excluded (logged, never mixed in):
    - piece whose .rdf <mp:licence> is not the pinned allow-listed licence
    - malformed SMF (bad header/chunk, truncated event, VLQ > 4 bytes,
      undefined status byte, data byte without running status, MTrk not
      ending with End-of-Track, MTrk count != header ntrks)
    - SMF format 2 (independent sequences)
    - division != 384 ticks per quarter note
    - any delta-time > 65535 (no clamping)
    - fewer than MIN_EVENTS = 1000 delta values (protocol median floor; the
      unfiltered population had a median of 978.5 events, see README)
    - fewer than 2 distinct delta values (degenerate)
    - byte-identical duplicate MIDI file (SHA-256) of an earlier record
    - identical delta stream (different MIDI bytes) of an earlier kept record,
      e.g. the same work catalogued twice in different transpositions
    - redundant part extract: every MTrk of the record is covered by a track
      of a kept record of the same piece (zip pieces ship the full score MIDI
      plus per-instrument part MIDIs; records are processed in order of
      descending header track count, then member name).  For this comparison
      only, each track is normalized by stripping its leading run of zero
      deltas (tick-0 setup events differ between part and score MIDIs).  A
      normalized track is covered when it equals a kept normalized track, or,
      if it has >= FUZZY_MIN_LEN events, when a kept normalized track of the
      same piece has a length within max(3, 2%) and
      difflib.SequenceMatcher(autojunk=False).ratio() >= FUZZY_RATIO.
      The duplicate-delta-stream hash is also computed over the normalized
      tracks, and is registered for kept and redundant-part records alike.  Emitted samples always keep the raw, unstripped deltas.
"""
import argparse
import array
import collections
import difflib
import hashlib
import io
import json
import os
import re
import struct
import sys
import zipfile

DATASET_ID = "mutopia_lilypond_midi_event_delta_ticks_u16"
SERIES_ID = "midi_event_delta_ticks_u16"
DIVISION = 384
MAX_DELTA = 65535
MIN_EVENTS = 1000  # realized unfiltered median was 978.5 < 1000 floor (see README)
FUZZY_MIN_LEN = 50
FUZZY_RATIO = 0.98
# Personal e-mail addresses must never be written to attribution outputs.
EMAIL_RE = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[A-Za-z]{2,}")


def strip_email(s):
    """Remove e-mail addresses (and their <...> wrapper) from a credit string."""
    s = re.sub(r"<\s*[^\s<>@]+@[^\s<>@]+\.[A-Za-z]{2,}\s*>", "", s)
    s = EMAIL_RE.sub("", s)
    return re.sub(r"\s+", " ", s).strip()

ALLOWED = {
    "Public Domain": "LicenseRef-PublicDomain",
    "Creative Commons Attribution 2.5": "CC-BY-2.5",
    "Creative Commons Attribution 3.0": "CC-BY-3.0",
    "Creative Commons Attribution 4.0": "CC-BY-4.0",
    "Creative Commons Attribution-ShareAlike 1.0": "CC-BY-SA-1.0",
    "Creative Commons Attribution-ShareAlike 2.0": "CC-BY-SA-2.0",
    "Creative Commons Attribution-ShareAlike 2.5": "CC-BY-SA-2.5",
    "Creative Commons Attribution-ShareAlike 3.0": "CC-BY-SA-3.0",
    "Creative Commons Attribution-ShareAlike 4.0": "CC-BY-SA-4.0",
}


class SMFError(Exception):
    pass


# ---------------------------------------------------------------- build parser
def _vlq(buf, pos, end):
    val = 0
    for i in range(4):
        if pos >= end:
            raise SMFError("truncated VLQ")
        b = buf[pos]
        pos += 1
        val = (val << 7) | (b & 0x7F)
        if not b & 0x80:
            return val, pos
    raise SMFError("VLQ longer than 4 bytes")


def parse_smf_build(buf):
    if len(buf) < 14 or buf[:4] != b"MThd":
        raise SMFError("missing MThd")
    hlen = struct.unpack(">I", buf[4:8])[0]
    if hlen < 6 or 8 + hlen > len(buf):
        raise SMFError("bad MThd length")
    fmt, ntrks, division = struct.unpack(">HHH", buf[8:14])
    pos = 8 + hlen
    track_lists = []
    tracks = 0
    while pos < len(buf):
        if pos + 8 > len(buf):
            raise SMFError("truncated chunk header")
        ctype = buf[pos:pos + 4]
        clen = struct.unpack(">I", buf[pos + 4:pos + 8])[0]
        start = pos + 8
        end = start + clen
        if end > len(buf):
            raise SMFError("truncated chunk")
        pos = end
        if ctype != b"MTrk":
            continue  # alien chunk: skipped per SMF spec
        tracks += 1
        cur = []
        track_lists.append(cur)
        p = start
        status = 0
        eot = False
        while p < end:
            if eot:
                raise SMFError("event after End-of-Track")
            d, p = _vlq(buf, p, end)
            cur.append(d)
            if p >= end:
                raise SMFError("truncated event")
            b = buf[p]
            if b == 0xFF:
                if p + 2 > end:
                    raise SMFError("truncated meta")
                mtype = buf[p + 1]
                ln, p = _vlq(buf, p + 2, end)
                p += ln
                status = 0
                if mtype == 0x2F:
                    eot = True
            elif b == 0xF0 or b == 0xF7:
                ln, p = _vlq(buf, p + 1, end)
                p += ln
                status = 0
            elif b >= 0xF0:
                raise SMFError("undefined status 0x%02X" % b)
            else:
                if b & 0x80:
                    status = b
                    p += 1
                elif status == 0:
                    raise SMFError("data byte without running status")
                hi = status & 0xF0
                p += 1 if hi in (0xC0, 0xD0) else 2
            if p > end:
                raise SMFError("event overruns track")
        if not eot:
            raise SMFError("MTrk without End-of-Track")
    if tracks != ntrks:
        raise SMFError("MTrk count %d != ntrks %d" % (tracks, ntrks))
    return fmt, ntrks, division, track_lists


# --------------------------------------------------------------- verify parser
class _Reader:
    def __init__(self, data):
        self.f = io.BytesIO(data)
        self.n = len(data)

    def left(self):
        return self.n - self.f.tell()

    def take(self, k):
        b = self.f.read(k)
        if len(b) != k:
            raise SMFError("short read")
        return b

    def byte(self):
        return self.take(1)[0]

    def varlen(self):
        out = 0
        for count in (1, 2, 3, 4):
            c = self.byte()
            out = out * 128 + (c % 128)
            if c < 128:
                return out
        raise SMFError("varlen > 4 bytes")


def _track_deltas(data):
    r = _Reader(data)
    out = []
    running = None
    ended = False
    data_len = {0x8: 2, 0x9: 2, 0xA: 2, 0xB: 2, 0xC: 1, 0xD: 1, 0xE: 2}
    while r.left() > 0:
        if ended:
            raise SMFError("bytes after EOT")
        out.append(r.varlen())
        first = r.byte()
        if first == 0xFF:
            kind = r.byte()
            r.take(r.varlen())
            running = None
            ended = kind == 0x2F
        elif first in (0xF0, 0xF7):
            r.take(r.varlen())
            running = None
        elif first > 0xF0:
            raise SMFError("bad status")
        elif first >= 0x80:
            running = first
            r.take(data_len[first >> 4])
        else:
            if running is None:
                raise SMFError("orphan data byte")
            r.take(data_len[running >> 4] - 1)
    if not ended:
        raise SMFError("no EOT")
    return out


def parse_smf_verify(data):
    r = _Reader(data)
    if r.take(4) != b"MThd":
        raise SMFError("no MThd")
    hlen = int.from_bytes(r.take(4), "big")
    if hlen < 6:
        raise SMFError("short MThd")
    hdr = r.take(hlen)
    fmt = int.from_bytes(hdr[0:2], "big")
    ntrks = int.from_bytes(hdr[2:4], "big")
    division = int.from_bytes(hdr[4:6], "big")
    all_deltas = []
    seen = 0
    while r.left() > 0:
        tag = r.take(4)
        body = r.take(int.from_bytes(r.take(4), "big"))
        if tag == b"MTrk":
            seen += 1
            all_deltas.append(_track_deltas(body))
    if seen != ntrks:
        raise SMFError("track count mismatch")
    return fmt, ntrks, division, all_deltas


# ------------------------------------------------------------ record handling
def read_sources(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l.strip()]
    ids = [int(r["mutopia_id"]) for r in rows]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        raise SystemExit("sources.tsv must be sorted by unique mutopia_id")
    return rows


def rdf_licence(path):
    txt = open(path, "rb").read().decode("utf-8", "replace")
    m = re.search(r"<mp:licence>([^<]*)</mp:licence>", txt)
    return m.group(1).strip() if m else None


def iter_records(dl, row):
    """Yield (record_name, member, bytes) for one piece in deterministic order."""
    pid = int(row["mutopia_id"])
    if row["kind"] == "mid":
        with open(os.path.join(dl, "midi", "%d.mid" % pid), "rb") as f:
            yield "m%05d_00" % pid, os.path.basename(row["url"]), f.read()
    else:
        with zipfile.ZipFile(os.path.join(dl, "midi", "%d-mids.zip" % pid)) as z:
            names = sorted(n for n in z.namelist()
                           if not n.endswith("/") and n.lower().endswith((".mid", ".midi")))
            for i, n in enumerate(names, 1):
                yield "m%05d_%02d" % (pid, i), n, z.read(n)


def norm_track(t):
    """Redundancy-comparison form of a track: leading zero deltas stripped."""
    i = 0
    n = len(t)
    while i < n and t[i] == 0:
        i += 1
    return tuple(t[i:])


def stream_key(tracks):
    """Hash of the normalized per-track delta sequences (track boundaries kept)."""
    h = hashlib.sha256()
    for t in tracks:
        nt = norm_track(t)
        h.update(struct.pack("<I", len(nt)))
        h.update(array.array("I", nt).tobytes())
    return h.hexdigest()


def track_covered(nt, piece_tracks):
    """nt: normalized track tuple; piece_tracks: set of kept normalized tracks."""
    if nt in piece_tracks:
        return True
    n = len(nt)
    if n < FUZZY_MIN_LEN:
        return False
    tol = max(3, 0.02 * n)
    for k in sorted(piece_tracks, key=lambda k: (abs(len(k) - n), k)):
        if abs(len(k) - n) > tol:
            break
        sm = difflib.SequenceMatcher(None, nt, k, autojunk=False)
        # real_quick_ratio / quick_ratio are upper bounds of ratio()
        if (sm.real_quick_ratio() >= FUZZY_RATIO and sm.quick_ratio() >= FUZZY_RATIO
                and sm.ratio() >= FUZZY_RATIO):
            return True
    return False


def decide(parser, data, seen_hashes, piece_tracks=frozenset(), min_events=None):
    """Return (status, flat_deltas, sha256, track_lists).

    status is 'kept' or an exclusion reason.  piece_tracks holds the normalized
    (norm_track) per-track delta sequences of records of the same piece already
    kept."""
    min_events = MIN_EVENTS if min_events is None else min_events
    h = hashlib.sha256(data).hexdigest()
    if h in seen_hashes:
        return "duplicate_of_" + seen_hashes[h], None, h, None
    try:
        fmt, ntrks, division, tracks = parser(data)
    except SMFError as e:
        return "malformed: %s" % e, None, h, None
    deltas = [d for t in tracks for d in t]
    if fmt == 2:
        return "format_2", None, h, None
    if division != DIVISION:
        return "division_%d" % division, None, h, None
    if deltas and max(deltas) > MAX_DELTA:
        return "delta_over_65535", None, h, None
    if len(deltas) < min_events:
        return "under_%d_events" % min_events, None, h, None
    if len(set(deltas)) < 2:
        return "degenerate_constant", None, h, None
    if piece_tracks:
        norm = [norm_track(t) for t in tracks]
        # cheap exact pass first, then the fuzzy pass track by track
        if all(nt in piece_tracks for nt in norm) or all(track_covered(nt, piece_tracks) for nt in norm):
            return "redundant_part_extract", None, h, tracks
    return "kept", deltas, h, tracks


def header_ntrks(data):
    return int.from_bytes(data[10:12], "big") if data[:4] == b"MThd" and len(data) >= 14 else 0


def paths(args):
    root = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(args.repo_root, args.data_dir)
    return (root, os.path.join(root, "downloads", DATASET_ID),
            os.path.join(root, "samples", DATASET_ID, SERIES_ID),
            os.path.join(root, "index", DATASET_ID),
            os.path.join(root, "filtered", DATASET_ID))


def run(args, mode):
    root, dl, sdir, idir, fdir = paths(args)
    rows = read_sources(args.sources)
    parser = parse_smf_build if mode == "build" else parse_smf_verify
    seen = {}
    seen_streams = {}
    kept = []
    excluded = collections.Counter()
    decisions = []
    for row in rows:
        pid = int(row["mutopia_id"])
        lic = rdf_licence(os.path.join(dl, "rdf", "%d.rdf" % pid))
        if lic not in ALLOWED or ALLOWED[lic] != row["licence_spdx"]:
            excluded["licence"] += 1
            decisions.append({"mutopia_id": pid, "status": "licence_not_allowed:%r" % lic})
            continue
        recs = list(iter_records(dl, row))
        # Processing order inside a piece: most tracks first (the full score
        # before part extracts), then member name.  Output order stays name order.
        order = sorted(recs, key=lambda r: (-header_ntrks(r[2]), r[1]))
        piece_tracks = set()
        piece_kept = {}
        for name, member, data in order:
            status, deltas, h, tracks = decide(parser, data, seen, piece_tracks)
            decisions.append({"record": name, "mutopia_id": pid, "member": member,
                              "midi_sha256": h, "status": status,
                              "events": len(deltas) if deltas else None})
            if status.startswith("duplicate_of_"):
                excluded["duplicate"] += 1
                continue
            seen[h] = name
            if status == "redundant_part_extract":
                # Its timing is already represented by kept records of this
                # piece; register its stream so a re-catalogued copy of it in
                # another piece is not let back in.
                seen_streams.setdefault(stream_key(tracks), name)
            if status == "kept":
                # Same timing stream under another catalogue entry (e.g. a
                # transposed re-edition such as BWV 1013 flute vs sax):
                # different MIDI bytes, identical delta sequence.  First
                # record in id / processing order wins.
                sh = stream_key(tracks)
                if sh in seen_streams:
                    status = "duplicate_delta_stream_of_" + seen_streams[sh]
                    decisions[-1]["status"] = status
                    excluded["duplicate_delta_stream"] += 1
                    continue
                seen_streams[sh] = name
            if status != "kept":
                excluded[status.split(":")[0]] += 1
                continue
            piece_tracks.update(norm_track(t) for t in tracks)
            piece_kept[name] = (name, member, row, deltas)
        kept.extend(piece_kept[k] for k in sorted(piece_kept))
    return root, sdir, idir, fdir, kept, excluded, decisions


def encode(deltas):
    a = array.array("H", deltas)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def cmd_build(args):
    root, sdir, idir, fdir, kept, excluded, decisions = run(args, "build")
    if not kept:
        raise SystemExit("no records kept")
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sdir, fn))
    agg = hashlib.sha256()
    index_rows, attrib = [], []
    for name, member, row, deltas in kept:
        payload = encode(deltas)
        path = os.path.join(sdir, name + ".bin")
        with open(path + ".tmp", "wb") as f:
            f.write(payload)
        os.replace(path + ".tmp", path)
        sha = hashlib.sha256(payload).hexdigest()
        agg.update(sha.encode())
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, root),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(payload),
            "value_count": len(deltas), "min": min(deltas), "max": max(deltas),
            "sha256": sha, "mutopia_id": int(row["mutopia_id"]),
            "source_member": member, "licence_spdx": row["licence_spdx"],
        })
        attrib.append([name, row["mutopia_id"], row["mp_id"], row["licence_spdx"],
                       row["composer"], row["title"], strip_email(row["maintainer"]), member, row["url"]])
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(idir, "attribution.tsv"), "w", encoding="utf-8") as f:
        f.write("sample\tmutopia_id\tmp_id\tlicence_spdx\tcomposer\ttitle\tmaintainer\tsource_member\tsource_url\n")
        for a in attrib:
            f.write("\t".join(str(x).replace("\t", " ") for x in a) + "\n")
    for fn in ("attribution.tsv",):
        with open(os.path.join(idir, fn), encoding="utf-8") as f:
            if EMAIL_RE.search(f.read()):
                raise SystemExit("e-mail address leaked into " + fn)
    with open(os.path.join(fdir, "decisions.jsonl"), "w", encoding="utf-8") as f:
        for d in decisions:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    summary = {"samples": len(index_rows), "values": sum(counts),
               "bytes": sum(r["sample_size_bytes"] for r in index_rows),
               "median_values": counts[len(counts) // 2] if len(counts) % 2 else
               (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
               "min_values": counts[0], "max_values": counts[-1],
               "pieces": len({r["mutopia_id"] for r in index_rows}),
               "excluded": dict(excluded), "aggregate_sha256": agg.hexdigest()}
    with open(os.path.join(fdir, "build_summary.json"), "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary, indent=1))


def cmd_verify(args):
    root, sdir, idir, fdir, kept, excluded, decisions = run(args, "verify")
    with open(os.path.join(idir, "samples.jsonl"), encoding="utf-8") as f:
        index = [json.loads(l) for l in f if l.strip()]
    if len(index) != len(kept):
        raise SystemExit("index rows %d != re-derived kept records %d" % (len(index), len(kept)))
    on_disk = sorted(fn for fn in os.listdir(sdir) if fn.endswith(".bin"))
    if on_disk != sorted(k[0] + ".bin" for k in kept):
        raise SystemExit("sample files on disk differ from re-derived record set")
    agg = hashlib.sha256()
    hist = collections.Counter()
    payload_hashes = set()
    for row, (name, member, src, deltas) in zip(index, kept):
        want_path = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".bin")
        if row["sample_path"] != want_path:
            raise SystemExit("index order/path mismatch: %s vs %s" % (row["sample_path"], want_path))
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != v:
                raise SystemExit("index field %s wrong in %s" % (k, name))
        with open(os.path.join(root, want_path), "rb") as f:
            payload = f.read()
        if len(payload) % 2:
            raise SystemExit("odd byte length " + name)
        vals = list(struct.unpack("<%dH" % (len(payload) // 2), payload))
        if vals != deltas:
            raise SystemExit("payload differs from independent re-parse: " + name)
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(payload):
            raise SystemExit("index counts wrong " + name)
        if row["min"] != min(vals) or row["max"] != max(vals):
            raise SystemExit("index min/max wrong " + name)
        if len(vals) < MIN_EVENTS or len(set(vals)) < 2 or not any(vals):
            raise SystemExit("degenerate sample " + name)
        sha = hashlib.sha256(payload).hexdigest()
        if row["sha256"] != sha:
            raise SystemExit("index sha256 wrong " + name)
        if sha in payload_hashes:
            raise SystemExit("duplicate sample payload " + name)
        payload_hashes.add(sha)
        agg.update(sha.encode())
        hist.update(vals)
    total = sum(hist.values())
    top_val, top_n = hist.most_common(1)[0]
    if top_n / total >= 0.95:
        raise SystemExit("aggregate dominated by value %d (%.1f%%)" % (top_val, 100 * top_n / total))
    with open(os.path.join(fdir, "build_summary.json")) as f:
        bs = json.load(f)
    if bs["aggregate_sha256"] != agg.hexdigest() or bs["samples"] != len(index):
        raise SystemExit("aggregate hash / count differs from build summary")
    if dict(excluded) != bs["excluded"]:
        raise SystemExit("exclusion counts differ: verify %r build %r" % (dict(excluded), bs["excluded"]))
    for path in (os.path.join(idir, "attribution.tsv"), args.sources):
        with open(path, encoding="utf-8") as f:
            m = EMAIL_RE.search(f.read())
        if m:
            raise SystemExit("e-mail-like string in %s: %r" % (path, m.group(0)))
    counts = sorted(r["value_count"] for r in index)
    print(json.dumps({"verified_samples": len(index), "values": total,
                      "median_values": counts[len(counts) // 2],
                      "distinct_values": len(hist),
                      "zero_fraction": round(hist[0] / total, 4),
                      "top_values": hist.most_common(8),
                      "excluded": dict(excluded)}, indent=1))
    print("verify OK")


# -------------------------------------------------------------------- selftest
def _vlq_enc(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.append(0x80 | (v & 0x7F))
        v >>= 7
    return bytes(reversed(out))


def _smf(tracks, division=DIVISION, fmt=1, ntrks=None, extra=b""):
    body = b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks) if ntrks is None else ntrks, division)
    for t in tracks:
        body += b"MTrk" + struct.pack(">I", len(t)) + t
    return body + extra


def selftest():
    # track 0: meta tempo, time sig, sysex, EOT
    t0 = (_vlq_enc(0) + b"\xff\x51\x03\x07\xa1\x20"
          + _vlq_enc(0) + b"\xff\x58\x04\x04\x02\x18\x08"
          + _vlq_enc(5) + b"\xf0" + _vlq_enc(3) + b"\x7e\x7f\xf7"
          + _vlq_enc(1536) + b"\xff\x2f\x00")
    # track 1: program change (1 byte), note on, running status, chan pressure
    # (1 byte), pitch bend, F7 escape, large delta 65535, EOT
    t1 = (_vlq_enc(0) + b"\xc0\x05"
          + _vlq_enc(0) + b"\x90\x3c\x40"
          + _vlq_enc(0) + b"\x40\x40"          # running status note on
          + _vlq_enc(384) + b"\x3c\x00"        # running status
          + _vlq_enc(128) + b"\xd0\x22"
          + _vlq_enc(64) + b"\xe0\x00\x40"
          + _vlq_enc(2) + b"\xf7" + _vlq_enc(1) + b"\x01"
          + _vlq_enc(65535) + b"\x80\x40\x00"
          + _vlq_enc(0) + b"\xff\x2f\x00")
    want = [0, 0, 5, 1536, 0, 0, 0, 384, 128, 64, 2, 65535, 0]
    alien = b"XFIH" + struct.pack(">I", 3) + b"abc"
    good = _smf([t0, t1])
    good_alien = _smf([t0, t1], extra=alien)
    for parser in (parse_smf_build, parse_smf_verify):
        for blob in (good, good_alien):
            fmt, ntrks, div, tl = parser(blob)
            assert (fmt, ntrks, div) == (1, 2, 384) and [x for t in tl for x in t] == want, (parser.__name__, tl)
            assert [len(t) for t in tl] == [4, 9]
        # running status after meta must fail (meta cancels running status)
        bad_rs = _vlq_enc(0) + b"\x90\x3c\x40" + _vlq_enc(0) + b"\xff\x01\x00" + _vlq_enc(0) + b"\x3c\x00" + _vlq_enc(0) + b"\xff\x2f\x00"
        for blob, label in ((_smf([bad_rs]), "rs-after-meta"),
                            (_smf([t1[:-4]]), "no-eot"),
                            (_smf([t0, t1], ntrks=3), "ntrks"),
                            (_smf([b"\x80\x80\x80\x80\x00\xff\x2f\x00"]), "vlq5"),
                            (_smf([_vlq_enc(0) + b"\xf2\x00\x00" + _vlq_enc(0) + b"\xff\x2f\x00"]), "status-f2"),
                            (good[:-3], "truncated"),
                            (_smf([t1 + _vlq_enc(0) + b"\x90\x3c\x40"]), "after-eot")):
            try:
                parser(blob)
            except SMFError:
                pass
            else:
                raise AssertionError("%s accepted %s" % (parser.__name__, label))
    # VLQ encoding of maximum 4-byte value
    big = _smf([_vlq_enc(0x0FFFFFFF) + b"\xff\x2f\x00"])
    assert parse_smf_build(big)[3] == [[0x0FFFFFFF]] == parse_smf_verify(big)[3]
    # decision policy
    seen = {}
    long_track = b"".join(_vlq_enc(96 if i % 2 else 0) + b"\x90\x3c\x40" for i in range(1200)) + b"\x00\xff\x2f\x00"
    st, d, h, tl = decide(parse_smf_build, _smf([long_track]), seen)
    assert st == "kept" and len(d) == 1201 and len(tl) == 1
    seen[h] = "x"
    assert decide(parse_smf_build, _smf([long_track]), seen)[0] == "duplicate_of_x"
    assert decide(parse_smf_verify, _smf([long_track], division=480), {})[0] == "division_480"
    assert decide(parse_smf_verify, _smf([t0, t1]), {}, min_events=1000)[0] == "under_1000_events"
    assert decide(parse_smf_verify, _smf([t0, t1]), {})[0] == ("kept" if MIN_EVENTS <= 13 else "under_%d_events" % MIN_EVENTS)
    over = _smf([long_track[:-4] + _vlq_enc(65536) + b"\xff\x2f\x00"])
    assert decide(parse_smf_build, over, {})[0] == "delta_over_65535"
    const = b"".join(_vlq_enc(0) + b"\x90\x3c\x40" for i in range(1200)) + b"\x00\xff\x2f\x00"
    assert decide(parse_smf_verify, _smf([const]), {})[0] == "degenerate_constant"
    # redundancy: a part file whose tracks all occur in the kept score
    score = _smf([t0, t1, long_track])
    st, d, h, tl = decide(parse_smf_build, score, {})
    pt = set(norm_track(t) for t in tl)
    assert decide(parse_smf_verify, _smf([t0, long_track]), {}, pt)[0] == "redundant_part_extract"
    # a genuinely different track (alternating 0/96 vs constant 96 rhythm) is kept
    other = b"".join(_vlq_enc(96) + b"\x90\x3c\x40" for i in range(1200)) + b"\x00\xff\x2f\x00"
    assert decide(parse_smf_verify, _smf([t0, other]), {}, pt)[0] == "kept"
    # (i) part whose tracks match the score's except for different tick-0 setup
    # events: score track has [0 PC, 0 name, 0 instrument], part [0 CC, 0 CC]
    setup_score = _vlq_enc(0) + b"\xc0\x05" + _vlq_enc(0) + b"\xff\x03\x01A" + _vlq_enc(0) + b"\xff\x04\x01B"
    setup_part = _vlq_enc(0) + b"\xb0\x07\x64" + _vlq_enc(0) + b"\xb0\x0a\x40"
    body = b"".join(_vlq_enc(96 + 96 * (i % 3)) + b"\x90\x3c\x40" for i in range(1200))
    eot = _vlq_enc(0) + b"\xff\x2f\x00"
    sc = _smf([t0, setup_score + body + eot, long_track])
    st, d, h, tl = decide(parse_smf_build, sc, {})
    assert st == "kept"
    pt2 = set(norm_track(t) for t in tl)
    part = _smf([t0, setup_part + body + eot])
    assert decide(parse_smf_build, part, {}, set(tuple(t) for t in tl))[0] == "kept"  # raw exact match fails
    assert decide(parse_smf_build, part, {}, pt2)[0] == "redundant_part_extract"
    assert decide(parse_smf_verify, part, {}, pt2)[0] == "redundant_part_extract"
    # raw deltas of a kept record are emitted unstripped
    assert decide(parse_smf_build, part, {})[1][:7] == [0, 0, 5, 1536, 0, 0, 96]
    # (ii) part with a one-event difference (an extra cue note) -> fuzzy covered
    cue = body[:600] + _vlq_enc(48) + b"\x90\x40\x40" + body[600:]
    assert decide(parse_smf_verify, _smf([t0, setup_part + cue + eot]), {}, pt2)[0] == "redundant_part_extract"
    assert decide(parse_smf_build, _smf([t0, setup_part + cue + eot]), {}, pt2)[0] == "redundant_part_extract"
    # a short (< FUZZY_MIN_LEN) differing track is never fuzzy-covered
    assert not track_covered((96, 192, 96, 48), {(96, 192, 96)})
    assert track_covered((96, 192, 96), {(96, 192, 96)})
    # stream_key ignores leading-zero setup differences but keeps track boundaries
    assert stream_key([[0, 0, 5, 6], [7]]) == stream_key([[0, 5, 6], [0, 0, 0, 7]])
    assert stream_key([[5, 6], [7]]) != stream_key([[5], [6, 7]])
    # e-mail sanitisation
    assert strip_email("jeff covey <jeff.covey@pobox.com>") == "jeff covey"
    assert strip_email("hanwen@cs.uu.nl") == "" and strip_email("rune@zedeler.dk") == ""
    assert strip_email("Chris Sawer") == "Chris Sawer"
    assert header_ntrks(score) == 3
    assert encode([1, 258]) == b"\x01\x00\x02\x01"
    print("selftest OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "build", "verify"])
    ap.add_argument("--repo-root")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "build":
        cmd_build(a)
    else:
        cmd_verify(a)


if __name__ == "__main__":
    main()
