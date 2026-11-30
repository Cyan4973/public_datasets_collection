"""Pure-stdlib reader for Bionano CMAP 0.2 consensus-map files (Solve 3.5 RefAligner).

Used by download.sh (semantic validation) and build.sh. verify.sh does NOT import
this module; it carries its own independent parser.

Contract enforced for the HPRC Saphyr DLE-1 de novo assemblies:
  - header lines (prefix '#') include, exactly:
      '# CMAP File Version:\t0.2'
      '# Label Channels:\t1'
      '# Nickase Recognition Site 1:\tcttaag;bngflgr001'
      '# Number of Consensus Maps:\t<N>'
      the '#h' column-name line and '#f' column-type line below
    and the RefAligner build line names SVNversion=10436 / RefAligner.cpp 10409
    (Solve 3.5 branch).
  - data rows have 17 tab-separated fields.
  - each CMapId forms one contiguous run of rows: SiteID 1..NumSites with
    LabelChannel 1, then exactly one SiteID NumSites+1 row with LabelChannel 0
    whose Position equals ContigLength (end-of-map sentinel).
  - ContigLength and NumSites are constant within a map; label positions are
    finite, non-decreasing and within [0, ContigLength].
  - the number of maps equals the header's 'Number of Consensus Maps'.
"""
from __future__ import annotations

import math
import re

HEADER_H = ("#h CMapId\tContigLength\tNumSites\tSiteID\tLabelChannel\tPosition\tStdDev\tCoverage\t"
            "Occurrence\tChimQuality\tSegDupL\tSegDupR\tFragileL\tFragileR\tOutlierFrac\tChimNorm\tMask")
HEADER_F = "#f int\tfloat\tint\tint\tint\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tfloat\tHex"
REQUIRED_LINES = (
    "# CMAP File Version:\t0.2",
    "# Label Channels:\t1",
    "# Nickase Recognition Site 1:\tcttaag;bngflgr001",
    HEADER_H,
    HEADER_F,
)
REQUIRED_SUBSTRINGS = ("SVNversion=10436", "RefAligner.cpp 10409", "/branches/Solve3.5/")
N_FIELDS = 17


class CmapError(ValueError):
    pass


def header_info(header_lines: list[str]) -> dict:
    """Check the header contract; return {'n_maps', 'refaligner', 'hostname'}."""
    problems = []
    for req in REQUIRED_LINES:
        if req not in header_lines:
            problems.append(f"missing header line {req!r}")
    joined = "\n".join(header_lines)
    for sub in REQUIRED_SUBSTRINGS:
        if sub not in joined:
            problems.append(f"header lacks {sub!r}")
    n_maps = None
    for line in header_lines:
        m = re.fullmatch(r"# Number of Consensus Maps:\t(\d+)", line)
        if m:
            n_maps = int(m.group(1))
    if n_maps is None:
        problems.append("missing 'Number of Consensus Maps'")
    if problems:
        raise CmapError("; ".join(problems))
    host = next((l.split("=", 1)[1] for l in header_lines if l.startswith("# hostname=")), "")
    return {"n_maps": n_maps, "refaligner": "RefAligner SVN 10436 (Solve3.5 branch, RefAligner.cpp r10409)", "hostname": host}


def iter_maps(path):
    """Yield (header_info, None) first, then one dict per consensus map in file order:
    {cmap_id, contig_length, contig_length_text, num_sites, positions(list[float]),
     position_texts(list[str]), first_line}.
    Raises CmapError on any contract violation."""
    header = []
    info = None
    cur = None
    seen = set()
    n_maps = 0
    with open(path, "r", encoding="ascii", newline="") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.endswith("\n"):
                raise CmapError(f"line {lineno}: missing final newline (truncated file?)")
            line = line[:-1]
            if line.endswith("\r"):
                raise CmapError(f"line {lineno}: CRLF line ending")
            if line.startswith("#"):
                if info is not None:
                    raise CmapError(f"line {lineno}: header line after data")
                header.append(line)
                continue
            if info is None:
                info = header_info(header)
                yield info, None
            f = line.split("\t")
            if len(f) != N_FIELDS:
                raise CmapError(f"line {lineno}: {len(f)} fields")
            cmap_id = int(f[0])
            num_sites = int(f[2])
            site_id = int(f[3])
            channel = int(f[4])
            pos_text = f[5]
            pos = float(pos_text)
            if not math.isfinite(pos):
                raise CmapError(f"line {lineno}: non-finite position {pos_text!r}")
            if cur is None or cur["cmap_id"] != cmap_id:
                if cur is not None:
                    raise CmapError(f"line {lineno}: map {cur['cmap_id']} ended without sentinel row")
                if cmap_id in seen:
                    raise CmapError(f"line {lineno}: CMapId {cmap_id} appears in two runs")
                seen.add(cmap_id)
                cur = {"cmap_id": cmap_id, "contig_length_text": f[1], "contig_length": float(f[1]),
                       "num_sites": num_sites, "positions": [], "position_texts": [], "first_line": lineno}
                if num_sites < 1:
                    raise CmapError(f"line {lineno}: map {cmap_id} NumSites={num_sites}")
            if f[1] != cur["contig_length_text"] or num_sites != cur["num_sites"]:
                raise CmapError(f"line {lineno}: ContigLength/NumSites change inside map {cmap_id}")
            expect_site = len(cur["positions"]) + 1
            if site_id != expect_site:
                raise CmapError(f"line {lineno}: map {cmap_id} SiteID {site_id}, expected {expect_site}")
            if site_id <= num_sites:
                if channel != 1:
                    raise CmapError(f"line {lineno}: label row with LabelChannel {channel}")
                if pos < 0 or pos > cur["contig_length"]:
                    raise CmapError(f"line {lineno}: position {pos_text} outside [0, {cur['contig_length_text']}]")
                if cur["positions"] and pos < cur["positions"][-1]:
                    raise CmapError(f"line {lineno}: position decreases in map {cmap_id}")
                cur["positions"].append(pos)
                cur["position_texts"].append(pos_text)
            else:
                if channel != 0 or pos_text != cur["contig_length_text"]:
                    raise CmapError(f"line {lineno}: bad end-of-map sentinel (channel {channel}, pos {pos_text})")
                done = cur
                cur = None
                n_maps += 1
                yield None, done
    if info is None:
        raise CmapError("no data rows")
    if cur is not None:
        raise CmapError(f"file ends inside map {cur['cmap_id']}")
    if n_maps != info["n_maps"]:
        raise CmapError(f"{n_maps} maps but header says {info['n_maps']}")
