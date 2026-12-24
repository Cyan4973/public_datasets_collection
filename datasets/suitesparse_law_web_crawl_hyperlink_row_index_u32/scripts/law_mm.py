#!/usr/bin/env python3
"""SuiteSparse LAW web-crawl graphs: Matrix Market row-index streams as little-endian uint32.

Subcommands
  selftest        exercise both decoders on synthetic tar.gz inputs (whole and truncated)
  list            print "<name> <mode> <file> <bytes> <tar_bytes> <etag>" for every pinned graph
  check-download  validate the local tarballs / prefixes against the pins (size, ETag, provenance,
                  tar member, Matrix Market banner, headers, size line)
  build           decoder A (zlib.decompressobj(31) + hand-written tar walker + split/int parse)
  verify          decoder B (gzip.GzipFile + tarfile stream mode + regex parse), independent checks

Pure standard library. Nothing is extracted to disk; every stream is inflated incrementally.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import zlib
from array import array

DATASET_ID = "suitesparse_law_web_crawl_hyperlink_row_index_u32"
SERIES_ID = "law_web_crawl_hyperlink_row_index_u32"
CAP = 12_000_000  # stored entries kept from a prefix graph, then cut back to the last complete column
PART = 8 * 1024 * 1024  # R2 multipart part size used for the "-N" ETags
BANNER = b"%%MatrixMarket matrix coordinate pattern general"

# (suitesparse id, name, n, nnz, mode, file bytes fetched, full tarball bytes, R2 ETag, .mtx member bytes)
# Pins: ssstats.csv 31-Oct-2023 (n, nnz, id) and HEAD on the R2 objects 2026-12-23 (bytes, ETag,
# Last-Modified 2026-11-25); member sizes from the tar header of a 2 MiB range probe.
# mode "whole": the full tarball is fetched and the complete matrix is emitted.
# mode "prefix": only the leading <file bytes> of the tarball are fetched (1.5x the bytes measured to
# hold 12,000,001 entries in a 2 MiB probe, rounded up to whole MiB).
GRAPHS = [
    (2441, "cnr-2000", 325557, 3216152, "whole", 7688540, 7688540,
     "41912f6affef46c55f1a51b1d8976542", 42799153),
    (2442, "in-2004", 1382908, 16917053, "whole", 38564988, 38564988,
     "c0974ba45f15e9704de8dd9cb03f3a58-5", 247441048),
    (2443, "eu-2005", 862664, 19235140, "whole", 47893367, 47893367,
     "747f70159471156d59ac018d77502923-6", 265363513),
    (2449, "webbase-2001", 118142155, 1019903190, "prefix", 46 << 20, 2659847027,
     "3099d4dfb2a5c5e076bc31585e6a2e30-318", 18497838955),
    (2450, "uk-2002", 18520486, 298113762, "prefix", 44 << 20, 761971654,
     "2d2002416521f718d0c3d89c79ea4fbe-91", 5042644981),
    (2451, "indochina-2004", 7414866, 194109311, "prefix", 41 << 20, 470921742,
     "b1abf5771236917c3b59b606f0b239b7-57", 3072872397),
    (2452, "it-2004", 41291594, 1150725436, "prefix", 45 << 20, 2904222202,
     "1acab2e6a636d84fa29066a863ef14da-347", 20241588318),
    (2453, "arabic-2005", 22744080, 639999458, "prefix", 42 << 20, 1602141669,
     "ab5aad2d82b6c5b91153bf1f29752468-191", 10893833669),
    (2454, "sk-2005", 50636154, 1949412601, "prefix", 39 << 20, 4974248982,
     "0dade9b098bd9cb24d7655816a1550da-593", 34382175184),
    (2455, "uk-2005", 39459925, 936364282, "prefix", 44 << 20, 2336896639,
     "ee171fe26ee0aada78573922b2a63a71-279", 16451551195),
]
FIELDS = ("sid", "name", "n", "nnz", "mode", "fetch_bytes", "tar_bytes", "etag", "member_bytes")
PINS = [dict(zip(FIELDS, g)) for g in GRAPHS]


def fatal(msg):
    raise SystemExit("FATAL: " + msg)


def local_file(pin):
    return pin["name"] + (".tar.gz" if pin["mode"] == "whole" else ".prefix.tar.gz")


def sample_name(pin):
    return "%d_%s.u32" % (pin["sid"], pin["name"])


# ----------------------------------------------------------------------------------------------
# Decoder A: zlib inflate + hand-written tar walker + Matrix Market body via split()/int()
# ----------------------------------------------------------------------------------------------
class Inflater:
    """Incremental gzip inflater over a local file; read(n) returns < n bytes only at stream end."""

    def __init__(self, path, allow_truncated):
        self.f = open(path, "rb")
        self.d = zlib.decompressobj(31)
        self.buf = bytearray()
        self.pos = 0
        self.src_done = False
        self.allow_truncated = allow_truncated
        self.truncated = False

    def _fill(self, need):
        while len(self.buf) - self.pos < need and not self.src_done:
            chunk = self.f.read(1 << 20)
            if not chunk:
                self.src_done = True
                if not self.d.eof:
                    if not self.allow_truncated:
                        fatal("gzip stream ends before its end-of-stream marker")
                    self.truncated = True
                break
            if self.d.eof:
                fatal("trailing bytes after the gzip member")
            out = self.d.decompress(chunk)
            if self.d.unused_data:
                fatal("trailing bytes after the gzip member")
            if self.pos:
                del self.buf[: self.pos]
                self.pos = 0
            self.buf += out

    def read(self, n):
        self._fill(n)
        end = min(len(self.buf), self.pos + n)
        out = bytes(self.buf[self.pos:end])
        self.pos = end
        return out

    def close(self):
        self.f.close()


def tar_number(field):
    """Tar numeric field: GNU base-256 (leading 0x80) or NUL/space-terminated octal."""
    if field[0] == 0x80:
        return int.from_bytes(field[1:], "big")
    if field[0] == 0xFF:
        fatal("negative base-256 tar number")
    s = field.split(b"\0", 1)[0].strip(b" ")
    if not s or not re.fullmatch(rb"[0-7]+", s):
        fatal("bad octal tar number %r" % field)
    return int(s, 8)


def tar_find_member(inf, want):
    """Walk tar headers until the first regular file; it must be `want`. Returns its size."""
    longname = None
    for _ in range(64):
        h = inf.read(512)
        if len(h) < 512:
            fatal("tar stream ends before member %s" % want)
        if h == b"\0" * 512:
            fatal("tar end-of-archive before member %s" % want)
        chk = sum(h[:148]) + 256 + sum(h[156:])
        if chk != tar_number(h[148:156]):
            fatal("tar header checksum mismatch")
        typ = h[156:157]
        size = tar_number(h[124:136])
        name = h[:100].split(b"\0", 1)[0]
        if h[257:262] == b"ustar" and h[345:500].strip(b"\0") and h[257:263] == b"ustar\0":
            name = h[345:500].split(b"\0", 1)[0] + b"/" + name
        padded = (size + 511) // 512 * 512
        if typ == b"L":
            longname = inf.read(padded)[:size].split(b"\0", 1)[0]
            continue
        if typ in (b"x", b"g"):
            pax = inf.read(padded)[:size]
            for m in re.finditer(rb"\d+ path=([^\n]*)\n", pax):
                longname = m.group(1)
            continue
        if longname is not None:
            name, longname = longname, None
        if typ == b"5":
            if size:
                inf.read(padded)
            continue
        if typ not in (b"0", b"\0"):
            fatal("unexpected tar member type %r for %r" % (typ, name))
        if name.decode("utf-8", "replace") != want:
            fatal("first regular tar member is %r, expected %s" % (name, want))
        return size
    fatal("too many tar headers before %s" % want)


ENTRY_BODY = re.compile(rb"(?:[1-9][0-9]* [1-9][0-9]*\n)*")


def parse_header_lines(text, pin):
    """text: bytes from member start containing the full comment block and the size line.
    Returns (offset just after the size line, header dict)."""
    lines = []
    pos = 0
    while True:
        nl = text.find(b"\n", pos)
        if nl < 0:
            fatal("Matrix Market header not complete in the first block")
        line = text[pos:nl]
        pos = nl + 1
        if not lines:
            if line.rstrip() != BANNER:
                fatal("%s: banner %r != %r" % (pin["name"], line[:80], BANNER))
        lines.append(line)
        if not line.startswith(b"%"):
            break
    size_line = lines[-1].split()
    comments = lines[:-1]
    hdr = {}
    for c in comments:
        m = re.match(rb"%\s*(name|id|kind|date):\s*(.*?)\s*$", c)
        if m and m.group(1).decode() not in hdr:
            hdr[m.group(1).decode()] = m.group(2).decode("utf-8", "replace")
    if hdr.get("name") != "LAW/" + pin["name"]:
        fatal("%s: header name %r" % (pin["name"], hdr.get("name")))
    if hdr.get("id") != str(pin["sid"]):
        fatal("%s: header id %r != %d" % (pin["name"], hdr.get("id"), pin["sid"]))
    if hdr.get("kind") != "directed graph":
        fatal("%s: header kind %r" % (pin["name"], hdr.get("kind")))
    want = [str(pin["n"]), str(pin["n"]), str(pin["nnz"])]
    if [t.decode() for t in size_line] != want:
        fatal("%s: size line %r != %r" % (pin["name"], size_line, want))
    hdr["comment_lines"] = len(comments)
    return pos, hdr


def iter_mtx_chunks_a(path, pin):
    """Yield (header dict, None) once, then raw entry-body bytes of the .mtx member."""
    inf = Inflater(path, allow_truncated=(pin["mode"] == "prefix"))
    want = "%s/%s.mtx" % (pin["name"], pin["name"])
    size = tar_find_member(inf, want)
    if size != pin["member_bytes"]:
        fatal("%s: member size %d != pinned %d" % (pin["name"], size, pin["member_bytes"]))
    head = inf.read(min(size, 1 << 16))
    off, hdr = parse_header_lines(head, pin)
    yield hdr, None
    remaining = size - len(head)
    if off < len(head):
        yield None, head[off:]
    while remaining > 0:
        chunk = inf.read(min(remaining, 4 << 20))
        if not chunk:
            break
        remaining -= len(chunk)
        yield None, chunk
    member_complete = remaining == 0
    if pin["mode"] == "whole":
        if not member_complete:
            fatal("%s: member truncated" % pin["name"])
        # Drain the rest of the archive (padding, end blocks, any further members) so that the
        # gzip CRC32/ISIZE trailer is checked by zlib.
        while inf.read(1 << 22):
            pass
        if not inf.d.eof:
            fatal("%s: gzip stream incomplete" % pin["name"])
    else:
        if member_complete:
            fatal("%s: prefix unexpectedly holds the whole member" % pin["name"])
    inf.close()


def decode_a(path, pin, out_path, cap=CAP):
    """Decode rows with decoder A, write LE uint32 rows to out_path. Returns stats dict."""
    limit = None if pin["mode"] == "whole" else cap + 1
    n = pin["n"]
    gi = 0           # entries processed
    pc = 0           # previous column
    pr = 0           # previous row in the current column
    col_start = 0    # index of the first entry of the current column
    ppc = 0          # column before the current one
    ncols_seen = 0
    rmin, rmax = None, None
    leftover = b""
    hdr = None
    swap = sys.byteorder != "little"
    tmp = out_path + ".part"
    with open(tmp, "wb") as out:
        for h, chunk in iter_mtx_chunks_a(path, pin):
            if h is not None:
                hdr = h
                continue
            data = leftover + chunk
            cut = data.rfind(b"\n") + 1
            body, leftover = data[:cut], data[cut:]
            if not body:
                continue
            if not ENTRY_BODY.fullmatch(body):
                fatal("%s: malformed entry line near entry %d" % (pin["name"], gi))
            tok = body.split()
            rows = array("I", map(int, tok[0::2]))
            cols = array("I", map(int, tok[1::2]))
            if limit is not None and gi + len(rows) > limit:
                rows = rows[: limit - gi]
                cols = cols[: limit - gi]
            if min(rows) < 1 or max(rows) > n or min(cols) < 1 or max(cols) > n:
                fatal("%s: index out of [1, %d] near entry %d" % (pin["name"], n, gi))
            for r, c in zip(rows, cols):
                if c != pc:
                    if c < pc:
                        fatal("%s: column decreases at entry %d" % (pin["name"], gi))
                    ppc = pc
                    pc = c
                    col_start = gi
                    ncols_seen += 1
                elif r <= pr:
                    fatal("%s: rows not strictly ascending in column %d at entry %d" % (pin["name"], c, gi))
                pr = r
                gi += 1
            lo, hi = min(rows), max(rows)
            rmin = lo if rmin is None else min(rmin, lo)
            rmax = hi if rmax is None else max(rmax, hi)
            if swap:
                rows.byteswap()
            rows.tofile(out)
            if limit is not None and gi >= limit:
                break
        if hdr is None:
            fatal("%s: no header" % pin["name"])
        if pin["mode"] == "whole":
            if leftover:
                fatal("%s: trailing partial line in whole member" % pin["name"])
            if gi != pin["nnz"]:
                fatal("%s: %d entries != size-line nnz %d" % (pin["name"], gi, pin["nnz"]))
            keep = gi
            last_col = pc
            ncols_kept = ncols_seen
        else:
            if gi < cap + 1:
                fatal("%s: prefix holds only %d complete entries; cap %d not reached (enlarge the "
                      "pinned prefix)" % (pin["name"], gi, cap))
            # col_start is the first index of the column holding entry cap+1: every entry before it
            # belongs to a complete column.
            keep = col_start
            if keep < cap // 2:
                fatal("%s: cut at column boundary keeps only %d entries" % (pin["name"], keep))
            last_col = ppc  # the column holding entry cap+1 is always dropped
            ncols_kept = ncols_seen - 1
        out.truncate(keep * 4)
    os.replace(tmp, out_path)
    return {"header": hdr, "entries_kept": keep, "entries_parsed": gi, "last_column_kept": last_col,
            "columns_started_kept": ncols_kept}


# ----------------------------------------------------------------------------------------------
# Decoder B: gzip.GzipFile + tarfile stream mode + regex parse (independent of decoder A)
# ----------------------------------------------------------------------------------------------
PAIR_RE = re.compile(rb"(\d+) (\d+)\n")


def iter_mtx_chunks_b(path, pin):
    """Yield raw bytes of the .mtx member (header included); EOF inside a prefix ends quietly."""
    want = "%s/%s.mtx" % (pin["name"], pin["name"])
    gz = gzip.GzipFile(path, "rb")
    tf = tarfile.open(fileobj=gz, mode="r|")
    member = None
    try:
        for ti in tf:
            if ti.isdir():
                continue
            if not ti.isreg() or ti.name != want:
                fatal("B: first regular member %r != %s" % (ti.name, want))
            member = ti
            break
    except (EOFError, tarfile.ReadError) as exc:
        fatal("B: cannot read tar headers: %s" % exc)
    if member is None:
        fatal("B: member %s missing" % want)
    if member.size != pin["member_bytes"]:
        fatal("B: member size %d != pinned %d" % (member.size, pin["member_bytes"]))
    fobj = tf.extractfile(member)
    got = 0
    try:
        while True:
            chunk = fobj.read(1 << 14)  # small reads: a truncated prefix loses < 16 KiB at its tail
            if not chunk:
                break
            got += len(chunk)
            yield chunk
    except (EOFError, tarfile.ReadError, zlib.error):
        if pin["mode"] != "prefix":
            raise
    if pin["mode"] == "whole":
        if got != member.size:
            fatal("B: member short read")
        rest = gz.read()  # end of archive; GzipFile checks CRC32/ISIZE at EOF
        del rest
    tf.close()
    gz.close()


def decode_b(path, pin, cap=CAP):
    """Return (sha256 hex of the LE uint32 row stream, stats dict) using decoder B."""
    whole = pin["mode"] == "whole"
    n = pin["n"]
    h = hashlib.sha256()
    buf = b""
    header_done = False
    entries = []   # pending (row, col) tuples not yet hashed (prefix mode needs a lookback)
    count = 0
    last_c = 0
    last_r = 0
    run_start = 0
    distinct = set()
    rmin, rmax = 1 << 40, 0
    hashed = 0
    stop = False
    pend_rows = array("I")

    def flush(upto):
        nonlocal hashed, pend_rows
        # hash rows with global index < upto
        k = upto - hashed
        if k <= 0:
            return
        part = pend_rows[:k]
        if sys.byteorder != "little":
            part.byteswap()
        h.update(part.tobytes())
        pend_rows = pend_rows[k:]
        hashed = upto

    for chunk in iter_mtx_chunks_b(path, pin):
        buf += chunk
        if not header_done:
            if len(buf) < (1 << 16) and b"\n\n" not in buf:
                # need enough bytes for the whole comment block + size line
                lines = buf.split(b"\n")
                if not any(l and not l.startswith(b"%") for l in lines[:-1]):
                    continue
            lines_end = 0
            first = True
            while True:
                nl = buf.find(b"\n", lines_end)
                if nl < 0:
                    fatal("B: header incomplete")
                line = buf[lines_end:nl]
                lines_end = nl + 1
                if first:
                    if line.strip() != BANNER:
                        fatal("B: banner mismatch")
                    first = False
                    continue
                if line.startswith(b"%"):
                    continue
                if line.split() != [str(pin["n"]).encode(), str(pin["n"]).encode(), str(pin["nnz"]).encode()]:
                    fatal("B: size line mismatch %r" % line)
                break
            buf = buf[lines_end:]
            header_done = True
        cut = buf.rfind(b"\n") + 1
        body, buf = buf[:cut], buf[cut:]
        pairs = PAIR_RE.findall(body)
        if len(pairs) != body.count(b"\n") or sum(len(a) + len(b) + 2 for a, b in pairs) != len(body):
            fatal("B: malformed entry body near entry %d" % count)
        for a, b in pairs:
            r = int(a)
            c = int(b)
            if not (1 <= r <= n and 1 <= c <= n):
                fatal("B: index out of range at entry %d" % count)
            if c < last_c:
                fatal("B: column order violation at entry %d" % count)
            if c == last_c and r <= last_r:
                fatal("B: duplicate / non-ascending row at entry %d" % count)
            if c != last_c:
                run_start = count
                last_c = c
            if not whole and count == cap:
                stop = True
                break
            last_r = r
            pend_rows.append(r)
            if len(distinct) < 1000:
                distinct.add(r)
            if r < rmin:
                rmin = r
            if r > rmax:
                rmax = r
            count += 1
        if stop:
            break
        # rows before the current column's start can never be cut away -> hash them
        flush(run_start if not whole else count)
    if whole:
        if buf:
            fatal("B: trailing partial line")
        if count != pin["nnz"]:
            fatal("B: %d entries != nnz %d" % (count, pin["nnz"]))
        keep = count
    else:
        if not stop:
            fatal("B: prefix does not reach cap+1 entries (%d)" % count)
        keep = run_start  # entry index cap starts or continues the column beginning at run_start
    # min/max/distinct must refer to kept rows only: recompute over the retained tail
    if keep < count:
        pend_rows = pend_rows[: keep - hashed]
    flush(keep)
    return h.hexdigest(), {"entries": keep, "distinct_ge": len(distinct)}


# ----------------------------------------------------------------------------------------------
# helpers shared by build / verify
# ----------------------------------------------------------------------------------------------
def md5_etag(path):
    """R2/S3 ETag: plain MD5 for single-part objects, MD5 of 8 MiB part digests + '-N' otherwise."""
    parts = []
    whole = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(PART)
            if not b:
                break
            whole.update(b)
            parts.append(hashlib.md5(b).digest())
    if len(parts) <= 1:
        return whole.hexdigest(), whole.hexdigest() + "-1"
    return hashlib.md5(b"".join(parts)).hexdigest() + "-%d" % len(parts), None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 22)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_provenance(downloads):
    p = os.path.join(downloads, "prefix_provenance.tsv")
    out = {}
    if os.path.exists(p):
        for line in open(p):
            f = line.rstrip("\n").split("\t")
            if len(f) == 4:
                out[f[0]] = f
    return out


def check_download(downloads, only=None):
    prov = read_provenance(downloads)
    for pin in PINS:
        if only and pin["name"] != only:
            continue
        path = os.path.join(downloads, local_file(pin))
        if not os.path.exists(path):
            fatal("missing %s" % path)
        size = os.path.getsize(path)
        if size != pin["fetch_bytes"]:
            fatal("%s: %d bytes != pinned %d" % (local_file(pin), size, pin["fetch_bytes"]))
        if pin["mode"] == "whole":
            etag, alt = md5_etag(path)
            if pin["etag"] not in (etag, alt):
                fatal("%s: ETag %s != pinned %s" % (pin["name"], etag, pin["etag"]))
        else:
            f = prov.get(pin["name"])
            if not f or f[1] != pin["etag"] or f[2] != str(pin["tar_bytes"]) or f[3] != str(pin["fetch_bytes"]):
                fatal("%s: prefix provenance %r does not match pins (etag/total/bytes)" % (pin["name"], f))
        # structural probe: tar member, banner, headers, size line, first entry lines
        gen = iter_mtx_chunks_a_probe(path, pin)
        print("check_ok %s mode=%s bytes=%d header_id=%s" % (pin["name"], pin["mode"], size, gen["id"]))


def iter_mtx_chunks_a_probe(path, pin):
    inf = Inflater(path, allow_truncated=True)
    want = "%s/%s.mtx" % (pin["name"], pin["name"])
    msize = tar_find_member(inf, want)
    if msize != pin["member_bytes"]:
        fatal("%s: member size %d != pinned %d" % (pin["name"], msize, pin["member_bytes"]))
    head = inf.read(1 << 16)
    off, hdr = parse_header_lines(head, pin)
    body = head[off: head.rfind(b"\n") + 1]
    if not body or not ENTRY_BODY.fullmatch(body):
        fatal("%s: first entry lines malformed" % pin["name"])
    inf.close()
    return hdr


# ----------------------------------------------------------------------------------------------
def cmd_build(a):
    cap = a.cap
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    pins = [p for p in PINS if not a.only or p["name"] in a.only.split(",")]
    expected = {sample_name(p) for p in pins}
    for f in os.listdir(sdir):
        if f not in expected:
            os.remove(os.path.join(sdir, f))
    rows = []
    stats = {"dataset_id": DATASET_ID, "cap_entries": cap, "graphs": []}
    for pin in sorted(pins, key=lambda p: p["sid"]):
        src = os.path.join(a.downloads, local_file(pin))
        out = os.path.join(sdir, sample_name(pin))
        st = decode_a(src, pin, out, cap)
        nbytes = os.path.getsize(out)
        # min/max from the stored dtype, streamed
        vmin, vmax = 1 << 40, -1
        with open(out, "rb") as f:
            while True:
                b = f.read(1 << 24)
                if not b:
                    break
                v = array("I")
                v.frombytes(b)
                if sys.byteorder != "little":
                    v.byteswap()
                vmin = min(vmin, min(v))
                vmax = max(vmax, max(v))
        sha = sha256_file(out)
        rel = os.path.relpath(out, a.data_root)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": nbytes, "value_count": nbytes // 4,
            "suitesparse_id": pin["sid"], "matrix": "LAW/" + pin["name"], "order": pin["n"],
            "nnz_total": pin["nnz"], "mode": pin["mode"],
            "coverage": "complete matrix" if pin["mode"] == "whole" else "leading complete columns",
            "last_column_kept": st["last_column_kept"], "min": vmin, "max": vmax, "sha256": sha,
        })
        g = {"name": pin["name"], "id": pin["sid"], "mode": pin["mode"], "n": pin["n"], "nnz": pin["nnz"],
             "entries_kept": st["entries_kept"], "entries_parsed": st["entries_parsed"],
             "last_column_kept": st["last_column_kept"], "columns_started_kept": st["columns_started_kept"],
             "fraction_of_matrix": round(st["entries_kept"] / pin["nnz"], 6),
             "min": vmin, "max": vmax, "source_bytes": os.path.getsize(src),
             "source_sha256": sha256_file(src), "sample_sha256": sha,
             "zlib6_ratio_first_16MiB": None, "header": st["header"]}
        with open(out, "rb") as f:
            head = f.read(16 << 20)
        g["zlib6_ratio_first_16MiB"] = round(len(head) / len(zlib.compress(head, 6)), 4)
        stats["graphs"].append(g)
        print("built %s mode=%s kept=%d parsed=%d last_col=%d min=%d max=%d" % (
            pin["name"], pin["mode"], st["entries_kept"], st["entries_parsed"], st["last_column_kept"], vmin, vmax))
        sys.stdout.flush()
    stats["sample_count"] = len(rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    with open(a.index + ".part", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".part", a.index)
    with open(a.stats + ".part", "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    os.replace(a.stats + ".part", a.stats)
    print("build_ok samples=%d values=%d bytes=%d" % (len(rows), stats["total_values"], stats["total_bytes"]))


def manifest_totals(path):
    txt = open(path).read()
    m1 = re.findall(r"^sample_count\s*=\s*(\d+)", txt, re.M)
    m2 = re.findall(r"^total_size_bytes\s*=\s*(\d+)", txt, re.M)
    if len(m1) != 1 or len(m2) != 1:
        fatal("manifest must declare exactly one sample_count / total_size_bytes")
    return int(m1[0]), int(m2[0])


def cmd_verify(a):
    cap = a.cap
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    pins = [p for p in PINS if not a.only or p["name"] in a.only.split(",")]
    idx = [json.loads(l) for l in open(a.index)]
    stats = json.load(open(a.stats))
    if len(idx) != len(pins):
        fatal("index has %d rows, expected %d" % (len(idx), len(pins)))
    present = sorted(os.listdir(sdir))
    if present != sorted(sample_name(p) for p in pins):
        fatal("sample directory content mismatch: %r" % present)
    hashes = set()
    total_bytes = 0
    total_vals = 0
    by_name = {g["name"]: g for g in stats["graphs"]}
    for pin, row in zip(sorted(pins, key=lambda p: p["sid"]), idx):
        out = os.path.join(sdir, sample_name(pin))
        exp_rel = os.path.relpath(out, a.data_root)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("sample_path", exp_rel),
                     ("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"),
                     ("element_size_bytes", 4), ("suitesparse_id", pin["sid"]), ("mode", pin["mode"])):
            if row.get(k) != v:
                fatal("index %s: %s=%r != %r" % (pin["name"], k, row.get(k), v))
        size = os.path.getsize(out)
        if size != row["sample_size_bytes"] or size % 4 or size // 4 != row["value_count"]:
            fatal("%s: sample size/value_count mismatch" % pin["name"])
        src = os.path.join(a.downloads, local_file(pin))
        sha_b, st = decode_b(src, pin, cap)
        sha_file = sha256_file(out)
        if sha_b != sha_file or sha_file != row["sha256"]:
            fatal("%s: decoder B stream sha256 %s != sample %s / index %s" % (pin["name"], sha_b, sha_file, row["sha256"]))
        if st["entries"] != row["value_count"]:
            fatal("%s: decoder B kept %d != index %d" % (pin["name"], st["entries"], row["value_count"]))
        if pin["mode"] == "whole" and row["value_count"] != pin["nnz"]:
            fatal("%s: whole graph must keep all %d entries" % (pin["name"], pin["nnz"]))
        if pin["mode"] == "prefix" and not (cap // 2 <= row["value_count"] <= cap):
            fatal("%s: prefix sample holds %d entries, outside [cap/2, cap]" % (pin["name"], row["value_count"]))
        if st["distinct_ge"] < 100:
            fatal("%s: fewer than 100 distinct values" % pin["name"])
        # stored-dtype min/max and per-column structure re-checked from the sample bytes alone
        vmin, vmax = 1 << 40, -1
        resets = 0
        prev = 0
        with open(out, "rb") as f:
            while True:
                b = f.read(1 << 24)
                if not b:
                    break
                v = array("I")
                v.frombytes(b)
                if sys.byteorder != "little":
                    v.byteswap()
                vmin = min(vmin, min(v))
                vmax = max(vmax, max(v))
                for x in v:
                    if x <= prev:
                        resets += 1
                    prev = x
        if vmin != row["min"] or vmax != row["max"]:
            fatal("%s: min/max %d/%d != index %r/%r" % (pin["name"], vmin, vmax, row["min"], row["max"]))
        if vmin < 1 or vmax > pin["n"]:
            fatal("%s: stored values outside [1, n]" % pin["name"])
        # each value occurs at most once per column, and every non-ascending step starts a column,
        # so the top-value share is <= (resets + 1) / N.
        fill_bound = (resets + 1) / row["value_count"]
        if fill_bound >= 0.80:
            fatal("%s: top-value fill bound %.3f >= 0.80" % (pin["name"], fill_bound))
        if vmax - vmin < 1000:
            fatal("%s: degenerate value range" % pin["name"])
        g = by_name.get(pin["name"])
        if not g or g["entries_kept"] != row["value_count"] or g["sample_sha256"] != sha_file:
            fatal("%s: ingest_stats.json mismatch" % pin["name"])
        if sha_file in hashes:
            fatal("%s: duplicate sample" % pin["name"])
        hashes.add(sha_file)
        total_bytes += size
        total_vals += row["value_count"]
        print("verified %s values=%d min=%d max=%d run_resets=%d fill_bound=%.4f sha256=%s" % (
            pin["name"], row["value_count"], vmin, vmax, resets, fill_bound, sha_file[:16]))
        sys.stdout.flush()
    if a.manifest:
        mc, mb = manifest_totals(a.manifest)
        if mc != len(idx) or mb != total_bytes:
            fatal("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (mc, mb, len(idx), total_bytes))
    if stats.get("total_bytes") != total_bytes or stats.get("sample_count") != len(idx):
        fatal("ingest_stats totals mismatch")
    print("verify_ok samples=%d values=%d bytes=%d" % (len(idx), total_vals, total_bytes))


# ----------------------------------------------------------------------------------------------
def synth_tar_gz(path, name, n, entries, dir_entry=True, gnu=True, extra_header=b""):
    body = (BANNER + b"\n%---\n% name: LAW/" + name.encode() + b"\n% id: 9\n% kind: directed graph\n"
            + extra_header + b"%---\n" + ("%d %d %d\n" % (n, n, len(entries))).encode()
            + b"".join(b"%d %d\n" % (r, c) for r, c in entries))
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w", format=tarfile.GNU_FORMAT if gnu else tarfile.USTAR_FORMAT) as tf:
        if dir_entry:
            ti = tarfile.TarInfo(name + "/")
            ti.type = tarfile.DIRTYPE
            tf.addfile(ti)
        ti = tarfile.TarInfo("%s/%s.mtx" % (name, name))
        ti.size = len(body)
        tf.addfile(ti, io.BytesIO(body))
    raw = gzip.compress(bio.getvalue(), 6)
    with open(path, "wb") as f:
        f.write(raw)
    return len(body), raw


def synth_entries(n, ncols, seed):
    import random
    rnd = random.Random(seed)
    ent = []
    for c in range(1, ncols + 1):
        k = rnd.randint(0, 12)
        rows = sorted(rnd.sample(range(1, n + 1), k))
        ent.extend((r, c) for r in rows)
    return ent


def expect_fail(fn, label):
    try:
        fn()
    except SystemExit as e:
        if str(e).startswith("FATAL"):
            return
        raise
    raise AssertionError("expected failure: " + label)


def cmd_selftest(_a):
    global PINS
    saved = PINS
    with tempfile.TemporaryDirectory() as td:
        # tar base-256 / octal number parsing
        assert tar_number(b"\x80" + (20241588318).to_bytes(11, "big")) == 20241588318
        assert tar_number(b"00000000017\0") == 15
        n = 5000
        ent = synth_entries(n, 4000, 1)
        p_whole = os.path.join(td, "g.tar.gz")
        msize, raw = synth_tar_gz(p_whole, "g", n, ent)
        pin = {"sid": 9, "name": "g", "n": n, "nnz": len(ent), "mode": "whole", "fetch_bytes": len(raw),
               "tar_bytes": len(raw), "etag": "", "member_bytes": msize}
        out = os.path.join(td, "g.u32")
        st = decode_a(p_whole, pin, out)
        rows = array("I")
        rows.frombytes(open(out, "rb").read())
        assert list(rows) == [r for r, _ in ent], "whole decode mismatch"
        sha_b, stb = decode_b(p_whole, pin)
        assert sha_b == sha256_file(out) and stb["entries"] == len(ent)
        # truncated prefix with a small cap: both decoders must cut at the same column boundary
        cap = 9000
        exp_cut = None
        cols_before = [c for _, c in ent]
        c_at = cols_before[cap]
        exp_cut = cols_before.index(c_at)
        for frac in (0.75, 0.9):
            p_pre = os.path.join(td, "gp.tar.gz")
            with open(p_pre, "wb") as f:
                f.write(raw[: int(len(raw) * frac)])
            pin_p = dict(pin, mode="prefix", fetch_bytes=int(len(raw) * frac))
            out_p = os.path.join(td, "gp.u32")
            st = decode_a(p_pre, pin_p, out_p, cap=cap)
            rp = array("I")
            rp.frombytes(open(out_p, "rb").read())
            assert st["entries_kept"] == exp_cut == len(rp), (st, exp_cut)
            assert list(rp) == [r for r, _ in ent[:exp_cut]]
            sha_b, stb = decode_b(p_pre, pin_p, cap=cap)
            assert sha_b == sha256_file(out_p) and stb["entries"] == exp_cut, (stb, exp_cut)
        # prefix too short for the cap
        with open(p_pre, "wb") as f:
            f.write(raw[: len(raw) // 4])
        expect_fail(lambda: decode_a(p_pre, dict(pin, mode="prefix"), out_p, cap=cap), "short prefix A")
        expect_fail(lambda: decode_b(p_pre, dict(pin, mode="prefix"), cap=cap), "short prefix B")
        # whole file truncated must fail
        expect_fail(lambda: decode_a(p_pre, pin, out_p), "truncated whole A")
        # structure violations
        bad_sets = {
            "col_decrease": ent[:100] + [(1, 1)] + ent[100:],
            "row_dup": ent[:50] + [ent[49]] + ent[50:],
            "row_oob": ent[:10] + [(n + 1, ent[9][1])] + ent[10:],
        }
        for label, be in bad_sets.items():
            pb = os.path.join(td, "b.tar.gz")
            ms, rb = synth_tar_gz(pb, "g", n, be)
            pbin = dict(pin, nnz=len(be), member_bytes=ms, fetch_bytes=len(rb))
            expect_fail(lambda: decode_a(pb, pbin, out_p), label + " A")
            expect_fail(lambda: decode_b(pb, pbin), label + " B")
        # wrong header id, wrong banner, ustar without dir entry still decodes
        pb = os.path.join(td, "b.tar.gz")
        ms, rb = synth_tar_gz(pb, "g", n, ent, dir_entry=False, gnu=False)
        decode_a(pb, dict(pin, member_bytes=ms), out_p)
        expect_fail(lambda: decode_a(pb, dict(pin, member_bytes=ms, sid=8), out_p), "id mismatch")
        expect_fail(lambda: decode_a(pb, dict(pin, member_bytes=ms + 1), out_p), "member size mismatch")
        # ETag helper
        blob = os.path.join(td, "blob")
        with open(blob, "wb") as f:
            f.write(os.urandom(PART + 100))
        et, _ = md5_etag(blob)
        d1 = hashlib.md5(open(blob, "rb").read()[:PART]).digest()
        d2 = hashlib.md5(open(blob, "rb").read()[PART:]).digest()
        assert et == hashlib.md5(d1 + d2).hexdigest() + "-2"
    PINS = saved
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    sp.add_parser("list")
    c = sp.add_parser("check-download")
    c.add_argument("--downloads", required=True)
    c.add_argument("--name")
    for name in ("build", "verify"):
        b = sp.add_parser(name)
        b.add_argument("--downloads", required=True)
        b.add_argument("--samples-dir", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--stats", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--cap", type=int, default=CAP, help=argparse.SUPPRESS)
        b.add_argument("--only", help=argparse.SUPPRESS)
        if name == "verify":
            b.add_argument("--manifest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest(a)
    elif a.cmd == "list":
        for p in PINS:
            print(p["name"], p["mode"], local_file(p), p["fetch_bytes"], p["tar_bytes"], p["etag"])
    elif a.cmd == "check-download":
        check_download(a.downloads, a.name)
    elif a.cmd == "build":
        cmd_build(a)
    else:
        cmd_verify(a)


if __name__ == "__main__":
    main()
