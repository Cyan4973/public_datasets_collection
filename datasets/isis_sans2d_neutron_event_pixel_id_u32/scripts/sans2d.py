#!/usr/bin/env python3
"""ISIS SANS2D event-mode pixel IDs: pin table, per-run validation, build, self-test.

Commands
  pins                         print "investigation rank datafile_id name size" for download.sh
  check-license FILE           ISIS data policy page must carry the CC-BY release sentence
  check-file FILE SIZE         exit 0 = valid run, exit 3 = semantically invalid run
                               (caller deletes it and falls back to the next pinned rank)
  selftest                     synthetic HDF5 round trips + validator rejections
  build --download-dir D --data-root R
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import html
import json
import os
import re
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import isis_h5  # noqa: E402

DATASET_ID = "isis_sans2d_neutron_event_pixel_id_u32"
SERIES_ID = "event_id_u32"
PINS = HERE / "pins.tsv"

# Post-2016 SANS2D lattice: two 120-tube x 512-pixel detectors = 122,880
# detector spectra, numbered 9..122888 (spectra 1-8 are histogram monitors).
N_SPEC = 122880
FIRST_SPEC = 9
N_TOF = 481
MIN_EVENTS = 200_000
EV = "/raw_data_1/detector_1_events"
# DAE tables that define the event_id -> detector pixel mapping; identical in
# probed 2016, 2018 and 2023 runs. A run with other tables is inadmissible.
DAE_TABLES = {
    "/raw_data_1/instrument/dae/spectra_table_file": "spectrum_gastubes_01.dat",
    "/raw_data_1/instrument/dae/wiring_table_file": "wiring_gastubes_01_event.dat",
    "/raw_data_1/instrument/dae/detector_table_file": "detector_gastubes_01.dat",
}


class Reject(Exception):
    """The run file is a valid download but not admissible material."""


def load_pins() -> list[dict]:
    with open(PINS, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit("empty pins.tsv")
    return rows


def pins_by_investigation() -> list[tuple[str, list[dict]]]:
    out: dict[str, list[dict]] = {}
    for r in load_pins():
        out.setdefault(r["investigation"], []).append(r)
    return [(k, sorted(v, key=lambda r: int(r["rank"]))) for k, v in out.items()]


def check_license(path: str) -> None:
    t = Path(path).read_text(encoding="utf-8", errors="replace")
    t = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", t)).split())
    need = ["embargo period of three years", "under the CC-BY license", "acknowledge ISIS",
            "Digital Object Identifiers"]
    missing = [n for n in need if n not in t]
    if missing:
        raise SystemExit(f"ERROR: ISIS data policy page lacks {missing}")
    print("license: ISIS data policy 3.4.2 CC-BY release sentence present")


def _string(h5: isis_h5.H5File, path: str) -> str:
    info, raw = h5.read_raw(path)
    if info["dtype"]["class"] != 3:
        raise Reject(f"{path} is not a string")
    return raw.split(b"\0")[0].decode("latin-1").strip()


def check_run(h5: isis_h5.H5File, *, n_spec: int = N_SPEC, first_spec: int = FIRST_SPEC,
              n_tof: int | None = N_TOF, min_events: int = MIN_EVENTS,
              beamline: str | None = "SANS2D", tables: dict | None = None) -> tuple[bytes, dict]:
    if tables is None and beamline is not None:
        tables = DAE_TABLES
    """Return (little-endian u32 event_id bytes, stats) or raise Reject."""
    if beamline is not None:
        try:
            bl = _string(h5, "/raw_data_1/beamline")
        except isis_h5.H5Error as exc:
            raise Reject(f"no beamline: {exc}") from exc
        if bl != beamline:
            raise Reject(f"beamline {bl!r} != {beamline!r}")
    try:
        cinfo = h5.info("/raw_data_1/detector_1/counts")
        spec = h5.read_ints("/raw_data_1/detector_1/spectrum_index")
    except isis_h5.H5Error as exc:
        raise Reject(f"no detector_1 histogram: {exc}") from exc
    dims = cinfo["dims"]
    want = [1, n_spec] + ([n_tof] if n_tof is not None else dims[2:3])
    if dims != want:
        raise Reject(f"detector_1/counts dims {dims} != {want}")
    if spec != list(range(first_spec, first_spec + n_spec)):
        raise Reject("detector_1/spectrum_index is not the contiguous reference lattice")
    for path, want_name in (tables or {}).items():
        try:
            val = _string(h5, path)
        except isis_h5.H5Error as exc:
            raise Reject(f"no {path}: {exc}") from exc
        base = re.split(r"[\\/]", val)[-1]
        if base != want_name:
            raise Reject(f"{path} = {base!r} != {want_name!r} (different spectrum mapping)")
    if not h5.exists(EV + "/event_id"):
        raise Reject("no detector_1_events/event_id (histogram-only run)")
    info = h5.info(EV + "/event_id")
    dt = info["dtype"]
    if not (dt["class"] == 0 and dt["size"] == 4 and not dt["signed"]) or len(info["dims"]) != 1:
        raise Reject(f"event_id is not a 1-D uint32 dataset: {info['dims']} {dt}")
    _, raw = h5.read_uint_le(EV + "/event_id", 4)
    ids = array.array("I")
    ids.frombytes(raw)
    if sys.byteorder != "little":
        ids.byteswap()
    n = len(ids)
    if n < min_events:
        raise Reject(f"{n} events < {min_events}")
    tc = h5.read_ints(EV + "/total_counts")
    if tc != [n]:
        raise Reject(f"total_counts {tc} != decoded event count {n}")
    eidx = h5.read_ints(EV + "/event_index")
    if not eidx or eidx[0] != 0 or eidx[-1] > n or any(b < a for a, b in zip(eidx, eidx[1:])):
        raise Reject("event_index is not a non-decreasing 0..n frame index")
    lo, hi = min(ids), max(ids)
    if lo < first_spec or hi > first_spec + n_spec - 1:
        raise Reject(f"event_id range [{lo},{hi}] outside detector spectra [{first_spec},{first_spec + n_spec - 1}]")
    distinct = len(set(ids))
    nondec = sum(1 for a, b in zip(ids, ids[1:]) if b >= a) / max(1, n - 1)
    stats = {"events": n, "frames": len(eidx), "min": lo, "max": hi, "distinct": distinct,
             "nondecreasing_fraction": round(nondec, 4)}
    return raw, stats


def cmd_check_file(path: str, size: int) -> int:
    p = Path(path)
    if p.stat().st_size != size:
        print(f"ERROR: {p.name}: {p.stat().st_size} bytes != pinned {size}", file=sys.stderr)
        return 2
    buf = p.read_bytes()
    if buf[:8] != isis_h5.SIG:
        print(f"ERROR: {p.name}: no HDF5 signature", file=sys.stderr)
        return 2
    try:
        h5 = isis_h5.H5File(buf)
        _, stats = check_run(h5)
    except Reject as exc:
        print(f"REJECT {p.name}: {exc}")
        return 3
    except isis_h5.H5Error as exc:
        print(f"REJECT {p.name}: HDF5 structure out of scope: {exc}")
        return 3
    print(f"OK {p.name}: {json.dumps(stats)}")
    return 0


def cmd_build(download_dir: Path, data_root: Path) -> None:
    runs_dir = download_dir / "runs"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    rows, table = [], []
    skipped = []
    for rb, cands in pins_by_investigation():
        chosen = None
        for c in cands:
            f = runs_dir / c["name"]
            if not f.exists():
                continue
            buf = f.read_bytes()
            if len(buf) != int(c["size_bytes"]):
                raise SystemExit(f"ERROR: {f.name} size {len(buf)} != pinned {c['size_bytes']}")
            try:
                raw, stats = check_run(isis_h5.H5File(buf))
            except (Reject, isis_h5.H5Error) as exc:
                print(f"skip {rb} {c['name']}: {exc}")
                continue
            chosen = (c, raw, stats)
            break
        if chosen is None:
            skipped.append(rb)
            print(f"investigation {rb}: no admissible downloaded run")
            continue
        c, raw, stats = chosen
        run = c["name"][:-4]
        out = sample_dir / f"RB{rb}_{run}.bin"
        out.write_bytes(raw)
        rel = out.relative_to(data_root).as_posix()
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(raw) // 4,
            "min": stats["min"], "max": stats["max"],
            "source_run": c["name"], "investigation": rb, "doi": c["doi"],
            "icat_datafile_id": int(c["datafile_id"]), "frames": stats["frames"],
            "distinct_ids": stats["distinct"], "nondecreasing_fraction": stats["nondecreasing_fraction"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        table.append([rb, c["name"], c["rank"], c["doi"], c["create_time"], str(stats["events"]),
                      str(stats["frames"]), str(stats["distinct"]), c["title"]])
        print(f"{rb} {c['name']} rank={c['rank']} events={stats['events']} distinct={stats['distinct']} "
              f"nondec={stats['nondecreasing_fraction']}")
    if len(rows) < 20:
        raise SystemExit(f"ERROR: only {len(rows)} admissible runs")
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(index_dir / "runs.tsv", "w") as fh:
        fh.write("investigation\trun\trank\tdoi\tcreate_time\tevents\tframes\tdistinct_ids\ttitle\n")
        for t in table:
            fh.write("\t".join(t) + "\n")
    tot = sum(r["sample_size_bytes"] for r in rows)
    vals = sorted(r["value_count"] for r in rows)
    print(f"samples={len(rows)} total_bytes={tot} values={sum(vals)} median_values={vals[len(vals) // 2]} "
          f"investigations_without_run={len(skipped)} {skipped}")


def cmd_selftest() -> None:
    import random
    import synth_h5
    import verify_events

    rng = random.Random(7)
    n_spec, first, n_tof = 40, 9, 5
    frames = [rng.randint(0, 6) for _ in range(30)]
    n = sum(frames)
    ids = [rng.randint(first, first + n_spec - 1) for _ in range(n)]
    # histogram: per-spectrum events minus a few "out of TOF range" events
    per = [0] * n_spec
    for v in ids:
        per[v - first] += 1
    hist = []
    for s in range(n_spec):
        k = max(0, per[s] - (1 if s % 7 == 0 else 0))
        row = [0] * n_tof
        for j in range(k):
            row[j % n_tof] += 1
        hist += row
    kw = dict(n_spec=n_spec, first_spec=first, n_tof=n_tof, min_events=10, beamline=None)
    ref = struct.pack(f"<{n}I", *ids)
    for v2 in (False, True):
        buf = synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist, events_v2=v2)
        h5 = isis_h5.H5File(buf)
        raw, stats = check_run(h5, **kw)
        assert raw == ref, "event_id round trip"
        assert stats["events"] == n and stats["frames"] == len(frames)
        cnt = h5.read_ints("/raw_data_1/detector_1/counts")
        assert cnt == hist, "3-D chunked counts round trip"
        assert verify_events.hist_check(h5, raw, n_spec=n_spec, first_spec=first, n_tof=n_tof,
                                        min_ratio=0.5)["hist_total"] == sum(hist)
    # big-endian chunked dataset is converted to little-endian
    w = synth_h5.Writer()
    d = w.chunked((11,), list(range(100, 111)), (4,), 4, False, big=True)
    h5 = isis_h5.H5File(w.finish(w.group({"x": d})))
    assert h5.read_ints("/x") == list(range(100, 111))
    # rejections
    bad = {
        "histogram-only": synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist, with_events=False),
        "total_counts": synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist, total_counts=n + 1),
        "range": synth_h5.make_run(ids[:-1] + [first + n_spec], frames, n_spec, first, n_tof, hist),
    }
    for name, buf in bad.items():
        try:
            check_run(isis_h5.H5File(buf), **kw)
        except Reject:
            continue
        raise AssertionError(f"validator accepted bad file: {name}")
    try:
        check_run(isis_h5.H5File(synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist)),
                  **{**kw, "n_spec": n_spec + 1})
        raise AssertionError("validator accepted wrong lattice")
    except Reject:
        pass
    try:
        check_run(isis_h5.H5File(synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist)),
                  **{**kw, "min_events": n + 1})
        raise AssertionError("validator accepted too-small run")
    except Reject:
        pass
    # histogram with more counts than events in one spectrum must fail verify
    hist2 = list(hist)
    hist2[3 * n_tof] += 1
    h5 = isis_h5.H5File(synth_h5.make_run(ids, frames, n_spec, first, n_tof, hist2))
    try:
        verify_events.hist_check(h5, ref, n_spec=n_spec, first_spec=first, n_tof=n_tof, min_ratio=0.5)
        raise AssertionError("hist_check accepted histogram > events")
    except ValueError:
        pass
    # corrupted deflate chunk is a structural error, never silently decoded
    w = synth_h5.Writer()
    start = len(w.buf)  # the first (deflated) chunk is allocated here
    d = w.chunked((11,), list(range(11)), (4,), 4, False)
    buf = bytearray(w.finish(w.group({"x": d})))
    assert isis_h5.H5File(bytes(buf)).read_ints("/x") == list(range(11))
    buf[start + 3] ^= 0xFF
    buf[start + 4] ^= 0xFF
    try:
        isis_h5.H5File(bytes(buf)).read_ints("/x")
        raise AssertionError("corrupted chunk decoded")
    except isis_h5.H5Error:
        pass
    print(f"selftest OK: {n} synthetic events; v1 and v2 object headers; raw (mask=1) chunk; "
          f"partial edge chunks; 3-D histogram; big-endian conversion; 7 rejection cases")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pins")
    p = sub.add_parser("check-license")
    p.add_argument("file")
    p = sub.add_parser("check-file")
    p.add_argument("file")
    p.add_argument("size", type=int)
    sub.add_parser("selftest")
    p = sub.add_parser("build")
    p.add_argument("--download-dir", required=True, type=Path)
    p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "pins":
        for r in load_pins():
            print(r["investigation"], r["rank"], r["datafile_id"], r["name"], r["size_bytes"])
    elif a.cmd == "check-license":
        check_license(a.file)
    elif a.cmd == "check-file":
        sys.exit(cmd_check_file(a.file, a.size))
    elif a.cmd == "selftest":
        cmd_selftest()
    elif a.cmd == "build":
        cmd_build(a.download_dir, a.data_root)


if __name__ == "__main__":
    main()
