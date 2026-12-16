#!/usr/bin/env python3
"""Day selection for the MESSENGER MAG EDR recipe (documentation path, run by discover.sh).

Three sub-commands, all pure standard library and offline:

  slots   LISTING_DIR INDEX.TAB CHECKSUMS.TXT N_DAYS
      Eligible products = MAGSCI*.TAB daily science tables that
        * appear in the PPI month listings with the full-day size class "71M"
          (20 samples/s over a whole day = 1,728,000 rows x 43 bytes = 74.3 MB),
        * have TARGET_NAME = MERCURY in INDEX/INDEX.TAB,
        * start on or after 2011-04-04 (start of the MESSENGER primary orbital
          mission; excludes the orbit-insertion/commissioning fortnight),
        * have an MD5 in CHECKSUMS.TXT.
      N_DAYS slots are placed evenly by index over the chronologically sorted
      eligible list; each slot prints its own product followed by 6 later
      alternates (earlier ones when the list runs out, i.e. for the last slot).
      Output TSV: slot, rank, product_id, rel_path_tab, md5_tab

  candidates SLOTS.TSV LABEL_DIR
      All candidates of every slot whose label passes the check below, in rank
      order (recipe candidates.tsv): slot, rank, product_id, date, rows,
      size_bytes, md5, url_tab, url_lbl. download.sh keeps, per slot, the first
      table that passes the full semantic validation.

  finalize SLOTS.TSV LABEL_DIR
      For every slot keep the first candidate whose label (LABEL_DIR/<pid>.LBL)
      has RECORD_BYTES = 43, ROWS = FILE_RECORDS >= MIN_ROWS, 5 columns, the
      expected column layout and START_TIME on the product's day.
      Output TSV (days.tsv): product_id, date, rows, size_bytes, md5, url_tab, url_lbl
"""
import collections
import datetime
import os
import re
import sys

BASE = "https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-MAG-2-EDR-RAWDATA-V1.0"
MIN_ROWS = 1_725_000  # >= 99.83 % of a full 20 sps day (1,728,000 rows)
FIRST_DAY = datetime.date(2011, 4, 4)
N_ALT = 6


def pid_date(pid):
    # MAGSCIyydddhhmm
    yy, ddd = int(pid[6:8]), int(pid[8:11])
    return datetime.date(2000 + yy, 1, 1) + datetime.timedelta(days=ddd - 1)


def cmd_slots(listing_dir, index_tab, checksums, n_days):
    sizes = {}
    rx = re.compile(r'(MAGSCI\d{9}_V\d)\.TAB</a>\s+\S+\s+\S+\s+(\S+)')
    for fn in sorted(os.listdir(listing_dir)):
        if not fn.endswith(".html"):
            continue
        with open(os.path.join(listing_dir, fn), encoding="utf-8", errors="replace") as f:
            for m in rx.finditer(f.read()):
                sizes[m.group(1)] = m.group(2)
    target = {}
    with open(index_tab, encoding="ascii", errors="replace") as f:
        for line in f:
            parts = [p.strip().strip('"').strip() for p in line.split(",")]
            if len(parts) < 8 or not parts[2].startswith("MAGSCI"):
                continue
            path = parts[1]
            m = re.search(r"(MAGSCI\d{9}_V\d)\.LBL", path)
            if m:
                target[m.group(1)] = (parts[5], parts[6])
    md5 = {}
    with open(checksums, encoding="ascii", errors="replace") as f:
        for line in f:
            p = line.split()
            if len(p) == 2 and p[1].endswith(".TAB") and "/MAGSCI" in p[1]:
                md5[os.path.basename(p[1])[:-4]] = (p[0], p[1][2:])
    eligible = []
    per_day = collections.Counter()
    for key, (tgt, start) in target.items():
        per_day[key[:11]] += 1
    for key in sorted(sizes):
        if sizes[key] != "71M" or key not in target or key not in md5:
            continue
        tgt, start = target[key]
        d = pid_date(key)
        if tgt != "MERCURY" or d < FIRST_DAY:
            continue
        if per_day[key[:11]] != 1:  # day split across several products
            continue
        eligible.append(key)
    eligible.sort(key=lambda k: (pid_date(k), k))
    n = len(eligible)
    sys.stderr.write(f"eligible full-day Mercury-orbit products: {n} "
                     f"({eligible[0]} .. {eligible[-1]})\n")
    for s in range(n_days):
        i = round(s * (n - 1) / (n_days - 1))
        order = list(range(i, min(n, i + 1 + N_ALT)))
        back = i - 1
        while len(order) < 1 + N_ALT and back >= 0:  # last slot: earlier alternates
            order.append(back)
            back -= 1
        for r, j in enumerate(order):
            key = eligible[j]
            m, rel = md5[key]
            print(f"{s}\t{r}\t{key}\t{rel}\t{m}")


