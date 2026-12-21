#!/usr/bin/env python3
"""Resolve the pinned HiRISE RED5 channel-0 EDR selection (documentation of how sources.tsv was made).

Network access goes through the `curl` CLI (the environment's proxy lives in ~/.curlrc).
Only directory listings, the 32,768-byte attached PDS3 label of each candidate file and,
when the label declares GAP_TABLE rows, the few-hundred-byte GAP_TABLE tail are fetched.

Selection rule (deterministic, re-checkable from sources.tsv + the downloaded labels):
  1. List https://hirise-pds.lpl.arizona.edu/PDS/EDR/ESP/ -> sorted ORB_* directories (779 on 2026-12-21).
  2. Take N_DIRS directories at positions floor((2j+1) * n / (2 * N_DIRS)), j < N_DIRS.
  3. In directory j list the ESP_* observations (sorted, n_obs) and walk them cyclically starting at
     floor(n_obs * frac(j * 0.6180339887)) (golden-ratio rotation so the walk does not always start at the
     lowest orbit / southernmost latitude code), at most MAX_TRIES observations.
  4. An observation is taken when <obs>_RED5_0.IMG exists in its listing and its label satisfies:
     PRODUCT_ID matches, INSTRUMENT_ID HIRISE, TARGET_NAME MARS, FILTER_NAME RED, MRO:CHANNEL_NUMBER 0,
     MRO:BINNING 2, MRO:LOOKUP_TABLE_TYPE "STORED", MRO:STIMULATION_LAMP_FLAG all OFF,
     IMAGE SAMPLE_BITS 8, LINE_SAMPLES 512, LINE_PREFIX_BYTES 18, LINE_SUFFIX_BYTES 16,
     MISSING_CONSTANT 16#FF#, 2000 <= LINES <= 50000 (one strip <= 25.6 MB, so no single
     observation dominates), listing size == (^IMAGE-1) + LINES*546 + GAP_ROWS*8,
     and the GAP_TABLE ranges cover < 20% of the IMAGE pixel bytes.
     The first passing observation of the walk is taken; at most one per directory.
"""
import argparse
import hashlib
import math
import re
import subprocess
import sys

BASE = "https://hirise-pds.lpl.arizona.edu/PDS/EDR/ESP/"
UA = "openzl-public-datasets-hirise-edr/1.0"
LABEL_BYTES = 32768
MAX_TRIES = 12
MAX_GAP_FRACTION = 0.20
MIN_LINES = 2000
MAX_LINES = 50000


def curl(url, rng=None):
    cmd = ["curl", "-fsSL", "--max-time", "120", "--retry", "5", "--retry-delay", "3",
           "--retry-all-errors", "-A", UA]
    if rng:
        cmd += ["-r", rng]
    cmd.append(url)
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def listing(url):
    html = curl(url).decode("latin1")
    out = []
    for m in re.finditer(r'<a href="([^"?/][^"]*)">[^<]*</a>\s+(\S+ \S+)\s+(\d+|-)', html):
        out.append((m.group(1), m.group(3)))
    return out


def label_text(raw):
    end = raw.find(b"\r\nEND\r\n")
    if end < 0:
        raise ValueError("no END in label")
    return raw[: end + 7].decode("latin1")


