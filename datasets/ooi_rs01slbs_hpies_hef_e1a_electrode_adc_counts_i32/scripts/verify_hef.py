#!/usr/bin/env python3
"""Independent verifier for ooi_rs01slbs_hpies_hef_e1a_electrode_adc_counts_i32.

Re-derives every sample without the build's code paths: port-agent frames are
found by an overlapping regex scan for the sync word (not the build's
sequential walker), the type-1 payload stream is split into CR LF lines and
'#3__DE' records are tokenised by hand (not the build's record regex), and the
Kermit CRC is the table-driven crc3kerm of the OOI driver
(mi/instrument/uw/hpies/crclib.py), not the build's bitwise loop. The day
screen is re-applied with its own constants; sample bytes, the index, the
manifest totals and the download-plan hashes are checked. Exits non-zero on
the first failure.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_rs01slbs_hpies_hef_e1a_electrode_adc_counts_i32"
SERIES_ID = "hef_e1a_electrode_adc_counts_i32"
MIN_RECORDS = 30_000
MAX_CRC_FAIL = 0.005
MAX_MALFORMED = 0.005
MAX_OUTSIDE_FRAMES = 0.001
MIN_SPAN, MAX_SPAN = 86400.0 - 1800.0, 86400.0 + 900.0
LIVE_LO, LIVE_HI = 1, (1 << 23) - 2
MAX_OUT_OF_RANGE = 0.001
MIN_DISTINCT, MAX_MODE, MAX_RUN = 500, 0.02, 30
MIN_DAYS = 100

SYNC_RE = re.compile(rb"(?=\xa3\x9d\x7a)")
CRCTA = [0, 4225, 8450, 12675, 16900, 21125, 25350, 29575,
         33800, 38025, 42250, 46475, 50700, 54925, 59150, 63375]
CRCTB = [0, 4489, 8978, 12955, 17956, 22445, 25910, 29887,
         35912, 40385, 44890, 48851, 51820, 56293, 59774, 63735]
TAG = b"#3__DE "


def crc3kerm(buf: bytes) -> int:
    crc = 0
    for ch in buf:
        c = crc ^ ch
        crc = (crc >> 8) ^ (CRCTA[(c & 240) >> 4] ^ CRCTB[c & 15])
    return crc


def scan(raw: bytes):
    """Every XOR-valid port-agent frame not overlapping an earlier valid one."""
    stream = []
    first_ts = last_ts = None
    covered = 0
    end_prev = 0
    for m in SYNC_RE.finditer(raw):
        pos = m.start()
        if pos < end_prev or pos + 16 > len(raw):
            continue
        ftype = raw[pos + 3]
        length, ck = struct.unpack_from(">HH", raw, pos + 4)
        if length < 16 or pos + length > len(raw):
            continue
        x = 0
        for b in raw[pos:pos + 6] + raw[pos + 8:pos + length]:
            x ^= b
        if x != ck:
            continue
        end_prev = pos + length
        covered += length
        if ftype == 1:
            stream.append(raw[pos + 16:pos + length])
            ts = struct.unpack_from(">Q", raw, pos + 8)[0] / 2**32 - 2208988800
            first_ts = ts if first_ts is None else first_ts
            last_ts = ts
    return b"".join(stream), first_ts, last_ts, covered


def is_int(tok: bytes, signed: bool) -> bool:
    if signed and tok[:1] == b"-":
        tok = tok[1:]
    return tok.isdigit()


def records(stream: bytes):
    """Return (e1a values, crc failures, malformed tag occurrences)."""
    vals = []
    crc_fail = 0
    lines = stream.split(b"\r\n")
    for line in lines[:-1]:            # the final piece is not CR LF terminated
        i = line.rfind(TAG)
        if i < 0:
            continue
        data, sep, crc = line[i:].rpartition(b"*")
        if not sep or len(crc) != 4 or not all(c in b"0123456789abcdefABCDEF" for c in crc):
            continue
        body = data[:-2] if data.endswith(b"\\r") else data
        toks = body[len(TAG):].split(b" ")
        if len(toks) != 7 or not is_int(toks[0], False) or not all(is_int(t, True) for t in toks[1:]):
            continue
        if crc3kerm(data) != int(crc, 16):
            crc_fail += 1
            continue
        vals.append(int(toks[2]))
    malformed = stream.count(b"#3__DE") - len(vals) - crc_fail
    return vals, crc_fail, malformed


def longest_run(a):
    best = run = 0
    prev = None
    for v in a:
        run = run + 1 if v == prev else 1
        prev = v
        best = max(best, run)
    return best


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path: Path):
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def selftest():
    assert crc3kerm(b"#3__DE 19 326217 280739 352392 7603 314092 329591") == 0x05FB
    assert crc3kerm(b"#3__DE 449 326019 280682 352448 7700 314208 329559\\r") == 0xC16D
    s = (b"#3__DE 19 326217 280739 352392 7603 314092 329591*05fb\r\n"
         b"#5_\\r*bc1e#3__DE 449 326019 280682 352448 7700 314208 329559\\r*c16d\r\n"
         b"#3__DE 19 326217 280739 352392 7603 314092 329591*05fc\r\n"
         b"#3__DE 29 3262\r\n#3__DE 39 1 2 3 4 5 6*0")
    v, cf, mal = records(s)
    assert v == [280739, 280682] and cf == 1 and mal == 2, (v, cf, mal)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    selftest()
    dd = Path(a.data_dir)
    root = dd if dd.is_absolute() else Path(a.repo_root) / dd
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != {SERIES_ID}:
        fail(f"manifest series {sorted(mseries)} != [{SERIES_ID}]")
    ms = mseries[SERIES_ID]
    if ms.get("role") != "primary" or ms.get("bit_width") != 32 or ms.get("numeric_kind") != "int":
        fail("manifest role/kind/width")
    sources = read_tsv(recipe / "sources.tsv")
    plan = {r["day"]: r for r in read_tsv(root / "downloads" / DATASET_ID / "download_plan.tsv")}
    index = [json.loads(ln) for ln in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()
             if ln.strip()]
    by_day = {r["utc_day"]: r for r in index}
    if len(by_day) != len(index):
        fail("duplicate index rows")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    accepted = []
    tot_crc = tot_mal = 0
    for src in sources:
        day = src["day"]
        rec = plan.get(day)
        if rec is None:
            fail(f"{day} missing from download_plan.tsv")
        sp = sdir / f"{day}.bin"
        if rec["status"] != "accepted":
            if day in by_day or sp.exists():
                fail(f"{day} was screen-rejected but has a sample")
            continue
        accepted.append(day)
        raw = (root / "downloads" / DATASET_ID / src["filename"]).read_bytes()
        if len(raw) != int(src["size_bytes"]):
            fail(f"{day}: size {len(raw)} != pinned {src['size_bytes']}")
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            fail(f"{day}: sha256 differs from download_plan.tsv")
        stream, t0, t1, covered = scan(raw)
        if t0 is None:
            fail(f"{day}: no type-1 frames")
        v, crc_fail, malformed = records(stream)
        n = len(v)
        tot_crc += crc_fail
        tot_mal += malformed
        if n < MIN_RECORDS:
            fail(f"{day}: {n} CRC-valid DE records")
        if crc_fail > MAX_CRC_FAIL * n or malformed > MAX_MALFORMED * n:
            fail(f"{day}: crc_fail={crc_fail} malformed={malformed}")
        if len(raw) - covered > MAX_OUTSIDE_FRAMES * len(raw):
            fail(f"{day}: {len(raw) - covered} bytes outside valid frames")
        if not (MIN_SPAN <= t1 - t0 <= MAX_SPAN):
            fail(f"{day}: type-1 frames span {t1 - t0:.1f} s, not a complete day")
        oor = sum(1 for x in v if x < LIVE_LO or x > LIVE_HI)
        if oor > MAX_OUT_OF_RANGE * n:
            fail(f"{day}: {oor} e1a values outside the live range")
        h = collections.Counter(v)
        if len(h) < MIN_DISTINCT or h.most_common(1)[0][1] > MAX_MODE * n or longest_run(v) > MAX_RUN:
            fail(f"{day}: degenerate e1a (distinct={len(h)})")
        blob = struct.pack(f"<{n}i", *v)
        if not sp.is_file() or sp.read_bytes() != blob:
            fail(f"{day}: sample bytes differ from the independent re-derivation")
        row = by_day.get(day)
        if row is None:
            fail(f"{day}: no index row")
        stored = struct.unpack(f"<{n}i", sp.read_bytes())
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.bin",
                "numeric_kind": "int", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": 4 * n, "value_count": n, "min": min(stored), "max": max(stored),
                "sha256": hashlib.sha256(blob).hexdigest(), "source_sha256": rec["sha256"],
                "source_file": src["filename"]}
        for key, val in want.items():
            if row.get(key) != val:
                fail(f"{day}: index {key}={row.get(key)!r} != {val!r}")
        print(f"verified day={day} records={n} crc_fail={crc_fail} malformed={malformed} "
              f"e1a={min(v)}..{max(v)} distinct={len(h)}", flush=True)
    if len(index) != len(accepted):
        fail(f"index has {len(index)} rows, expected {len(accepted)}")
    files = sorted(p.name for p in sdir.glob("*"))
    if files != sorted(f"{d}.bin" for d in accepted):
        fail("stray or missing sample files")
    tot = sum(r["sample_size_bytes"] for r in index)
    if ms.get("sample_count") != len(index) or ms.get("total_size_bytes") != tot:
        fail(f"manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
             f"!= realized {len(index)}/{tot}")
    if len(accepted) < MIN_DAYS:
        fail(f"only {len(accepted)} accepted days (< {MIN_DAYS})")
    print(f"verify_ok days={len(accepted)} bytes={tot} values={tot // 4} crc_fail={tot_crc} malformed={tot_mal}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
