#!/usr/bin/env python3
"""Resolve scripts/projects.tsv from discovery probes (see discover.sh).

Inputs (all fetched by discover.sh with curl):
  --urls       sorted list of https://data.proteindiffraction.org/jcsg/*.tz|*.tar.gz
               links found on the IRRMC search 'beamline=BL12-2' result page(s)
  --probe-dir  <project>.bin (first 262,144 bytes of the tarball) and
               <project>.h (curl response headers) for every link
  --pages-dir  <project>.html project pages (DOI), optional on the first pass

Rule: keep every project whose first regular .cbf tar member has a CBF header
that matches irrmc_cbf.REQUIRED_LINES exactly (PILATUS 6M S/N 60-0101 SSRL,
CBFlib v0.7.8, threshold 6000 eV, Tau 110 ns, Flat_field (nil), bad-pixel
mask badpix_mask.tif, trim directory p6m0101_T8p0_vrf_m0p3_090729, signed
32-bit byte-offset 2463x2527, padding 4095). No subsampling: all matches.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import irrmc_cbf as cbf  # noqa: E402

COLUMNS = ["project", "url", "archive_size", "last_modified", "etag", "doi", "member", "member_size"] + list(cbf.PINNED_FIELDS)


def project_of(url: str) -> str:
    name = url.rsplit("/", 1)[1]
    for ext in (".tar.gz", ".tz"):
        if name.endswith(ext):
            return name[: -len(ext)]
    raise SystemExit(f"unexpected archive name {url}")


def probe(project: str, probe_dir: Path) -> tuple[dict[str, str] | None, str]:
    data = (probe_dir / f"{project}.bin").read_bytes()
    hdrs = (probe_dir / f"{project}.h").read_text(encoding="latin1")
    try:
        out, _ = cbf.inflate_prefix(data, 1 << 30)
        found = cbf.first_cbf_member(out)
    except cbf.SourceError as exc:
        return None, f"tar/gzip: {exc}"
    if found is None:
        return None, "no .cbf member in the probe (e.g. MarCCD .mccd era)"
    name, off, size = found
    try:
        text, _ = cbf.split_cbf(out[off:off + 65536])
        fields = cbf.check_cbf_header(text, None)
    except (cbf.SourceError, UnicodeDecodeError) as exc:
        det = re.search(r"# Detector: ([^\r\n]*)", out[off:off + 4096].decode("latin1"))
        return None, f"regime: {exc} [{det.group(1) if det else '?'}]"
    cr = re.search(r"(?im)^content-range:\s*bytes\s+0-\d+/(\d+)\s*$", hdrs)
    lm = re.search(r"(?im)^last-modified:\s*(.+?)\s*$", hdrs)
    et = re.search(r"(?im)^etag:\s*(.+?)\s*$", hdrs)
    if not cr:
        return None, "no Content-Range in probe"
    row = {"project": project, "archive_size": cr.group(1), "last_modified": lm.group(1) if lm else "",
           "etag": et.group(1).strip('"') if et else "", "doi": "", "member": name, "member_size": str(size)}
    row.update(fields)
    return row, "match"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", type=Path, required=True)
    ap.add_argument("--probe-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pages-dir", type=Path)
    args = ap.parse_args()
    urls = [u.strip() for u in args.urls.read_text().splitlines() if u.strip()]
    if urls != sorted(set(urls)):
        raise SystemExit("URL list must be sorted and unique")
    keep = []
    for url in urls:
        project = project_of(url)
        row, why = probe(project, args.probe_dir)
        print(f"{project}\t{why}", file=sys.stderr)
        if row:
            row["url"] = url
            keep.append(row)
    keep.sort(key=lambda r: r["project"])
    if args.pages_dir:
        for row in keep:
            text = (args.pages_dir / f"{row['project']}.html").read_text(encoding="utf-8", errors="replace")
            dois = sorted(set(re.findall(r"doi:(10\.18430/[A-Za-z0-9._-]+)", text)))
            if len(dois) != 1:
                raise SystemExit(f"{row['project']}: expected one IRRMC DOI on the project page, got {dois}")
            row["doi"] = dois[0]
    print(f"urls={len(urls)} matching={len(keep)}", file=sys.stderr)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in keep:
            handle.write("\t".join(row[c] or "-" for c in COLUMNS) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
