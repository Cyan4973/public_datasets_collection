"""Build SPARC 33 colon HRM int16 samples (units of 0.1 mmHg, sensor-major).

Per recording (sub-NN.txt, tab-separated, CR row separators):
  column 1 = time (s, 0.1 s step), column 2 = marker channel, columns 3.. =
  calibrated pressure (mmHg) per catheter sensor, oral end first.
Every pressure token must have at most 2 decimals with a hundredths digit of
0 or 5 (parsed internally as exact x20 half-step codes). Sensor columns that
are constant, or that equal the mean of their two neighbouring columns on
every row (the exporter's interpolation of an interior dead sensor), or that
contain any 0.05 mmHg midpoint (odd x20 code: the exporter's interpolation of
an edge sensor against an unexported neighbour), or that duplicate an earlier
kept column, are dropped. Every kept token must then lie on the 0.1 mmHg
lattice (fatal otherwise); kept sensors are written sensor-major as
little-endian int16 = mmHg x 10.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrm_common as C  # noqa: E402

LINE_SPLIT = re.compile(r"\r\n|\r|\n")


class ParseError(Exception):
    pass


def hundredths(token: str) -> int:
    """Exact decimal text (at most 2 decimals) -> integer hundredths."""
    neg = token.startswith("-")
    body = token[1:] if neg else token
    if "." in body:
        ip, fp = body.split(".", 1)
        if not ip.isdigit() or not fp.isdigit() or not 1 <= len(fp) <= 2:
            raise ParseError(f"bad numeric token {token!r}")
        h = int(ip) * 100 + int(fp.ljust(2, "0"))
    else:
        if not body.isdigit():
            raise ParseError(f"bad numeric token {token!r}")
        h = int(body) * 100
    return -h if neg else h


def parse_recording(raw: bytes) -> dict:
    """Parse one recording; return per-sensor int16 code columns and stats."""
    text = raw.decode("ascii")
    lines = LINE_SPLIT.split(text)
    ncols = None
    non_numeric = 0
    malformed = 0
    times: list[int] = []
    markers: dict[int, int] = {}
    cols: list[array] = []
    cache: dict[str, int] = {}
    for line in lines:
        line = line.rstrip(" \t")
        if not line:
            continue
        if not (line[0].isdigit() or line[0] == "-"):
            non_numeric += 1
            continue
        fields = line.split("\t")
        if ncols is None:
            ncols = len(fields)
            if ncols < 5:
                raise ParseError(f"too few columns: {ncols}")
            cols = [array("i") for _ in range(ncols - 2)]
        if len(fields) != ncols:
            malformed += 1
            continue
        t = hundredths(fields[0])
        if times and t - times[-1] != C.TIME_STEP_HUNDREDTHS:
            raise ParseError(f"time step {(t - times[-1]) / 100} s at t={t / 100} (row {len(times)})")
        times.append(t)
        m = hundredths(fields[1])
        if m % 100:
            raise ParseError(f"non-integer marker value {fields[1]!r}")
        markers[m // 100] = markers.get(m // 100, 0) + 1
        for j, tok in enumerate(fields[2:]):
            code = cache.get(tok)
            if code is None:
                h = hundredths(tok)
                if h % 5:
                    raise ParseError(f"value {tok!r} is not on the 0.05 mmHg lattice")
                code = h // 5  # half-step (x20) code; halved after column selection
                cache[tok] = code
            cols[j].append(code)
    if ncols is None:
        raise ParseError("no numeric rows")
    if malformed > C.MAX_MALFORMED_ROWS:
        raise ParseError(f"{malformed} rows with a column count != {ncols}")
    if non_numeric > C.MAX_NON_NUMERIC_LINES:
        raise ParseError(f"{non_numeric} non-numeric lines")
    return {"ncols": ncols, "times": times, "markers": markers, "cols": cols,
            "non_numeric_lines": non_numeric, "malformed_rows": malformed}


def classify_columns(cols: list[array]) -> dict:
    s = len(cols)
    constant = [j for j in range(s) if min(cols[j]) == max(cols[j])]
    interpolated = []
    for j in range(1, s - 1):
        a, b, c = cols[j - 1], cols[j], cols[j + 1]
        if all(2 * y == x + z for x, y, z in zip(a, b, c)):
            interpolated.append(j)
    edge_interpolated = [j for j in range(s)
                         if j not in constant and j not in interpolated
                         and any(v & 1 for v in cols[j])]
    duplicate = []
    kept = []
    for j in range(s):
        if j in constant or j in interpolated or j in edge_interpolated:
            continue
        if any(cols[j] == cols[k] for k in kept):
            duplicate.append(j)
            continue
        kept.append(j)
    neighbour_mean_share = {}
    for j in kept:
        if 0 < j < s - 1:
            hits = sum(1 for x, y, z in zip(cols[j - 1], cols[j], cols[j + 1]) if 2 * y == x + z)
            neighbour_mean_share[j + 1] = round(hits / len(cols[j]), 4)
    return {"constant": constant, "interpolated": interpolated,
            "edge_interpolated": edge_interpolated, "duplicate": duplicate,
            "kept": kept, "neighbour_mean_share": neighbour_mean_share}


def sample_stats(values: array) -> dict:
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    top_code, top_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {"distinct_codes": len(counts), "top_code": top_code,
            "top_value_share": round(top_n / len(values), 6),
            "min_code": min(counts), "max_code": max(counts)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    root = args.data_root
    download_dir = os.path.join(root, "downloads", C.DATASET_ID)
    sample_dir = os.path.join(root, "samples", C.DATASET_ID, C.SERIES_ID)
    index_dir = os.path.join(root, "index", C.DATASET_ID)
    filtered_dir = os.path.join(root, "filtered", C.DATASET_ID)
    for d in (sample_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))
    rows = []
    stats = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "recordings": [], "dropped": []}
    for inv in C.read_inventory():
        subject = inv["subject"]
        with open(C.params_path(download_dir, subject), "rb") as handle:
            params = C.check_params(handle.read().decode("latin-1"))
        with open(C.data_path(download_dir, subject), "rb") as handle:
            raw = handle.read()
        try:
            rec = parse_recording(raw)
        except ParseError as exc:
            raise SystemExit(f"{subject}: {exc}")
        cls = classify_columns(rec["cols"])
        n_rows = len(rec["times"])
        out = array("h")
        for j in cls["kept"]:
            for v in rec["cols"][j]:
                if v & 1:
                    raise SystemExit(f"{subject}: kept sensor {j + 1} has a value off the 0.1 mmHg lattice")
                code = v >> 1
                if not C.INT16_MIN <= code <= C.INT16_MAX:
                    raise SystemExit(f"{subject}: kept sensor {j + 1} value outside int16 after x10")
                out.append(code)
        entry = {
            "subject": subject,
            "rows": n_rows,
            "time_start_s": rec["times"][0] / 100,
            "time_end_s": rec["times"][-1] / 100,
            "source_sensor_columns": rec["ncols"] - 2,
            "kept_sensor_numbers": [j + 1 for j in cls["kept"]],
            "dropped_constant_sensor_numbers": [j + 1 for j in cls["constant"]],
            "dropped_interpolated_sensor_numbers": [j + 1 for j in cls["interpolated"]],
            "dropped_edge_interpolated_sensor_numbers": [j + 1 for j in cls["edge_interpolated"]],
            "dropped_duplicate_sensor_numbers": [j + 1 for j in cls["duplicate"]],
            "kept_neighbour_mean_share": cls["neighbour_mean_share"],
            "marker_value_counts": {str(k): v for k, v in sorted(rec["markers"].items())},
            "non_numeric_lines": rec["non_numeric_lines"],
            "malformed_rows_dropped": rec["malformed_rows"],
            "params": params,
        }
        if len(out) < C.MIN_VALUES_PER_SAMPLE or not cls["kept"]:
            entry["drop_reason"] = "fewer than 1000 kept values"
            stats["dropped"].append(entry)
            continue
        st = sample_stats(out)
        entry.update(st)
        if st["top_value_share"] >= C.MAX_TOP_VALUE_SHARE:
            entry["drop_reason"] = "one value covers >= 80% of the sample"
            stats["dropped"].append(entry)
            continue
        if sys.byteorder != "little":
            out.byteswap()
        payload = out.tobytes()
        rel = os.path.join("samples", C.DATASET_ID, C.SERIES_ID, f"{subject}.bin")
        with open(os.path.join(root, rel), "wb") as handle:
            handle.write(payload)
        row = {
            "dataset_id": C.DATASET_ID,
            "series_id": C.SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(out),
            "subject": subject,
            "sensor_count": len(cls["kept"]),
            "time_steps": n_rows,
            "sample_shape": [len(cls["kept"]), n_rows],
            "sample_axes": ["sensor_oral_to_anal", "time_0p1s"],
            "kept_sensor_numbers": entry["kept_sensor_numbers"],
            "dropped_interpolated_sensor_numbers": entry["dropped_interpolated_sensor_numbers"],
            "dropped_edge_interpolated_sensor_numbers": entry["dropped_edge_interpolated_sensor_numbers"],
            "unit": "0.1 mmHg",
            "min_code": st["min_code"],
            "max_code": st["max_code"],
            "distinct_codes": st["distinct_codes"],
            "top_value_share": st["top_value_share"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows.append(row)
        stats["recordings"].append(entry)
        print(f"{subject}: rows={n_rows} sensors kept={len(cls['kept'])}/{rec['ncols'] - 2} "
              f"interp={entry['dropped_interpolated_sensor_numbers']} edge={entry['dropped_edge_interpolated_sensor_numbers']} const={entry['dropped_constant_sensor_numbers']} "
              f"dup={entry['dropped_duplicate_sensor_numbers']} values={len(out)} top={st['top_value_share']}",
              flush=True)
    stats["sample_count"] = len(rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as handle:
        json.dump(stats, handle, indent=1, sort_keys=True)
    print(f"wrote {len(rows)} samples, {stats['total_values']} values, {stats['total_bytes']} bytes; dropped {len(stats['dropped'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
