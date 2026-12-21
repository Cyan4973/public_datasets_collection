#!/usr/bin/env python3
"""Build JADE raw jet-chamber (JETC) hit streams from FPACK/BOS tape files.

Pure standard library. Layout (all words big-endian 32-bit):

* physical record: 6930 words = [NW=6930, NUSED, segments ...]
* segment: 11-word header [0x04030201, 17, seq, 'RUNE', 'VENT', run, event,
  w7, w8, segcode, NDATA] followed by NDATA words of banks.
  segcode 0 = complete logical record, 1 = first, 2 = middle, 3 = last.
* bank piece: 10-word header [10, name, '    ', NR, NCOL, NROW, NCODE, NPREV,
  NDATA, fmt] followed by NDATA words. A bank split across physical records is
  repeated with NPREV = words already given; it is complete when its length
  reaches NCOL*NROW.
* JETC (NR=0, 'B16 ', format code hw[0]=102, period-27 raw data): big-endian
  halfwords hw[0..1] header, hw[2..99] cumulative 1-based cell pointers
  (hw[99]-1 = hit halfwords), hits of four halfwords from hw[100]:
  (8*wire+hit, amplitude left end, amplitude right end, drift time).

One sample per complete data-taking run of a contiguous file block: the run's
first logical record must be its begin record (event 0, HEAD type 64) and the
run must be followed by another run inside the same block.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "cern_opendata_jade_jetc_jet_chamber_raw_hits_u16"
REC_WORDS = 6930
REC_BYTES = REC_WORDS * 4
FMT_CODE = 0x04030201
SEG_HEAD_LEN = 17
EXPECTED_PERIOD = 27
JETC_FORMAT = 102
MIN_RUN_HITS = 1000
MAX_MALFORMED_FRACTION = 0.001
MAX_HW1_FRACTION = 0.05
SERIES = {
    "amp": "jetc_hit_pulse_amplitude_left_u16",
    "time": "jetc_hit_drift_time_u16",
}
SEG_HDR = struct.Struct(">11I")
BANK_HDR = struct.Struct(">I4s4sIIIIII4s")
BIG_ENDIAN_HOST = sys.byteorder == "big"


class FormatError(RuntimeError):
    pass


def read_selection(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        block, tape, fname, size, adler, file_id = line.split("\t")
        rows.append(
            {"block": block, "tape": tape, "file": fname, "size": int(size), "adler32": adler, "file_id": file_id}
        )
    return rows


def blocks_of(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    out: list[tuple[str, list[dict]]] = []
    for row in rows:
        if not out or out[-1][0] != row["block"]:
            out.append((row["block"], []))
        out[-1][1].append(row)
    return out


def iter_segments(paths: list[Path], stats: dict):
    """Yield (segcode, run, event, payload_bytes) for every segment in order."""
    for path in paths:
        size = path.stat().st_size
        if size % REC_BYTES:
            raise FormatError(f"{path.name}: size {size} is not a multiple of {REC_BYTES}")
        with path.open("rb") as handle:
            rec_no = 0
            while True:
                buf = handle.read(REC_BYTES)
                if not buf:
                    break
                if len(buf) != REC_BYTES:
                    raise FormatError(f"{path.name}: short physical record {rec_no}")
                nw, nused = struct.unpack_from(">2I", buf, 0)
                if nw != REC_WORDS or not (13 <= nused <= REC_WORDS):
                    raise FormatError(f"{path.name}: bad physical record header {nw} {nused} at {rec_no}")
                pos = 2
                while pos < nused:
                    if pos + 11 > nused:
                        raise FormatError(f"{path.name}: truncated segment header at record {rec_no}")
                    h = SEG_HDR.unpack_from(buf, pos * 4)
                    if h[0] != FMT_CODE or h[1] != SEG_HEAD_LEN or h[3:5] != (0x52554E45, 0x56454E54):
                        raise FormatError(f"{path.name}: bad segment header at record {rec_no} word {pos}")
                    ndata = h[10]
                    end = pos + 11 + ndata
                    if end > nused or h[9] not in (0, 1, 2, 3):
                        raise FormatError(f"{path.name}: bad segment length/code at record {rec_no}")
                    yield h[9], h[5], h[6], buf[(pos + 11) * 4 : end * 4]
                    pos = end
                rec_no += 1
            stats["physical_records"] += rec_no


def iter_logical_records(paths: list[Path], stats: dict):
    """Reassemble logical records; yield (run, event, {(name, nr): (fmt, bytes)})."""
    current = None  # [run, event, banks(dict), partial(dict)]
    for segcode, run, event, payload in iter_segments(paths, stats):
        if segcode in (0, 1):
            if current is not None:
                raise FormatError(f"logical record {current[:2]} not terminated before {run},{event}")
            current = [run, event, {}, {}]
        else:
            if current is None:
                stats["orphan_continuation_segments"] += 1
                continue
            if (current[0], current[1]) != (run, event):
                raise FormatError(f"continuation key {run},{event} != open record {current[:2]}")
        banks, partial = current[2], current[3]
        off = 0
        n = len(payload)
        while off < n:
            if off + 40 > n:
                raise FormatError("truncated bank header")
            (hl, name, name2, nr, ncol, nrow, ncode, nprev, ndata, fmt) = BANK_HDR.unpack_from(payload, off)
            if hl != 10 or off + 40 + 4 * ndata > n:
                raise FormatError(f"bad bank header {name!r} in record {run},{event}")
            data = payload[off + 40 : off + 40 + 4 * ndata]
            off += 40 + 4 * ndata
            key = (name.decode("latin1"), nr)
            total = ncol * nrow
            if nprev == 0:
                if key in partial or key in banks:
                    raise FormatError(f"duplicate bank {key} in record {run},{event}")
                partial[key] = [fmt, bytearray(data), total]
            else:
                piece = partial.get(key)
                if piece is None or len(piece[1]) != 4 * nprev or piece[2] != total:
                    raise FormatError(f"bank continuation mismatch {key} in record {run},{event}")
                piece[1] += data
                stats["split_bank_continuations"] += 1
            piece = partial[key]
            if len(piece[1]) == 4 * total:
                banks[key] = (piece[0].decode("latin1"), bytes(piece[1]))
                del partial[key]
            elif len(piece[1]) > 4 * total:
                raise FormatError(f"bank overflow {key} in record {run},{event}")
        if segcode in (0, 3):
            if partial:
                raise FormatError(f"unfinished banks {sorted(partial)} in record {run},{event}")
            stats["logical_records"] += 1
            yield current[0], current[1], banks
            current = None
    if current is not None:
        stats["unterminated_logical_records_at_block_end"] += 1


def be_halfwords(raw: bytes) -> array.array:
    hw = array.array("H", raw)
    if not BIG_ENDIAN_HOST:
        hw.byteswap()
    return hw


def decode_jetc(fmt: str, raw: bytes, stats: dict):
    """Return (amplitude_left, drift_time) arrays, or None for a skipped bank.

    Fatal (wrong regime): format tag != 'B16 ', format code != 102.
    Skipped and counted: hw[1] != 0 (readout-status word; observed values 1 and 3;
    hw[1]=1 banks often carry a trailing non-hit interval after cell 96, hw[1]=3
    banks are rare, very large readouts) and structurally malformed banks.
    """
    if fmt != "B16 ":
        raise FormatError(f"JETC bank format tag {fmt!r}")
    hw = be_halfwords(raw)
    if len(hw) < 100 or hw[0] != JETC_FORMAT:
        raise FormatError(f"JETC format code {hw[0] if hw else None} != {JETC_FORMAT}")
    if hw[1] != 0:
        stats["jetc_banks_skipped_nonzero_hw1"] += 1
        vals = stats["jetc_skipped_hw1_values"]
        vals[str(hw[1])] = vals.get(str(hw[1]), 0) + 1
        return None
    ptr = hw[2:100]
    ok = ptr[0] == 1 and ptr[96] == ptr[97] and 100 + ptr[97] - 1 == len(hw)
    if ok:
        for k in range(96):
            if ptr[k + 1] < ptr[k] or (ptr[k + 1] - 1) % 4:
                ok = False
                break
    if ok:
        hits = hw[100:]
        for k in range(96):
            for p in range(ptr[k] - 1, ptr[k + 1] - 1, 4):
                if (hits[p] >> 7) != k:  # wire code = 8*wire + hit; cell = wire // 16
                    ok = False
                    break
            if not ok:
                break
    if not ok:
        stats["jetc_banks_skipped_malformed"] += 1
        return None
    return hits[1::4], hits[3::4]


def run_block(block: str, paths: list[Path], stats: dict):
    """Yield complete runs: dict(run, events, amp, time, first_event)."""
    seen_runs: set[int] = set()
    cur = None
    for run, event, banks in iter_logical_records(paths, stats):
        head = banks.get(("HEAD", 0))
        jetc_keys = [k for k in banks if k[0] == "JETC"]
        htype = None
        if head is not None:
            hh = be_halfwords(head[1])
            if len(hh) < 12:
                raise FormatError("short HEAD bank")
            if hh[8] != EXPECTED_PERIOD:
                raise FormatError(f"HEAD period {hh[8]} != {EXPECTED_PERIOD} in {run},{event}")
            if hh[9] != run or hh[10] != event:
                raise FormatError(f"HEAD run/event {hh[9]},{hh[10]} != key {run},{event}")
            htype = hh[11]
        elif jetc_keys:
            raise FormatError(f"JETC without HEAD in {run},{event}")
        if cur is None or run != cur["run"]:
            if cur is not None:
                cur["terminated"] = True
                yield cur
            if run in seen_runs:
                raise FormatError(f"run {run} reappears non-contiguously in block {block}")
            seen_runs.add(run)
            cur = {
                "run": run,
                "block": block,
                # complete start: the run's first logical record is its begin record
                "starts_with_begin": event == 0 and htype == 64,
                "events": 0,
                "records": 0,
                "amp": array.array("H"),
                "time": array.array("H"),
                "terminated": False,
                "nonphysics_jetc": 0,
            }
        cur["records"] += 1
        if jetc_keys:
            if jetc_keys != [("JETC", 0)]:
                raise FormatError(f"unexpected JETC bank numbers {jetc_keys} in {run},{event}")
            stats["jetc_banks"] += 1
            if htype != 1:
                # special-run readout (e.g. type 15, seen in one run): the whole run is skipped
                stats["jetc_banks_in_nonphysics_records"] += 1
                cur["nonphysics_jetc"] += 1
                continue
            decoded = decode_jetc(*banks[("JETC", 0)], stats)
            if decoded is not None:
                cur["amp"].extend(decoded[0])
                cur["time"].extend(decoded[1])
                cur["events"] += 1
                stats["jetc_banks_used"] += 1
    if cur is not None:
        yield cur  # terminated stays False: cannot prove the run ended inside the block


def le_bytes(values: array.array) -> bytes:
    out = array.array("H", values)
    if BIG_ENDIAN_HOST:
        out.byteswap()
    return out.tobytes()


def build(args) -> None:
    recipe = Path(args.recipe)
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    rows = read_selection(recipe / "selection.tsv")
    for sid in SERIES.values():
        d = samples_root / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats = {k: 0 for k in [
        "physical_records", "logical_records", "split_bank_continuations", "orphan_continuation_segments",
        "unterminated_logical_records_at_block_end", "jetc_banks", "jetc_banks_used",
        "jetc_banks_skipped_nonzero_hw1", "jetc_banks_skipped_malformed", "jetc_banks_in_nonphysics_records",
    ]}
    stats["jetc_skipped_hw1_values"] = {}
    run_log = []
    index_rows = []
    all_runs: set[int] = set()
    for block, files in blocks_of(rows):
        paths = []
        for row in files:
            p = downloads / row["tape"] / row["file"]
            if not p.is_file() or p.stat().st_size != row["size"]:
                raise SystemExit(f"missing or wrong-sized local file {p}")
            paths.append(p)
        for r in run_block(block, paths, stats):
            nhits = len(r["amp"])
            reason = "emitted"
            if not r["starts_with_begin"]:
                reason = "skipped_started_before_block"
            elif not r["terminated"]:
                reason = "skipped_unterminated_at_block_end"
            elif r["nonphysics_jetc"]:
                reason = "skipped_special_run_nonphysics_jetc"
            elif nhits < MIN_RUN_HITS:
                reason = "skipped_fewer_than_min_hits"
            run_log.append({"block": block, "run": r["run"], "records": r["records"], "jetc_events": r["events"],
                            "nonphysics_jetc": r["nonphysics_jetc"], "hits": nhits, "outcome": reason})
            print(f"block={block} run={r['run']} records={r['records']} jetc_events={r['events']} hits={nhits} {reason}",
                  flush=True)
            if reason != "emitted":
                continue
            if r["run"] in all_runs:
                raise SystemExit(f"run {r['run']} emitted twice")
            all_runs.add(r["run"])
            for key, sid in SERIES.items():
                vals = r[key]
                payload = le_bytes(vals)
                rel = f"samples/{DATASET_ID}/{sid}/run_{r['run']:05d}.bin"
                (data_root / rel).write_bytes(payload)
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(payload), "value_count": len(vals),
                    "min_value": min(vals), "max_value": max(vals), "zero_count": vals.count(0),
                    "run": r["run"], "tape_block": block, "jetc_events": r["events"],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
    if stats["jetc_banks_skipped_malformed"] > MAX_MALFORMED_FRACTION * max(stats["jetc_banks"], 1):
        raise SystemExit(f"too many malformed JETC banks: {stats['jetc_banks_skipped_malformed']} of {stats['jetc_banks']}")
    if stats["jetc_banks_skipped_nonzero_hw1"] > MAX_HW1_FRACTION * max(stats["jetc_banks"], 1):
        raise SystemExit(f"too many nonzero-hw1 JETC banks: {stats['jetc_banks_skipped_nonzero_hw1']} of {stats['jetc_banks']}")
    index_rows.sort(key=lambda x: (x["series_id"], x["run"]))
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    outcome_counts: dict[str, int] = {}
    for r in run_log:
        outcome_counts[r["outcome"]] = outcome_counts.get(r["outcome"], 0) + 1
    summary = {
        "dataset_id": DATASET_ID,
        "structure": stats,
        "run_outcomes": outcome_counts,
        "hits_in_emitted_runs": sum(r["hits"] for r in run_log if r["outcome"] == "emitted"),
        "hits_in_skipped_runs": sum(r["hits"] for r in run_log if r["outcome"] != "emitted"),
        "series": {},
        "runs": run_log,
    }
    for sid in SERIES.values():
        rs = [x for x in index_rows if x["series_id"] == sid]
        summary["series"][sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(x["sample_size_bytes"] for x in rs),
            "value_count": sum(x["value_count"] for x in rs),
            "zero_count": sum(x["zero_count"] for x in rs),
            "min_value": min(x["min_value"] for x in rs) if rs else None,
            "max_value": max(x["max_value"] for x in rs) if rs else None,
        }
    tmp = stats_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, stats_path)
    print(json.dumps({k: v for k, v in summary.items() if k != "runs"}, indent=1, sort_keys=True))
    if not index_rows:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build"])
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        build(args)
    except FormatError as exc:
        raise SystemExit(f"FATAL format error: {exc}")


if __name__ == "__main__":
    main()
