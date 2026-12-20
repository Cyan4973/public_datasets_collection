#!/usr/bin/env python3
"""Tor CollecTor relay extra-info descriptors -> per-month uint64 byte histories.

Subcommands:
  build   stream every pinned monthly archive with tarfile 'r|xz' (never extract),
          parse the write-history / dirreq-write-history / ipv6-write-history
          lines, de-duplicate per (relay fingerprint, interval end), keep the
          intervals that END inside the archive month, emit one raw
          little-endian uint64 sample per (series, month) plus the index.
  verify  independently re-derive every sample with a different decoder path
          (incremental lzma + hand-written tar header walker + line splitting),
          re-hash the archives, and compare bytes, index fields, statistics,
          structural checks and manifest totals.

Pure standard library. Relay fingerprints and nicknames are used only as sort
and de-duplication keys and are never written anywhere.
"""
from __future__ import annotations

import argparse
import array
import calendar
import collections
import datetime as dt
import hashlib
import json
import lzma
import re
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "tor_collector_relay_extrainfo_byte_history_u64"
SERIES = [
    ("write_history_bytes_u64", "write-history"),
    ("dirreq_write_history_bytes_u64", "dirreq-write-history"),
    ("ipv6_write_history_bytes_u64", "ipv6-write-history"),
]
KEYWORDS = [kw for _, kw in SERIES]
INTERVAL = 86400
U63 = 1 << 63

# Structural thresholds shared by build and verify (both fail hard).
MIN_DESCRIPTORS = 20_000
MIN_86400_SHARE = 0.95
MAX_MALFORMED_SHARE = 0.001
MIN_VALUES = 1_000
MIN_DISTINCT = 1_000
MAX_TOP_FILL = 0.80
MIN_1024_SHARE = 0.99
MIN_MAX_VALUE = 10**10
MIN_MEDIAN_VALUE = 10**6


