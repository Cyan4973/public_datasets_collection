#!/usr/bin/env python3
"""Deterministic stratified run selection for mendeley_milling_toolwear_dynamometer_force_f32.

Inputs: the Mendeley public API record (JSON, version 3) and the dataset's own
``filelist.csv``.  Rule: for each of the nine tools (T1-T3 on M1, T4-T6 on M2,
T7-T9 on M3), sort that tool's runs by run number and keep RUNS_PER_TOOL runs at
evenly spaced rank positions ``round(i * (n - 1) / (RUNS_PER_TOOL - 1))``,
i = 0..RUNS_PER_TOOL-1.  Run number increases monotonically with tool contact
time and flank wear, so each tool contributes its first (new) run, its last
(end-of-life) run and evenly spaced runs between: the subset is stratified
across machines, tools and wear (VB) levels.

Output (stdout): TSV with filename, file_id, size, sha256, machine, tool, run,
contact_time, wear, in selection order (tool, run).
"""
from __future__ import annotations

import csv
import json
import sys

RUNS_PER_TOOL = 33
EXPECTED_VERSION = 3
EXPECTED_DOI = "10.17632/zpxs87bjt8.3"


def select(api_path: str, filelist_path: str) -> list[dict]:
    with open(api_path, encoding="utf-8") as fh:
        api = json.load(fh)
    if api.get("id") != "zpxs87bjt8" or api.get("version") != EXPECTED_VERSION:
        raise SystemExit(f"unexpected API record id/version: {api.get('id')} {api.get('version')}")
    if api.get("doi", {}).get("id") != EXPECTED_DOI:
        raise SystemExit(f"unexpected DOI {api.get('doi')}")
    if api.get("data_licence", {}).get("short_name") != "CC BY 4.0":
        raise SystemExit(f"unexpected licence {api.get('data_licence')}")
    files = {}
    for entry in api["files"]:
        details = entry["content_details"]
        files[entry["filename"]] = {
            "file_id": entry["id"],
            "size": int(entry["size"]),
            "sha256": details["sha256_hash"],
        }
        if int(details["size"]) != int(entry["size"]):
            raise SystemExit(f"size disagreement for {entry['filename']}")
    with open(filelist_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    by_tool: dict[int, list[dict]] = {}
    for row in rows:
        name = row["filename"]
        expected = "M{machine}T{tool}R{run}C{cumulated_tool_contact_time}VB{wear}.h5".format(**row)
        if name != expected:
            raise SystemExit(f"filelist row label mismatch: {name} vs {expected}")
        if name not in files:
            raise SystemExit(f"{name} listed in filelist.csv but absent from API record")
        by_tool.setdefault(int(row["tool"]), []).append(row)
    if sorted(by_tool) != list(range(1, 10)):
        raise SystemExit(f"unexpected tool set {sorted(by_tool)}")
    out = []
    for tool in sorted(by_tool):
        runs = sorted(by_tool[tool], key=lambda r: int(r["run"]))
        if len({r["machine"] for r in runs}) != 1:
            raise SystemExit(f"tool {tool} spans machines")
        n = len(runs)
        positions = sorted({round(i * (n - 1) / (RUNS_PER_TOOL - 1)) for i in range(RUNS_PER_TOOL)})
        if len(positions) != RUNS_PER_TOOL:
            raise SystemExit(f"tool {tool}: duplicate positions")
        for pos in positions:
            row = runs[pos]
            meta = files[row["filename"]]
            out.append({
                "filename": row["filename"],
                "file_id": meta["file_id"],
                "size": meta["size"],
                "sha256": meta["sha256"],
                "machine": int(row["machine"]),
                "tool": tool,
                "run": int(row["run"]),
                "contact_time": int(row["cumulated_tool_contact_time"]),
                "wear": int(row["wear"]),
            })
    return out


FIELDS = ["filename", "file_id", "size", "sha256", "machine", "tool", "run", "contact_time", "wear"]


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: select_runs.py API_JSON FILELIST_CSV > runs.tsv")
    rows = select(sys.argv[1], sys.argv[2])
    out = csv.DictWriter(sys.stdout, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
    out.writeheader()
    out.writerows(rows)


if __name__ == "__main__":
    main()
