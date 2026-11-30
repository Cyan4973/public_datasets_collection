#!/usr/bin/env python3
"""Resolve scripts/projects.tsv from discovery probes (see discover.sh).

Inputs (all fetched by discover.sh with curl):
  --urls      sorted list of https://data.proteindiffraction.org/csgid/*.tar.bz2
              links found on the IRRMC search 'beamline=19-ID' result pages
  --probe-dir <project>.bin (first 458,752 bytes of the tarball) and
              <project>.h (curl response headers) for the probed projects

Rule: probe every third URL of the sorted list (lines 1, 4, 7, ...); keep the
projects whose first .img member is 18,880,512 bytes and whose SMV header
matches irrmc_smv.REQUIRED_HEADER exactly (ADSC Q315r SN 914, TH7899, 2x2
hardware binning, CREV=1, fast ADC, pedestal 40, BEAMLINE_NAME=ID19_,
HEADER_BYTES=6144); take TAKE of them at evenly spaced positions
floor((2k+1)*n/(2*TAKE)), k=0..TAKE-1, in project-name order.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import irrmc_smv as smv  # noqa: E402

TAKE = 40
COLUMNS = ["project", "url", "archive_size", "last_modified", "etag", "doi", "member", "member_size", "header_bytes",
           "smv_date", "distance_mm", "osc_range_deg", "exposure_s", "wavelength_a",
           "prefix_bytes", "prefix_sha256", "frame_sha256"]


def probe(project: str, probe_dir: Path) -> dict[str, str] | None:
    data = (probe_dir / f"{project}.bin").read_bytes()
    hdrs = (probe_dir / f"{project}.h").read_text(encoding="latin1")
    try:
        out, _ = smv.decode_prefix(data, 1 << 30)
        found = smv.first_image_member(out)
    except smv.SourceError:
        return None
    if found is None:
        return None
    name, off, size = found
    raw = out[off:off + 6144]
    try:
        pairs, _ = smv.parse_smv_header(raw)
    except (smv.SourceError, UnicodeDecodeError):
        return None
    values = smv.header_values(pairs)
    if values.get("HEADER_BYTES") != ["6144"] or size != 6144 + smv.FRAME_BYTES:
        return None
    for key, want in smv.REQUIRED_HEADER.items():
        if values.get(key, []) != want:
            return None
    if any(len(values.get(k, [])) != 1 for k in ("DATE", "DISTANCE", "OSC_RANGE", "TIME")):
        return None
    wl = values.get("WAVELENGTH", [])
    if not wl or len(set(wl)) != 1:
        return None
    cr = re.search(r"(?im)^content-range:\s*bytes\s+0-\d+/(\d+)\s*$", hdrs)
    lm = re.search(r"(?im)^last-modified:\s*(.+?)\s*$", hdrs)
    et = re.search(r"(?im)^etag:\s*(.+?)\s*$", hdrs)
    return {
        "project": project,
        "archive_size": cr.group(1),
        "last_modified": lm.group(1) if lm else "",
        "etag": et.group(1).strip('"') if et else "",
        "doi": "",
        "member": name,
        "member_size": str(size),
        "header_bytes": "6144",
        "smv_date": values["DATE"][0],
        "distance_mm": values["DISTANCE"][0],
        "osc_range_deg": values["OSC_RANGE"][0],
        "exposure_s": values["TIME"][0],
        "wavelength_a": wl[0],
        "prefix_bytes": "",
        "prefix_sha256": "",
        "frame_sha256": "",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", type=Path, required=True)
    ap.add_argument("--probe-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pages-dir", type=Path, help="project pages <project>.html; the DOI is read from them")
    args = ap.parse_args()
    urls = [u.strip() for u in args.urls.read_text().splitlines() if u.strip()]
    if urls != sorted(set(urls)):
        raise SystemExit("URL list must be sorted and unique")
    probed = urls[0::3]
    keep = []
    for url in probed:
        project = url.rsplit("/", 1)[1][:-len(".tar.bz2")]
        row = probe(project, args.probe_dir)
        print(f"{project}\t{'match' if row else 'skip'}", file=sys.stderr)
        if row:
            row["url"] = url
            keep.append(row)
    n = len(keep)
    if n < TAKE:
        raise SystemExit(f"only {n} matching projects")
    chosen = [keep[(2 * k + 1) * n // (2 * TAKE)] for k in range(TAKE)]
    if args.pages_dir:
        for row in chosen:
            text = (args.pages_dir / f"{row['project']}.html").read_text(encoding="utf-8", errors="replace")
            dois = sorted(set(re.findall(r"doi:(10\.18430/[A-Za-z0-9._-]+)", text)))
            if len(dois) != 1:
                raise SystemExit(f"{row['project']}: expected one IRRMC DOI on the project page, got {dois}")
            row["doi"] = dois[0]
    print(f"urls={len(urls)} probed={len(probed)} matching={n} chosen={len(chosen)}", file=sys.stderr)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in chosen:
            handle.write("\t".join(row[c] or "-" for c in COLUMNS) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
