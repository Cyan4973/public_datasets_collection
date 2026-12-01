#!/usr/bin/env python3
"""ZIP64 central-directory parsing, member range extraction and WAV checks for
the Magenta Groove MIDI Dataset v1.0.0 drum-fill recipe (download side).

Pure standard library. Network I/O is done by download.sh with curl; this
tool only parses and validates what curl fetched.

Subcommands
  check-tail     validate the 206 tail response (archive identity pins) and
                 print the exact central-directory byte range
  check-cd       validate the fetched central directory (206, size, sha256)
  derive         list every member from the central directory and write the
                 fill selection and the evidence-member table
  compare        require derived tables == pinned tables (byte-exact)
  extract        validate one member range, inflate, check CRC/size, write
  check-wav      structural check of one cached WAV (exit 1 when invalid)
  evidence       check LICENSE text, README and info.csv against selection
"""
import argparse
import bisect
import csv
import hashlib
import io
import os
import re
import struct
import sys
import zlib

ZIP_SIZE = 5111599714
ZIP_ETAG = '"99db7e2a087761a913b2abfb19e86181"'
ZIP_GENERATION = "1556582299849385"
ZIP_LAST_MODIFIED = "Mon, 29 Apr 2019 23:58:19 GMT"
CD_OFFSET = 5111313275
CD_SIZE = 286341
CD_SHA256 = "1020c8fd18f95beed44b3c92abdcc11b6d8937bd2d66ceca09ba3796beef2537"
CD_ENTRIES = 2315
EXPECTED_FILLS = 646
EVIDENCE_MEMBERS = ("groove/LICENSE", "groove/README", "groove/info.csv")
FILL_RE = re.compile(
    r"^groove/drummer\d+/(?:session\d+|eval_session)/\d+_[a-z0-9\-]+_\d+_fill_\d+-\d+\.wav$"
)
LICENSE_SENTENCE = (
    "This work is licensed under the Creative Commons Attribution 4.0 "
    "International License."
)
SEL_HEADER = ["member", "local_header_offset", "range_start", "range_end",
              "method", "compressed_size", "uncompressed_size", "crc32"]


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- headers
def parse_headers(path):
    """Return (status, {lower-name: value}) of the LAST response block."""
    text = open(path, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    status, hdr = None, {}
    for block in blocks:
        lines = block.splitlines()
        m = re.match(r"HTTP/[\d.]+\s+(\d+)", lines[0])
        if not m:
            continue
        status, hdr = int(m.group(1)), {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                hdr.setdefault(k.strip().lower(), v.strip())
    if status is None:
        die("no HTTP status line in %s" % path)
    return status, hdr


def check_range_response(headers, data_path, start, end, total=ZIP_SIZE):
    status, hdr = parse_headers(headers)
    if status != 206:
        die("expected HTTP 206 for %s, got %s" % (data_path, status))
    want = "bytes %d-%d/%d" % (start, end, total)
    if hdr.get("content-range") != want:
        die("content-range %r != %r" % (hdr.get("content-range"), want))
    size = os.path.getsize(data_path)
    if size != end - start + 1:
        die("%s has %d bytes, expected %d" % (data_path, size, end - start + 1))
    return hdr


# ---------------------------------------------------------------- zip
def parse_central_directory(cd):
    """Return a list of dicts for every central-directory entry."""
    entries, p = [], 0
    while p < len(cd):
        if cd[p:p + 4] != b"PK\x01\x02":
            die("bad central directory signature at %d" % p)
        (_vm, _vn, flags, method, _t, _d, crc, csize, usize, nl, el, cl,
         _dn, _ia, _ea, lho) = struct.unpack("<6H3L5H2L", cd[p + 4:p + 46])
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<2H", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hl]
            if hid == 0x0001:
                vals = list(struct.unpack("<%dQ" % (hl // 8), body[:hl // 8 * 8]))
                k = 0
                if usize == 0xFFFFFFFF:
                    usize = vals[k]; k += 1
                if csize == 0xFFFFFFFF:
                    csize = vals[k]; k += 1
                if lho == 0xFFFFFFFF:
                    lho = vals[k]; k += 1
            q += 4 + hl
        entries.append(dict(name=name, flags=flags, method=method, crc=crc,
                            csize=csize, usize=usize, lho=lho))
        p += 46 + nl + el + cl
    return entries


def member_ranges(entries):
    """Exact [start, end] of every member: its local header up to the next
    member's local header (or the central directory). Valid because no
    member uses a data descriptor (flag bit 3), which derive() asserts."""
    offs = sorted(e["lho"] for e in entries) + [CD_OFFSET]
    if len(set(offs)) != len(offs):
        die("duplicate local header offsets")
    out = {}
    for e in entries:
        nxt = offs[bisect.bisect_right(offs, e["lho"])]
        out[e["name"]] = (e["lho"], nxt - 1)
    return out


def inflate_member(buf, entry):
    """Validate a local header + data range and return the member bytes."""
    if buf[:4] != b"PK\x03\x04":
        die("%s: bad local header signature" % entry["name"])
    (_ver, flags, method, _t, _d, crc, _cs, _us, nl, el) = struct.unpack(
        "<5H3L2H", buf[4:30])
    name = buf[30:30 + nl].decode("utf-8")
    if name != entry["name"]:
        die("local name %r != central %r" % (name, entry["name"]))
    if flags & 0x0009:
        die("%s: encrypted or data-descriptor member (flags %#x)" % (name, flags))
    start = 30 + nl + el
    if len(buf) - start != entry["csize"]:
        die("%s: range holds %d data bytes, central directory says %d"
            % (name, len(buf) - start, entry["csize"]))
    if method != entry["method"]:
        die("%s: local method %d != central %d" % (name, method, entry["method"]))
    if method == 0:
        data = buf[start:]
    elif method == 8:
        d = zlib.decompressobj(-15)
        data = d.decompress(buf[start:]) + d.flush()
        if not d.eof or d.unused_data:
            die("%s: DEFLATE stream does not end exactly at the range end" % name)
    else:
        die("%s: unsupported method %d" % (name, method))
    if len(data) != entry["usize"]:
        die("%s: inflated %d bytes, expected %d" % (name, len(data), entry["usize"]))
    if zlib.crc32(data) & 0xFFFFFFFF != entry["crc"]:
        die("%s: CRC-32 mismatch" % name)
    return data


# ---------------------------------------------------------------- wav
def wav_data_chunk(data, label):
    """Walk RIFF chunks, assert PCM 2ch 44.1 kHz 16-bit, return data bytes."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        die("%s: not RIFF/WAVE" % label)
    riff_size = struct.unpack("<L", data[4:8])[0]
    if riff_size + 8 != len(data):
        die("%s: RIFF size %d inconsistent with file length %d"
            % (label, riff_size, len(data)))
    p, fmt, pcm = 12, None, None
    while p + 8 <= len(data):
        cid = data[p:p + 4]
        size = struct.unpack("<L", data[p + 4:p + 8])[0]
        body = data[p + 8:p + 8 + size]
        if len(body) != size:
            die("%s: truncated chunk %r" % (label, cid))
        if cid == b"fmt ":
            if fmt is not None:
                die("%s: duplicate fmt chunk" % label)
            fmt = struct.unpack("<HHLLHH", body[:16])
        elif cid == b"data":
            if pcm is not None:
                die("%s: duplicate data chunk" % label)
            pcm = body
        p += 8 + size + (size & 1)
    if p != len(data) and p != len(data) + 1:
        die("%s: trailing garbage after RIFF chunks" % label)
    if fmt != (1, 2, 44100, 176400, 4, 16):
        die("%s: unexpected fmt %r" % (label, fmt))
    if pcm is None or len(pcm) == 0 or len(pcm) % 4:
        die("%s: missing or misaligned data chunk" % label)
    return pcm


# ---------------------------------------------------------------- tables
def read_tsv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write_tsv(path, header, rows):
    with open(path, "w", newline="") as f:
        f.write("\t".join(header) + "\n")
        for r in rows:
            f.write("\t".join(str(r[h]) for h in header) + "\n")


# ---------------------------------------------------------------- commands
def cmd_check_tail(a):
    start = ZIP_SIZE - a.tail_bytes
    hdr = check_range_response(a.headers, a.tail, start, ZIP_SIZE - 1)
    for key, want in (("etag", ZIP_ETAG), ("x-goog-generation", ZIP_GENERATION),
                      ("last-modified", ZIP_LAST_MODIFIED)):
        if hdr.get(key) != want:
            die("archive %s %r != pinned %r (re-uploaded archive?)"
                % (key, hdr.get(key), want))
    t = open(a.tail, "rb").read()
    i = t.rfind(b"PK\x05\x06")
    if i < 0 or i + 22 != len(t):
        die("end-of-central-directory record not at archive end")
    j = t.rfind(b"PK\x06\x07", 0, i)
    if j != i - 20:
        die("ZIP64 locator missing")
    _disk, z64_off, _ndisk = struct.unpack("<LQL", t[j + 4:j + 20])
    k = z64_off - start
    if k < 0 or t[k:k + 4] != b"PK\x06\x06":
        die("ZIP64 end record not where the locator says")
    (_sz, _vm, _vn, _d1, _d2, n1, n2, cd_size, cd_off) = struct.unpack(
        "<Q2H2L4Q", t[k + 4:k + 56])
    if (n1, n2, cd_size, cd_off) != (CD_ENTRIES, CD_ENTRIES, CD_SIZE, CD_OFFSET):
        die("ZIP64 end record (%d, %d, %d, %d) != pinned" % (n1, n2, cd_size, cd_off))
    if cd_off + cd_size != z64_off:
        die("central directory does not end at the ZIP64 end record")
    print("%d\t%d" % (cd_off, cd_off + cd_size - 1))


def cmd_check_cd(a):
    check_range_response(a.headers, a.cd, CD_OFFSET, CD_OFFSET + CD_SIZE - 1)
    h = hashlib.sha256(open(a.cd, "rb").read()).hexdigest()
    if h != CD_SHA256:
        die("central directory sha256 %s != pinned %s" % (h, CD_SHA256))
    print("central_directory ok entries=%d sha256=%s" % (CD_ENTRIES, h))


def cmd_derive(a):
    entries = parse_central_directory(open(a.cd, "rb").read())
    if len(entries) != CD_ENTRIES:
        die("parsed %d entries, expected %d" % (len(entries), CD_ENTRIES))
    if any(e["flags"] & 0x0009 for e in entries):
        die("archive uses encryption or data descriptors")
    ranges = member_ranges(entries)
    by_name = {e["name"]: e for e in entries}
    fills = sorted((e for e in entries
                    if e["name"].endswith(".wav") and "_fill_" in e["name"]),
                   key=lambda e: e["name"])
    for e in fills:
        if not FILL_RE.match(e["name"]):
            die("unexpected fill member name %r" % e["name"])
        if e["method"] != 8:
            die("%s: method %d, expected DEFLATE" % (e["name"], e["method"]))
    if len(fills) != EXPECTED_FILLS:
        die("found %d fill WAV members, expected %d" % (len(fills), EXPECTED_FILLS))
    rows = []
    for e in fills:
        s, t = ranges[e["name"]]
        rows.append(dict(member=e["name"], local_header_offset=e["lho"],
                         range_start=s, range_end=t, method=e["method"],
                         compressed_size=e["csize"], uncompressed_size=e["usize"], crc32="%08x" % e["crc"]))
    write_tsv(a.selection_out, SEL_HEADER, rows)
    ev = []
    for name in EVIDENCE_MEMBERS:
        e = by_name.get(name) or die("evidence member %s missing" % name)
        s, t = ranges[name]
        ev.append(dict(member=name, local_header_offset=e["lho"], range_start=s,
                       range_end=t, method=e["method"],
                       compressed_size=e["csize"], uncompressed_size=e["usize"], crc32="%08x" % e["crc"]))
    write_tsv(a.evidence_out, SEL_HEADER, ev)
    print("derived fills=%d compressed=%d uncompressed=%d"
          % (len(rows), sum(r["compressed_size"] for r in rows),
             sum(r["uncompressed_size"] for r in rows)))


def cmd_compare(a):
    if open(a.derived, "rb").read() != open(a.pinned, "rb").read():
        die("derived table %s differs from pinned %s" % (a.derived, a.pinned))
    print("selection matches pinned table %s" % os.path.basename(a.pinned))


def entry_from_row(r):
    return dict(name=r["member"], flags=0, method=int(r["method"]),
                crc=int(r["crc32"], 16), csize=int(r["compressed_size"]),
                usize=int(r["uncompressed_size"]), lho=int(r["local_header_offset"]))


def find_row(table, member):
    for r in read_tsv(table):
        if r["member"] == member:
            return r
    die("member %s not in %s" % (member, table))


def cmd_extract(a):
    r = find_row(a.table, a.member)
    s, t = int(r["range_start"]), int(r["range_end"])
    check_range_response(a.headers, a.range_file, s, t)
    entry = entry_from_row(r)
    buf = open(a.range_file, "rb").read()
    data = inflate_member(buf, entry)
    if a.member.endswith(".wav"):
        wav_data_chunk(data, a.member)
    tmp = a.out + ".tmp"
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, a.out)


def cmd_check_wav(a):
    r = find_row(a.table, a.member)
    data = open(a.path, "rb").read()
    if len(data) != int(r["uncompressed_size"]):
        die("%s: size mismatch" % a.path)
    if "%08x" % (zlib.crc32(data) & 0xFFFFFFFF) != r["crc32"]:
        die("%s: CRC-32 mismatch" % a.path)
    wav_data_chunk(data, a.member)


def cmd_final_check(a):
    rows = read_tsv(a.selection)
    if a.prune:
        # Remove cached files that are not pinned or fail size/CRC/RIFF, so the
        # fetch loop re-downloads them; missing files are fine here.
        expected = {os.path.join(a.wav_dir, r["member"][len("groove/"):]): r for r in rows}
        removed = kept = 0
        for root, _dirs, files in os.walk(a.wav_dir):
            for fn in files:
                p = os.path.join(root, fn)
                r = expected.get(p)
                ok = False
                if r is not None:
                    data = open(p, "rb").read()
                    ok = (len(data) == int(r["uncompressed_size"]) and
                          "%08x" % (zlib.crc32(data) & 0xFFFFFFFF) == r["crc32"])
                if ok:
                    kept += 1
                else:
                    os.remove(p)
                    removed += 1
                    print("pruned %s" % p)
        print("prune kept=%d removed=%d" % (kept, removed))
        return
    n, total = 0, 0
    for r in rows:
        path = os.path.join(a.wav_dir, r["member"][len("groove/"):])
        if not os.path.exists(path):
            die("missing %s" % path)
        data = open(path, "rb").read()
        if len(data) != int(r["uncompressed_size"]) or \
                "%08x" % (zlib.crc32(data) & 0xFFFFFFFF) != r["crc32"]:
            die("%s fails size/CRC check" % path)
        pcm = wav_data_chunk(data, r["member"])
        if pcm.count(0) == len(pcm):
            die("%s: all-zero PCM" % path)
        n += 1
        total += len(pcm)
    expected = {os.path.join(a.wav_dir, r["member"][len("groove/"):]) for r in rows}
    extra = []
    for root, _dirs, files in os.walk(a.wav_dir):
        for fn in files:
            p = os.path.join(root, fn)
            if p not in expected:
                extra.append(p)
    if extra:
        die("unexpected files in wav dir: %s" % extra[:5])
    print("final_check wav_files=%d pcm_bytes=%d" % (n, total))


def cmd_evidence(a):
    lic = open(os.path.join(a.evidence_dir, "LICENSE"), "rb").read().decode("utf-8")
    if LICENSE_SENTENCE not in lic or "creativecommons.org/licenses/by/4.0" not in lic:
        die("groove/LICENSE does not carry the CC BY 4.0 statement")
    readme = open(os.path.join(a.evidence_dir, "README"), "rb").read().decode("utf-8")
    if "magenta.tensorflow.org/datasets/groove" not in readme:
        die("groove/README does not point at the dataset page")
    with open(os.path.join(a.evidence_dir, "info.csv"), newline="") as f:
        info = list(csv.DictReader(f))
    if len(info) != 1150:
        die("info.csv has %d rows, expected 1150" % len(info))
    fills = {"groove/" + r["audio_filename"] for r in info
             if r["beat_type"] == "fill" and r["audio_filename"]}
    sel = {r["member"] for r in read_tsv(a.selection)}
    if fills != sel:
        die("info.csv fill audio set differs from selection (%d vs %d)"
            % (len(fills), len(sel)))
    print("evidence ok: CC BY 4.0 LICENSE, README, info.csv lists the same %d fill WAVs"
          % len(fills))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-tail"); p.add_argument("--tail", required=True)
    p.add_argument("--headers", required=True)
    p.add_argument("--tail-bytes", type=int, required=True)
    p.set_defaults(fn=cmd_check_tail)
    p = sub.add_parser("check-cd"); p.add_argument("--cd", required=True)
    p.add_argument("--headers", required=True); p.set_defaults(fn=cmd_check_cd)
    p = sub.add_parser("derive"); p.add_argument("--cd", required=True)
    p.add_argument("--selection-out", required=True)
    p.add_argument("--evidence-out", required=True); p.set_defaults(fn=cmd_derive)
    p = sub.add_parser("compare"); p.add_argument("--derived", required=True)
    p.add_argument("--pinned", required=True); p.set_defaults(fn=cmd_compare)
    p = sub.add_parser("extract"); p.add_argument("--table", required=True)
    p.add_argument("--member", required=True); p.add_argument("--headers", required=True)
    p.add_argument("--range-file", required=True); p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_extract)
    p = sub.add_parser("check-wav"); p.add_argument("--table", required=True)
    p.add_argument("--member", required=True); p.add_argument("--path", required=True)
    p.set_defaults(fn=cmd_check_wav)
    p = sub.add_parser("final-check"); p.add_argument("--selection", required=True)
    p.add_argument("--wav-dir", required=True)
    p.add_argument("--prune", action="store_true"); p.set_defaults(fn=cmd_final_check)
    p = sub.add_parser("evidence"); p.add_argument("--evidence-dir", required=True)
    p.add_argument("--selection", required=True); p.set_defaults(fn=cmd_evidence)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
