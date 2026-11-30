#!/usr/bin/env python3
"""Semantic validation of the downloaded NHTSA UDS zips and API provenance."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys
import zipfile

ARLCB = "ADVANCED RESEARCH LOAD CELL BARRIER"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--scripts-dir", required=True)
    args = ap.parse_args()
    sys.path.insert(0, args.scripts_dir)
    import uds1992

    ddir = Path(args.download_dir)
    with open(args.sources, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    listing = {}
    for shard in ("search_7000_8999.json", "search_9000_11000.json"):
        search = json.loads((ddir / "api" / shard).read_text())
        if search["meta"]["pagination"]["total"] != len(search["results"]):
            raise SystemExit(f"{shard}: listing truncated")
        if len(search["results"]) < 1000:
            raise SystemExit(f"{shard}: listing unexpectedly short")
        listing.update({r["testNo"]: r for r in search["results"]})
    for row in rows:
        t = int(row["test_no"])
        rec = listing.get(t)
        if rec is None:
            raise SystemExit(f"test {t} missing from by-search listing")
        if (rec["testType"], rec["testConfiguration"], rec["impactAngle"]) != (
                "NEW CAR ASSESSMENT TEST", "VEHICLE INTO BARRIER", 0):
            raise SystemExit(f"test {t} is not an NCAP vehicle-into-barrier angle-0 test")
        if rec["testPerformer"] != row["lab"] or int(rec["modelYear"]) != int(row["model_year"]):
            raise SystemExit(f"test {t} lab/model-year metadata changed")
        docs = json.loads((ddir / "api" / f"docs_{t}.json").read_text())["results"]
        if not docs or docs[0]["udsFiles"] != row["url"]:
            raise SystemExit(f"test {t}: documents API udsFiles differs from pinned URL")
        bar = json.loads((ddir / "api" / f"barrier_{t}.json").read_text())["results"]
        if not bar or (bar[0]["barrierShape"], bar[0]["barrierCommentary"],
                       bar[0]["rigidOrDeformableBarrier"], bar[0]["angleofFixedBarrier"]) != (
                "LOAD CELL BARRIER", ARLCB, "RIGID", "0"):
            raise SystemExit(f"test {t}: barrier info is not the rigid ARLCB at 0 deg")

        path = ddir / "uds" / row["filename"]
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise SystemExit(f"test {t}: CRC failure in member {bad}")
            names = [n for n in zf.namelist() if n.lower().endswith(".uds")]
            if len(names) < 400:
                raise SystemExit(f"test {t}: only {len(names)} .uds members")
            fx = 0
            errors = 0
            for name in names:
                try:
                    p = uds1992.parse(zf.read(name))
                except uds1992.UdsError as exc:
                    errors += 1
                    print(f"warning test={t} member={name} unparseable: {exc}")
                    if errors > len(names) // 50:
                        raise SystemExit(f"test {t}: too many unparseable UDS members")
                    continue
                if p["test_no"] != t:
                    raise SystemExit(f"test {t}: member {name} carries test number {p['test_no']}")
                if (p["sensor"] == "FORCE" and p["axis"] == "XG"
                        and p["attachment"].startswith("LOAD CELL ROW")
                        and p["barrier_comment"] == ARLCB):
                    fx += 1
            if fx < 150:
                raise SystemExit(f"test {t}: only {fx} ARLCB XG FORCE load-cell curves")
        print(f"validated test={t} members={len(names)} arlcb_fx_curves={fx} unparseable={errors}")
    print(f"download_validation=ok tests={len(rows)}")


if __name__ == "__main__":
    main()
