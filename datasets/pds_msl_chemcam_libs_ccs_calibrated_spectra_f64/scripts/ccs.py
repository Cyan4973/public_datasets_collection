#!/usr/bin/env python3
"""MSL ChemCam LIBS CCS (cleaned, calibrated spectra) helpers.

Pure standard library. Used by discover.sh (candidate listing, window
selection, header probes), download.sh (payload validation) and build.sh
(CSV parse and sample emission). verify.sh uses the independent
scripts/verify_ccs.py instead.

CCS product layout (PDS3 MSL-M-CHEMCAM-LIBS-4/5-RDR-V1.0, PRODUCT_TYPE
"CHEMCAM-CCS", written by the ChemCam team's CCOPS pipeline): CRLF text,
17 '#' header rows ("# KEY = value , , , ..." padded with one ", " per
column), the last of which names the columns "# wave , shot1 , ...,
shotN , median , mean", then 6144 data rows "wave, s1, ..., sN, median,
mean" of ASCII reals printed with 8 significant digits.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

DATASET_ID = "pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
SERIES_ID = "chemcam_ccs_shot_spectra_f64"
VOLUME_URL = "https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-4_5-rdr-v1/mslccm_1xxx"
CHANNELS = 6144
FIRST_WAVE = "240.81100"
LAST_WAVE = "905.57349"
# SHA-256 of the 6144 wavelength strings joined by "\n" (stripped of spaces),
# identical in CCOPS 2.0, 3.0 and 3.1 products probed across sols 13-4711.
WAVE_GRID_SHA256_FULL = "3e509122b9c6504105376e0c21a4085beb35db5651343c0ca8ee87d34c2c74c6"
# Processing family pinned for homogeneity (see README "Homogeneity"): only
# CCOPS 3.1 products. In the volume, 3.1 starts at sol 1418 (errata release
# 18: CCS reprocessed from sol 1418 with a new wavelength calibration);
# earlier sols carry CCOPS 2.0/2.1/3.0 and are not candidates.
ALLOWED_SOFTWARE_VERSIONS = ("3.1",)
MIN_SOL = 1418
# Onboard calibration-target holder distance is ~1.59 m; Mars targets are
# >= ~1.7 m (survey of 601 headers). Observations closer than this, or whose
# TARGET names a calibration target, are excluded.
MIN_DISTT_MM = 1700.0
PINNED_PARAMS = {
    "SOFTWARE_NAME": "CCOPS",
    "CONTINUUMUVMIN": 6.0,
    "CONTINUUMVISMIN": 6.0,
    "CONTINUUMVNIREND": 3.0,
    "CONTINUUMVNIRMIN": 5.0,
    "DNOISEITER": 10.0,
    "DNOISESIG": 3.0,
    "MATCHEDFILTER": 2.0,
}
REQUIRED_KEYS = ("PRODUCER_ID", "PRODUCT_CREATION_TIME", "SOFTWARE_NAME", "SOFTWARE_VERSION_ID", "DARK",
                 "CONTINUUMUVMIN", "CONTINUUMVISMIN", "CONTINUUMVNIREND", "CONTINUUMVNIRMIN", "DISTT",
                 "DNOISEITER", "DNOISESIG", "NSHOTS", "MATCHEDFILTER", "TARGET", "TEMP")
NAME_RE = re.compile(r"cl5_(\d{9})ccs_f\d{7}ccam\d{5}p3\.csv")
MD5_LINE_RE = re.compile(r"^([0-9A-Fa-f]{32})\s+mslccm_1xxx\\data\\sol(\d{5})\\(cl5_\d{9}ccs_f\d{7}ccam\d{5}p3\.csv)\s*$")
NUM_RE = re.compile(r"-?(\d+\.\d*|\d*\.\d+)(e[+-]\d+)?")
# Calibration-target observations are excluded (see README): header TARGET
# "Cal Target N" / "Cal_Target..." / "CCCT..." (case-insensitive), or
# DISTT below MIN_DISTT_MM.
CALTARGET_RE = re.compile(r"^(cal[ _\-]?target|ccct)", re.I)


class CcsError(ValueError):
    pass


def header_value(raw: str) -> str:
    """'# KEY = value , , ,' -> value text before the comma padding."""
    return raw.split(",", 1)[0].strip()


def parse_header(lines: list[str]) -> dict:
    """Parse the 17 '#' rows. Raises CcsError on any structural deviation."""
    if len(lines) != 17 or not all(line.startswith("#") for line in lines):
        raise CcsError(f"expected 17 '#' header rows, got {len(lines)}")
    keys: dict[str, str] = {}
    for line in lines[:16]:
        body = header_value(line[1:])
        if "=" not in body:
            raise CcsError(f"header row without '=': {body[:60]!r}")
        k, v = body.split("=", 1)
        parts = k.split()
        if not parts:
            raise CcsError("empty header key")
        key = parts[0]
        if len(parts) > 1 and parts[1:] != ["FLOAT"]:
            raise CcsError(f"unexpected header key form {k!r}")
        keys[key] = v.strip()
    if tuple(keys) != REQUIRED_KEYS:
        raise CcsError(f"header keys {tuple(keys)} != expected")
    nshots = int(keys["NSHOTS"])
    cols = [c.strip() for c in lines[16][1:].split(",")]
    want = ["wave"] + [f"shot{i}" for i in range(1, nshots + 1)] + ["median", "mean"]
    if cols != want:
        raise CcsError(f"column row does not match NSHOTS={nshots}")
    for line in lines[:16]:
        pad = line[1:].split(",")[1:]
        if len(pad) != len(want) - 1 or any(p.strip() for p in pad):
            raise CcsError("header padding does not match the column count")
    keys["_nshots"] = nshots
    return keys


def policy_reason(h: dict) -> str:
    """'' if the header belongs to the pinned product family, else a reason."""
    if h["SOFTWARE_NAME"] != PINNED_PARAMS["SOFTWARE_NAME"]:
        return "software_name"
    if h["SOFTWARE_VERSION_ID"] not in ALLOWED_SOFTWARE_VERSIONS:
        return f"ccops_version_{h['SOFTWARE_VERSION_ID']}"
    for k, v in PINNED_PARAMS.items():
        if k == "SOFTWARE_NAME":
            continue
        try:
            if float(h[k]) != v:
                return f"param_{k}"
        except ValueError:
            return f"param_{k}"
    if h["_nshots"] < 1:
        return "nshots"
    if CALTARGET_RE.match(h["TARGET"].strip()):
        return "calibration_target"
    try:
        if float(h["DISTT"]) < MIN_DISTT_MM:
            return "calibration_distance"
    except ValueError:
        return "distt"
    return ""


def split_text(text: str) -> tuple[list[str], list[str]]:
    if "\r\n" not in text[:4096]:
        raise CcsError("not CRLF text")
    lines = text.split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()
    head = [ln for ln in lines[:17]]
    return head, lines[17:]


def parse_csv(raw: bytes) -> dict:
    """Full parse of one CCS product: header + 6144 rows.

    Returns header dict, the wave strings, and the shot-major float64 array.
    """
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as e:
        raise CcsError(f"non-ASCII payload: {e}")
    if text.lstrip().lower().startswith(("<html", "<!doctype")):
        raise CcsError("HTML error page")
    head, rows = split_text(text)
    h = parse_header(head)
    n = h["_nshots"]
    if len(rows) != CHANNELS:
        raise CcsError(f"expected {CHANNELS} data rows, got {len(rows)}")
    waves: list[str] = []
    cols: list[list[float]] = [[] for _ in range(n)]
    for r, line in enumerate(rows):
        if line.startswith("#"):
            raise CcsError(f"comment row inside data at row {r}")
        f = [c.strip() for c in line.split(",")]
        if len(f) != n + 3:
            raise CcsError(f"row {r}: {len(f)} fields, want {n + 3}")
        for s in f:
            if not NUM_RE.fullmatch(s):
                raise CcsError(f"row {r}: non-numeric field {s!r}")
        waves.append(f[0])
        for i in range(n):
            cols[i].append(float(f[1 + i]))
    if waves[0] != FIRST_WAVE or waves[-1] != LAST_WAVE:
        raise CcsError(f"wavelength grid ends {waves[0]}..{waves[-1]}")
    wsha = hashlib.sha256("\n".join(waves).encode()).hexdigest()
    if wsha != WAVE_GRID_SHA256_FULL:
        raise CcsError(f"wavelength grid sha256 {wsha} differs from pinned grid")
    out = array.array("d")
    for c in cols:
        out.extend(c)
    if any(not math.isfinite(v) for v in out):
        raise CcsError("non-finite value")
    return {"header": h, "wave_sha256": wsha, "values": out, "nshots": n}


def values_le_bytes(values: array.array) -> bytes:
    a = array.array("d", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


# ---------------------------------------------------------------- discovery

def cmd_candidates(args) -> int:
    rows = []
    for line in open(args.md5, encoding="ascii", errors="strict"):
        m = MD5_LINE_RE.match(line.rstrip("\r\n"))
        if m:
            md5, sol, name = m.groups()
            if int(sol) >= MIN_SOL:
                rows.append((int(sol), name, md5.lower()))
    rows.sort()
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["idx", "sol", "csv_filename", "md5", "sclk"])
        for i, (sol, name, md5) in enumerate(rows):
            w.writerow([i, sol, name, md5, NAME_RE.fullmatch(name).group(1)])
    print(f"candidates={len(rows)}", file=sys.stderr)
    return 0


def load_candidates(path: str) -> list[dict]:
    return list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))


def edr_sclks(path: str) -> set[str]:
    if not path:
        return set()
    out = set()
    for r in csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"):
        m = re.match(r"cl5_(\d{9})edr_", r["product"])
        if m:
            out.add(m.group(1))
    return out


def window_order(n_cand: int, windows: int, k: int) -> list[int]:
    lo, hi = (k * n_cand) // windows, ((k + 1) * n_cand) // windows
    mid = (lo + hi) // 2
    return list(range(mid, hi)) + list(range(lo, mid))


def candidate_url(c: dict) -> str:
    return f"{VOLUME_URL}/data/sol{int(c['sol']):05d}/{c['csv_filename']}"


def probe_result(probe_dir: Path, c: dict) -> dict | None:
    """None if not probed yet; else {'ok': bool, 'reason', 'header', 'size'}."""
    name = c["csv_filename"]
    body, hdrs = probe_dir / f"{name}.body", probe_dir / f"{name}.headers"
    if not body.is_file() or not hdrs.is_file():
        return None
    m = None
    for line in hdrs.read_text(encoding="latin-1").splitlines():
        mm = re.match(r"(?i)content-range:\s*bytes\s+0-\d+/(\d+)", line.strip())
        if mm:
            m = mm
    if not m:
        return {"ok": False, "reason": "no_content_range"}
    size = int(m.group(1))
    try:
        text = body.read_bytes().decode("ascii")
        lines = text.split("\r\n")
        if len(lines) < 19:
            return {"ok": False, "reason": "header_truncated", "size": size}
        h = parse_header(lines[:17])
        if not lines[17].startswith(FIRST_WAVE + ","):
            return {"ok": False, "reason": "first_wave", "size": size}
    except (CcsError, UnicodeDecodeError, ValueError) as e:
        return {"ok": False, "reason": f"header_error:{e}"[:120], "size": size}
    reason = policy_reason(h)
    return {"ok": not reason, "reason": reason, "header": h, "size": size}


def resolve(cands: list[dict], probe_dir: Path, windows: int, skip: set[str]):
    """Yield (k, chosen|None, todo|None, rejected list) per window."""
    for k in range(windows):
        rejected = []
        chosen = todo = None
        for i in window_order(len(cands), windows, k):
            c = cands[i]
            if c["sclk"] in skip:
                rejected.append((c, "in_accepted_edr_selection"))
                continue
            res = probe_result(probe_dir, c)
            if res is None:
                todo = c
                break
            if res["ok"]:
                chosen = (c, res)
                break
            rejected.append((c, res["reason"]))
        yield k, chosen, todo, rejected


def cmd_round(args) -> int:
    cands = load_candidates(args.candidates)
    skip = edr_sclks(args.edr_sources)
    for _k, chosen, todo, _rej in resolve(cands, Path(args.probe_dir), args.windows, skip):
        if todo is not None:
            print(f"{todo['csv_filename']}\t{candidate_url(todo)}")
    return 0


def cmd_survey(args) -> int:
    """Population statistics from every probed header (discovery evidence)."""
    import collections
    cands = load_candidates(args.candidates)
    stats = collections.Counter()
    ns = collections.Counter()
    for c in cands:
        res = probe_result(Path(args.probe_dir), c)
        if res is None:
            continue
        stats[res["reason"] or "ok"] += 1
        if "header" in res:
            ns[res["header"]["_nshots"]] += 1
            stats["ver_" + res["header"]["SOFTWARE_VERSION_ID"]] += 1
    print(json.dumps({"reasons": stats, "nshots": {str(k): v for k, v in sorted(ns.items())}}, indent=1, sort_keys=True))
    return 0


def cmd_finalize(args) -> int:
    import collections
    cands = load_candidates(args.candidates)
    skip = edr_sclks(args.edr_sources)
    out_rows, reasons = [], collections.Counter()
    for k, chosen, todo, rej in resolve(cands, Path(args.probe_dir), args.windows, skip):
        for _c, why in rej:
            reasons[why.split(":")[0]] += 1
        if todo is not None:
            raise SystemExit(f"window {k} unresolved; run more probe rounds")
        if chosen is None:
            print(f"window {k}: no eligible product", file=sys.stderr)
            reasons["window_empty"] += 1
            continue
        c, res = chosen
        h = res["header"]
        out_rows.append({
            "window": k, "sol": int(c["sol"]), "csv_filename": c["csv_filename"], "csv_url": candidate_url(c),
            "file_bytes": res["size"], "md5": c["md5"], "nshots": h["_nshots"],
            "ccops_version": h["SOFTWARE_VERSION_ID"], "target": h["TARGET"].strip().replace("\t", " "),
            "distt_mm": h["DISTT"],
        })
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        cols = ["ordinal", "window", "sol", "csv_filename", "csv_url", "file_bytes", "md5", "nshots",
                "ccops_version", "target", "distt_mm"]
        w.writerow(cols)
        for i, r in enumerate(out_rows, 1):
            r["ordinal"] = i
            w.writerow([r[c] for c in cols])
    total = sum(r["file_bytes"] for r in out_rows)
    print(json.dumps({"selected": len(out_rows), "bytes": total, "rejections": reasons,
                      "nshots": collections.Counter(r["nshots"] for r in out_rows),
                      "versions": collections.Counter(r["ccops_version"] for r in out_rows)}, sort_keys=True), file=sys.stderr)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("candidates"); a.add_argument("--md5", required=True); a.add_argument("--out", required=True)
    for name in ("round", "finalize", "survey"):
        b = sub.add_parser(name)
        b.add_argument("--candidates", required=True)
        b.add_argument("--probe-dir", required=True)
        b.add_argument("--windows", type=int, default=200)
        b.add_argument("--edr-sources", default="")
        if name == "finalize":
            b.add_argument("--out", required=True)
    args = p.parse_args()
    return {"candidates": cmd_candidates, "round": cmd_round, "finalize": cmd_finalize, "survey": cmd_survey}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
