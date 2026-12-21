#!/usr/bin/env python3
"""Authoring-time site discovery for nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8.

Not run by download/build/verify. Documents how sources.tsv was produced.

Usage (from a scratch directory, never from the repo):
    python3 -I discover.py <scratch_dir> <out_sources_tsv>

Steps
1. ODE REST (results=f, pt=SDNDTM, limit=1000) lists every LROC NAC DTM product
   with its files; keep NAC_DTM_<SITE>_CONF.IMG entries ("CONFIDENCE MAP").
   Sites listed by more than one product are dropped (ambiguous version).
2. Pool = equirectangular (E) sites with ODE KBytes in [24000, 41000]; take
   every STRIDE-th site of the sorted pool. Polar-stereographic (P) sites are
   few (32); every P site with ODE KBytes in [10000, 60000] is a candidate.
3. For every candidate fetch (small requests only): the PDS4 label
   NAC_DTM_<SITE>_CONF.xml (file_size, md5_checksum, lro:product_version_id),
   the first 16 KB of the IMG (attached PDS3 label), the README.TXT (confidence
   code table), and 24 blocks of 4 image rows at evenly spaced lines.
4. Keep candidates whose label passes the format checks, whose README table
   equals the reference table, whose PDS3 PRODUCT_VERSION_ID is "v1.9", whose
   sampled values lie in {0,1,2,3,4,10..15}, and whose sampled code-0 share is
   < 0.55 and whose sampled dominant-code share is < 0.70 (margins under the
   0.65 code-0 and 0.80 dominant-code limits enforced on the full raster).
5. Select N_EQUIRECT passing E sites evenly spaced in sorted order plus up to
   N_POLAR passing P sites closest to 33 MB; write sources.tsv.
   Candidates whose files are unreachable on the host (HTTP 404) are dropped.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import subprocess
import sys
from pathlib import Path

ODE = ("https://oderest.rsl.wustl.edu/live2/?query=product&target=moon&ihid=LRO&iid=LROC"
       "&pt=SDNDTM&results=f&output=JSON&limit=1000")
BASE = ("https://pds.mcp.nasa.gov/data/store/img/lunar_reconnaissance_orbiter/pds4/lroc/"
        "lro-l-lroc-5-rdr/LROLRC_2001/DATA/SDP/NAC_DTM")
STRIDE = 5
N_EQUIRECT = 22
N_POLAR = 3
MAX_PROBE_ZERO = 0.55
MAX_PROBE_DOMINANT = 0.70
ALLOWED = {0, 1, 2, 3, 4, 10, 11, 12, 13, 14, 15}
REF_TABLE = [
    "Value Description",
    "0 NoDATA, outside boundary (e.g. out of stereo pair overlap)",
    "1 Shadowed",
    "2 Saturated",
    "3 Suspicious (edge, corner, did not correlate, etc.)",
    "4 Interpolated / Extrapolated (e.g. from neighbor pixels)",
    "10-14 Value range of successful correlations",
    "15 Manually edited",
]


def curl(url: str, out: Path, rng: str | None = None) -> bytes:
    cmd = ["curl", "-fsSL", "--retry", "5", "--retry-delay", "3", "--max-time", "120", "-o", str(out)]
    if rng:
        cmd += ["-r", rng]
    subprocess.run(cmd + [url], check=True)
    return out.read_bytes()


def readme_table(text: str) -> list[str]:
    lines = text.replace("\r", "").split("\n")
    try:
        i = next(k for k, l in enumerate(lines) if l.strip() == "CONFIDENCE MAP TABLE LOOKUP")
    except StopIteration:
        return []
    out = []
    for l in lines[i + 1:]:
        if not l.strip():
            if out:
                break
            continue
        out.append(" ".join(l.split()))
    return out


def parse_label(head: bytes) -> dict:
    end = re.search(rb"\r?\nEND\r?\n", head)
    if not end:
        raise ValueError("no END in label head")
    text = head[: end.end()].decode("latin-1")
    kv = {}
    obj = []
    for line in text.splitlines():
        m = re.match(r"\s*([A-Z_^0-9]+)\s*=\s*(.*?)\s*$", line)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip('"')
        if k == "OBJECT":
            obj.append(v)
            continue
        if k == "END_OBJECT":
            obj.pop()
            continue
        kv[(obj[-1] if obj else "") + ":" + k] = v
    return kv


def probe(site: str, scratch: Path) -> dict:
    d = scratch / site
    d.mkdir(parents=True, exist_ok=True)
    url = f"{BASE}/{site}/NAC_DTM_{site}_CONF.IMG"
    rec = {"site": site, "url": url}
    xml = curl(f"{BASE}/{site}/NAC_DTM_{site}_CONF.xml", d / "conf.xml").decode("utf-8", "replace")
    rec["size"] = int(re.search(r"<file_size unit=\"byte\">(\d+)</file_size>", xml).group(1))
    rec["md5"] = re.search(r"<md5_checksum>([0-9a-f]{32})</md5_checksum>", xml).group(1)
    m = re.search(r"<lro:product_version_id>([^<]+)</lro:product_version_id>", xml)
    rec["pds4_lro_product_version_id"] = m.group(1) if m else ""
    head = curl(url, d / "head.bin", "0-16383")
    kv = parse_label(head)
    rb = int(kv[":RECORD_BYTES"]); lr = int(kv[":LABEL_RECORDS"]); im = int(kv[":^IMAGE"])
    lines = int(kv["IMAGE:LINES"]); ls = int(kv["IMAGE:LINE_SAMPLES"])
    rec.update(record_bytes=rb, label_records=lr, image_record=im, lines=lines, line_samples=ls,
               product_version_id=kv.get(":PRODUCT_VERSION_ID", ""),
               projection=kv.get("IMAGE_MAP_PROJECTION:MAP_PROJECTION_TYPE", ""),
               map_scale=kv.get("IMAGE_MAP_PROJECTION:MAP_SCALE", ""),
               center_latitude=kv.get("IMAGE_MAP_PROJECTION:CENTER_LATITUDE", ""),
               sample_type=kv.get("IMAGE:SAMPLE_TYPE"), sample_bits=kv.get("IMAGE:SAMPLE_BITS"),
               bands=kv.get("IMAGE:BANDS"), core_null=kv.get("IMAGE:CORE_NULL"))
    fmt_ok = (rb == ls and im == lr + 1 and rec["sample_bits"] == "8" and rec["bands"] == "1"
              and rec["sample_type"] == "MSB_UNSIGNED_INTEGER" and rec["core_null"] == "0"
              and rec["size"] == (lr + lines) * rb)
    rec["format_ok"] = fmt_ok
    readme = curl(f"{BASE}/{site}/NAC_DTM_{site}_README.TXT", d / "readme.txt").decode("latin-1")
    rec["readme_table_ok"] = readme_table(readme) == REF_TABLE
    hist = [0] * 256
    trans = 0
    n = 0
    off0 = (im - 1) * rb
    for b in range(24):
        line = int((b + 0.5) * lines / 24)
        line = min(line, lines - 4)
        start = off0 + line * rb
        blk = curl(url, d / f"blk{b:02d}.bin", f"{start}-{start + 4 * rb - 1}")
        for v in blk:
            hist[v] += 1
        trans += sum(1 for i in range(1, len(blk)) if blk[i] != blk[i - 1])
        n += len(blk)
    rec["probe_values"] = n
    rec["probe_hist"] = {str(v): c for v, c in enumerate(hist) if c}
    rec["probe_zero_share"] = round(hist[0] / n, 4)
    rec["probe_transitions_per_byte"] = round(trans / n, 4)
    rec["probe_alphabet_ok"] = all(v in ALLOWED for v, c in enumerate(hist) if c)
    return rec


def safe_probe(site: str, scratch: Path) -> dict:
    try:
        return probe(site, scratch)
    except Exception as exc:  # unreachable product (e.g. HTTP 404 on the host)
        return {"site": site, "error": repr(exc)[:200]}


def main() -> None:
    scratch = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2])
    scratch.mkdir(parents=True, exist_ok=True)
    ode = json.loads(curl(ODE, scratch / "ode_f.json"))
    products = ode["ODEResults"]["Products"]["Product"]
    conf: dict[str, list[int]] = {}
    proj: dict[str, str] = {}
    for p in products:
        files = p["Product_files"]["Product_file"]
        files = [files] if isinstance(files, dict) else files
        for f in files:
            name = f["FileName"].upper()
            m = re.match(r"NAC_DTM_(\w+)_CONF\.IMG$", name)
            if m:
                conf.setdefault(m.group(1), []).append(int(f["KBytes"]))
            m = re.match(r"NAC_DTM_(\w+?)_([EP])\d{3}[NS]\d{4}\.IMG$", name)
            if m:
                proj[m.group(1)] = m.group(2)
    sites = sorted(s for s, v in conf.items() if len(v) == 1)
    pool = [s for s in sites if proj.get(s) == "E" and 24000 <= conf[s][0] <= 41000]
    polar = [s for s in sites if proj.get(s) == "P" and 10000 <= conf[s][0] <= 60000]
    cands = pool[::STRIDE] + polar
    print(f"products={len(products)} unique_conf_sites={len(sites)} pool_E={len(pool)} pool_P={len(polar)} "
          f"candidates={len(cands)}", file=sys.stderr)
    with cf.ThreadPoolExecutor(8) as ex:
        recs = list(ex.map(lambda s: safe_probe(s, scratch / "sites"), cands))
    for r in recs:
        r["polar"] = r["site"] in polar
        if "error" in r:
            r["pass"] = False
            continue
        n = r["probe_values"]
        dom = max(r["probe_hist"].items(), key=lambda kv: kv[1])
        r["probe_dominant_code"] = int(dom[0])
        r["probe_dominant_share"] = round(dom[1] / n, 4)
        r["pass"] = (r["format_ok"] and r["readme_table_ok"] and r["product_version_id"] == "v1.9"
                     and r["probe_alphabet_ok"] and r["probe_zero_share"] < MAX_PROBE_ZERO
                     and r["probe_dominant_share"] < MAX_PROBE_DOMINANT)
    (scratch / "candidates.json").write_text(json.dumps(recs, indent=1))
    ok_e = sorted((r for r in recs if r["pass"] and not r["polar"]), key=lambda r: r["site"])
    ok_p = sorted((r for r in recs if r["pass"] and r["polar"]), key=lambda r: abs(r["size"] - 33_000_000))
    picks = [ok_e[round(i * (len(ok_e) - 1) / (N_EQUIRECT - 1))] for i in range(min(N_EQUIRECT, len(ok_e)))]
    picks = sorted({r["site"]: r for r in picks + ok_p[:N_POLAR]}.values(), key=lambda r: r["site"])
    print(f"pass_E={len(ok_e)} pass_P={len(ok_p)} selected={len(picks)} "
          f"bytes={sum(r['size'] for r in picks)}", file=sys.stderr)
    cols = ["site", "size", "md5", "record_bytes", "label_records", "lines", "line_samples",
            "product_version_id", "projection", "map_scale_m", "center_latitude_deg",
            "probe_zero_share", "probe_dominant_code", "probe_dominant_share", "url"]
    with out.open("w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in picks:
            r = dict(r)
            r["projection"] = r["projection"].replace(" ", "_")
            r["map_scale_m"] = r["map_scale"].split()[0][:6]
            r["center_latitude_deg"] = r["center_latitude"].split()[0]
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")


if __name__ == "__main__":
    main()
