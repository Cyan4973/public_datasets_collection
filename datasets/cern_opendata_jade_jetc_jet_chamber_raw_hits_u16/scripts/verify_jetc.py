#!/usr/bin/env python3
"""Independent verification for the JADE JETC raw-hit recipe.

Re-derives every run sample from the local FPACK tape files with a separate
code path (integer word tuples, logical records assembled from all of their
segments before bank reassembly), then checks samples, index, build stats and
manifest. Same policy as the build: period-27 HEAD, JETC NR 0 / 'B16 ' /
format code 102 everywhere (fatal otherwise); hw[1]!=0 banks and malformed
banks skipped and counted; complete runs only (begin record first, followed
by another run inside the same contiguous block); runs with < 1000 hits
skipped; runs containing JETC banks in non-physics (HEAD type != 1)
records are special runs and skipped whole; no value filtering or remapping.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "cern_opendata_jade_jetc_jet_chamber_raw_hits_u16"
NW = 6930
AMP = "jetc_hit_pulse_amplitude_left_u16"
TIME = "jetc_hit_drift_time_u16"
MIN_RUN_HITS = 1000
TAG = {name: struct.unpack(">I", name.encode())[0] for name in ("HEAD", "JETC", "RUNE", "VENT", "B16 ")}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def selection(recipe: Path):
    rows = []
    for line in (recipe / "selection.tsv").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            b, t, f, size, adler, _fid = line.split("\t")
            rows.append((b, t, f, int(size), adler))
    return rows


def logical_records(paths):
    """Yield (run, event, [bank pieces]) where a piece is (name, nr, ncol*nrow, nprev, words)."""
    open_key = None
    pieces = []
    for path in paths:
        with path.open("rb") as fh:
            while True:
                raw = fh.read(NW * 4)
                if not raw:
                    break
                if len(raw) != NW * 4:
                    fail(f"{path}: partial physical record")
                w = struct.unpack(f">{NW}I", raw)
                if w[0] != NW or w[1] > NW:
                    fail(f"{path}: bad record header")
                i = 2
                while i < w[1]:
                    if w[i] != 0x04030201 or w[i + 1] != 17 or w[i + 3] != TAG["RUNE"] or w[i + 4] != TAG["VENT"]:
                        fail(f"{path}: bad segment header")
                    run, event, code, nd = w[i + 5], w[i + 6], w[i + 9], w[i + 10]
                    j, end = i + 11, i + 11 + nd
                    if end > w[1]:
                        fail(f"{path}: segment overruns record")
                    if code in (0, 1):
                        if open_key is not None:
                            fail("unterminated logical record inside block")
                        open_key, pieces = (run, event), []
                    elif open_key is None:
                        i = end
                        continue  # orphan continuation at block start
                    elif open_key != (run, event):
                        fail("continuation segment key mismatch")
                    while j < end:
                        if w[j] != 10:
                            fail("bad bank header length")
                        n = w[j + 8]
                        pieces.append((w[j + 1], w[j + 3], w[j + 4] * w[j + 5], w[j + 7], w[j + 9], w[j + 10 : j + 10 + n]))
                        j += 10 + n
                    if j != end:
                        fail("bank walk overran segment")
                    if code in (0, 3):
                        yield open_key[0], open_key[1], pieces
                        open_key, pieces = None, []
                    i = end


def assemble(pieces):
    banks = {}
    for name, nr, total, nprev, fmt, words in pieces:
        key = (name, nr)
        if nprev == 0:
            if key in banks:
                fail("duplicate bank")
            banks[key] = [total, fmt, list(words)]
        else:
            if key not in banks or len(banks[key][2]) != nprev:
                fail("bank continuation mismatch")
            banks[key][2].extend(words)
    for key, (total, _fmt, words) in banks.items():
        if len(words) != total:
            fail(f"incomplete bank {key}")
    return banks


def halfwords(words):
    return struct.unpack(f">{2 * len(words)}H", struct.pack(f">{len(words)}I", *words))


def derive(recipe: Path, downloads: Path, counters: dict):
    """Yield (run, block, amp, time) for every complete run, block by block."""
    rows = selection(recipe)
    blocks = []
    for b, t, f, size, adler in rows:
        p = downloads / t / f
        if not p.is_file() or p.stat().st_size != size:
            fail(f"missing/wrong-size {p}")
        a = 1
        with p.open("rb") as fh:
            while chunk := fh.read(1 << 24):
                a = zlib.adler32(chunk, a)
        if f"{a & 0xFFFFFFFF:08x}" != adler:
            fail(f"adler32 mismatch {p}")
        if not blocks or blocks[-1][0] != b:
            blocks.append((b, []))
        blocks[-1][1].append(p)
    for block, paths in blocks:
        order = []  # list of [run, began, amp list, time list]
        for run, event, pieces in logical_records(paths):
            banks = assemble(pieces)
            head = banks.get((TAG["HEAD"], 0))
            jetc = [k for k in banks if k[0] == TAG["JETC"]]
            htype = None
            if head is not None:
                hh = halfwords(head[2])
                if hh[8] != 27 or hh[9] != run or hh[10] != event:
                    fail(f"HEAD mismatch at {run},{event}")
                htype = hh[11]
            if not order or order[-1][0] != run:
                if any(o[0] == run for o in order):
                    fail(f"run {run} non-contiguous")
                order.append([run, event == 0 and htype == 64, array.array("H"), array.array("H"), 0])
            if not jetc:
                continue
            if jetc != [(TAG["JETC"], 0)] or htype is None:
                fail(f"unexpected JETC bank set {jetc} / record type {htype} at {run},{event}")
            counters["jetc_banks"] += 1
            if htype != 1:
                counters["jetc_banks_in_nonphysics_records"] += 1
                order[-1][4] += 1
                continue
            _total, fmt, words = banks[(TAG["JETC"], 0)]
            if fmt != TAG["B16 "]:
                fail("JETC not B16")
            hw = halfwords(words)
            if hw[0] != 102:
                fail(f"JETC header {hw[:2]} at {run},{event}")
            if hw[1]:
                counters["jetc_banks_skipped_nonzero_hw1"] += 1
                hv = counters["jetc_skipped_hw1_values"]
                hv[str(hw[1])] = hv.get(str(hw[1]), 0) + 1
                continue
            p = hw[2:100]
            good = (
                p[0] == 1
                and p[96] == p[97]
                and len(hw) == 99 + p[97]
                and all(p[k] <= p[k + 1] and (p[k + 1] - 1) % 4 == 0 for k in range(96))
                and all(hw[100 + q] // 128 == k for k in range(96) for q in range(p[k] - 1, p[k + 1] - 1, 4))
            )
            if not good:
                counters["jetc_banks_skipped_malformed"] += 1
                continue
            order[-1][2].extend(hw[101::4])
            order[-1][3].extend(hw[103::4])
        for idx, (run, began, amp, tim, special) in enumerate(order):
            terminated = idx + 1 < len(order)
            if began and terminated and not special and len(amp) >= MIN_RUN_HITS:
                yield run, block, amp, tim
            else:
                counters["runs_not_emitted"] += 1
        order.clear()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe, root = Path(args.recipe), Path(args.data_root)
    counters = {"jetc_banks": 0, "jetc_banks_skipped_nonzero_hw1": 0, "jetc_skipped_hw1_values": {}, "jetc_banks_skipped_malformed": 0, "jetc_banks_in_nonphysics_records": 0, "runs_not_emitted": 0}
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_series = {AMP: {}, TIME: {}}
    for r in rows:
        if r["dataset_id"] != DATASET_ID or r["series_id"] not in by_series:
            fail(f"bad index row {r}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail("bad index dtype fields")
        if r["run"] in by_series[r["series_id"]]:
            fail(f"duplicate index row for run {r['run']}")
        by_series[r["series_id"]][r["run"]] = r
    seen = set()
    for run, block, amp, tim in derive(recipe, root / "downloads" / DATASET_ID, counters):
        if run in seen:
            fail(f"run {run} derived twice")
        seen.add(run)
        if len(amp) != len(tim):
            fail("series misaligned")
        for sid, vals in ((AMP, amp), (TIME, tim)):
            row = by_series[sid].get(run)
            if row is None:
                fail(f"{sid}: derived run {run} missing from index")
            le = array.array("H", vals)
            if sys.byteorder == "big":
                le.byteswap()
            expected = le.tobytes()
            path = root / row["sample_path"]
            if path.read_bytes() != expected:
                fail(f"{path}: bytes differ from re-derivation")
            if (row["value_count"], row["sample_size_bytes"], row["tape_block"]) != (len(vals), len(expected), block):
                fail(f"{path}: index count/size/block mismatch")
            if row["sha256"] != hashlib.sha256(expected).hexdigest() or row["min_value"] != min(vals) or row["max_value"] != max(vals):
                fail(f"{path}: index sha/min/max mismatch")
            if len(set(vals)) < 16:
                fail(f"{path}: degenerate sample")
            if sid == AMP and max(vals) > 4095:
                fail(f"{path}: amplitude above 12-bit ADC range")
            if sid == TIME and max(vals) >= 32768:
                fail(f"{path}: drift time above 15-bit range")
    if not seen:
        fail("no complete runs derived")
    for sid in by_series:
        if set(by_series[sid]) != seen:
            fail(f"{sid}: index runs differ from re-derived runs ({len(by_series[sid])} vs {len(seen)})")
    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    for k in ("jetc_banks", "jetc_banks_skipped_nonzero_hw1", "jetc_skipped_hw1_values", "jetc_banks_skipped_malformed", "jetc_banks_in_nonphysics_records"):
        if stats["structure"][k] != counters[k]:
            fail(f"build stat {k}={stats['structure'][k]} vs verify {counters[k]}")
    if counters["jetc_banks_skipped_malformed"] > 0.001 * counters["jetc_banks"]:
        fail("malformed bank fraction above 0.1%")
    if counters["jetc_banks_skipped_nonzero_hw1"] > 0.05 * counters["jetc_banks"]:
        fail("nonzero-hw1 bank fraction above 5%")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    total_values = 0
    for s in manifest["series"]:
        if s.get("role") != "primary":
            continue
        rs = list(by_series[s["id"]].values())
        size = sum(r["sample_size_bytes"] for r in rs)
        if s["sample_count"] != len(rs) or s["total_size_bytes"] != size:
            fail(f"manifest {s['id']}: sample_count/total_size {s['sample_count']}/{s['total_size_bytes']} vs {len(rs)}/{size}")
        med = statistics.median(r["value_count"] for r in rs)
        if med < 1000:
            fail(f"{s['id']}: median sample values {med} < 1000")
        total_values += sum(r["value_count"] for r in rs)
    if total_values < 10000:
        fail("primary floor")
    print(json.dumps({"verified_runs": len(seen), "primary_values": total_values, **counters}, sort_keys=True))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
