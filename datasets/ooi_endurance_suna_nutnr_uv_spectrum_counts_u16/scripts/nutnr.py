#!/usr/bin/env python3
"""Decode OOI Coastal Endurance NUTNR (Sea-Bird/Satlantic SUNA V2) daily DCL logs.

Pure standard library. Subcommands:
  plan-missing  write a curl config for pinned logs not yet present
  finalize      check fetched .part files (size, ETag), validate payloads,
                rename, SHA-256 them into download_plan.tsv
  build         decode every pinned log, keep eligible logs, emit samples and
                the sample index
  selftest      run the decoder on a synthetic log
  probe         print per-file decode statistics for local files

Log format (mooring data-concentrator logger, one file per UTC day): every
line starts with a DCL timestamp 'YYYY/MM/DD HH:MM:SS.mmm ' followed by either
logger/instrument text ('[nutnr:DLOGP7]:...', '[...] vMainNitrateTask()::INFO-
Start SUNA SN:1060 V2, FW 2.5.1', ...) or one SUNA full-ASCII frame:

  SATSLF<SN4>,<YYYYDDD>,<hours>,<NO3 uM>,<NO3 mg/L>,<A254>,<A350>,<Br mg/L>,
  <spectral average>,<dark value>,<integration factor>,
  <256 spectrometer channel counts>,
  <19 trailer fields: temperatures, humidity, voltages, currents, fit
   diagnostics, blanks>,<checksum>

286 comma-separated fields in total. 0-based split index 10 is the small
integration-time factor (observed 1); indices 11..266 are the 256 channel
counts (observed floor ~700-830 = the dark level, peaks to ~52,000); the
checksum (last field) is (-sum of the frame bytes from 'S' through the last
comma) mod 256, verified on every probed frame.

Kept: SATSLF light frames only, with exactly 286 fields, a valid checksum and
256 channel fields that are plain decimal integers in 0..65535. Dropped:
SATSDF dark frames, ISUS-era SATNLC/SATNDC/SATNLF frames, truncated, merged
or corrupt lines, and all header/trailer scalars.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import sys
from array import array
from pathlib import Path

DATASET_ID = "ooi_endurance_suna_nutnr_uv_spectrum_counts_u16"
SERIES = "suna_light_spectrum_counts_u16"
N_FIELDS = 286
CH0 = 11  # first channel field (0-based)
N_CH = 256
MIN_FRAMES = 12  # a log with fewer accepted light frames is not emitted
# A log whose light frames hold fewer distinct count values than there are
# channels carries no lamp spectrum (lamp failure: every "light" frame sits at
# the ~600-1000 count dark level) and is not emitted.
MIN_DISTINCT = 256
DCL_PREFIX = re.compile(rb"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}\.\d{3} ")
SN_RE = re.compile(rb"SATSLF\d{4}")
UINT_RE = re.compile(rb"\d{1,5}")
DATE_RE = re.compile(rb"\d{7}")
HEADER_RE = re.compile(rb"SUNA SN:(\d+) V2, FW ([0-9.]+)")
FRAME_TAG = re.compile(rb"SAT[A-Z]{3}")
SITES = ("CE01ISSM", "CE02SHSM", "CE04OSSM", "CE06ISSM", "CE07SHSM", "CE09OSSM")


class DecodeError(Exception):
    pass


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def frame_checksum(frame: bytes) -> int:
    return (-sum(frame[:frame.rfind(b",") + 1])) & 0xFF


def parse_frame(frame: bytes) -> tuple[list[int] | None, str]:
    """frame starts at 'SATSLF'. Returns (256 channel counts, '') or (None, reason)."""
    if b"\r" in frame:
        return None, "embedded_cr"
    f = frame.split(b",")
    if len(f) != N_FIELDS:
        return None, "field_count"
    if not SN_RE.fullmatch(f[0]):
        return None, "bad_tag"
    if not (f[-1].isdigit() and len(f[-1]) <= 3) or int(f[-1]) != frame_checksum(frame):
        return None, "checksum"
    if not DATE_RE.fullmatch(f[1]) or not UINT_RE.fullmatch(f[10]):
        return None, "bad_header"
    ch = f[CH0:CH0 + N_CH]
    if not all(UINT_RE.fullmatch(x) for x in ch):
        return None, "non_integer_channel"
    vals = [int(x) for x in ch]
    if max(vals) > 0xFFFF:
        return None, "channel_out_of_range"
    return vals, ""


def decode_log(raw: bytes) -> tuple[list[list[int]], dict]:
    frames: list[list[int]] = []
    tags = collections.Counter()
    reject = collections.Counter()
    serials = collections.Counter()
    integ = collections.Counter()
    headers = set()
    lines = 0
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        lines += 1
        m = HEADER_RE.search(line)
        if m:
            headers.add(f"SN {m.group(1).decode()} FW {m.group(2).decode()}")
        t = FRAME_TAG.search(line)
        if not t:
            continue
        tag = t.group(0).decode()
        tags[tag] += 1
        if tag != "SATSLF":
            continue
        if not DCL_PREFIX.match(line) or t.start() != 24:
            reject["no_dcl_prefix"] += 1
            continue
        frame = line[24:]
        vals, why = parse_frame(frame)
        if vals is None:
            reject[why] += 1
            continue
        frames.append(vals)
        f = frame.split(b",", 11)
        serials[f[0][6:].decode()] += 1
        integ[f[10].decode()] += 1
    stats = {"lines": lines, "frame_tags": dict(sorted(tags.items())), "accepted_frames": len(frames),
             "rejected_SATSLF": dict(sorted(reject.items())), "suna_serials": dict(sorted(serials.items())),
             "integration_factor": dict(sorted(integ.items())), "header_banners": sorted(headers)}
    return frames, stats


def to_le(frames: list[list[int]]) -> bytes:
    a = array("H")
    for fr in frames:
        a.extend(fr)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def decode_file(raw: bytes) -> tuple[bytes | None, dict]:
    frames, stats = decode_log(raw)
    if len(frames) < MIN_FRAMES:
        stats["excluded"] = "too_few_light_frames"
        stats["excluded_detail"] = f"{len(frames)} accepted SATSLF frames (< {MIN_FRAMES})"
        return None, stats
    flat = [v for fr in frames for v in fr]
    stats["min"] = min(flat)
    stats["max"] = max(flat)
    stats["distinct"] = len(set(flat))
    if stats["distinct"] < MIN_DISTINCT:
        stats["excluded"] = "dark_level_only"
        stats["excluded_detail"] = (f"{stats['distinct']} distinct values (< {MIN_DISTINCT}), "
                                    f"range {stats['min']}..{stats['max']}: no lamp spectrum")
        return None, stats
    return to_le(frames), stats


def check_payload(raw: bytes) -> dict:
    """Semantic validation of a fetched log (independent of eligibility)."""
    if not raw:
        raise DecodeError("empty file")
    head = raw[:1024].lower()
    if b"<html" in head or b"<!doctype" in head:
        raise DecodeError("HTML payload")
    first = raw.split(b"\n", 1)[0]
    if not DCL_PREFIX.match(first):
        raise DecodeError("first line lacks a DCL timestamp")
    frames, stats = decode_log(raw)
    return {"accepted_frames": len(frames), "frame_tags": stats["frame_tags"]}


# ---------------------------------------------------------------- io helpers
def read_tsv(path: Path) -> list[dict]:
    rows = []
    with path.open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def local_path(dl: Path, src: dict) -> Path:
    return dl / src["site"] / src["deployment"] / src["filename"]


def sample_name(src: dict) -> str:
    return f"{src['site']}_{src['deployment']}_{src['filename'][:8]}.bin"


# No max-time: stalls are bounded by speed-limit/speed-time; files are <= ~1.5 MB.
CURL_TRANSFER_OPTS = ("globoff\nsilent\nshow-error\nfail\nlocation\nretry = 10\nretry-delay = 5\n"
                      "retry-all-errors\nconnect-timeout = 60\nspeed-limit = 512\nspeed-time = 120\n")


def cmd_plan_missing(args) -> int:
    dl = Path(args.download_dir)
    n = 0
    with open(args.out, "w") as fh:
        for src in read_tsv(Path(args.sources)):
            p = local_path(dl, src)
            if p.is_file() and p.stat().st_size == int(src["size_bytes"]):
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            part = p.with_name(p.name + ".part")
            hdr = p.with_name(p.name + ".hdr")
            for q in (part, hdr):
                if q.exists():
                    q.unlink()
            if n:
                fh.write("next\n")
            fh.write(f'url = "{src["url"]}"\noutput = "{part}"\ndump-header = "{hdr}"\n'
                     f'user-agent = "{args.user_agent}"\n{CURL_TRANSFER_OPTS}')
            n += 1
    print(f"missing_files={n}")
    return 0


def last_header(hdr_text: str, name: str) -> str | None:
    val = None
    for line in hdr_text.replace("\r", "").split("\n"):
        k, sep, v = line.partition(":")
        if sep and k.strip().lower() == name:
            val = v.strip().strip('"')
    return val


def cmd_finalize(args) -> int:
    """Promote complete .part files, then validate every pinned log.

    A log failing validation is deleted and re-fetched on the next pass; if a
    re-fetch yields byte-identical content (same SHA-256 at the pinned size and
    ETag), the defect is the archive's own: the file is kept with status
    invalid_payload and the build excludes it.
    """
    dl = Path(args.download_dir)
    sources = read_tsv(Path(args.sources))
    fail_log = dl / "payload_failures.tsv"
    seen_fail = {}
    if fail_log.is_file():
        for line in fail_log.read_text().splitlines():
            fn, sha = line.split("\t")[:2]
            seen_fail[fn] = sha
    plan_rows = []
    bad = 0
    total = 0
    frames_total = 0
    for src in sources:
        p = local_path(dl, src)
        key = f"{src['site']}/{src['deployment']}/{src['filename']}"
        part = p.with_name(p.name + ".part")
        hdr = p.with_name(p.name + ".hdr")
        if part.is_file():
            etag = last_header(hdr.read_text(errors="replace"), "etag") if hdr.is_file() else None
            if etag is not None and etag != src["etag"]:
                print(f"ETAG MISMATCH {key}: pinned {src['etag']} remote {etag}", file=sys.stderr)
                return 3
            if part.stat().st_size == int(src["size_bytes"]) and etag == src["etag"]:
                os.replace(part, p)
            else:
                print(f"incomplete {key}: {part.stat().st_size} of {src['size_bytes']} bytes", file=sys.stderr)
                part.unlink()
            if hdr.is_file():
                hdr.unlink()
        if not p.is_file():
            bad += 1
            continue
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        status = "ok"
        nfr = 0
        try:
            if len(raw) != int(src["size_bytes"]):
                raise DecodeError(f"size {len(raw)} != pinned {src['size_bytes']}")
            nfr = check_payload(raw)["accepted_frames"]
        except DecodeError as exc:
            if len(raw) == int(src["size_bytes"]) and seen_fail.get(key) == sha:
                status = "invalid_payload"
                print(f"archive-side defect kept {key}: {exc}", file=sys.stderr)
            else:
                print(f"invalid payload {key}: {exc}; removing for re-fetch", file=sys.stderr)
                with fail_log.open("a") as fh:
                    fh.write(f"{key}\t{sha}\t{exc}\n")
                p.unlink()
                bad += 1
                continue
        total += len(raw)
        frames_total += nfr
        plan_rows.append((src["site"], src["deployment"], src["filename"], src["size_bytes"], src["etag"],
                          sha, status, str(nfr), src["url"]))
    if bad:
        print(f"finalize_incomplete missing_or_invalid={bad}")
        return 2
    with open(Path(args.plan), "w") as fh:
        fh.write("site\tdeployment\tfilename\tsize_bytes\tetag\tsha256\tstatus\tlight_frames\turl\n")
        for r in plan_rows:
            fh.write("\t".join(r) + "\n")
    print(f"finalize_ok files={len(plan_rows)} bytes={total} accepted_light_frames={frames_total}")
    return 0


def cmd_build(args) -> int:
    root = data_root(Path(args.repo_root), args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {f"{r['site']}/{r['deployment']}/{r['filename']}": r for r in read_tsv(dl / "download_plan.tsv")}
    samples = root / "samples" / DATASET_ID / SERIES
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (samples, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in samples.glob("*.bin*"):
        old.unlink()
    rows = []
    per_file = []
    excluded = collections.Counter()
    for src in sources:
        key = f"{src['site']}/{src['deployment']}/{src['filename']}"
        path = local_path(dl, src)
        if not path.is_file():
            raise DecodeError(f"missing download {path}")
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise DecodeError(f"{key}: size differs from pinned {src['size_bytes']}")
        digest = hashlib.sha256(raw).hexdigest()
        rec = plan.get(key)
        if rec is None or rec["sha256"] != digest:
            raise DecodeError(f"{key}: sha256 absent from or differs from download_plan.tsv")
        if rec["status"] == "invalid_payload":
            sample, stats = None, {"excluded": "invalid_payload"}
        else:
            sample, stats = decode_file(raw)
        stats.update({"site": src["site"], "deployment": src["deployment"], "source_file": src["filename"],
                      "source_bytes": len(raw), "source_sha256": digest})
        per_file.append(stats)
        print(f"{key}: frames={stats.get('accepted_frames', 0)} rejected={stats.get('rejected_SATSLF', {})} "
              f"tags={stats.get('frame_tags', {})}" + (f" EXCLUDED {stats['excluded']}" if sample is None else ""))
        if sample is None:
            excluded[stats["excluded"]] += 1
            continue
        name = sample_name(src)
        out = samples / name
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(sample)
        os.replace(tmp, out)
        nfr = stats["accepted_frames"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 2,
            "shape": [nfr, N_CH],
            "axes": ["light_frame", "spectral_channel"],
            "min": stats["min"],
            "max": stats["max"],
            "sha256": hashlib.sha256(sample).hexdigest(),
            "site": src["site"],
            "deployment": src["deployment"],
            "suna_serials": sorted(stats["suna_serials"]),
            "source_file": src["filename"],
            "source_url": src["url"],
            "source_sha256": digest,
        })
    if not rows:
        raise DecodeError("no eligible logs")
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["shape"][0] for r in rows)
    per_site = collections.Counter(r["site"] for r in rows)
    serials = collections.Counter(s for r in rows for s in r["suna_serials"])
    totals = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
              "value_count": sum(r["value_count"] for r in rows), "files_pinned": len(sources),
              "files_excluded": dict(sorted(excluded.items())),
              "deployments": len({(r["site"], r["deployment"]) for r in rows}),
              "samples_per_site": dict(sorted(per_site.items())),
              "samples_per_serial": dict(sorted(serials.items())),
              "frames_per_sample": {"min": counts[0], "p10": counts[len(counts) // 10],
                                    "median": counts[len(counts) // 2], "p90": counts[9 * len(counts) // 10],
                                    "max": counts[-1]},
              "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows)}
    (filtered / "ingest_stats.json").write_text(
        json.dumps({"dataset_id": DATASET_ID, "series_id": SERIES, "totals": totals, "files": per_file},
                   indent=1, sort_keys=True) + "\n")
    print("totals", json.dumps(totals, sort_keys=True))
    return 0


# ---------------------------------------------------------------- selftest
def _frame(sn: int, k: int, channels: list[int], integ: str = "1") -> bytes:
    head = [f"SATSLF{sn:04d}", "2024280", f"{20.5 + k / 100:.6f}", "-1.95", "-0.0274", "-0.0015", "-0.0022",
            "0.00", "17904", "767", integ]
    trail = ["14.7", "14.7", "14.7", "1097654", "1.8", "11.7", "12.0", "5.0", "538", "25.47", "5.69",
             "-2.3756", "0.935023", "0.000215", "", "", "", ""]
    body = (",".join(head + [str(c) for c in channels] + trail) + ",").encode()
    return body + str((-sum(body)) & 0xFF).encode()


def synthetic() -> tuple[bytes, bytes, int]:
    out = [b"2024/10/06 20:31:03.187 [nutnr:DLOGP7]:Logger started: Idle state, without initialize",
           b"2024/10/06 20:31:13.732 [2024/10/06 20:31:10] vMainNitrateTask()::INFO-Start SUNA SN:1060 V2, FW 2.5.1"]
    expected = []
    for k in range(20):
        ch = [65535 if k == 3 else 760 + (k * 7 + i * 13) % 50 + (i * 197) % 40000 for i in range(N_CH)]
        ch[0], ch[-1] = 1000 + k, 4096 + k  # markers for the first and last channel
        fr = _frame(1060, k, ch)
        ts = f"2024/10/06 20:{32 + k:02d}:11.075 ".encode()
        if k == 4:
            bad = bytearray(fr)
            bad[200] = ord("1") if bad[200] != ord("1") else ord("2")
            out.append(ts + bytes(bad))  # checksum failure
            continue
        if k == 6:
            out.append(ts + fr[:900])  # truncated
            continue
        if k == 8:
            out.append(fr)  # no DCL prefix
            continue
        if k == 10:
            out.append(ts + _frame(1060, k, ch[:5] + ["7x7"] + ch[6:]))  # valid checksum, bad channel
            continue
        out.append(ts + fr + (b"\r" if k % 2 else b""))
        expected.append(ch)
        if k == 12:
            out.append(ts + b"SATSDF1060," + b",".join(b"760" for _ in range(280)))  # dark frame
            out.append(ts + b"SATNLC0298,2015005,5.0,12.3,0.1,0.2,0.3,0.4")  # ISUS frame
    return b"\n".join(out) + b"\n", to_le(expected), len(expected)


def cmd_selftest(args) -> int:
    raw, expected, n = synthetic()
    sample, st = decode_file(raw)
    assert sample == expected, st
    assert st["accepted_frames"] == n == 16, st
    rej = st["rejected_SATSLF"]
    assert rej == {"checksum": 1, "field_count": 1, "no_dcl_prefix": 1, "non_integer_channel": 1}, st
    assert st["frame_tags"] == {"SATNLC": 1, "SATSDF": 1, "SATSLF": 20}, st
    assert st["header_banners"] == ["SN 1060 FW 2.5.1"], st
    a = array("H", sample)
    if sys.byteorder == "big":
        a.byteswap()
    assert a[0] == 1000 and a[N_CH - 1] == 4096 and a[N_CH] == 1001, (a[0], a[N_CH - 1], a[N_CH])
    assert 65535 in a
    assert check_payload(raw)["accepted_frames"] == n
    for junk in (b"", b"<html><body>404</body></html>", b"garbage\n"):
        try:
            check_payload(junk)
        except DecodeError:
            continue
        raise AssertionError(f"payload not rejected: {junk!r}")
    thin, st2 = decode_file(b"\n".join(raw.split(b"\n")[:6]) + b"\n")
    assert thin is None and st2["excluded"] == "too_few_light_frames", st2
    print(f"selftest_ok accepted={st['accepted_frames']} rejected={rej} tags={st['frame_tags']}")
    return 0


def cmd_probe(args) -> int:
    for f in args.files:
        sample, st = decode_file(Path(f).read_bytes())
        print(Path(f).name, json.dumps(st, sort_keys=True))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan-missing")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--user-agent", required=True)
    f = sub.add_parser("finalize")
    f.add_argument("--sources", required=True)
    f.add_argument("--download-dir", required=True)
    f.add_argument("--plan", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    pr = sub.add_parser("probe")
    pr.add_argument("files", nargs="+")
    args = ap.parse_args()
    try:
        return {"plan-missing": cmd_plan_missing, "finalize": cmd_finalize, "build": cmd_build,
                "selftest": cmd_selftest, "probe": cmd_probe}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
