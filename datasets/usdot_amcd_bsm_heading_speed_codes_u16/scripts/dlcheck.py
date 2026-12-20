"""Download-time payload validation for usdot_amcd_bsm_heading_speed_codes_u16.

Usage:
  dlcheck.py meta <metadata_v1.json> <view.json>   licence + identity evidence
  dlcheck.py groups <groups.json>                   live count(*) group-by == pins
  dlcheck.py select                                 the pinned $select projection
  dlcheck.py keys                                   obu<TAB>test<TAB>n<TAB>csv name
  dlcheck.py csv <file> <obu> <test> <n>            one group's CSV export
"""

import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def check_meta(meta_path: str, view_path: str) -> None:
    with open(meta_path, encoding="utf-8") as fh:
        meta = json.load(fh)
    with open(view_path, encoding="utf-8") as fh:
        view = json.load(fh)
    if meta.get("id") != pins.VIEW_ID or view.get("id") != pins.VIEW_ID:
        fail("metadata id mismatch")
    if meta.get("license") != pins.LICENSE_NAME:
        fail(f"metadata v1 licence is {meta.get('license')!r}, expected {pins.LICENSE_NAME!r}")
    if view.get("licenseId") != pins.LICENSE_ID:
        fail(f"view licenseId is {view.get('licenseId')!r}, expected {pins.LICENSE_ID!r}")
    lic = view.get("license") or {}
    if lic.get("name") != pins.LICENSE_NAME or lic.get("termsLink") != pins.LICENSE_TERMS:
        fail(f"view licence block mismatch: {lic!r}")
    if "Advanced Messaging Concept Development" not in str(meta.get("name", "")):
        fail(f"unexpected dataset name {meta.get('name')!r}")
    cols = {c.get("fieldName") for c in view.get("columns", [])}
    for field in pins.CSV_FIELDS[1:]:
        if field not in cols:
            fail(f"column {field} missing from view")
    print(f"meta ok: {meta.get('name')} licence={view.get('licenseId')} attribution={str(meta.get('attribution'))[:80]}...")


def check_groups(path: str) -> None:
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        fail("group-by response is not a JSON list")
    live = {}
    for r in rows:
        try:
            live[(int(r["obu_id"]), int(r["test_no"]))] = int(r["n"])
        except (KeyError, TypeError, ValueError):
            fail(f"bad group-by row {r!r}")
    pinned = {(o, t): n for o, t, n in pins.GROUPS}
    if live != pinned:
        diff = sorted(set(live.items()) ^ set(pinned.items()))
        fail(f"live per-group count(*) differs from pins: {diff[:10]}")
    print(f"groups ok: {len(live)} groups, {sum(live.values())} rows (matches pins)")


def check_csv(path: str, obu: int, test: int, n: int) -> None:
    with open(path, "rb") as fh:
        head = fh.read(256)
    if head.lstrip().startswith((b"<", b"{", b"[")):
        fail(f"{path}: payload looks like HTML/JSON, not CSV: {head[:120]!r}")
    count = 0
    ids = set()
    prev_t = -1
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header != pins.CSV_FIELDS:
            fail(f"{path}: header {header!r} != {pins.CSV_FIELDS!r}")
        for row in reader:
            count += 1
            if len(row) != len(pins.CSV_FIELDS):
                fail(f"{path}: row {count} has {len(row)} fields")
            rid = row[pins.COL[":id"]]
            o, t, tr = row[pins.COL["obu_id"]], row[pins.COL["test_no"]], row[pins.COL["time_received"]]
            if not rid or rid in ids:
                fail(f"{path}: empty or repeated :id {rid!r} at row {count}")
            ids.add(rid)
            if o != str(obu) or t != str(test):
                fail(f"{path}: row {count} is obu {o!r} test {t!r}, expected {obu}/{test}")
            try:
                ti = int(tr)
                int(row[pins.COL["mode_of_transmission"]])
            except ValueError:
                fail(f"{path}: row {count} time_received/mode_of_transmission not integers")
            if ti < prev_t:
                fail(f"{path}: time_received not non-decreasing at row {count}")
            prev_t = ti
            for name in pins.NUMERIC_FIELDS:
                val = row[pins.COL[name]]
                if val != "":
                    try:
                        float(val)
                    except ValueError:
                        fail(f"{path}: row {count} {name} {val!r} not numeric")
    if count != n:
        fail(f"{path}: {count} data rows, server-side count(*) is {n} (truncated or mismatched)")
    if count >= pins.CSV_LIMIT:
        fail(f"{path}: row count reached $limit {pins.CSV_LIMIT}")
    print(f"csv ok: {os.path.basename(path)} rows={count}")


def main() -> None:
    if len(sys.argv) < 2:
        fail(__doc__)
    cmd = sys.argv[1]
    if cmd == "meta" and len(sys.argv) == 4:
        check_meta(sys.argv[2], sys.argv[3])
    elif cmd == "groups" and len(sys.argv) == 3:
        check_groups(sys.argv[2])
    elif cmd == "select":
        print(pins.CSV_SELECT)
    elif cmd == "keys":
        for o, t, n in pins.GROUPS:
            print(f"{o}\t{t}\t{n}\t{pins.csv_name(o, t)}")
    elif cmd == "csv" and len(sys.argv) == 6:
        check_csv(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
    else:
        fail(__doc__)


if __name__ == "__main__":
    main()
