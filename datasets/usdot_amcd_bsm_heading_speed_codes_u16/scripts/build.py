"""Build AMCD BSM heading / speed J2735 code samples (uint16 LE) from local CSVs.

Usage: build.py <DATA_ROOT>

Per (obu_id, test_no) record:
  1. read the group CSV (csv module), check header and obu/test on every row;
  2. sort the rows (VCC-server reception events, one per forwarding RSU) by
     (time_received, :id) and collapse multi-RSU relay copies: a row is
     dropped when an already-kept message with the identical Part-I payload
     key (raw text of pins.PAYLOAD_FIELDS, latitude .. brake_applied_status)
     was received < DEDUP_WINDOW_MS (50 ms) earlier, checked against every
     kept message in that trailing window; same-ms rows with different
     payloads are all kept; identical payloads >= 50 ms apart (the OBU's
     native repeat ~100 ms later) are kept;
  3. keep the surviving messages in (time_received, :id) order (irregular
     cadence, kept as received, no resampling);
  4. drop messages with an empty speed or heading field (counted), convert
     heading/0.0125 and speed/0.02 to integers with an |error| < 1e-6 lattice
     assert (an off-lattice or out-of-range value rejects the whole record),
     drop messages carrying a J2735 'unavailable' code (heading 28800,
     speed 8191; counted), so heading and speed stay message-aligned;
  5. reject the record (both series) when it has < 1000 messages, any series
     whose most common value covers >= 80 % of messages, or < 64 distinct
     values;
  6. write <series>/obuNNN_testT.bin as little-endian uint16.
"""

import collections
import csv
import hashlib
import json
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402


class RecordReject(Exception):
    pass


def to_code(text: str, step: float, what: str) -> int:
    q = float(text) / step
    code = round(q)
    if abs(q - code) >= pins.LATTICE_TOL:
        raise RecordReject(f"{what} {text!r} is off the {step} lattice (q={q!r})")
    return code


def convert_rows(rows, obu: int, test: int) -> dict:
    """rows: iterable of CSV rows in pins.CSV_FIELDS order."""
    nf = len(pins.CSV_FIELDS)
    ci, co, ct, ctr, cm = (pins.COL[k] for k in (":id", "obu_id", "test_no", "time_received",
                                                 "mode_of_transmission"))
    cs, ch = pins.COL["speed"], pins.COL["heading"]
    events = []
    rows_by_mode = collections.Counter()
    for row in rows:
        if len(row) != nf:
            raise RecordReject(f"row {len(events) + 1} has {len(row)} fields")
        if row[co] != str(obu) or row[ct] != str(test):
            raise RecordReject(f"row {len(events) + 1} belongs to obu {row[co]} test {row[ct]}")
        rows_by_mode[row[cm]] += 1
        key = tuple(row[c] for c in pins.PAYLOAD_COLS)
        events.append((int(row[ctr]), row[ci], key, row[cm], row[cs], row[ch]))
    source_rows = len(events)
    events.sort(key=lambda e: (e[0], e[1]))

    # Relay-copy collapse: trailing window of kept messages (time, key); a row
    # is dropped when any kept message received in the last DEDUP_WINDOW_MS has
    # the same payload key (not only the last kept message, so interleaved
    # copies are caught).
    window = pins.DEDUP_WINDOW_MS
    recent = collections.deque()          # kept (t, key) with now - t < window
    recent_keys = collections.Counter()   # multiset of keys in `recent`
    kept = []
    kept_by_mode = collections.Counter()
    copy_delta_hist = collections.Counter()
    for t, _rid, key, mode, speed, heading in events:
        while recent and t - recent[0][0] >= window:
            recent_keys[recent.popleft()[1]] -= 1
        if recent_keys[key] > 0:
            d = t - max(rt for rt, rk in recent if rk == key)
            copy_delta_hist["00-04" if d < 5 else "05-09" if d < 10 else "10-19" if d < 20 else "20-49"] += 1
            continue
        recent.append((t, key))
        recent_keys[key] += 1
        kept.append((t, speed, heading))
        kept_by_mode[mode] += 1
    relay_copies = source_rows - len(kept)

    hstep = float(pins.HEADING_STEP)
    sstep = float(pins.SPEED_STEP)
    heading_codes, speed_codes = [], []
    missing = sentinel = 0
    for t, speed, heading in kept:
        if speed == "" or heading == "":
            missing += 1
            continue
        h = to_code(heading, hstep, "heading")
        s = to_code(speed, sstep, "speed")
        if not 0 <= h <= pins.HEADING_UNAVAILABLE or not 0 <= s <= pins.SPEED_UNAVAILABLE:
            raise RecordReject(f"out-of-range code heading={h} speed={s} at time_received {t}")
        if h == pins.HEADING_UNAVAILABLE or s == pins.SPEED_UNAVAILABLE:
            sentinel += 1
            continue
        heading_codes.append(h)
        speed_codes.append(s)
    return {
        "source_rows": source_rows,
        "rows_by_mode_of_transmission": dict(sorted(rows_by_mode.items())),
        "relay_copies_dropped": relay_copies,
        "relay_copy_delta_ms_hist": dict(sorted(copy_delta_hist.items())),
        "kept_messages": len(kept),
        "kept_by_mode_of_transmission": dict(sorted(kept_by_mode.items())),
        "missing_dropped": missing,
        "sentinel_dropped": sentinel,
        "time_received_first": kept[0][0] if kept else None,
        "time_received_last": kept[-1][0] if kept else None,
        "heading": heading_codes,
        "speed": speed_codes,
    }


