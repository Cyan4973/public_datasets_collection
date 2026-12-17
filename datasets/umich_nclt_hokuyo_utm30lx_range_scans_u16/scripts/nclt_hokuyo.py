#!/usr/bin/env python3
"""Download-validation and build helper for umich_nclt_hokuyo_utm30lx_range_scans_u16.

Pure standard library. Network I/O is done by download.sh with curl; this tool
only parses local files.

Source format (publisher's read_hokuyo_30m.py, nclt.pdf): the first member of
each NCLT session tarball <date>_hokuyo.tar.gz is <date>/hokuyo_30m.bin, a
sequence of 2,170-byte scan records: little-endian uint64 utime (microseconds)
followed by 1,081 little-endian uint16 range codes (range_m = code*0.005-100,
beams -135..+135 degrees in 0.25 degree steps). A trailing partial record is
ignored.

Window rule (fixed): total_scans = member_bytes // 2170;
start_scan = total_scans // 2 - WINDOW_SCANS // 2; the window is the
WINDOW_SCANS consecutive complete scans [start_scan, start_scan+WINDOW_SCANS),
i.e. centred on the middle scan of the session log. Bytes of the decompressed
tar stream needed: 512 + (start_scan + WINDOW_SCANS) * 2170.

Subcommands:
  self-test
  plan        --member-bytes M --tar-bytes T            -> prints need/start/guess
  check-headers --headers H --start S --size T --etag E [--status 206]
  coverage    --prefix P --session D --member-bytes M   -> exit 0 covered, 10 not yet
  finalize    --prefix P --session D --member-bytes M --tar-bytes T --etag E --receipt R
  check-receipt --prefix P --receipt R --session D --member-bytes M
  build       --sessions TSV --downloads DIR --samples DIR --index FILE --stats FILE --dataset-id ID
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import struct
import sys
import tarfile
import zlib

BEAMS = 1081
REC = 8 + 2 * BEAMS  # 2170
WINDOW_SCANS = 16000
TAR_BLOCK = 512
NO_RETURN = 20000
CODE_MIN = 20000  # range 0 m; negative ranges are impossible
CODE_MAX = 40000  # +100 m, documented lattice ceiling
GAP_US = 37538  # 1.5 x nominal 25,025 us scan period
CHUNK = 4096
PRIMARY_SERIES = "hokuyo_utm30lx_range_code_u16"
AUX_SERIES = "hokuyo_scan_utime_u64"


def die(msg: str, code: int = 1) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def window(member_bytes: int) -> tuple[int, int, int]:
    window_scans = WINDOW_SCANS
    total = member_bytes // REC
    if total < window_scans:
        die(f"member has only {total} scans < window {window_scans}")
    start = total // 2 - window_scans // 2
    need = TAR_BLOCK + (start + window_scans) * REC
    return total, start, need


def parse_tar_header(block: bytes, session: str, member_bytes: int) -> None:
    if len(block) < TAR_BLOCK:
        die("tar header truncated")
    name = block[0:100].split(b"\0", 1)[0].decode("ascii", "replace")
    prefix = block[345:500].split(b"\0", 1)[0].decode("ascii", "replace") if block[257:262] == b"ustar" else ""
    full = f"{prefix}/{name}" if prefix else name
    expected = f"{session}/hokuyo_30m.bin"
    if full != expected:
        die(f"first tar member is {full!r}, expected {expected!r}")
    if block[156:157] not in (b"0", b"\0"):
        die(f"first tar member typeflag {block[156:157]!r} is not a regular file")
    size = int(block[124:136].strip(b"\0 ") or b"0", 8)
    if size != member_bytes:
        die(f"member size {size} != pinned {member_bytes}")
    stored = int(block[148:156].strip(b"\0 ") or b"0", 8)
    calc = sum(block[:148]) + 8 * 32 + sum(block[156:512])
    if stored != calc:
        die(f"tar header checksum mismatch stored={stored} computed={calc}")


class Streamer:
    """Feed a gzip prefix in CHUNK-byte steps; keep only requested output ranges."""

    def __init__(self, path: str):
        self.path = path

    def run(self, need: int, keep_from: int | None = None, keep_to: int | None = None):
        """Return (covered, min_prefix_bytes, header_bytes, kept_bytes, total_out)."""
        d = zlib.decompressobj(31)
        out_pos = 0
        header = bytearray()
        kept = bytearray()
        min_prefix = None
        consumed = 0
        with open(self.path, "rb") as fh:
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    break
                consumed += len(chunk)
                data = d.decompress(chunk)
                if d.unused_data:
                    die("gzip member ended inside the prefix (unexpected for a 100+ MB tarball)")
                if data:
                    if len(header) < TAR_BLOCK:
                        header += data[: TAR_BLOCK - len(header)]
                    if keep_from is not None:
                        lo = max(keep_from, out_pos)
                        hi = min(keep_to, out_pos + len(data))
                        if hi > lo:
                            kept += data[lo - out_pos: hi - out_pos]
                    out_pos += len(data)
                if out_pos >= need and min_prefix is None:
                    min_prefix = consumed
                    break
        return min_prefix is not None, min_prefix, bytes(header), bytes(kept), out_pos


def scan_window(raw: bytes, start_scan: int) -> dict:
    """Validate a window of scan records and return stats (used by finalize and build)."""
    n = len(raw) // REC
    if n * REC != len(raw) or n != WINDOW_SCANS:
        die(f"window has {len(raw)} bytes, expected {WINDOW_SCANS * REC}")
    codes_fmt = f"<{BEAMS}H"
    prev_t = None
    gaps = 0
    max_step = 0
    min_step = None
    no_return = 0
    lo, hi = 65535, 0
    identical = 0
    prev_codes = None
    zero_diff = 0
    for i in range(n):
        off = i * REC
        t = struct.unpack_from("<Q", raw, off)[0]
        codes = struct.unpack_from(codes_fmt, raw, off + 8)
        if prev_t is not None:
            step = t - prev_t
            if step <= 0:
                die(f"utime not strictly increasing at window scan {i} (scan {start_scan + i})")
            if step > GAP_US:
                gaps += 1
            max_step = max(max_step, step)
            min_step = step if min_step is None else min(min_step, step)
        prev_t = t
        c_lo = min(codes)
        c_hi = max(codes)
        if c_lo < CODE_MIN or c_hi > CODE_MAX:
            die(f"range code outside [{CODE_MIN},{CODE_MAX}] at window scan {i}: {c_lo}..{c_hi}")
        lo = min(lo, c_lo)
        hi = max(hi, c_hi)
        no_return += codes.count(NO_RETURN)
        if prev_codes is not None and codes == prev_codes:
            identical += 1
        prev = codes[0]
        for c in codes[1:]:
            if c == prev:
                zero_diff += 1
            prev = c
        prev_codes = codes
    values = n * BEAMS
    return {
        "scans": n,
        "utime_first": struct.unpack_from("<Q", raw, 0)[0],
        "utime_last": prev_t,
        "min_step_us": min_step,
        "max_step_us": max_step,
        "gap_count": gaps,
        "code_min": lo,
        "code_max": hi,
        "no_return_count": no_return,
        "no_return_fraction": round(no_return / values, 6),
        "identical_consecutive_scans": identical,
        "zero_beam_diff_fraction": round(zero_diff / (n * (BEAMS - 1)), 6),
    }


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    total, start, need = window(a.member_bytes)
    frac = need / (TAR_BLOCK + a.member_bytes)
    # First request: 0.75 x the uncompressed fraction (the hokuyo_30m member is
    # ~80-85% of the compressed tarball and session starts compress best);
    # download.sh then extends in fixed steps until the window is covered.
    guess = min(a.tar_bytes, max(4 << 20, int(a.tar_bytes * 0.75 * frac)))
    print(f"{total} {start} {need} {guess}")


def cmd_check_headers(a) -> None:
    text = open(a.headers, "rb").read().decode("latin-1")
    blocks = [b for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]
    if not blocks:
        die("no response headers")
    lines = blocks[-1].split("\n")
    status = lines[0].split()
    if len(status) < 2 or status[1] != str(a.status):
        die(f"HTTP status {lines[0]!r}, expected {a.status}")
    hdr = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    cr = hdr.get("content-range", "")
    if not cr.startswith(f"bytes {a.start}-") or not cr.endswith(f"/{a.size}"):
        die(f"Content-Range {cr!r} does not start at {a.start} with total {a.size}")
    if hdr.get("etag") != a.etag:
        die(f"ETag {hdr.get('etag')!r} != pinned {a.etag!r}")
    print(f"headers_ok start={a.start} content_range={cr!r}")


def cmd_coverage(a) -> None:
    total, start, need = window(a.member_bytes)
    covered, min_prefix, header, _, out = Streamer(a.prefix).run(need)
    if len(header) >= TAR_BLOCK:
        parse_tar_header(header, a.session, a.member_bytes)
    if covered:
        print(f"covered session={a.session} need={need} min_prefix={min_prefix} file={os.path.getsize(a.prefix)}")
        return
    print(f"not_covered session={a.session} need={need} decompressed={out} file={os.path.getsize(a.prefix)}")
    sys.exit(10)


def cmd_finalize(a) -> None:
    total, start, need = window(a.member_bytes)
    lo = TAR_BLOCK + start * REC
    covered, min_prefix, header, kept, _ = Streamer(a.prefix).run(need, lo, need)
    if not covered:
        die("prefix does not cover the window")
    parse_tar_header(header, a.session, a.member_bytes)
    stats = scan_window(kept, start)
    size = os.path.getsize(a.prefix)
    if size < min_prefix:
        die("internal: prefix shorter than min_prefix")
    if size > min_prefix:
        with open(a.prefix, "r+b") as fh:
            fh.truncate(min_prefix)
    receipt = {
        "session": a.session,
        "url_tar_bytes": a.tar_bytes,
        "etag": a.etag,
        "member": f"{a.session}/hokuyo_30m.bin",
        "member_bytes": a.member_bytes,
        "total_scans": total,
        "start_scan": start,
        "window_scans": WINDOW_SCANS,
        "needed_uncompressed_bytes": need,
        "prefix_bytes": min_prefix,
        "prefix_sha256": sha256_file(a.prefix),
        "fetched_bytes_before_trim": size,
        "window_stats": stats,
    }
    tmp = a.receipt + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(receipt, fh, indent=1, sort_keys=True)
    os.replace(tmp, a.receipt)
    print(f"finalized session={a.session} prefix_bytes={min_prefix} trimmed={size - min_prefix} "
          f"no_return={stats['no_return_fraction']} gaps={stats['gap_count']} codes={stats['code_min']}..{stats['code_max']}")


def cmd_check_receipt(a) -> None:
    r = json.load(open(a.receipt))
    total, start, need = window(a.member_bytes)
    if r.get("session") != a.session or r.get("start_scan") != start or r.get("needed_uncompressed_bytes") != need:
        die("receipt does not match the current window rule")
    if os.path.getsize(a.prefix) != r["prefix_bytes"]:
        die("prefix size != receipt")
    if sha256_file(a.prefix) != r["prefix_sha256"]:
        die("prefix sha256 != receipt")
    print(f"receipt_ok session={a.session} prefix_bytes={r['prefix_bytes']}")


def read_sessions(path: str) -> list[dict]:
    rows = []
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def cmd_build(a) -> None:
    sessions = read_sessions(a.sessions)
    prim_dir = os.path.join(a.samples, PRIMARY_SERIES)
    aux_dir = os.path.join(a.samples, AUX_SERIES)
    os.makedirs(prim_dir, exist_ok=True)
    os.makedirs(aux_dir, exist_ok=True)
    data_root = os.path.dirname(os.path.dirname(os.path.abspath(a.samples)))
    rows = []
    stats_all = []
    for s in sessions:
        date = s["session"]
        member_bytes = int(s["member_bytes"])
        prefix = os.path.join(a.downloads, f"{date}_hokuyo.prefix.tar.gz")
        receipt = json.load(open(os.path.join(a.downloads, f"{date}_hokuyo.receipt.json")))
        if os.path.getsize(prefix) != receipt["prefix_bytes"] or sha256_file(prefix) != receipt["prefix_sha256"]:
            die(f"{date}: prefix does not match receipt")
        if s.get("prefix_sha256") and s["prefix_sha256"] != receipt["prefix_sha256"]:
            die(f"{date}: prefix sha256 differs from the pinned value in sessions.tsv")
        total, start, need = window(member_bytes)
        lo = TAR_BLOCK + start * REC
        covered, _, header, kept, _ = Streamer(prefix).run(need, lo, need)
        if not covered:
            die(f"{date}: prefix does not cover the window")
        parse_tar_header(header, date, member_bytes)
        st = scan_window(kept, start)
        codes = bytearray(WINDOW_SCANS * BEAMS * 2)
        utimes = bytearray(WINDOW_SCANS * 8)
        mv = memoryview(kept)
        for i in range(WINDOW_SCANS):
            off = i * REC
            utimes[i * 8:(i + 1) * 8] = mv[off:off + 8]
            codes[i * BEAMS * 2:(i + 1) * BEAMS * 2] = mv[off + 8:off + REC]
        if sys.byteorder != "little":
            die("big-endian host not supported")
        p_path = os.path.join(prim_dir, f"{date}.bin")
        u_path = os.path.join(aux_dir, f"{date}.bin")
        with open(p_path, "wb") as fh:
            fh.write(codes)
        with open(u_path, "wb") as fh:
            fh.write(utimes)
        common = {
            "session": date,
            "source_member": f"{date}/hokuyo_30m.bin",
            "member_bytes": member_bytes,
            "total_scans": total,
            "start_scan": start,
            "window_scans": WINDOW_SCANS,
            "prefix_sha256": receipt["prefix_sha256"],
            "utime_first": st["utime_first"],
            "utime_last": st["utime_last"],
        }
        rows.append({
            "dataset_id": a.dataset_id, "series_id": PRIMARY_SERIES,
            "sample_path": os.path.relpath(p_path, data_root),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(codes),
            "value_count": WINDOW_SCANS * BEAMS, "sample_shape": [WINDOW_SCANS, BEAMS],
            "sample_axes": ["scan", "beam"],
            "min": st["code_min"], "max": st["code_max"],
            "no_return_count": st["no_return_count"], "no_return_fraction": st["no_return_fraction"],
            "identical_consecutive_scans": st["identical_consecutive_scans"],
            "zero_beam_diff_fraction": st["zero_beam_diff_fraction"],
            "gap_count": st["gap_count"], "min_step_us": st["min_step_us"], "max_step_us": st["max_step_us"],
            "sha256": hashlib.sha256(codes).hexdigest(), **common,
        })
        rows.append({
            "dataset_id": a.dataset_id, "series_id": AUX_SERIES,
            "sample_path": os.path.relpath(u_path, data_root),
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(utimes),
            "value_count": WINDOW_SCANS, "sample_shape": [WINDOW_SCANS], "sample_axes": ["scan"],
            "min": st["utime_first"], "max": st["utime_last"],
            "sha256": hashlib.sha256(utimes).hexdigest(), **common,
        })
        stats_all.append({"session": date, **st, "total_scans": total, "start_scan": start})
        print(f"{date}: scans {start}..{start + WINDOW_SCANS - 1} of {total}; no_return={st['no_return_fraction']:.3f} "
              f"identical={st['identical_consecutive_scans']} gaps={st['gap_count']} codes={st['code_min']}..{st['code_max']}")
    fills = sorted(x["no_return_fraction"] for x in stats_all)
    median_fill = fills[len(fills) // 2] if len(fills) % 2 else (fills[len(fills) // 2 - 1] + fills[len(fills) // 2]) / 2
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    tmp = a.index + ".tmp"
    with open(tmp, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, a.index)
    summary = {
        "sessions": len(stats_all),
        "window_scans": WINDOW_SCANS,
        "primary_bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == PRIMARY_SERIES),
        "aux_bytes": sum(r["sample_size_bytes"] for r in rows if r["series_id"] == AUX_SERIES),
        "median_no_return_fraction": median_fill,
        "max_no_return_fraction": fills[-1],
        "min_no_return_fraction": fills[0],
        "per_session": stats_all,
    }
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w") as fh:
        json.dump(summary, fh, indent=1)
    print(f"summary sessions={len(stats_all)} primary_bytes={summary['primary_bytes']} "
          f"median_no_return={median_fill:.3f} range={fills[0]:.3f}..{fills[-1]:.3f}")
    check_policy(stats_all, median_fill)


def check_policy(stats_all: list[dict], median_fill: float) -> None:
    """Shared degeneracy policy (verify.sh re-implements it independently)."""
    for st in stats_all:
        if st["no_return_fraction"] >= 0.95:
            die(f"{st['session']}: window is {st['no_return_fraction']:.3f} no-return codes (degenerate)")
        if st["code_min"] == st["code_max"]:
            die(f"{st['session']}: constant window")
        if st["identical_consecutive_scans"] > WINDOW_SCANS // 10:
            die(f"{st['session']}: {st['identical_consecutive_scans']} byte-identical consecutive scans (frozen log)")
    if median_fill >= 0.80:
        die(f"median per-session no-return fraction {median_fill:.3f} >= 0.80: windows too sparse")


# ---------------------------------------------------------------- self-test

def _synthetic_tar(session: str, scans: int, partial: int = 0, first: str | None = None) -> bytes:
    import random
    rnd = random.Random(7)
    body = bytearray()
    t = 1326000000000000
    for i in range(scans):
        t += 25025 if i % 97 else 50050
        body += struct.pack("<Q", t)
        codes = [NO_RETURN if rnd.random() < 0.4 else 20000 + rnd.randrange(1, 6000) for _ in range(BEAMS)]
        body += struct.pack(f"<{BEAMS}H", *codes)
    body += b"\x01" * partial
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
        name = first or f"{session}/hokuyo_30m.bin"
        info = tarfile.TarInfo(name)
        info.size = len(body)
        tf.addfile(info, io.BytesIO(bytes(body)))
        info2 = tarfile.TarInfo(f"{session}/hokuyo_4m.bin")
        other = os.urandom(5000)
        info2.size = len(other)
        tf.addfile(info2, io.BytesIO(other))
    return buf.getvalue(), bytes(body)


def cmd_self_test(_a) -> None:
    import tempfile
    global WINDOW_SCANS
    saved = WINDOW_SCANS
    WINDOW_SCANS = 40
    try:
        with tempfile.TemporaryDirectory() as td:
            session = "2099-01-01"
            gz, body = _synthetic_tar(session, 101, partial=600)
            member_bytes = len(body)
            total, start, need = window(member_bytes)
            assert total == 101 and start == 50 - 20, (total, start)
            full = os.path.join(td, "full.tar.gz")
            open(full, "wb").write(gz)
            # Full file covers; minimal prefix is smaller than the file.
            covered, min_prefix, header, kept, _ = Streamer(full).run(need, TAR_BLOCK + start * REC, need)
            assert covered
            parse_tar_header(header, session, member_bytes)
            assert kept == body[start * REC:(start + WINDOW_SCANS) * REC]
            # A prefix that is too short does not cover.
            short = os.path.join(td, "short.tar.gz")
            open(short, "wb").write(gz[:300])
            assert not Streamer(short).run(need)[0]
            # min_prefix prefix covers and reproduces the same window bytes.
            pre = os.path.join(td, "pre.tar.gz")
            open(pre, "wb").write(gz[:min_prefix])
            c2, m2, _, kept2, _ = Streamer(pre).run(need, TAR_BLOCK + start * REC, need)
            assert c2 and m2 == min_prefix and kept2 == kept
            st = scan_window(kept, start)
            assert st["scans"] == WINDOW_SCANS and st["code_min"] >= CODE_MIN
            exp_utime = struct.unpack_from("<Q", body, start * REC)[0]
            assert st["utime_first"] == exp_utime
            # finalize trims to min_prefix and records a receipt.
            work = os.path.join(td, "work.tar.gz")
            open(work, "wb").write(gz)
            rec = os.path.join(td, "r.json")
            ns = argparse.Namespace(prefix=work, session=session, member_bytes=member_bytes,
                                    tar_bytes=len(gz), etag='"x-1"', receipt=rec)
            cmd_finalize(ns)
            assert os.path.getsize(work) == min_prefix
            assert json.load(open(rec))["prefix_sha256"] == hashlib.sha256(gz[:min_prefix]).hexdigest()
            # Wrong first member is rejected.
            gz_bad, _ = _synthetic_tar(session, 101, first=f"{session}/hokuyo_4m.bin")
            bad = os.path.join(td, "bad.tar.gz")
            open(bad, "wb").write(gz_bad)
            _, _, hb, _, _ = Streamer(bad).run(need)
            try:
                parse_tar_header(hb, session, member_bytes)
            except SystemExit:
                pass
            else:
                raise AssertionError("wrong member accepted")
            # Out-of-range code is rejected.
            badwin = bytearray(kept)
            struct.pack_into("<H", badwin, 8, 19999)
            try:
                scan_window(bytes(badwin), start)
            except SystemExit:
                pass
            else:
                raise AssertionError("code 19999 accepted")
    finally:
        WINDOW_SCANS = saved
    print("self-test ok")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    q = sub.add_parser("plan")
    q.add_argument("--member-bytes", type=int, required=True)
    q.add_argument("--tar-bytes", type=int, required=True)
    q = sub.add_parser("check-headers")
    q.add_argument("--headers", required=True)
    q.add_argument("--start", type=int, required=True)
    q.add_argument("--size", type=int, required=True)
    q.add_argument("--etag", required=True)
    q.add_argument("--status", type=int, default=206)
    for name in ("coverage", "finalize", "check-receipt"):
        q = sub.add_parser(name)
        q.add_argument("--prefix", required=True)
        q.add_argument("--session", required=True)
        q.add_argument("--member-bytes", type=int, required=True)
        if name == "finalize":
            q.add_argument("--tar-bytes", type=int, required=True)
            q.add_argument("--etag", required=True)
        if name in ("finalize", "check-receipt"):
            q.add_argument("--receipt", required=True)
    q = sub.add_parser("build")
    for k in ("--sessions", "--downloads", "--samples", "--index", "--stats", "--dataset-id"):
        q.add_argument(k, required=True)
    a = p.parse_args()
    {
        "self-test": cmd_self_test, "plan": cmd_plan, "check-headers": cmd_check_headers,
        "coverage": cmd_coverage, "finalize": cmd_finalize, "check-receipt": cmd_check_receipt,
        "build": cmd_build,
    }[a.cmd](a)


if __name__ == "__main__":
    main()
