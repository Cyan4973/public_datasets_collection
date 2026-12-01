"""Check the data.nist.gov RMM record of the dataset (used by download.sh).

usage: check_record.py <rmm_record.json>
"""

import json
import sys

rec = json.load(open(sys.argv[1]))["ResultData"][0]
assert rec["@id"] == "ark:/88434/mds11fxs51", rec["@id"]
assert rec["ediid"] == "754A77D9DA1E771AE0532457068179851962", rec["ediid"]
assert rec["title"] == "Degradation Measurement of Robot Arm Position Accuracy", rec["title"]
assert rec["license"] == "https://www.nist.gov/open/license", "license changed: %r" % rec["license"]
assert rec["accessLevel"] == "public", rec["accessLevel"]
assert rec.get("doi") == "doi:10.18434/M31962", rec.get("doi")
print("record ok: @id=%s license=%s accessLevel=public version=%s modified=%s"
      % (rec["@id"], rec["license"], rec.get("version"), rec.get("modified")))