def qc(rec: dict) -> dict:
    n = len(rec["heading"])
    out = {"messages": n}
    if n < pins.MIN_MESSAGES:
        raise RecordReject(f"only {n} messages")
    for name in ("heading", "speed"):
        counts = collections.Counter(rec[name])
        mode_value, mode_count = counts.most_common(1)[0]
        share = mode_count / n
        out[f"{name}_mode_value"] = mode_value
        out[f"{name}_mode_share"] = round(share, 6)
        out[f"{name}_distinct"] = len(counts)
        out[f"{name}_zero_share"] = round(counts.get(0, 0) / n, 6)
        if share >= pins.MAX_MODE_SHARE:
            raise RecordReject(f"{name} mode {mode_value} covers {share:.3f} >= {pins.MAX_MODE_SHARE}")
        if len(counts) < pins.MIN_DISTINCT:
            raise RecordReject(f"{name} has only {len(counts)} distinct values")
    return out


def read_group(path: str, obu: int, test: int) -> dict:
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != pins.CSV_FIELDS:
            raise RecordReject(f"header {header!r}")
        return convert_rows(reader, obu, test)


def main() -> None:
    data_root = sys.argv[1]
    did = pins.DATASET_ID
    dl = os.path.join(data_root, "downloads", did)
    sample_root = os.path.join(data_root, "samples", did)
    index_dir = os.path.join(data_root, "index", did)
    filtered = os.path.join(data_root, "filtered", did)
    if os.path.isdir(sample_root):
        shutil.rmtree(sample_root)
    for sid, _ in pins.SERIES:
        os.makedirs(os.path.join(sample_root, sid), exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered, exist_ok=True)

    index_rows = []
    records = []
    rejected = []
    for obu, test, n in pins.GROUPS:
        path = os.path.join(dl, pins.csv_name(obu, test))
        if not os.path.isfile(path):
            sys.exit(f"FATAL: missing {path}; run download.sh")
        try:
            rec = read_group(path, obu, test)
            if rec["source_rows"] != n:
                sys.exit(f"FATAL: {path} has {rec['source_rows']} rows, pinned count(*) {n}")
            stats = qc(rec)
        except RecordReject as exc:
            print(f"reject obu {obu} test {test}: {exc}")
            rejected.append({"obu_id": obu, "test_no": test, "reason": str(exc)})
            continue
        stem = pins.sample_stem(obu, test)
        for sid, name in pins.SERIES:
            values = rec[name]
            raw = struct.pack(f"<{len(values)}H", *values)
            rel = f"samples/{did}/{sid}/{stem}.bin"
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(raw)
            index_rows.append({
                "dataset_id": did,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(values),
                "min": min(values),
                "max": max(values),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "obu_id": obu,
                "test_no": test,
                "source_field": name,
            })
        meta = {k: v for k, v in rec.items() if k not in ("heading", "speed")}
        meta.update(stats)
        meta.update({"obu_id": obu, "test_no": test})
        records.append(meta)
        print(f"ok obu {obu:3d} test {test}: rows={rec['source_rows']} relay={rec['relay_copies_dropped']} "
              f"missing={rec['missing_dropped']} sentinel={rec['sentinel_dropped']} msgs={stats['messages']} "
              f"hmode={stats['heading_mode_share']:.3f} smode={stats['speed_mode_share']:.3f}")

    index_rows.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    totals = {sid: {"samples": 0, "values": 0, "bytes": 0} for sid, _ in pins.SERIES}
    for row in index_rows:
        t = totals[row["series_id"]]
        t["samples"] += 1
        t["values"] += row["value_count"]
        t["bytes"] += row["sample_size_bytes"]
    summary = {
        "dataset_id": did,
        "records_kept": len(records),
        "records_rejected": rejected,
        "source_rows": sum(r["source_rows"] for r in records),
        "dedup_window_ms": pins.DEDUP_WINDOW_MS,
        "relay_copies_dropped": sum(r["relay_copies_dropped"] for r in records),
        "kept_messages": sum(r["kept_messages"] for r in records),
        "missing_dropped": sum(r["missing_dropped"] for r in records),
        "sentinel_dropped": sum(r["sentinel_dropped"] for r in records),
        "messages": sum(r["messages"] for r in records),
        "series_totals": totals,
        "records": records,
    }
    with open(os.path.join(filtered, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}, sort_keys=True))
    if not records:
        sys.exit("FATAL: no records kept")


if __name__ == "__main__":
    main()
