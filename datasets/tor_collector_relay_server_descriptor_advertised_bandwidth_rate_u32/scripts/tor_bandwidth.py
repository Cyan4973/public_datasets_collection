#!/usr/bin/env python3
"""Tor CollecTor relay server descriptors -> per-month uint32 advertised bandwidth rate.

Subcommands:
  build   stream every pinned monthly archive with tarfile 'r|xz' (never
          extract), take the first field (bandwidth-avg) of the single
          'bandwidth avg burst observed' line of every server descriptor, in
          tar-member order, and emit one raw little-endian uint32 sample per
          month plus the index and per-month statistics.
  verify  independently re-derive every sample with a different decoder path
          (incremental lzma + hand-written tar header walker + plain line
          splitting), re-hash the archives, and compare sample bytes, index
          fields, statistics, structural checks and manifest totals.
  selftest  run both member parsers and both tar readers on synthetic input.

Member acceptance rule (identical in both decoders):
  * the member is a regular tar file under server-descriptors-YYYY-MM/;
  * its first line is an '@type server-descriptor 1.x' annotation;
  * it has exactly one line starting with 'router ' (one descriptor);
  * it has exactly one line starting with 'bandwidth ' (with the space, so
    'bandwidth-weights' or other prefixes never match);
  * that line has exactly three ASCII-decimal tokens after the keyword;
  * the first token (bandwidth-avg) is <= 2^31-1 (tor clamps to INT32_MAX).
Anything else is counted under a named skip reason and not emitted.

Pure standard library. Nicknames, addresses, fingerprints and contact lines are
never read into the output.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import lzma
import re
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "tor_collector_relay_server_descriptor_advertised_bandwidth_rate_u32"
SERIES_ID = "advertised_bandwidth_rate_u32"
INT32_MAX = (1 << 31) - 1
EXPECTED_MONTHS = 21
EXPECTED_DOWNLOAD_BYTES = 4_451_310_960

# Structural thresholds shared by build and verify (both fail hard).
MIN_DESCRIPTORS = 20_000
MAX_SKIP_SHARE = 0.01
MIN_DISTINCT = 50
MAX_TOP_FILL = 0.80
MIN_MAX_VALUE = 10**6

SKIP_REASONS = ("bad_annotation", "router_line_count", "no_bandwidth_line",
                "multiple_bandwidth_lines", "malformed_bandwidth_line", "avg_above_int32_max")


def load_months(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        ym, size, sha = line.split("\t")
        rows.append((ym, int(size), sha))
    return rows


def archive_name(ym: str) -> str:
    return f"server-descriptors-{ym}.tar.xz"


def new_stats(ym: str) -> dict:
    return {"month": ym, "tar_file_members": 0, "accepted_descriptors": 0,
            "skipped": {r: 0 for r in SKIP_REASONS}}


# ----------------------------------------------------------------------------
# build decoder: tarfile streaming + regex over each member
# ----------------------------------------------------------------------------
ROUTER_RE = re.compile(rb"^router ", re.M)
BW_RE = re.compile(rb"^bandwidth ([^\n]*)$", re.M)
DIGITS_RE = re.compile(rb"[0-9]+")


def build_parse_member(data: bytes, st: dict) -> int | None:
    if not re.match(rb"@type server-descriptor 1\.[0-9]+[ \t]*(\n|$)", data):
        st["skipped"]["bad_annotation"] += 1
        return None
    if len(ROUTER_RE.findall(data)) != 1:
        st["skipped"]["router_line_count"] += 1
        return None
    bws = BW_RE.findall(data)
    if not bws:
        st["skipped"]["no_bandwidth_line"] += 1
        return None
    if len(bws) > 1:
        st["skipped"]["multiple_bandwidth_lines"] += 1
        return None
    toks = bws[0].rstrip(b" \t\r").split(b" ")
    if len(toks) != 3 or not all(DIGITS_RE.fullmatch(t) for t in toks):
        st["skipped"]["malformed_bandwidth_line"] += 1
        return None
    v = int(toks[0])
    if v > INT32_MAX:
        st["skipped"]["avg_above_int32_max"] += 1
        return None
    st["accepted_descriptors"] += 1
    return v


def build_iter_members(fileobj, prefix: str, label: str):
    with tarfile.open(fileobj=fileobj, mode="r|xz") as tf:
        for ti in tf:
            if not ti.isfile():
                continue
            if not ti.name.startswith(prefix):
                raise SystemExit(f"{label}: unexpected member {ti.name!r}")
            yield ti.name, tf.extractfile(ti).read()


def build_month(path: Path, ym: str) -> tuple[list[int], dict]:
    st = new_stats(ym)
    vals: list[int] = []
    with path.open("rb") as fh:
        for _name, data in build_iter_members(fh, f"server-descriptors-{ym}/", path.name):
            st["tar_file_members"] += 1
            v = build_parse_member(data, st)
            if v is not None:
                vals.append(v)
    return vals, st


# ----------------------------------------------------------------------------
# verify decoder: incremental lzma + manual tar walker + line splitting
# ----------------------------------------------------------------------------
def verify_iter_members(chunk_iter, label: str):
    """Yield (name, payload) for regular members from an iterator of xz chunks."""
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    buf = bytearray()
    pos = 0

    def need(n: int) -> bool:
        nonlocal buf, pos
        while len(buf) - pos < n:
            if pos > (1 << 22):
                del buf[:pos]
                pos = 0
            if dec.eof:
                return False
            try:
                c = next(chunk_iter)
            except StopIteration:
                return False
            buf += dec.decompress(c)
        return True

    zero_blocks = 0
    while True:
        if not need(512):
            break
        hdr = bytes(buf[pos:pos + 512])
        pos += 512
        if hdr == b"\0" * 512:
            zero_blocks += 1
            if zero_blocks >= 2:
                break
            continue
        zero_blocks = 0
        name = hdr[0:100].split(b"\0", 1)[0].decode("utf-8", "replace")
        if hdr[257:262] == b"ustar":
            pfx = hdr[345:500].split(b"\0", 1)[0].decode("utf-8", "replace")
            if pfx:
                name = pfx + "/" + name
        sf = hdr[124:136]
        size = int.from_bytes(sf[1:], "big") if sf[0] & 0x80 else int(sf.split(b"\0", 1)[0].strip() or b"0", 8)
        typ = hdr[156:157]
        if typ in (b"L", b"K", b"x", b"g"):
            raise SystemExit(f"{label}: unsupported tar extension header type {typ!r} at {name!r}")
        padded = (size + 511) // 512 * 512
        if not need(padded):
            raise SystemExit(f"{label}: truncated tar member {name!r}")
        payload = bytes(buf[pos:pos + size])
        pos += padded
        if typ in (b"0", b"\0"):
            yield name, payload
    if zero_blocks < 2:
        raise SystemExit(f"{label}: tar end-of-archive marker not found (truncated archive?)")
    for c in chunk_iter:
        if not dec.eof:
            dec.decompress(c)
    if not dec.eof:
        raise SystemExit(f"{label}: xz stream incomplete")


def verify_parse_member(text: str, st: dict) -> int | None:
    lines = text.split("\n")
    first = lines[0].rstrip(" \t")
    ann = first.split(" ")
    if not (len(ann) == 3 and ann[0] == "@type" and ann[1] == "server-descriptor"
            and ann[2].startswith("1.") and ann[2][2:].isdigit() and ann[2][2:].isascii()):
        st["skipped"]["bad_annotation"] += 1
        return None
    routers = 0
    bw_lines = []
    for line in lines:
        if line.startswith("router "):
            routers += 1
        elif line.startswith("bandwidth "):
            bw_lines.append(line)
    if routers != 1:
        st["skipped"]["router_line_count"] += 1
        return None
    if not bw_lines:
        st["skipped"]["no_bandwidth_line"] += 1
        return None
    if len(bw_lines) > 1:
        st["skipped"]["multiple_bandwidth_lines"] += 1
        return None
    toks = bw_lines[0][len("bandwidth "):].rstrip(" \t\r").split(" ")
    if len(toks) != 3 or not all(t and t.isascii() and t.isdigit() for t in toks):
        st["skipped"]["malformed_bandwidth_line"] += 1
        return None
    v = int(toks[0])
    if v > INT32_MAX:
        st["skipped"]["avg_above_int32_max"] += 1
        return None
    st["accepted_descriptors"] += 1
    return v


def verify_month(path: Path, ym: str, expected_sha: str) -> tuple[list[int], dict]:
    st = new_stats(ym)
    vals: list[int] = []
    h = hashlib.sha256()

    def chunks():
        with path.open("rb") as fh:
            while True:
                c = fh.read(1 << 20)
                if not c:
                    break
                h.update(c)
                yield c

    prefix = f"server-descriptors-{ym}/"
    for name, payload in verify_iter_members(chunks(), path.name):
        if not name.startswith(prefix):
            raise SystemExit(f"{path.name}: unexpected member {name!r}")
        st["tar_file_members"] += 1
        v = verify_parse_member(payload.decode("ascii", "replace"), st)
        if v is not None:
            vals.append(v)
    if h.hexdigest() != expected_sha:
        raise SystemExit(f"{path.name}: sha256 {h.hexdigest()} != pinned {expected_sha}")
    return vals, st


# ----------------------------------------------------------------------------
# shared checks and serialization
# ----------------------------------------------------------------------------
def check_month(st: dict) -> None:
    ym = st["month"]
    if st["accepted_descriptors"] < MIN_DESCRIPTORS:
        raise SystemExit(f"{ym}: only {st['accepted_descriptors']} accepted descriptors (< {MIN_DESCRIPTORS})")
    skipped = sum(st["skipped"].values())
    share = skipped / st["tar_file_members"]
    st["skipped_share"] = round(share, 6)
    if share > MAX_SKIP_SHARE:
        raise SystemExit(f"{ym}: skipped member share {share:.5f} > {MAX_SKIP_SHARE}: {st['skipped']}")


def pack_u32le(vals: list[int]) -> bytes:
    a = array.array("I", vals)
    if a.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def unpack_u32le(raw: bytes) -> list[int]:
    a = array.array("I")
    if a.itemsize != 4:
        raise SystemExit("array('I') is not 4 bytes on this platform")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tolist()


def sample_stats(vals: list[int]) -> dict:
    n = len(vals)
    c = collections.Counter(vals)
    srt = sorted(vals)
    top_val, top_n = c.most_common(1)[0]
    return {
        "value_count": n,
        "min": srt[0],
        "max": srt[-1],
        "median": srt[n // 2],
        "distinct_count": len(c),
        "zero_count": c.get(0, 0),
        "top_value": top_val,
        "top_value_fraction": round(top_n / n, 6),
        "values_gt_65535_fraction": round(sum(1 for v in vals if v > 65535) / n, 6),
        "values_eq_int32_max": c.get(INT32_MAX, 0),
    }


def check_sample(label: str, s: dict) -> None:
    problems = []
    if s["value_count"] < MIN_DESCRIPTORS:
        problems.append(f"value_count {s['value_count']} < {MIN_DESCRIPTORS}")
    if s["distinct_count"] < MIN_DISTINCT:
        problems.append(f"distinct {s['distinct_count']} < {MIN_DISTINCT}")
    if s["top_value_fraction"] >= MAX_TOP_FILL:
        problems.append(f"top value {s['top_value']} fills {s['top_value_fraction']}")
    if s["max"] > INT32_MAX or s["max"] < MIN_MAX_VALUE:
        problems.append(f"max {s['max']} outside [{MIN_MAX_VALUE}, 2^31-1]")
    if s["min"] == s["max"]:
        problems.append("constant sample")
    if problems:
        raise SystemExit(f"{label}: degenerate sample: " + "; ".join(problems))


def rel_sample_path(ym: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/server-descriptors-{ym}.bin"


def check_scope(months) -> None:
    total = sum(s for _, s, _ in months)
    if len(months) != EXPECTED_MONTHS or total != EXPECTED_DOWNLOAD_BYTES:
        raise SystemExit(f"months.tsv scope {len(months)} archives / {total} B != "
                         f"{EXPECTED_MONTHS} / {EXPECTED_DOWNLOAD_BYTES}")


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------
def cmd_build(a) -> int:
    data_root = Path(a.data_root)
    months = load_months(Path(a.months))
    check_scope(months)
    dl = data_root / "downloads" / DATASET_ID
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.jsonl"
    for p in (index_path.parent, stats_path.parent, sdir):
        p.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    rows, all_stats = [], []
    for ym, size, _sha in months:
        path = dl / archive_name(ym)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local archive {path} (run download.sh)")
        vals, st = build_month(path, ym)
        check_month(st)
        s = sample_stats(vals)
        check_sample(f"{SERIES_ID} {ym}", s)
        raw = pack_u32le(vals)
        rel = rel_sample_path(ym)
        (data_root / rel).write_bytes(raw)
        st.update({k: v for k, v in s.items()})
        all_stats.append(st)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(vals),
            "source_archive": archive_name(ym),
            "source_field": "bandwidth line, first field (bandwidth-avg)",
            "month": ym,
            "tar_file_members": st["tar_file_members"],
            "skipped_members": sum(st["skipped"].values()),
            "sha256": hashlib.sha256(raw).hexdigest(),
            **{k: v for k, v in s.items() if k != "value_count"},
        })
        print(f"{ym}: values={len(vals)} members={st['tar_file_members']} skipped={st['skipped']} "
              f"min={s['min']} median={s['median']} max={s['max']} distinct={s['distinct_count']} "
              f"top={s['top_value']}@{s['top_value_fraction']} int32max={s['values_eq_int32_max']}", flush=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with stats_path.open("w", encoding="utf-8") as fh:
        for st in all_stats:
            fh.write(json.dumps(st, sort_keys=True) + "\n")
    print(f"total samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in rows)} "
          f"max_top_value_fraction={max(r['top_value_fraction'] for r in rows)}")
    return 0


def cmd_verify(a) -> int:
    data_root = Path(a.data_root)
    months = load_months(Path(a.months))
    check_scope(months)
    dl = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_month = {r["month"]: r for r in rows}
    if len(by_month) != len(rows) or set(by_month) != {ym for ym, _, _ in months}:
        raise SystemExit("index months differ from pinned scope or contain duplicates")
    sroot = data_root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(data_root)) for p in sroot.rglob("*") if p.is_file()}
    if on_disk != {r["sample_path"] for r in rows}:
        raise SystemExit("sample files on disk differ from index rows")
    skipped_total = collections.Counter()
    for ym, size, sha in months:
        path = dl / archive_name(ym)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local archive {path}")
        vals, st = verify_month(path, ym, sha)
        check_month(st)
        skipped_total.update(st["skipped"])
        r = by_month[ym]
        raw = (data_root / r["sample_path"]).read_bytes()
        if raw != pack_u32le(vals):
            raise SystemExit(f"{ym}: sample bytes differ from independent re-derivation "
                             f"(file {len(raw)} B, rederived {4 * len(vals)} B)")
        s = sample_stats(unpack_u32le(raw))
        check_sample(f"{SERIES_ID} {ym}", s)
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                 "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                 "sample_size_bytes": len(raw), "value_count": len(vals),
                 "sample_path": rel_sample_path(ym), "source_archive": archive_name(ym),
                 "tar_file_members": st["tar_file_members"],
                 "skipped_members": sum(st["skipped"].values()),
                 "sha256": hashlib.sha256(raw).hexdigest()}
        for k, v in {**fixed, **{k: v for k, v in s.items() if k != "value_count"}}.items():
            if r.get(k) != v:
                raise SystemExit(f"{ym}: index field {k}={r.get(k)!r} != {v!r}")
        print(f"{ym}: OK values={len(vals)} skipped={sum(st['skipped'].values())} "
              f"top={s['top_value']}@{s['top_value_fraction']} distinct={s['distinct_count']}", flush=True)
    series = [s for s in manifest.get("series", [])]
    if [s.get("id") for s in series] != [SERIES_ID]:
        raise SystemExit("manifest must declare exactly the one primary series")
    ser = series[0]
    cnt, tot = len(rows), sum(r["sample_size_bytes"] for r in rows)
    if ser.get("sample_count") != cnt or ser.get("total_size_bytes") != tot:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser.get('sample_count')}/"
                         f"{ser.get('total_size_bytes')} != realized {cnt}/{tot}")
    if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 32, "little"):
        raise SystemExit("manifest series: wrong kind/width/endianness")
    hs = [r["sha256"] for r in rows]
    if len(set(hs)) != len(hs):
        raise SystemExit("two monthly samples have identical bytes")
    if tot > 1_000_000_000:
        raise SystemExit(f"primary bytes {tot} exceed 1 GB cap")
    print(f"verify OK samples={cnt} values={sum(r['value_count'] for r in rows)} bytes={tot} "
          f"skipped_by_reason={dict(skipped_total)}")
    return 0


# ----------------------------------------------------------------------------
# synthetic self-test of both decoders
# ----------------------------------------------------------------------------
def cmd_selftest(_a) -> int:
    good = ("@type server-descriptor 1.0\nrouter n 1.2.3.4 9001 0 0\nplatform Tor\n"
            "published 2008-07-01 00:00:00\nbandwidth {} 6291456 52361\n"
            "bandwidth-weights x\nrouter-signature\n-----BEGIN SIGNATURE-----\nabc\n")
    members = [
        ("server-descriptors-2008-07/0/a/aa", good.format(3145728)),
        ("server-descriptors-2008-07/0/b/bb", good.format(20480)),
        ("server-descriptors-2008-07/1/c/cc", good.format(INT32_MAX)),
        ("server-descriptors-2008-07/1/d/dd", good.format(INT32_MAX + 1)),            # avg_above_int32_max
        ("server-descriptors-2008-07/2/e/ee", good.format(5).replace("@type", "@typo")),  # bad_annotation
        ("server-descriptors-2008-07/2/f/ff", good.format(7).replace("bandwidth 7 ", "bandwidth-x 7 ")),  # no_bandwidth_line
        ("server-descriptors-2008-07/3/g/gg", good.format(8) + "bandwidth 1 2 3\n"),  # multiple
        ("server-descriptors-2008-07/3/h/hh", good.format("9 10")),                   # malformed (4 tokens)
        ("server-descriptors-2008-07/4/i/ii", good.format("-1")),                      # malformed
        ("server-descriptors-2008-07/4/j/jj", good.format(11) + "router m 1 1 1 1\n"),  # router count
        ("server-descriptors-2008-07/5/k/kk", good.format(0).replace("1.0", "1.1", 1) + "bandwidth \n"),  # multiple
        ("server-descriptors-2008-07/6/l/ll", good.format(4294967296)),               # above int32
        ("server-descriptors-2008-07/7/m/mm", good.format(102400) + "   "),
    ]
    expected_vals = [3145728, 20480, INT32_MAX, 102400]
    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        d = tarfile.TarInfo("server-descriptors-2008-07/")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        for name, text in members:
            b = text.encode("ascii")
            ti = tarfile.TarInfo(name)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    xz = lzma.compress(raw_tar.getvalue(), format=lzma.FORMAT_XZ)
    results = []
    for label, it, parse in (
        ("build", build_iter_members(io.BytesIO(xz), "server-descriptors-2008-07/", "synthetic"),
         lambda p, st: build_parse_member(p, st)),
        ("verify", verify_iter_members(iter([xz[i:i + 97] for i in range(0, len(xz), 97)]), "synthetic"),
         lambda p, st: verify_parse_member(p.decode("ascii", "replace"), st)),
    ):
        st = new_stats("2008-07")
        vals = []
        for name, payload in it:
            st["tar_file_members"] += 1
            v = parse(payload, st)
            if v is not None:
                vals.append(v)
        results.append((label, vals, st))
        print(label, vals, st["skipped"])
        if vals != expected_vals:
            raise SystemExit(f"selftest {label}: values {vals} != {expected_vals}")
    if results[0][2] != results[1][2]:
        raise SystemExit("selftest: build and verify statistics differ")
    exp_skip = {"bad_annotation": 1, "router_line_count": 1, "no_bandwidth_line": 1,
                "multiple_bandwidth_lines": 2, "malformed_bandwidth_line": 2, "avg_above_int32_max": 2}
    if results[0][2]["skipped"] != exp_skip:
        raise SystemExit(f"selftest: skip counts {results[0][2]['skipped']} != {exp_skip}")
    if unpack_u32le(pack_u32le(expected_vals)) != expected_vals or pack_u32le([1])[0] != 1:
        raise SystemExit("selftest: u32 little-endian round trip failed")
    print("selftest OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--months", required=True)
        p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    return {"build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