def parse_label(text):
    kv = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv.setdefault(k.strip(), []).append(v.strip().strip('"'))
    return kv


def label_ok(text, key):
    kv = parse_label(text)
    try:
        rows = int(kv["ROWS"][0])
        if int(kv["FILE_RECORDS"][0]) != rows:
            return None, "FILE_RECORDS != ROWS"
        if int(kv["RECORD_BYTES"][0]) != 43 or int(kv["ROW_BYTES"][0]) != 43:
            return None, "record bytes"
        if int(kv["COLUMNS"][0]) != 5:
            return None, "columns"
        if kv["NAME"] != ["TIME_TAG", "ACTUAL_RANGE", "SAMPLE_X", "SAMPLE_Y", "SAMPLE_Z"]:
            return None, f"column names {kv['NAME']}"
        if kv["START_BYTE"] != ["1", "17", "20", "28", "36"]:
            return None, "start bytes"
        if kv["TARGET_NAME"][0] != "MERCURY":
            return None, "target"
        if kv["START_TIME"][0][:10] != pid_date(key).isoformat():
            return None, "start date"
        if kv["PRODUCT_ID"][0] != key[:15]:
            return None, "product id"
    except (KeyError, ValueError, IndexError) as e:
        return None, f"label parse {e!r}"
    if rows < MIN_ROWS:
        return None, f"rows {rows} < {MIN_ROWS}"
    return rows, "ok"


def cmd_finalize(slots_tsv, label_dir):
    slots = collections.OrderedDict()
    with open(slots_tsv) as f:
        for line in f:
            s, r, key, rel, m = line.rstrip("\n").split("\t")
            slots.setdefault(int(s), []).append((key, rel, m))
    print("product_id\tdate\trows\tsize_bytes\tmd5\turl_tab\turl_lbl")
    used = set()
    for s, cands in slots.items():
        chosen = None
        for key, rel, m in cands:
            if key in used:
                continue
            lp = os.path.join(label_dir, key + ".LBL")
            if not os.path.exists(lp):
                continue
            with open(lp, encoding="ascii", errors="replace") as f:
                rows, why = label_ok(f.read(), key)
            if rows is None:
                sys.stderr.write(f"slot {s}: skip {key}: {why}\n")
                continue
            chosen = (key, rel, m, rows)
            break
        if chosen is None:
            sys.exit(f"slot {s}: no candidate passed the label check")
        key, rel, m, rows = chosen
        used.add(key)
        url_tab = f"{BASE}/{rel}"
        url_lbl = url_tab[:-4] + ".LBL"
        print(f"{key}\t{pid_date(key).isoformat()}\t{rows}\t{rows * 43}\t{m}\t{url_tab}\t{url_lbl}")


def cmd_candidates(slots_tsv, label_dir):
    """All label-passing candidates per slot, in rank order (candidates.tsv).

    download.sh walks each slot's list and keeps the first table that passes the
    full semantic validation (100 % ACTUAL_RANGE = 0, 20 sps cadence)."""
    seen = set()
    print("slot\trank\tproduct_id\tdate\trows\tsize_bytes\tmd5\turl_tab\turl_lbl")
    with open(slots_tsv) as f:
        rows_in = [line.rstrip("\n").split("\t") for line in f if line.strip()]
    per_slot = collections.Counter()
    for s, r, key, rel, m in rows_in:
        if key in seen:
            continue
        lp = os.path.join(label_dir, key + ".LBL")
        if not os.path.exists(lp):
            continue
        with open(lp, encoding="ascii", errors="replace") as fh:
            rows, why = label_ok(fh.read(), key)
        if rows is None:
            sys.stderr.write(f"slot {s}: skip {key}: {why}\n")
            continue
        seen.add(key)
        rank = per_slot[s]
        per_slot[s] += 1
        url_tab = f"{BASE}/{rel}"
        print(f"{s}\t{rank}\t{key}\t{pid_date(key).isoformat()}\t{rows}\t{rows * 43}\t{m}\t{url_tab}\t{url_tab[:-4]}.LBL")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "candidates":
        cmd_candidates(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 6 and sys.argv[1] == "slots":
        cmd_slots(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]))
    elif len(sys.argv) == 4 and sys.argv[1] == "finalize":
        cmd_finalize(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
