#!/usr/bin/env python3
"""BrainVision (BrainAmp MR plus) multiplexed INT_16 decoder for OpenNeuro ds002336.

Pure standard library. Subcommands:
  selftest                         synthetic header/marker/multiplexed-data tests
  check-description --path P       CC0 / name / DOI check of dataset_description.json
  check-run --selection S --subject X --dir D [--eeg P]
                                   pinned vhdr/vmrk semantics (+ optional .eeg size,
                                   frame count and non-constant selected channels)
  build --recipe-dir R --data-dir D
                                   emit one little-endian int16 sample per
                                   (run, selected EEG channel) plus the index
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import operator
import os
import re
import sys
import tempfile
from pathlib import Path

DATASET_ID = "openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16"
SERIES_ID = "brainamp_mr_inscanner_eeg_i16"
TASK = "eegfmriNF"
N_CHANNELS = 64
FRAME_BYTES = N_CHANNELS * 2
SAMPLING_INTERVAL_US = 200
SAMPLING_RATE_HZ = 5000
RESOLUTION = "0.5"
UNIT = "µV"
TR_POINTS = 10_000
# Fixed electrode subset, spread over the scalp (frontal pole, right lateral
# frontal, left temporal, right central, vertex, midline parietal, left
# parietal, right occipital). Located by name in every header, never by index.
SELECTED_CHANNELS = ["Fp1", "F8", "T7", "C4", "Cz", "Pz", "P7", "O2"]
DESCRIPTION_NAME = (
    "A multi-modal human neuroimaging dataset for data integration: simultaneous EEG and fMRI "
    "acquisition during a motor imagery neurofeedback task: XP1"
)
DESCRIPTION_DOI = "10.18112/openneuro.ds002336.v2.0.2"
DESCRIPTION_MD5 = "072eebdd2f648f76d58db821da0568fa"
# Stream policy (identical in verify_streams.py).
CLIP_EXCLUDE_FRACTION = 0.01   # stream excluded (not fatal) when > 1% of values sit at -32768/32767
MIN_DISTINCT = 1000
MIN_PEAK_TO_PEAK = 1000
MAX_FLAT_RUN = SAMPLING_RATE_HZ  # 1 s of identical codes is degenerate (fatal)
CHUNK_FRAMES = 65_536


class FormatError(Exception):
    pass


# ---------------------------------------------------------------- parsing

def parse_vhdr(text: str) -> dict:
    """Parse a BrainVision header into sections, channel table and amplifier table."""
    if not text.startswith("Brain Vision Data Exchange Header File Version 1.0"):
        raise FormatError("not a BrainVision 1.0 header")
    sections: dict[str, dict[str, str]] = {}
    current = None
    comment_lines: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        m = re.fullmatch(r"\[(.+)\]", line.strip())
        if m:
            current = m.group(1)
            sections.setdefault(current, {})
            continue
        if current == "Comment":
            comment_lines.append(line)
            continue
        if current is None or not line or line.startswith(";"):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            sections[current][key.strip()] = value.strip()
    channels = []
    chinfo = sections.get("Channel Infos", {})
    for i in range(1, len(chinfo) + 1):
        value = chinfo.get(f"Ch{i}")
        if value is None:
            raise FormatError(f"channel table gap at Ch{i}")
        parts = value.split(",")
        if len(parts) < 4:
            raise FormatError(f"short channel entry Ch{i}={value!r}")
        channels.append({"index": i, "name": parts[0], "ref": parts[1], "resolution": parts[2], "unit": parts[3]})
    amp = {}
    for line in comment_lines:
        m = re.match(r"^(\d+)\s+(\S+)\s+(\d+)\s+([\d.]+) µV\s+(\S+)\s+(\S+)\s+(\S+)", line)
        if m:
            amp[int(m.group(1))] = {
                "name": m.group(2), "phys": int(m.group(3)), "resolution": m.group(4),
                "low_cutoff_s": m.group(5), "high_cutoff_hz": m.group(6), "notch": m.group(7),
            }
    comment = "\n".join(comment_lines)
    rate = re.search(r"Sampling Rate \[Hz\]: (\d+)", comment)
    soft = re.search(r"S o f t w a r e  F i l t e r s\n=+\n(\S+)", comment)
    return {
        "common": sections.get("Common Infos", {}),
        "binary": sections.get("Binary Infos", {}),
        "channels": channels,
        "amplifier": amp,
        "amp_rate_hz": int(rate.group(1)) if rate else None,
        "software_filters": soft.group(1) if soft else None,
    }


def check_vhdr(hdr: dict, data_file: str, marker_file: str) -> dict[str, int]:
    """Enforce the pinned regime; return {selected name: 0-based channel index}."""
    c, b = hdr["common"], hdr["binary"]
    expect = {
        "DataFile": data_file, "MarkerFile": marker_file, "DataFormat": "BINARY",
        "DataOrientation": "MULTIPLEXED", "NumberOfChannels": str(N_CHANNELS),
        "SamplingInterval": str(SAMPLING_INTERVAL_US),
    }
    for key, value in expect.items():
        if c.get(key) != value:
            raise FormatError(f"vhdr {key}={c.get(key)!r}, expected {value!r}")
    if c.get("DataType", "TIMEDOMAIN") != "TIMEDOMAIN":
        raise FormatError(f"vhdr DataType={c.get('DataType')!r}")
    if b.get("BinaryFormat") != "INT_16":
        raise FormatError(f"vhdr BinaryFormat={b.get('BinaryFormat')!r}")
    if b.get("UseBigEndianOrder", "NO").upper() != "NO":
        raise FormatError("vhdr declares big-endian order")
    chans = hdr["channels"]
    if len(chans) != N_CHANNELS:
        raise FormatError(f"{len(chans)} channel entries, expected {N_CHANNELS}")
    names = [ch["name"] for ch in chans]
    if len(set(names)) != N_CHANNELS:
        raise FormatError("duplicate channel names")
    for ch in chans:
        if ch["resolution"] != RESOLUTION or ch["unit"] != UNIT or ch["ref"] != "":
            raise FormatError(f"channel {ch['name']} resolution/unit/ref {ch['resolution']!r} {ch['unit']!r} {ch['ref']!r}")
    if names.count("ECG") != 1:
        raise FormatError("expected exactly one ECG channel")
    if hdr["amp_rate_hz"] != SAMPLING_RATE_HZ:
        raise FormatError(f"amplifier sampling rate {hdr['amp_rate_hz']}")
    if hdr["software_filters"] != "Disabled":
        raise FormatError(f"software filters {hdr['software_filters']!r}")
    amp = hdr["amplifier"]
    if sorted(amp) != list(range(1, N_CHANNELS + 1)):
        raise FormatError("amplifier table incomplete")
    for i, row in amp.items():
        if (row["name"], row["phys"], row["resolution"], row["low_cutoff_s"], row["high_cutoff_hz"], row["notch"]) != (
            names[i - 1], i, RESOLUTION, "10", "250", "Off"
        ):
            raise FormatError(f"amplifier row {i} differs: {row}")
    selected = {}
    for name in SELECTED_CHANNELS:
        if name not in names or name == "ECG":
            raise FormatError(f"selected channel {name} missing")
        selected[name] = names.index(name)
    return selected


def parse_vmrk(text: str) -> list[dict]:
    if not text.startswith("Brain Vision Data Exchange Marker File, Version 1.0"):
        raise FormatError("not a BrainVision 1.0 marker file")
    markers = []
    in_info = False
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if line.strip().startswith("["):
            in_info = line.strip() == "[Marker Infos]"
            continue
        if not in_info or not line or line.startswith(";"):
            continue
        m = re.fullmatch(r"Mk(\d+)=([^,]*),([^,]*),(\d+),(\d+),(\d+)(?:,(.*))?", line)
        if not m:
            raise FormatError(f"bad marker line {line!r}")
        markers.append({"n": int(m.group(1)), "type": m.group(2), "desc": m.group(3),
                        "pos": int(m.group(4)), "size": int(m.group(5)), "chan": int(m.group(6))})
    if [mk["n"] for mk in markers] != list(range(1, len(markers) + 1)):
        raise FormatError("marker numbering not contiguous")
    return markers


def check_vmrk(markers: list[dict], data_file: str, text: str, n_frames: int,
               r128_count: int, first: int, last: int) -> list[int]:
    if f"DataFile={data_file}" not in text:
        raise FormatError("vmrk DataFile mismatch")
    segments = [mk for mk in markers if mk["type"] == "New Segment"]
    if len(segments) != 1 or segments[0]["pos"] != 1:
        raise FormatError("expected one New Segment at point 1")
    r128 = [mk["pos"] for mk in markers if mk["type"] == "Response" and mk["desc"] == "R128"]
    if len(r128) != r128_count or r128[0] != first or r128[-1] != last:
        raise FormatError(f"R128 count/first/last {len(r128)}/{r128[:1]}/{r128[-1:]} != pinned {r128_count}/{first}/{last}")
    if any(b - a != TR_POINTS for a, b in zip(r128, r128[1:])):
        raise FormatError("R128 spacing is not exactly 10,000 points")
    if r128[-1] > n_frames:
        raise FormatError("R128 beyond end of data")
    return r128


# ---------------------------------------------------------------- decoding

def decode_channels(path: Path, n_frames: int, indices: list[int], chunk_frames: int = CHUNK_FRAMES) -> dict[int, array.array]:
    """De-multiplex selected channels of a little-endian INT_16 multiplexed file."""
    size = path.stat().st_size
    if size != n_frames * FRAME_BYTES:
        raise FormatError(f"{path.name}: {size} bytes, expected {n_frames} x {FRAME_BYTES}")
    if len(set(indices)) != len(indices) or not all(0 <= i < N_CHANNELS for i in indices):
        raise FormatError(f"bad channel index list {indices}")
    out = {i: array.array("h") for i in indices}
    swap = sys.byteorder != "little"
    with path.open("rb") as fh:
        remaining = n_frames
        while remaining:
            take = min(chunk_frames, remaining)
            raw = fh.read(take * FRAME_BYTES)
            if len(raw) != take * FRAME_BYTES:
                raise FormatError("short read")
            a = array.array("h")
            a.frombytes(raw)
            if swap:
                a.byteswap()
            for i in indices:
                out[i].extend(a[i::N_CHANNELS])
            remaining -= take
    for i in indices:
        if len(out[i]) != n_frames:
            raise FormatError("channel length mismatch")
    return out


def to_le_bytes(a: array.array) -> bytes:
    if sys.byteorder != "little":
        b = array.array("h", a)
        b.byteswap()
        return b.tobytes()
    return a.tobytes()


def longest_flat_run(a: array.array) -> int:
    if len(a) == 0:
        return 0
    eq = bytes(map(operator.eq, a, a[1:]))
    longest = max(map(len, re.findall(rb"\x01+", eq)), default=0)
    return longest + 1


def stream_stats(a: array.array) -> dict:
    n = len(a)
    clipped = a.count(32767) + a.count(-32768)
    return {
        "min": min(a), "max": max(a), "distinct_values": len(set(a)),
        "clip_count": clipped, "clip_fraction": round(clipped / n, 8),
        "max_flat_run": longest_flat_run(a),
    }


def stream_problems(st: dict) -> list[str]:
    problems = []
    if st["distinct_values"] < MIN_DISTINCT:
        problems.append(f"distinct {st['distinct_values']} < {MIN_DISTINCT}")
    if st["max"] - st["min"] < MIN_PEAK_TO_PEAK:
        problems.append(f"peak-to-peak {st['max'] - st['min']} < {MIN_PEAK_TO_PEAK}")
    if st["max_flat_run"] > MAX_FLAT_RUN:
        problems.append(f"flat run {st['max_flat_run']} > {MAX_FLAT_RUN}")
    return problems


# ---------------------------------------------------------------- helpers

def read_selection(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for row in rows:
        for key in ("eeg_size", "vhdr_size", "vmrk_size", "n_frames", "r128_count", "first_r128_point", "last_r128_point"):
            row[key] = int(row[key])
        if row["eeg_size"] != row["n_frames"] * FRAME_BYTES:
            raise FormatError(f"selection: {row['subject']} size/frames inconsistent")
    return rows


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def base_name(row: dict) -> str:
    return f"{row['subject']}_task-{row['task']}_eeg"


def check_description(path: Path) -> None:
    if md5_file(path) != DESCRIPTION_MD5:
        raise FormatError("dataset_description.json MD5 mismatch")
    d = json.loads(path.read_text(encoding="utf-8"))
    if d.get("License") != "CC0" or d.get("Name") != DESCRIPTION_NAME or d.get("DatasetDOI") != DESCRIPTION_DOI:
        raise FormatError("dataset_description.json license/name/DOI mismatch")
    print(f"description ok: License={d['License']} DOI={d['DatasetDOI']}")


def check_run(row: dict, run_dir: Path, eeg: Path | None) -> tuple[dict[str, int], list[int]]:
    base = base_name(row)
    vhdr_path, vmrk_path = run_dir / f"{base}.vhdr", run_dir / f"{base}.vmrk"
    for p, size, md5 in ((vhdr_path, row["vhdr_size"], row["vhdr_md5"]), (vmrk_path, row["vmrk_size"], row["vmrk_md5"])):
        if p.stat().st_size != size or md5_file(p) != md5:
            raise FormatError(f"{p.name}: size/MD5 mismatch")
    vhdr_text = vhdr_path.read_text(encoding="utf-8")
    vmrk_text = vmrk_path.read_text(encoding="utf-8")
    selected = check_vhdr(parse_vhdr(vhdr_text), f"{base}.eeg", f"{base}.vmrk")
    r128 = check_vmrk(parse_vmrk(vmrk_text), f"{base}.eeg", vmrk_text, row["n_frames"],
                      row["r128_count"], row["first_r128_point"], row["last_r128_point"])
    if eeg is not None:
        size = eeg.stat().st_size
        if size != row["eeg_size"]:
            raise FormatError(f"{eeg.name}: {size} bytes != pinned {row['eeg_size']}")
        # Non-constant selected channels in the first, middle and last 10,000 frames.
        with eeg.open("rb") as fh:
            for start in (0, row["n_frames"] // 2, row["n_frames"] - TR_POINTS):
                fh.seek(start * FRAME_BYTES)
                a = array.array("h")
                a.frombytes(fh.read(TR_POINTS * FRAME_BYTES))
                if sys.byteorder != "little":
                    a.byteswap()
                for name, idx in selected.items():
                    col = a[idx::N_CHANNELS]
                    if min(col) == max(col):
                        raise FormatError(f"{eeg.name}: channel {name} constant near frame {start}")
    return selected, r128


# ---------------------------------------------------------------- build

def build(recipe_dir: Path, data_dir: Path) -> None:
    rows = read_selection(recipe_dir / "selection.tsv")
    dl = data_dir / "downloads" / DATASET_ID
    check_description(dl / "dataset_description.json")
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows, excluded, runs = [], [], []
    digests: dict[str, str] = {}
    for row in rows:
        base = base_name(row)
        eeg = dl / "eeg" / f"{base}.eeg"
        if md5_file(eeg) != row["eeg_md5"]:
            raise FormatError(f"{eeg.name}: MD5 mismatch")
        selected, r128 = check_run(row, dl / "eeg", eeg)
        chans = decode_channels(eeg, row["n_frames"], list(selected.values()))
        kept = 0
        for name, idx in selected.items():
            a = chans[idx]
            st = stream_stats(a)
            problems = stream_problems(st)
            if problems:
                raise FormatError(f"{row['subject']} {name}: degenerate stream: {problems}")
            if st["clip_fraction"] > CLIP_EXCLUDE_FRACTION:
                excluded.append({"subject": row["subject"], "channel": name, "clip_fraction": st["clip_fraction"]})
                print(f"exclude {row['subject']} {name}: clip fraction {st['clip_fraction']}")
                continue
            payload = to_le_bytes(a)
            digest = hashlib.sha256(payload).hexdigest()
            if digest in digests:
                raise FormatError(f"duplicate payload {row['subject']} {name} == {digests[digest]}")
            digests[digest] = f"{row['subject']} {name}"
            fname = f"{row['subject']}_task-{row['task']}_{name}.bin"
            target = out_dir / fname
            with tempfile.NamedTemporaryFile(dir=out_dir, delete=False, suffix=".tmp") as tmp:
                tmp.write(payload)
            os.replace(tmp.name, target)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(target.relative_to(data_dir)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(a),
                "subject": row["subject"],
                "task": row["task"],
                "channel": name,
                "channel_number": idx + 1,
                "resolution_uv": 0.5,
                "sampling_rate_hz": SAMPLING_RATE_HZ,
                "r128_count": len(r128),
                "first_r128_point": r128[0],
                "last_r128_point": r128[-1],
                "source_key": f"ds002336/{row['subject']}/eeg/{base}.eeg",
                "source_version_id": row["eeg_version"],
                **st,
                "sha256": digest,
            })
            kept += 1
        runs.append({"subject": row["subject"], "n_frames": row["n_frames"], "r128_count": len(r128), "kept_channels": kept})
        print(f"run {row['subject']}: frames={row['n_frames']} r128={len(r128)} kept={kept}")
    index_path = index_dir / "samples.jsonl"
    with index_path.open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "selected_channels": SELECTED_CHANNELS,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "total_clip_count": sum(r["clip_count"] for r in index_rows),
        "excluded_streams": excluded,
        "runs": runs,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "runs"}))


# ---------------------------------------------------------------- selftest

def selftest() -> None:
    import random
    rng = random.Random(1234)
    names = [f"E{i}" for i in range(1, 65)]
    for pos, name in zip((0, 7, 12, 4, 17, 18, 14, 9), SELECTED_CHANNELS):
        names[pos] = name
    names[31] = "ECG"
    chan_lines = "\n".join(f"Ch{i}={n},,0.5,µV" for i, n in enumerate(names, 1))
    amp_lines = "\n".join(f"{i:<5} {n:<10} {i:<16} 0.5 µV             10              250              Off               10" for i, n in enumerate(names, 1))
    vhdr = (
        "Brain Vision Data Exchange Header File Version 1.0\n; c\n\n[Common Infos]\nCodepage=UTF-8\n"
        "DataFile=x.eeg\nMarkerFile=x.vmrk\nDataFormat=BINARY\nDataOrientation=MULTIPLEXED\n"
        "NumberOfChannels=64\nSamplingInterval=200\n\n[Binary Infos]\nBinaryFormat=INT_16\n\n"
        f"[Channel Infos]\n; e\n{chan_lines}\n\n[Comment]\n\nSampling Rate [Hz]: 5000\n"
        f"#     Name\n{amp_lines}\n\nS o f t w a r e  F i l t e r s\n==============================\nDisabled\n"
    )
    sel = check_vhdr(parse_vhdr(vhdr), "x.eeg", "x.vmrk")
    assert sel == {n: names.index(n) for n in SELECTED_CHANNELS}, sel
    for bad in (vhdr.replace("INT_16", "IEEE_FLOAT_32"), vhdr.replace("MULTIPLEXED", "VECTORIZED"),
                vhdr.replace("Ch5=", "Ch5=X,,0.1,µV;"), vhdr.replace("Disabled", "Enabled"),
                vhdr.replace("Ch18=Cz", "Ch18=Cq")):
        try:
            check_vhdr(parse_vhdr(bad), "x.eeg", "x.vmrk")
        except FormatError:
            pass
        else:
            raise AssertionError("bad header accepted")
    vmrk = ("Brain Vision Data Exchange Marker File, Version 1.0\n\n[Common Infos]\nCodepage=UTF-8\nDataFile=x.eeg\n\n"
            "[Marker Infos]\n; c\nMk1=New Segment,,1,1,0,20150814151228383961\nMk2=Response,R128,101,1,0\n"
            "Mk3=Stimulus,S 99,150,1,0\nMk4=Response,R128,10101,1,0\nMk5=Response,R128,20101,1,0\n")
    r = check_vmrk(parse_vmrk(vmrk), "x.eeg", vmrk, 30000, 3, 101, 20101)
    assert r == [101, 10101, 20101]
    try:
        bad = vmrk.replace("20101", "20102")
        check_vmrk(parse_vmrk(bad), "x.eeg", bad, 30000, 3, 101, 20102)
    except FormatError:
        pass
    else:
        raise AssertionError("irregular R128 spacing accepted")
    # Synthetic multiplexed data: value(c, t) unique per channel; odd chunking.
    n_frames = 1000
    truth = [[rng.randint(-32768, 32767) for _ in range(n_frames)] for _ in range(N_CHANNELS)]
    frames = array.array("h", (truth[c][t] for t in range(n_frames) for c in range(N_CHANNELS)))
    if sys.byteorder != "little":
        frames.byteswap()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.eeg"
        p.write_bytes(frames.tobytes())
        idx = list(sel.values()) + [63, 31]
        for chunk in (1, 7, 333, 1000, 5000):
            got = decode_channels(p, n_frames, idx, chunk_frames=chunk)
            for i in idx:
                assert list(got[i]) == truth[i], (chunk, i)
                le = to_le_bytes(got[i])
                assert le == b"".join(v.to_bytes(2, "little", signed=True) for v in truth[i])
        try:
            decode_channels(p, n_frames + 1, idx)
        except FormatError:
            pass
        else:
            raise AssertionError("size mismatch accepted")
    assert longest_flat_run(array.array("h", [1, 2, 2, 2, 3, 3])) == 3
    assert longest_flat_run(array.array("h", [5])) == 1
    assert longest_flat_run(array.array("h", [1, 2, 3])) == 1
    st = stream_stats(array.array("h", [32767, -32768, 0, 0]))
    assert st["clip_count"] == 2 and st["clip_fraction"] == 0.5 and st["max_flat_run"] == 2
    print("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-description")
    p.add_argument("--path", required=True)
    p = sub.add_parser("check-run")
    p.add_argument("--selection", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--eeg", default="")
    p = sub.add_parser("build")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "check-description":
            check_description(Path(args.path))
        elif args.cmd == "check-run":
            rows = [r for r in read_selection(Path(args.selection)) if r["subject"] == args.subject]
            if len(rows) != 1:
                raise FormatError(f"subject {args.subject} not in selection")
            sel, r128 = check_run(rows[0], Path(args.dir), Path(args.eeg) if args.eeg else None)
            print(f"run ok {args.subject}: channels {sel} r128={len(r128)}")
        elif args.cmd == "build":
            build(Path(args.recipe_dir).resolve(), Path(args.data_dir).resolve())
    except FormatError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
