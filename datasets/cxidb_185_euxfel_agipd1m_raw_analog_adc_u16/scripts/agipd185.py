#!/usr/bin/env python3
"""Helper for the CXIDB ID 185 AGIPD-1M raw analog-plane recipe.

Subcommands (all local-only; network I/O stays in download.sh/curl):
  check-license <id-185.html>          CC0 sentence + JSON-LD cc0 licence + raw/ link present
  check-listing <run> <listing.html>   every pinned file of <run> is listed
  curl-config <download_dir> <file>    curl -K config for the missing ranges of one pinned file
  accept <download_dir> <file> <curl_writeout_log>
                                       validate fetched .part ranges (206, length, sha256 or frame
                                       semantics) and promote them; exit 4 if some are still missing
  files                                pinned file names, one per line
  check-all <download_dir>             every pinned range present and valid (cache-hit test)
  build <data_root>                    decode, cross-check against pins, emit samples + index
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agipd_h5  # noqa: E402

DATASET_ID = "cxidb_185_euxfel_agipd1m_raw_analog_adc_u16"
SERIES_ID = "agipd_analog_adc_u16"
BASE = "https://cxidb.org/data/185/raw"
PINS = HERE / "pins.tsv"
EXPECTED_FILES = 144
FRAMES_PER_FILE = 8
UA = "openzl-public-datasets-acquisition/1.0"
NAME_RE = re.compile(r"^RAW-R(\d{4})-AGIPD(\d\d)-S(\d{5})\.h5$")

# Frame validity rules shared by download (accept), build and verify.
ADC_MAX = 16383          # AGIPD digitises with a 14-bit ADC
MIN_DISTINCT = 256
MAX_MODAL_FRACTION = 0.5
MEAN_RANGE = (1000.0, 12000.0)


def load_pins() -> dict[str, dict]:
    files: dict[str, dict] = {}
    with open(PINS) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            name = row["file"]
            m = NAME_RE.match(name)
            if not m:
                raise SystemExit(f"bad pinned file name {name}")
            rec = files.setdefault(name, {
                "name": name, "run": f"r{m.group(1)}", "module": int(m.group(2)), "sequence": int(m.group(3)),
                "url": f"{BASE}/r{m.group(1)}/{name}", "content_length": int(row["content_length"]),
                "meta": [], "frames": [],
            })
            if int(row["content_length"]) != rec["content_length"]:
                raise SystemExit(f"inconsistent content_length for {name}")
            off, length = int(row["offset"]), int(row["length"])
            if row["kind"] == "meta":
                rec["meta"].append({"offset": off, "length": length, "sha256": row["sha256"]})
            elif row["kind"] == "frame":
                if length != agipd_h5.ANALOG_BYTES:
                    raise SystemExit(f"frame length {length} in {name}")
                rec["frames"].append({"offset": off, "length": length, "chunk": int(row["chunk"]), "k": int(row["k"]),
                                      "frame_index": int(row["frame_index"]), "cell_id": int(row["cell_id"]),
                                      "train_id": int(row["train_id"]), "pulse_id": int(row["pulse_id"])})
            else:
                raise SystemExit(f"bad pin kind {row['kind']}")
    if len(files) != EXPECTED_FILES:
        raise SystemExit(f"pins hold {len(files)} files, expected {EXPECTED_FILES}")
    for rec in files.values():
        if len(rec["frames"]) != FRAMES_PER_FILE or not rec["meta"]:
            raise SystemExit(f"{rec['name']}: {len(rec['frames'])} frames, {len(rec['meta'])} meta ranges")
        if len({f["chunk"] for f in rec["frames"]}) != 1:
            raise SystemExit(f"{rec['name']}: frames span several chunks")
    return files


def range_path(download_dir: Path, name: str, kind: str, offset: int, length: int) -> Path:
    return download_dir / name[:-3] / f"{kind}_{offset}_{length}.bin"


def frame_problem(data: bytes) -> str | None:
    """Return why a candidate analog plane is invalid, or None."""
    if len(data) != agipd_h5.ANALOG_BYTES:
        return f"length {len(data)}"
    vals = struct.unpack("<65536H", data)
    hi = max(vals)
    if hi > ADC_MAX:
        return f"value {hi} exceeds the 14-bit ADC range"
    counts: dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    if len(counts) < MIN_DISTINCT:
        return f"only {len(counts)} distinct values"
    if max(counts.values()) / len(vals) > MAX_MODAL_FRACTION:
        return "modal value covers more than half of the frame"
    mean = sum(vals) / len(vals)
    if not MEAN_RANGE[0] <= mean <= MEAN_RANGE[1]:
        return f"mean {mean:.1f} outside {MEAN_RANGE}"
    return None


def frame_stats(data: bytes) -> dict:
    vals = struct.unpack("<65536H", data)
    return {"min": min(vals), "max": max(vals), "mean": round(sum(vals) / len(vals), 3), "distinct": len(set(vals))}


def ranges_of(rec: dict):
    for m in rec["meta"]:
        yield "meta", m["offset"], m["length"], m["sha256"]
    for f in rec["frames"]:
        yield "frame", f["offset"], f["length"], ""


def range_ok(path: Path, kind: str, length: int, sha: str) -> str | None:
    if not path.is_file():
        return "missing"
    data = path.read_bytes()
    if len(data) != length:
        return f"length {len(data)} != {length}"
    if kind == "meta":
        if hashlib.sha256(data).hexdigest() != sha:
            return "sha256 mismatch"
        return None
    return frame_problem(data)


def cmd_check_license(html_path: str) -> int:
    text = Path(html_path).read_text(errors="replace")
    need = ["Licensed under the CC0 Public Domain Dedication Waiver",
            '"license" : "http://creativecommons.org/about/cc0"',
            "CXIDB ID 185", 'href="data/185/raw/"', "European XFEL"]
    missing = [n for n in need if n not in text]
    if missing:
        print(f"licence/landing check failed, missing: {missing}", file=sys.stderr)
        return 1
    print("licence ok: CC0 sentence and JSON-LD cc0 present")
    return 0


def cmd_check_listing(run: str, html_path: str) -> int:
    text = Path(html_path).read_text(errors="replace")
    listed = set(re.findall(r"RAW-R\d{4}-AGIPD\d\d-S\d{5}\.h5", text))
    want = [n for n, r in load_pins().items() if r["run"] == run]
    missing = [n for n in want if n not in listed]
    if not want or missing:
        print(f"{run}: pinned files not listed: {missing or 'none pinned'}", file=sys.stderr)
        return 1
    print(f"{run}: {len(want)} pinned files listed ({len(listed)} AGIPD files in run)")
    return 0


def cmd_curl_config(download_dir: str, name: str) -> int:
    rec = load_pins()[name]
    ddir = Path(download_dir)
    (ddir / name[:-3]).mkdir(parents=True, exist_ok=True)
    groups = []
    for kind, off, length, sha in ranges_of(rec):
        final = range_path(ddir, name, kind, off, length)
        if range_ok(final, kind, length, sha) is None:
            continue
        part = final.with_suffix(".part")
        groups.append("\n".join([
            f'url = "{rec["url"]}"',
            f"range = {off}-{off + length - 1}",
            f'output = "{part}"',
            f"max-filesize = {length + 1}",
            "location", "retry = 5", "retry-delay = 10", "retry-all-errors", "connect-timeout = 60",
            "speed-limit = 1024", "speed-time = 120", f'user-agent = "{UA}"',
            'write-out = "%{http_code} %{size_download} %{content_type} ' + str(part) + '\\n"',
        ]))
    print("\nnext\n".join(groups))
    return 0


def cmd_accept(download_dir: str, name: str, writeout_log: str) -> int:
    rec = load_pins()[name]
    ddir = Path(download_dir)
    codes: dict[str, str] = {}
    if os.path.exists(writeout_log):
        for line in Path(writeout_log).read_text().splitlines():
            parts = line.split()
            if len(parts) >= 3:
                codes[parts[-1]] = parts[0]
    missing = 0
    for kind, off, length, sha in ranges_of(rec):
        final = range_path(ddir, name, kind, off, length)
        if range_ok(final, kind, length, sha) is None:
            continue
        part = final.with_suffix(".part")
        problem = None
        if not part.is_file():
            problem = "not fetched"
        elif codes.get(str(part)) != "206":
            problem = f"HTTP status {codes.get(str(part))} (need 206 Partial Content)"
        else:
            problem = range_ok(part, kind, length, sha)
        if problem is None:
            os.replace(part, final)
        else:
            missing += 1
            if part.exists():
                part.unlink()
            if problem not in ("not fetched",) and not problem.startswith("HTTP status"):
                print(f"REJECT {name} {kind} @{off}: {problem}", file=sys.stderr)
                if kind == "meta" or "length" not in problem:
                    return 2  # semantically invalid payload: fatal
            print(f"retry {name} {kind} @{off}: {problem}")
    return 4 if missing else 0


def cmd_files() -> int:
    for name in sorted(load_pins()):
        print(name)
    return 0


def cmd_check_all(download_dir: str) -> int:
    bad = 0
    ddir = Path(download_dir)
    for name, rec in sorted(load_pins().items()):
        for kind, off, length, sha in ranges_of(rec):
            problem = range_ok(range_path(ddir, name, kind, off, length), kind, length, sha)
            if problem:
                bad += 1
                if bad <= 20:
                    print(f"{name} {kind} @{off}: {problem}")
    print(f"invalid or missing ranges: {bad}")
    return 1 if bad else 0


def load_view(ddir: Path, rec: dict, with_frames: bool = True) -> agipd_h5.RangeView:
    pieces = {}
    for kind, off, length, sha in ranges_of(rec):
        if kind == "frame" and not with_frames:
            continue
        path = range_path(ddir, rec["name"], kind, off, length)
        problem = range_ok(path, kind, length, sha)
        if problem:
            raise SystemExit(f"{rec['name']} {kind} @{off}: {problem}")
        pieces[off] = path.read_bytes()
    return agipd_h5.RangeView(rec["content_length"], pieces)


def resolve_file(ddir: Path, rec: dict) -> list[tuple[dict, bytes]]:
    """Re-resolve one pinned file from its local ranges; return (frame pin, analog bytes) pairs."""
    meta_view = load_view(ddir, rec, with_frames=False)
    chunk = rec["frames"][0]["chunk"]
    info = agipd_h5.locate(meta_view, chunk)  # must need nothing beyond the meta ranges
    if info["module"] != rec["module"]:
        raise SystemExit(f"{rec['name']}: channel says module {info['module']}")
    full = load_view(ddir, rec, with_frames=True)
    out = []
    for fp in rec["frames"]:
        k = fp["k"]
        off = agipd_h5.analog_offset(info["data_addr"], k)
        if off != fp["offset"] or fp["frame_index"] != chunk * agipd_h5.CHUNK_FRAMES + k:
            raise SystemExit(f"{rec['name']} frame {k}: resolved offset {off} != pinned {fp['offset']}")
        for key, field in (("cellId", "cell_id"), ("trainId", "train_id"), ("pulseId", "pulse_id")):
            if info[key][k] != fp[field]:
                raise SystemExit(f"{rec['name']} frame {k}: {key} {info[key][k]} != pinned {fp[field]}")
        if not 0 <= fp["cell_id"] < 352:
            raise SystemExit(f"{rec['name']} frame {k}: cellId {fp['cell_id']} outside 0..351")
        out.append((fp, full[off:off + agipd_h5.ANALOG_BYTES]))
    return out


def sample_rel(rec: dict, fp: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{rec['name'][:-3]}_f{fp['frame_index']:06d}.bin"


def cmd_build(data_root: str) -> int:
    root = Path(data_root)
    ddir = root / "downloads" / DATASET_ID
    if cmd_check_license(str(ddir / "id-185.html")):
        return 1
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for d in (sdir, idir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    rows = []
    seen_hash: dict[str, str] = {}
    seen_key: set[tuple] = set()
    for name, rec in sorted(load_pins().items()):
        for fp, data in resolve_file(ddir, rec):
            problem = frame_problem(data)
            if problem:
                raise SystemExit(f"{name} frame {fp['frame_index']}: {problem}")
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen_hash:
                raise SystemExit(f"duplicate frame {name}/{fp['frame_index']} == {seen_hash[digest]}")
            seen_hash[digest] = f"{name}/{fp['frame_index']}"
            key = (rec["module"], fp["train_id"], fp["cell_id"])
            if key in seen_key:
                raise SystemExit(f"repeated (module, train, cell) {key}")
            seen_key.add(key)
            rel = sample_rel(rec, fp)
            tmp = root / (rel + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, root / rel)
            st = frame_stats(data)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": len(data) // 2,
                "shape": [512, 128], "run": rec["run"], "module": rec["module"], "sequence": rec["sequence"],
                "source_url": rec["url"], "source_content_length": rec["content_length"],
                "source_offset": fp["offset"], "frame_index": fp["frame_index"], "cell_id": fp["cell_id"],
                "train_id": fp["train_id"], "pulse_id": fp["pulse_id"], "sha256": digest, **st,
            })
        print(f"built {name}: {FRAMES_PER_FILE} frames", flush=True)
    with open(idir / "samples.jsonl.tmp", "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idir / "samples.jsonl.tmp", idir / "samples.jsonl")
    summary = {
        "samples": len(rows), "bytes": sum(r["sample_size_bytes"] for r in rows),
        "runs": sorted({r["run"] for r in rows}), "modules": sorted({r["module"] for r in rows}),
        "distinct_cells": len({r["cell_id"] for r in rows}), "files": len({r["source_url"] for r in rows}),
        "global_min": min(r["min"] for r in rows), "global_max": max(r["max"] for r in rows),
    }
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, args = argv[0], argv[1:]
    table = {
        "check-license": cmd_check_license, "check-listing": cmd_check_listing, "curl-config": cmd_curl_config,
        "accept": cmd_accept, "files": cmd_files, "check-all": cmd_check_all, "build": cmd_build,
    }
    if cmd not in table:
        print(f"unknown command {cmd}", file=sys.stderr)
        return 2
    return table[cmd](*args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