def load_months(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        ym, size, sha = line.split("\t")
        rows.append((ym, int(size), sha))
    return rows


def month_window(ym: str) -> tuple[int, int]:
    y, m = int(ym[:4]), int(ym[5:7])
    start = calendar.timegm((y, m, 1, 0, 0, 0))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return start, calendar.timegm((ny, nm, 1, 0, 0, 0))


def epoch(ts: str) -> int:
    d = dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    return calendar.timegm(d.timetuple())


def archive_name(ym: str) -> str:
    return f"extra-infos-{ym}.tar.xz"


class MonthAccumulator:
    """De-duplicating accumulator shared logic: (fp, slot_end) -> (published, value).

    Conflict rule: the value from the descriptor with the latest `published`
    timestamp wins; an exact `published` tie keeps the larger value (never
    observed to matter, but makes the result independent of tar order).
    """

    def __init__(self, ym: str):
        self.ym = ym
        self.start, self.end = month_window(ym)
        self.slots = {kw: {} for kw in KEYWORDS}
        self.stats = {
            "month": ym,
            "descriptors": 0,
            "descriptors_missing_fingerprint_or_published": 0,
            "interval_lines": {kw: {} for kw in KEYWORDS},
            "malformed_lines": {kw: 0 for kw in KEYWORDS},
            "raw_values_86400": {kw: 0 for kw in KEYWORDS},
            "out_of_month_values": {kw: 0 for kw in KEYWORDS},
            "duplicate_slot_values": {kw: 0 for kw in KEYWORDS},
            "conflicting_slot_values": {kw: 0 for kw in KEYWORDS},
        }
        self._epoch_cache: dict[str, int] = {}

    def history(self, fp: str | None, pub: str | None, kw: str, end_ts: str,
                interval: str, values: str | None) -> None:
        st = self.stats
        iv = st["interval_lines"][kw]
        iv[interval] = iv.get(interval, 0) + 1
        if interval != str(INTERVAL):
            return
        if fp is None or pub is None:
            st["malformed_lines"][kw] += 1
            return
        if values is None or values == "":
            return
        toks = values.split(",")
        if not all(t.isascii() and t.isdigit() for t in toks):
            st["malformed_lines"][kw] += 1
            return
        vals = [int(t) for t in toks]
        if any(v >= U63 for v in vals):
            st["malformed_lines"][kw] += 1
            return
        end = self._epoch_cache.get(end_ts)
        if end is None:
            end = epoch(end_ts)
            self._epoch_cache[end_ts] = end
        n = len(vals)
        slots = self.slots[kw]
        for i, v in enumerate(vals):
            st["raw_values_86400"][kw] += 1
            se = end - INTERVAL * (n - 1 - i)
            if not (self.start <= se < self.end):
                st["out_of_month_values"][kw] += 1
                continue
            key = (fp, se)
            old = slots.get(key)
            if old is None:
                slots[key] = (pub, v)
                continue
            st["duplicate_slot_values"][kw] += 1
            if old[1] != v:
                st["conflicting_slot_values"][kw] += 1
            if (pub, v) > old:
                slots[key] = (pub, v)

    def finish(self) -> dict[str, list[int]]:
        st = self.stats
        if st["descriptors"] < MIN_DESCRIPTORS:
            raise SystemExit(f"{self.ym}: only {st['descriptors']} descriptors (< {MIN_DESCRIPTORS})")
        out = {}
        for kw in KEYWORDS:
            iv = st["interval_lines"][kw]
            total = sum(iv.values())
            share = iv.get(str(INTERVAL), 0) / total if total else 0.0
            st.setdefault("share_86400", {})[kw] = round(share, 6)
            if share < MIN_86400_SHARE:
                raise SystemExit(f"{self.ym} {kw}: 86400 s lines are only {share:.4f} of {total}")
            mal = st["malformed_lines"][kw] / total if total else 1.0
            if mal > MAX_MALFORMED_SHARE:
                raise SystemExit(f"{self.ym} {kw}: malformed line share {mal:.5f}")
            slots = self.slots[kw]
            out[kw] = [slots[k][1] for k in sorted(slots)]
            st.setdefault("relays", {})[kw] = len({k[0] for k in slots})
            st.setdefault("kept_values", {})[kw] = len(out[kw])
        return out


# ----------------------------------------------------------------------------
# build decoder: tarfile streaming + regex over each member
# ----------------------------------------------------------------------------
LINE_RE = re.compile(
    rb"^(extra-info|published|write-history|dirreq-write-history|ipv6-write-history)"
    rb"(?: ([^\n]*))?$",
    re.M,
)
HIST_RE = re.compile(rb"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \((\d+) s\)(?: (\S*))?\s*$")


def build_parse_member(acc: MonthAccumulator, data: bytes) -> None:
    fp = pub = None
    for m in LINE_RE.finditer(data):
        kw = m.group(1)
        rest = m.group(2) or b""
        if kw == b"extra-info":
            acc.stats["descriptors"] += 1
            parts = rest.split()
            fp = parts[1].decode("ascii") if len(parts) >= 2 else None
            pub = None
            if fp is None:
                acc.stats["descriptors_missing_fingerprint_or_published"] += 1
        elif kw == b"published":
            pub = rest.decode("ascii").strip()[:19] or None
        else:
            k = kw.decode("ascii")
            h = HIST_RE.match(rest)
            if h is None:
                acc.stats["interval_lines"][k]["unparsed"] = acc.stats["interval_lines"][k].get("unparsed", 0) + 1
                acc.stats["malformed_lines"][k] += 1
                continue
            vals = h.group(3).decode("ascii") if h.group(3) is not None else None
            acc.history(fp, pub, k, h.group(1).decode("ascii"), h.group(2).decode("ascii"), vals)


def build_month(path: Path, ym: str) -> tuple[dict[str, list[int]], dict]:
    acc = MonthAccumulator(ym)
    members = 0
    prefix = f"extra-infos-{ym}/"
    with tarfile.open(path, mode="r|xz") as tf:
        for ti in tf:
            if not ti.isfile():
                continue
            if not ti.name.startswith(prefix):
                raise SystemExit(f"{path.name}: unexpected member {ti.name!r}")
            members += 1
            f = tf.extractfile(ti)
            build_parse_member(acc, f.read())
    acc.stats["tar_file_members"] = members
    return acc.finish(), acc.stats


# ----------------------------------------------------------------------------
# verify decoder: incremental lzma + manual tar walker + line splitting
# ----------------------------------------------------------------------------
def iter_tar_members_manual(path: Path, hasher):
    """Yield (name, payload bytes) for regular members; also feeds `hasher`."""
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    buf = bytearray()
    pos = 0

    def chunks():
        with path.open("rb") as fh:
            while True:
                c = fh.read(1 << 20)
                if not c:
                    break
                hasher.update(c)
                yield c

    src = chunks()

    def need(n: int) -> bool:
        nonlocal buf, pos
        while len(buf) - pos < n:
            if pos > (1 << 22):
                del buf[:pos]
                pos = 0
            if dec.eof:
                return False
            try:
                c = next(src)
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
        prefix = hdr[345:500].split(b"\0", 1)[0].decode("utf-8", "replace") if hdr[257:262] == b"ustar" else ""
        if prefix:
            name = prefix + "/" + name
        sf = hdr[124:136]
        if sf[0] & 0x80:
            size = int.from_bytes(sf[1:], "big")
        else:
            size = int(sf.split(b"\0", 1)[0].strip() or b"0", 8)
        typ = hdr[156:157]
        padded = (size + 511) // 512 * 512
        if not need(padded):
            raise SystemExit(f"{path.name}: truncated tar member {name!r}")
        payload = bytes(buf[pos:pos + size])
        pos += padded
        if typ in (b"0", b"\0"):
            yield name, payload
    if zero_blocks < 2:
        raise SystemExit(f"{path.name}: tar end-of-archive marker not found (truncated archive?)")
    # drain so the hasher sees the whole file; the xz stream must then be complete
    for c in src:
        if not dec.eof:
            dec.decompress(c)
    if not dec.eof:
        raise SystemExit(f"{path.name}: xz stream incomplete")


def verify_parse_member(acc: MonthAccumulator, text: str) -> None:
    fp = pub = None
    for line in text.split("\n"):
        if line.startswith("extra-info "):
            acc.stats["descriptors"] += 1
            p = line.split(" ")
            fp = p[2] if len(p) >= 3 and p[2] else None
            pub = None
            if fp is None:
                acc.stats["descriptors_missing_fingerprint_or_published"] += 1
            continue
        if line.startswith("published "):
            pub = line[10:29] or None
            continue
        for kw in KEYWORDS:
            if line.startswith(kw + " "):
                # format: DATE TIME (NSEC s) [VALUES] -> tokens: DATE, TIME, "(NSEC", "s)", [VALUES]
                p = line[len(kw) + 1:].rstrip().split(" ")
                if (len(p) not in (4, 5) or len(p[0]) != 10 or len(p[1]) != 8
                        or not p[2].startswith("(") or p[3] != "s)"):
                    acc.stats["interval_lines"][kw]["unparsed"] = acc.stats["interval_lines"][kw].get("unparsed", 0) + 1
                    acc.stats["malformed_lines"][kw] += 1
                    break
                interval = p[2][1:]
                if not interval.isdigit():
                    acc.stats["interval_lines"][kw]["unparsed"] = acc.stats["interval_lines"][kw].get("unparsed", 0) + 1
                    acc.stats["malformed_lines"][kw] += 1
                    break
                vals = p[4] if len(p) == 5 else None
                acc.history(fp, pub, kw, p[0] + " " + p[1], interval, vals)
                break


def verify_month(path: Path, ym: str, expected_sha: str) -> tuple[dict[str, list[int]], dict]:
    acc = MonthAccumulator(ym)
    h = hashlib.sha256()
    members = 0
    prefix = f"extra-infos-{ym}/"
    for name, payload in iter_tar_members_manual(path, h):
        if not name.startswith(prefix):
            raise SystemExit(f"{path.name}: unexpected member {name!r}")
        members += 1
        verify_parse_member(acc, payload.decode("ascii", "replace"))
    if h.hexdigest() != expected_sha:
        raise SystemExit(f"{path.name}: sha256 {h.hexdigest()} != pinned {expected_sha}")
    acc.stats["tar_file_members"] = members
    return acc.finish(), acc.stats


# ----------------------------------------------------------------------------
# shared sample checks and serialization
# ----------------------------------------------------------------------------
def pack_u64le(vals: list[int]) -> bytes:
    a = array.array("Q", vals)
    if a.itemsize != 8:
        raise SystemExit("array('Q') is not 8 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def unpack_u64le(raw: bytes) -> list[int]:
    a = array.array("Q")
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
        "non_1024_multiple_count": sum(1 for v in vals if v % 1024),
        "values_ge_2p32": sum(1 for v in vals if v >= 1 << 32),
    }


def check_sample(label: str, s: dict) -> None:
    n = s["value_count"]
    problems = []
    if n < MIN_VALUES:
        problems.append(f"value_count {n} < {MIN_VALUES}")
    if s["distinct_count"] < MIN_DISTINCT:
        problems.append(f"distinct {s['distinct_count']} < {MIN_DISTINCT}")
    if s["top_value_fraction"] >= MAX_TOP_FILL:
        problems.append(f"top value fills {s['top_value_fraction']}")
    if (n - s["non_1024_multiple_count"]) / n < MIN_1024_SHARE:
        problems.append(f"1024-multiple share {(n - s['non_1024_multiple_count']) / n:.4f}")
    if s["max"] >= U63 or s["max"] < MIN_MAX_VALUE:
        problems.append(f"max {s['max']} outside [{MIN_MAX_VALUE}, 2^63)")
    if s["median"] < MIN_MEDIAN_VALUE:
        problems.append(f"median {s['median']} < {MIN_MEDIAN_VALUE}")
    if problems:
        raise SystemExit(f"{label}: degenerate sample: " + "; ".join(problems))


def rel_sample_path(series_id: str, ym: str) -> str:
    return f"samples/{DATASET_ID}/{series_id}/extra-infos-{ym}.bin"


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------
def cmd_build(a) -> int:
    data_root = Path(a.data_root)
    months = load_months(Path(a.months))
    dl = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.jsonl"
    for p in (index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        d = samples_root / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    rows = []
    all_stats = []
    for ym, size, _sha in months:
        path = dl / archive_name(ym)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local archive {path} (run download.sh)")
        per_kw, st = build_month(path, ym)
        for sid, kw in SERIES:
            vals = per_kw[kw]
            s = sample_stats(vals)
            check_sample(f"{sid} {ym}", s)
            raw = pack_u64le(vals)
            rel = rel_sample_path(sid, ym)
            (data_root / rel).write_bytes(raw)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "source_archive": archive_name(ym),
                "source_keyword": kw,
                "month": ym,
                "relay_count": st["relays"][kw],
                "sha256": hashlib.sha256(raw).hexdigest(),
                **{k: v for k, v in s.items() if k != "value_count"},
            })
            print(f"{ym} {sid}: values={len(vals)} relays={st['relays'][kw]} min={s['min']} "
                  f"median={s['median']} max={s['max']} zeros={s['zero_count']} "
                  f"non1024={s['non_1024_multiple_count']} top_frac={s['top_value_fraction']}", flush=True)
        print(f"{ym} stats: " + json.dumps({k: st[k] for k in ('descriptors', 'tar_file_members',
              'duplicate_slot_values', 'conflicting_slot_values', 'out_of_month_values', 'share_86400')}),
              flush=True)
        all_stats.append(st)
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with stats_path.open("w", encoding="utf-8") as fh:
        for st in all_stats:
            fh.write(json.dumps(st, sort_keys=True) + "\n")
    for sid, _ in SERIES:
        rs = [r for r in rows if r["series_id"] == sid]
        print(f"series {sid}: samples={len(rs)} values={sum(r['value_count'] for r in rs)} "
              f"bytes={sum(r['sample_size_bytes'] for r in rs)}")
    print(f"total samples={len(rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


def cmd_verify(a) -> int:
    data_root = Path(a.data_root)
    months = load_months(Path(a.months))
    dl = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["month"]): r for r in rows}
    if len(by_key) != len(rows):
        raise SystemExit("duplicate (series, month) rows in index")
    expected_keys = {(sid, ym) for sid, _ in SERIES for ym, _, _ in months}
    if set(by_key) != expected_keys:
        raise SystemExit(f"index keys differ from pinned scope: missing={sorted(expected_keys - set(by_key))[:5]} "
                         f"extra={sorted(set(by_key) - expected_keys)[:5]}")
    samples_root = data_root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(data_root)) for p in samples_root.rglob("*.bin")}
    if on_disk != {r["sample_path"] for r in rows}:
        raise SystemExit("sample files on disk differ from index rows")
    conflicts_total = dups_total = 0
    for ym, size, sha in months:
        path = dl / archive_name(ym)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local archive {path}")
        per_kw, st = verify_month(path, ym, sha)
        for sid, kw in SERIES:
            dups_total += st["duplicate_slot_values"][kw]
            conflicts_total += st["conflicting_slot_values"][kw]
            r = by_key[(sid, ym)]
            vals = per_kw[kw]
            raw_expected = pack_u64le(vals)
            sample = data_root / r["sample_path"]
            raw = sample.read_bytes()
            if raw != raw_expected:
                raise SystemExit(f"{sid} {ym}: sample bytes differ from independent re-derivation "
                                 f"(file {len(raw)} B, rederived {len(raw_expected)} B)")
            s = sample_stats(unpack_u64le(raw))
            check_sample(f"{sid} {ym}", s)
            fixed = {"dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 64,
                     "endianness": "little", "element_size_bytes": 8,
                     "sample_size_bytes": len(raw), "value_count": len(vals),
                     "sample_path": rel_sample_path(sid, ym), "source_keyword": kw,
                     "relay_count": st["relays"][kw], "sha256": hashlib.sha256(raw).hexdigest()}
            for k, v in {**fixed, **{k: v for k, v in s.items() if k != "value_count"}}.items():
                if r.get(k) != v:
                    raise SystemExit(f"{sid} {ym}: index field {k}={r.get(k)!r} != {v!r}")
            print(f"{ym} {sid}: OK values={len(vals)} max={s['max']} zeros={s['zero_count']} "
                  f"non1024={s['non_1024_multiple_count']}", flush=True)
        print(f"{ym}: descriptors={st['descriptors']} conflicts={st['conflicting_slot_values']}", flush=True)
    # manifest totals
    for ser in manifest.get("series", []):
        sid = ser["id"]
        rs = [r for r in rows if r["series_id"] == sid]
        if not rs:
            raise SystemExit(f"manifest series {sid} has no samples")
        cnt, tot = len(rs), sum(r["sample_size_bytes"] for r in rs)
        if ser.get("sample_count") != cnt or ser.get("total_size_bytes") != tot:
            raise SystemExit(f"manifest {sid}: sample_count/total_size_bytes {ser.get('sample_count')}/"
                             f"{ser.get('total_size_bytes')} != realized {cnt}/{tot}")
        if (ser.get("numeric_kind"), ser.get("bit_width"), ser.get("endianness")) != ("uint", 64, "little"):
            raise SystemExit(f"manifest {sid}: wrong kind/width/endianness")
    if {s["id"] for s in manifest.get("series", [])} != {sid for sid, _ in SERIES}:
        raise SystemExit("manifest series ids differ from recipe series")
    # cross-series degeneracy: no two series may share identical bytes for a month
    for ym, _, _ in months:
        hs = [by_key[(sid, ym)]["sha256"] for sid, _ in SERIES]
        if len(set(hs)) != len(hs):
            raise SystemExit(f"{ym}: two series have identical sample bytes")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > 1_000_000_000:
        raise SystemExit(f"primary bytes {total} exceed 1 GB cap")
    print(f"verify OK samples={len(rows)} bytes={total} duplicate_slot_values={dups_total} "
          f"conflicting_slot_values={conflicts_total}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--months", required=True)
        p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    return cmd_build(a) if a.cmd == "build" else cmd_verify(a)


if __name__ == "__main__":
    sys.exit(main())
