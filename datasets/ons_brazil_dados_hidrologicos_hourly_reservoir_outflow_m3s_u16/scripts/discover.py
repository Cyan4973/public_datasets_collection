"""Resolve and pin the monthly DADOS_HIDROLOGICOS_HO resources.

Inputs (fetched by discover.sh with curl):
  * the CKAN package_show JSON for dados_hidrologicos_ho
  * the S3 ListObjectsV2 XML for prefix dataset/dados_hidrologicos_ho/
Output: sources.tsv with one row per selected month (parquet key, size, ETag,
Last-Modified) plus the CSV cross-check rows.

Selection: months listed by CKAN as PARQUET resources with FIRST_MONTH <=
month <= LAST_MONTH. LAST_MONTH is the newest month whose file ONS no longer
rewrites (each month file keeps being regenerated until the end of the
following month; the in-progress month is regenerated every 15 minutes).
"""

from __future__ import annotations

import argparse
import json
import re
import sys

FIRST_MONTH = "2019_01"
LAST_MONTH = "2026_10"
CSV_CROSSCHECK = ("2019_01", "2023_06", "2026_10")
PREFIX = "dataset/dados_hidrologicos_ho/"


def months_between(a: str, b: str) -> list[str]:
    y, m = map(int, a.split("_"))
    out = []
    while f"{y:04d}_{m:02d}" <= b:
        out.append(f"{y:04d}_{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckan", required=True)
    ap.add_argument("--listing", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    doc = json.load(open(args.ckan, encoding="utf-8"))
    if not doc.get("success"):
        raise SystemExit("CKAN response not successful")
    res = doc["result"]
    if res.get("license_id") != "cc-by":
        raise SystemExit(f"unexpected license_id {res.get('license_id')!r}")
    ckan_months = set()
    for r in res["resources"]:
        m = re.fullmatch(r"https://ons-aws-prod-opendata\.s3\.amazonaws\.com/dataset/dados_hidrologicos_ho/"
                         r"DADOS_HIDROLOGICOS_HO_(\d{4}_\d{2})\.parquet", r.get("url", ""))
        if m and r.get("format", "").upper() == "PARQUET":
            ckan_months.add(m.group(1))
    wanted = months_between(FIRST_MONTH, LAST_MONTH)
    missing = [m for m in wanted if m not in ckan_months]
    if missing:
        raise SystemExit(f"CKAN does not list parquet months {missing}")

    xml = open(args.listing, encoding="utf-8").read()
    if "<IsTruncated>false</IsTruncated>" not in xml:
        raise SystemExit("S3 listing truncated")
    objs = {}
    for c in re.findall(r"<Contents>(.*?)</Contents>", xml, re.S):
        g = lambda n: re.search(f"<{n}>(.*?)</{n}>", c, re.S).group(1)  # noqa: E731
        objs[g("Key")] = (int(g("Size")), g("ETag").replace("&quot;", "").strip('"'), g("LastModified"))

    rows = []
    for m in wanted:
        key = f"{PREFIX}DADOS_HIDROLOGICOS_HO_{m}.parquet"
        if key not in objs:
            raise SystemExit(f"missing S3 object {key}")
        size, etag, lm = objs[key]
        rows.append(("parquet", m, key, size, etag, lm))
    for m in CSV_CROSSCHECK:
        key = f"{PREFIX}DADOS_HIDROLOGICOS_HO_{m}.csv"
        size, etag, lm = objs[key]
        rows.append(("csv", m, key, size, etag, lm))
    for key in (f"{PREFIX}DicionarioDados_DadosHidrologicosHorarios.json",):
        size, etag, lm = objs[key]
        rows.append(("dictionary", "-", key, size, etag, lm))

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("kind\tmonth\tkey\tsize\tetag\tlast_modified\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    pq = [r for r in rows if r[0] == "parquet"]
    print(f"parquet_months={len(pq)} parquet_bytes={sum(r[3] for r in pq)} "
          f"total_bytes={sum(r[3] for r in rows)} ckan_parquet_months={len(ckan_months)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
