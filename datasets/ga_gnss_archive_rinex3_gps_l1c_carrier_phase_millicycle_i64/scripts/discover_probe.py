#!/usr/bin/env python3
"""discover.sh helper for ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64.

Pure standard library; no network I/O (discover.sh does every request with curl).

Subcommands:
  stations SITES_JSON...           select the GA-operated station population from the
                                   GA site-log API (gws.geodesy.ga.gov.au/corsSites pages)
  pick API_JSON STATION FILENAME   print size, S3 versionId, fileId, createdAt, modifiedAt
                                   and the presigned URL of the one API entry whose object
                                   name is FILENAME (the API also returns the next day)
  classify LISTING PREFIX_DIR      classify every station-day from a 32 KiB gzip prefix and
                                   print sources.tsv

Station rule (rights): siteStatus PUBLIC, an open tenancy in ARGN (51) or AUSCOPE (101),
and every open tenancy in the GA / international set below. A site that is also in a
state or commercial CORS network (GPSnet, CORSnet-NSW, SunPOZ, SmartNet, ...) or that is
only PROPOSED is excluded, because those networks may carry their own terms.
"""
from __future__ import annotations

import json
import os
import re
import sys

# The GNSS decoder is imported from the accepted IGS D1C recipe, not copied.
_REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.dont_write_bytecode = True  # never write .pyc into datasets/ (imported decoder)
sys.path.insert(0, os.path.join(_REPO, "datasets", "igs_bkg_rinex3_gps_l1_doppler_i32", "scripts"))
import crxd1c  # noqa: E402

YEAR = 2025
DOY = "182"
ANCHOR_NETWORKS = {51: "ARGN", 101: "AUSCOPE"}
ALLOWED_NETWORKS = {
    1: "APREF", 51: "ARGN", 101: "AUSCOPE", 351: "IGS", 491802: "distribute-to-igs",
    965852: "NPIC", 3344902: "RVS", 932302: "SOUTHPAN",
}
FILE_RE = re.compile(r"^([A-Z0-9]{4})([0-9]{2})([A-Z]{3})_R_(\d{4})(\d{3})0000_01D_30S_MO\.crx\.gz$")


def cmd_stations(paths: list[str]) -> None:
    sites = []
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            sites += json.load(fh)["_embedded"]["corsSites"]
    print("station\tsite_status\topen_networks\tdecision", flush=True)
    seen = set()
    for s in sorted(sites, key=lambda x: x["fourCharacterId"]):
        sid = s["fourCharacterId"]
        if sid in seen:
            continue
        seen.add(sid)
        nets = sorted({t["corsNetworkId"] for t in s.get("networkTenancies") or []
                       if (t.get("period") or {}).get("to") is None})
        if not any(n in ANCHOR_NETWORKS for n in nets):
            continue
        names = ",".join(ALLOWED_NETWORKS.get(n, str(n)) for n in nets)
        if s.get("siteStatus") != "PUBLIC":
            decision = "excluded_not_public"
        elif any(n not in ALLOWED_NETWORKS for n in nets):
            decision = "excluded_other_network"
        else:
            decision = "candidate"
        print(f"{sid}\t{s.get('siteStatus')}\t{names}\t{decision}")


def cmd_pick(api_json: str, station: str, filename: str) -> None:
    try:
        with open(api_json, encoding="utf-8") as fh:
            entries = json.load(fh)
    except (OSError, ValueError):
        entries = []
    hits = []
    for e in entries if isinstance(entries, list) else []:
        loc = e.get("fileLocation") or ""
        name = loc.split("?", 1)[0].rsplit("/", 1)[-1]
        if (name == filename and e.get("siteId") == station and e.get("fileType") == "obs"
                and e.get("filePeriod") == "01D" and str(e.get("rinexVersion")) == "3"):
            m = re.search(r"[?&]versionId=([^&]+)", loc)
            hits.append((int(e["fileSize"]), m.group(1) if m else "", e.get("fileId", ""),
                         e.get("createdAt", ""), e.get("modifiedAt", ""), e.get("metadataStatus", ""), loc))
    if len(hits) != 1:
        sys.exit(f"pick: {len(hits)} API entries for {filename}")
    print("\t".join(str(x) for x in hits[0]))


def classify(raw: bytes) -> dict:
    out = {"receiver_type": "", "rinex_version": "", "l1c_index": "", "c1c_index": "",
           "prefix_l1c_values": "0", "prefix_l1c_max_abs": "", "selection": "bad_header", "note": ""}
    try:
        res = crxd1c.decode_observable(raw, "G", "L1C", allow_truncated=True)
    except crxd1c.CrxError as exc:
        msg = str(exc)
        if "L1C not declared" in msg or "system G not declared" in msg:
            out["selection"] = "no_gps_l1c"
        out["note"] = msg
        return out
    hdr = res["header"]
    g = hdr["obs_types"].get("G", [])
    out["receiver_type"] = hdr["receiver_type"]
    out["rinex_version"] = hdr["rinex_version"]
    out["l1c_index"] = str(res["obs_index"])
    out["c1c_index"] = str(g.index("C1C")) if "C1C" in g else ""
    series = res["series"]
    last = max((t for s in series.values() for t, _ in s), default=None)
    vals = [v for s in series.values() for t, v in s if t != last]
    out["prefix_l1c_values"] = str(len(vals))
    if vals:
        out["prefix_l1c_max_abs"] = str(max(abs(v) for v in vals))
    if hdr["interval"] is not None and abs(hdr["interval"] - 30.0) > 1e-6:
        out["selection"] = "not_30s"
        out["note"] = f"INTERVAL {hdr['interval']}"
        return out
    if "C1C" not in g:
        out["selection"] = "no_gps_c1c"
        return out
    out["selection"] = "keep"
    out["note"] = "header ok: GPS L1C and C1C declared, 30 s"
    return out


def cmd_classify(listing: str, prefix_dir: str) -> None:
    cols = ["station", "filename", "size_bytes", "version_id", "file_id", "created_at", "modified_at",
            "sha256", "receiver_type", "rinex_version", "l1c_index", "c1c_index", "prefix_l1c_values",
            "prefix_l1c_max_abs", "selection", "note"]
    print("\t".join(cols))
    for line in open(listing, encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        station, filename, size, version_id, file_id, created, modified = f[:7]
        row = {"station": station, "filename": filename, "size_bytes": size, "version_id": version_id,
               "file_id": file_id, "created_at": created, "modified_at": modified, "sha256": ""}
        m = FILE_RE.match(filename)
        if not filename:
            row.update(selection="no_file_for_day", note=f[7] if len(f) > 7 else "")
        elif not m or m.group(1) != station or m.group(4) != str(YEAR) or m.group(5) != DOY:
            row.update(selection="unexpected_name")
        else:
            raw = open(os.path.join(prefix_dir, filename), "rb").read()
            row.update(classify(raw))
        print("\t".join(str(row.get(c, "")) for c in cols))


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "stations":
        cmd_stations(sys.argv[2:])
    elif cmd == "pick":
        cmd_pick(*sys.argv[2:5])
    elif cmd == "classify":
        cmd_classify(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
