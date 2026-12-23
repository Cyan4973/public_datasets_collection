#!/usr/bin/env python3
"""Authoring-time helper for discover.sh (not used by download/build/verify).

Subcommands:
  sql-query                          print the IDC v3 /sql JSON request body
  uncoded <sql_result.json>          list <crdc_series_uuid>/<crdc_instance_uuid> of the
                                     IMC instances without a coded staining substance
  pick <sql_result.json> <hdr_dir>   list the Histone H3 instance (one per IMC series)
  tsv <sql_result.json> <hdr_dir> <heads.txt>   write instances.tsv to stdout

The coded staining substances in sm_instance_index cover only 8-9 markers per
panel; the Histone H3 channel is uncoded there, so it is identified from the
instance header OpticalPathDescription (one per series, OpticalPathIdentifier 45).
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dicom_imc as D  # noqa: E402

SQL = (
    "SELECT i.PatientID, i.SeriesInstanceUID, i.crdc_series_uuid, i.SeriesDescription, i.license_short_name, "
    "i.instanceCount, s.SOPInstanceUID, s.crdc_instance_uuid, s.staining_usingSubstance_CodeMeaning AS stain, "
    "s.ImageType, s.TransferSyntaxUID, s.instance_size, s.TotalPixelMatrixColumns AS cols, "
    "s.TotalPixelMatrixRows AS rows FROM index i JOIN sm_instance_index s ON i.SeriesInstanceUID = s.SeriesInstanceUID "
    "WHERE i.collection_id = 'htan_wustl' AND i.SeriesDescription = 'IMC' "
    "ORDER BY i.PatientID, i.SeriesInstanceUID, s.SOPInstanceUID"
)
MARKER = "Histone H3"
COLUMNS = ["roi", "patient_id", "panel_channels", "crdc_series_uuid", "crdc_instance_uuid", "series_instance_uid",
           "sop_instance_uid", "optical_path_id", "marker", "rows", "cols", "object_size", "s3_etag", "pixel_offset"]


def load_rows(path):
    d = json.load(open(path))
    if d.get("truncated"):
        sys.exit("FATAL: /sql result truncated")
    return d["rows"]


def picks(rows, hdr_dir):
    by_series = {}
    for x in rows:
        if x["stain"]:
            continue
        h = D.parse(Path(hdr_dir, x["crdc_instance_uuid"] + ".hdr").read_bytes())
        ops = h["optical_paths"]
        if len(ops) == 1 and ops[0].get("OpticalPathDescription") == MARKER:
            if x["crdc_series_uuid"] in by_series:
                sys.exit("FATAL: two %s instances in series %s" % (MARKER, x["crdc_series_uuid"]))
            by_series[x["crdc_series_uuid"]] = (x, h)
    series = {x["crdc_series_uuid"] for x in rows}
    if set(by_series) != series:
        sys.exit("FATAL: %d of %d IMC series have a %s instance" % (len(by_series), len(series), MARKER))
    return [by_series[s] for s in sorted(by_series, key=lambda s: (by_series[s][0]["PatientID"],
                                                                   by_series[s][0]["SeriesInstanceUID"]))]


def main(argv):
    cmd = argv[0]
    if cmd == "sql-query":
        print(json.dumps({"sql": SQL}))
        return 0
    rows = load_rows(argv[1])
    if cmd == "uncoded":
        for x in rows:
            if not x["stain"]:
                print("%s/%s" % (x["crdc_series_uuid"], x["crdc_instance_uuid"]))
        return 0
    sel = picks(rows, argv[2])
    if cmd == "pick":
        for x, _ in sel:
            print("%s/%s" % (x["crdc_series_uuid"], x["crdc_instance_uuid"]))
        return 0
    if cmd == "tsv":
        heads = {}
        for line in open(argv[3]):
            m = re.search(r'(?i)etag:\s*"([0-9a-f]{32})".*?content-length:\s*(\d+)\s+\S+/(\S+)$', line.strip())
            if m:
                heads[m.group(3)] = (m.group(1), int(m.group(2)))
        print("\t".join(COLUMNS))
        for i, (x, h) in enumerate(sel):
            etag, size = heads[x["crdc_instance_uuid"]]
            if size != x["instance_size"]:
                sys.exit("FATAL: HEAD size %d != IDC instance_size %d" % (size, x["instance_size"]))
            geo = D.check_imc_instance(h, expect={"SOPInstanceUID": x["SOPInstanceUID"],
                                                  "TotalPixelMatrixRows": x["rows"],
                                                  "TotalPixelMatrixColumns": x["cols"]})
            if x["license_short_name"] != "CC BY 4.0" or x["TransferSyntaxUID"] != D.EXPLICIT_LE:
                sys.exit("FATAL: unexpected license/transfer syntax for %s" % x["crdc_instance_uuid"])
            print("\t".join(str(v) for v in [
                i, x["PatientID"], x["instanceCount"], x["crdc_series_uuid"], x["crdc_instance_uuid"],
                x["SeriesInstanceUID"], x["SOPInstanceUID"], geo["optical_path_id"], geo["optical_path_desc"],
                geo["rows"], geo["cols"], size, etag, h["pixel_offset"]]))
        c = Counter(x["instanceCount"] for x, _ in sel)
        print("selected %d instances; panels %r" % (len(sel), dict(c)), file=sys.stderr)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
