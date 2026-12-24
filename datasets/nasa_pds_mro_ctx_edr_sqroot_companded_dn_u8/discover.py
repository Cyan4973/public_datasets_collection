#!/usr/bin/env python3
"""Resolve the pinned CTX EDR selection (sources.tsv) from the PDS Imaging Node.

Documentation of how the resources were chosen; download/build/verify never
run this. Network access goes through curl (subprocess) so the ~/.curlrc
proxy applies. Usage:

    python3 discover.py --out-dir <dir>   # writes sources.tsv + discover.log there

Rule (deterministic, re-checked by download/build/verify from labels):
  * N_SLOTS evenly spaced volumes mrox_<v>, v = 1 + floor((2j+1) * 5626 / (2*N_SLOTS)).
  * Each volume's index/index.tab is parsed with the column START_BYTE/BYTES
    read from its own index/index.lbl (not hard-coded).
  * Index filter: TARGET_NAME = MARS, LINE_SAMPLES = 5056, SPATIAL_SUMMING = 1,
    MIN_LINES <= LINES <= MAX_LINES, DATA_QUALITY_DESC = OK,
    INCIDENCE_ANGLE < 80 (daylit; avoids dark terminator/polar-night fill).
  * Candidates are sorted by PRODUCT_ID and walked cyclically from a
    golden-ratio-rotated start; the first one whose attached label passes
    the label checks and whose HTTP size equals (^IMAGE-1+LINES)*RECORD_BYTES
    is taken (at most one per volume, at most MAX_TRIES label probes).
  * If a volume yields nothing, the next volumes (v+1 .. v+7) are tried.
"""
import argparse
import hashlib
import math
import re
import subprocess
import sys

BASE = "https://planetarydata.jpl.nasa.gov/img/data/mro/ctx"
N_VOLUMES = 5626
N_SLOTS = 24
MIN_LINES = 3072
MAX_LINES = 7168
MAX_TRIES = 8
GOLD = (math.sqrt(5) - 1) / 2

LABEL_EXPECT = {
    "PDS_VERSION_ID": "PDS3",
    "RECORD_TYPE": "FIXED_LENGTH",
    "RECORD_BYTES": "5056",
    "LABEL_RECORDS": "1",
    "^IMAGE": "2",
    "INSTRUMENT_ID": "CTX",
    "TARGET_NAME": "MARS",
    "DATA_SET_ID": "MRO-M-CTX-2-EDR-L0-V1.0",
    "SAMPLE_BIT_MODE_ID": "SQROOT",
    "SAMPLING_FACTOR": "1",
    "DATA_QUALITY_DESC": "OK",
    "IMAGE.LINE_SAMPLES": "5056",
    "IMAGE.LINE_PREFIX_BYTES": "0",
    "IMAGE.LINE_SUFFIX_BYTES": "0",
    "IMAGE.SAMPLE_TYPE": "UNSIGNED_INTEGER",
    "IMAGE.SAMPLE_BITS": "8",
}