def kv(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else None


def obj_block(text, name):
    m = re.search(r"^OBJECT\s*=\s*" + name + r"\s*$(.*?)^END_OBJECT\s*=\s*" + name + r"\s*$", text, re.M | re.S)
    if not m:
        raise ValueError("no object " + name)
    return m.group(1)


def pixel_bytes_before(x, lines, rec, prefix, ns):
    x = max(0, min(x, lines * rec))
    full, rem = divmod(x, rec)
    return full * ns + max(0, min(rem - prefix, ns))


def check(url, size, product):
    raw = curl(url, "0-%d" % (LABEL_BYTES - 1))
    if len(raw) != LABEL_BYTES:
        raise RuntimeError("short label response for %s (%d bytes); re-run" % (url, len(raw)))
    t = label_text(raw)
    req = {
        "PRODUCT_ID": '"%s"' % product, "INSTRUMENT_ID": '"HIRISE"', "TARGET_NAME": '"MARS"',
        "FILTER_NAME": '"RED"', "MRO:CHANNEL_NUMBER": "0", "MRO:BINNING": "2",
        "MRO:LOOKUP_TABLE_TYPE": '"STORED"', "MRO:STIMULATION_LAMP_FLAG": "(OFF, OFF, OFF)",
        "LABEL_RECORDS": "32768 <BYTES>",
    }
    for k, v in req.items():
        if kv(t, k) != v:
            return None, "%s=%s" % (k, kv(t, k))
    img = obj_block(t, "IMAGE")
    ireq = {"SAMPLE_BITS": "8", "LINE_SAMPLES": "512", "LINE_PREFIX_BYTES": "18",
            "LINE_SUFFIX_BYTES": "16", "MISSING_CONSTANT": "16#FF#", "SAMPLE_TYPE": "MSB_UNSIGNED_INTEGER"}
    for k, v in ireq.items():
        if kv(img, k) != v:
            return None, "IMAGE.%s=%s" % (k, kv(img, k))
    lines = int(kv(img, "LINES"))
    if not MIN_LINES <= lines <= MAX_LINES:
        return None, "lines=%d" % lines
    ptr = int(kv(t, "^IMAGE").split()[0])
    gap_ptr = int(kv(t, "^GAP_TABLE").split()[0])
    gap_rows = int(kv(obj_block(t, "GAP_TABLE"), "ROWS"))
    rec = 18 + 512 + 16
    if gap_ptr != ptr + lines * rec or size != (ptr - 1) + lines * rec + gap_rows * 8:
        return None, "layout size=%d" % size
    gap_px = 0
    if gap_rows:
        g = curl(url, "%d-%d" % (gap_ptr - 1, gap_ptr - 2 + gap_rows * 8))
        base = ptr - 1
        for i in range(gap_rows):
            s = int.from_bytes(g[8 * i: 8 * i + 4], "big") - base
            e = int.from_bytes(g[8 * i + 4: 8 * i + 8], "big") - base
            gap_px += pixel_bytes_before(e, lines, rec, 18, 512) - pixel_bytes_before(s, lines, rec, 18, 512)
    frac = gap_px / (lines * 512)
    if frac >= MAX_GAP_FRACTION:
        return None, "gap_fraction=%.3f" % frac
    info = {
        "lines": lines, "image_offset": ptr, "gap_rows": gap_rows, "gap_pixel_fraction": "%.6f" % frac,
        "tdi": kv(t, "MRO:TDI"), "lut_number": kv(t, "MRO:LOOKUP_TABLE_NUMBER"),
        "start_time": kv(t, "START_TIME"), "label_sha256": hashlib.sha256(raw).hexdigest(),
    }
    return info, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-dirs", type=int, default=60)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    orbs = sorted(n.rstrip("/") for n, _ in listing(BASE) if n.startswith("ORB_"))
    print("orb_dirs", len(orbs), file=sys.stderr)
    cols = ["orb_dir", "observation_id", "product_id", "url", "size_bytes", "lines", "image_offset",
            "gap_rows", "gap_pixel_fraction", "tdi", "lut_number", "start_time", "label_sha256"]
    rows = []
    for j in range(a.n_dirs):
        d = orbs[(2 * j + 1) * len(orbs) // (2 * a.n_dirs)]
        obs = sorted(n.rstrip("/") for n, _ in listing(BASE + d + "/") if n.startswith("ESP_"))
        start = int(len(obs) * math.modf(j * 0.6180339887)[0])
        took = None
        for k in range(min(MAX_TRIES, len(obs))):
            o = obs[(start + k) % len(obs)]
            files = dict(listing(BASE + d + "/" + o + "/"))
            product = o + "_RED5_0"
            if product + ".IMG" not in files:
                print(j, d, o, "no RED5_0", file=sys.stderr)
                continue
            url = BASE + d + "/" + o + "/" + product + ".IMG"
            size = int(files[product + ".IMG"])
            info, why = check(url, size, product)
            print(j, d, o, why, file=sys.stderr)
            if info:
                took = dict(orb_dir=d, observation_id=o, product_id=product, url=url, size_bytes=size, **info)
                break
        if took:
            rows.append(took)
        else:
            print(j, d, "NO ELIGIBLE OBSERVATION", file=sys.stderr)
    with open(a.out, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")
    print("selected", len(rows), "pixel_bytes", sum(r["lines"] * 512 for r in rows),
          "file_bytes", sum(r["size_bytes"] for r in rows), file=sys.stderr)


if __name__ == "__main__":
    main()