def curl(url, rng=None, head=False):
    cmd = ["curl", "-fsSL", "--max-time", "120", "--retry", "4", "--retry-delay", "3"]
    if rng:
        cmd += ["-r", rng]
    if head:
        cmd += ["-I"]
    cmd.append(url)
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def parse_label(text):
    out, obj = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line == "END":
            break
        m = re.match(r"^(\^?[A-Z0-9_:]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip().strip('"')
        if k == "OBJECT":
            obj = v
            continue
        if k == "END_OBJECT":
            obj = None
            continue
        out[(obj + "." + k) if obj else k] = v
    return out


def index_columns(lbl):
    cols, cur = {}, {}
    for line in lbl.splitlines():
        line = line.strip()
        m = re.match(r"^(NAME|START_BYTE|BYTES)\s*=\s*(\S+)", line)
        if m:
            cur[m.group(1)] = m.group(2)
        if line.startswith("END_OBJECT") and "COLUMN" in line and "NAME" in cur:
            cols[cur["NAME"]] = (int(cur["START_BYTE"]) - 1, int(cur["BYTES"]))
            cur = {}
    return cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()
    log = open(f"{a.out_dir}/discover.log", "w")

    def say(*x):
        s = " ".join(str(i) for i in x)
        print(s)
        log.write(s + "\n")
        log.flush()

    rows = []
    say(f"rule: N_SLOTS={N_SLOTS} volumes over mrox_0001..mrox_{N_VOLUMES:04d}, LINES in [{MIN_LINES},{MAX_LINES}]")
    for j in range(N_SLOTS):
        v0 = 1 + (2 * j + 1) * N_VOLUMES // (2 * N_SLOTS)
        got = None
        for v in range(v0, min(v0 + 8, N_VOLUMES + 1)):
            vol = f"mrox_{v:04d}"
            try:
                lbl = curl(f"{BASE}/{vol}/index/index.lbl").decode("latin-1")
                tab = curl(f"{BASE}/{vol}/index/index.tab").decode("latin-1")
            except subprocess.CalledProcessError as e:
                say(f"slot {j} {vol}: index fetch failed {e}")
                continue
            cols = index_columns(lbl)

            def f(r, name):
                s, n = cols[name]
                return r[s:s + n].strip().strip('"').strip()

            cands = []
            for r in tab.split("\r\n"):
                if len(r) < 500:
                    continue
                try:
                    if (f(r, "TARGET_NAME") == "MARS" and f(r, "LINE_SAMPLES") == "5056"
                            and f(r, "SPATIAL_SUMMING") == "1" and f(r, "DATA_QUALITY_DESC") == "OK"
                            and MIN_LINES <= int(f(r, "LINES")) <= MAX_LINES
                            and float(f(r, "INCIDENCE_ANGLE")) < 80.0):
                        cands.append(r)
                except ValueError:
                    continue
            cands.sort(key=lambda r: f(r, "PRODUCT_ID"))
            say(f"slot {j} {vol}: {len(tab.split(chr(13)+chr(10)))-1} rows, {len(cands)} index candidates")
            if not cands:
                continue
            start = int(((j + 1) * GOLD % 1.0) * len(cands))
            for t in range(min(MAX_TRIES, len(cands))):
                r = cands[(start + t) % len(cands)]
                # the server stores data/ in lower case; file names keep case
                url = f"{BASE}/{vol}/data/{f(r, 'FILE_SPECIFICATION_NAME').split('/')[-1]}"
                try:
                    raw = curl(url, rng="0-5055")
                except subprocess.CalledProcessError as e:
                    say(f"  reject {url}: label fetch failed {e}")
                    continue
                lab = parse_label(raw.decode("latin-1"))
                bad = [k for k, exp in LABEL_EXPECT.items() if lab.get(k) != exp]
                lines = int(lab.get("IMAGE.LINES", "0"))
                if lab.get("IMAGE.LINES") != f(r, "LINES"):
                    bad.append("LINES!=index")
                if lab.get("FILE_RECORDS") != str(lines + 1):
                    bad.append("FILE_RECORDS")
                if bad:
                    say(f"  reject {url}: label {bad} mode={lab.get('SAMPLE_BIT_MODE_ID')}")
                    continue
                hdr = curl(url, head=True).decode("latin-1")
                size = int(re.findall(r"(?im)^content-length:\s*(\d+)", hdr)[-1])
                lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", hdr)[-1]
                if size != (lines + 1) * 5056:
                    say(f"  reject {url}: size {size} != {(lines + 1) * 5056}")
                    continue
                got = dict(
                    volume=vol, product_id=lab["PRODUCT_ID"], url=url, size_bytes=size,
                    lines=lines, start_time=lab["START_TIME"], orbit=lab["ORBIT_NUMBER"],
                    mode=f(r, "INSTRUMENT_MODE_ID"), center_lat=f(r, "CENTER_LATITUDE"),
                    center_lon=f(r, "CENTER_LONGITUDE"), incidence=f(r, "INCIDENCE_ANGLE"),
                    label_checksum=lab["IMAGE.CHECKSUM"], last_modified=lm,
                    label_sha256=hashlib.sha256(raw[:5056]).hexdigest(),
                )
                say(f"  take {url} lines={lines} lat={got['center_lat']} inc={got['incidence']} "
                    f"mode={got['mode']} checksum={got['label_checksum']}")
                break
            if got:
                break
        if got:
            rows.append(got)
        else:
            say(f"slot {j}: nothing selected")
    keys = ["volume", "product_id", "url", "size_bytes", "lines", "start_time", "orbit", "mode",
            "center_lat", "center_lon", "incidence", "label_checksum", "last_modified", "label_sha256"]
    with open(f"{a.out_dir}/sources.tsv", "w") as o:
        o.write("\t".join(keys) + "\n")
        for r in rows:
            o.write("\t".join(str(r[k]) for k in keys) + "\n")
    tot = sum(r["size_bytes"] for r in rows)
    say(f"selected {len(rows)} files, {tot} bytes, pixels {sum(r['lines'] * 5056 for r in rows)}")


if __name__ == "__main__":
    sys.exit(main())
