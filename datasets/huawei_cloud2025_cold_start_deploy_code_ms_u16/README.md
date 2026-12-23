# Huawei Public Cloud Trace 2025: serverless cold-start code-deployment time (deployCodeCost), uint16 ms

The time Huawei's production YuanRong serverless (FaaS) platform spends
downloading, extracting and deploying function code during each cold start.
It is logged in seconds on an exact 1 ms lattice and emitted as little-endian
uint16 milliseconds. There is one sample per region-day cold-start file:
5 regions x 31 days = 155 samples.

## Source

- Release README (schema and links):
  <https://github.com/sir-lab/data-release/blob/main/README_data_release_2025.md>,
  section "Huawei Public cold starts" ("These files contain every cold start
  analyzed in our 2025 paper", 31 days).
- Resources: five Google Drive objects, fetched anonymously from
  `https://drive.usercontent.google.com/download?id=<id>&export=download&confirm=t`.
  Range probes on 2026-12-23 gave these sizes; Drive last-modified is 2025-11-20.

| region | Drive id | bytes | uncompressed CSV |
|---|---|---|---|
| R1 | `1mMQtfZNtg-EPmGmGYuOzC5KPbZoXRd8e` | 489,658,856 | 1,161,042,542 |
| R2 | `1qjnBBH_yEOnxAG5vFPQwx6xyITZrrP8L` | 149,200,756 | 336,031,417 |
| R3 | `1WlUk-tQLao6mU0FoMx9YO2-HIMevEDjX` | 20,636,393 | 48,743,139 |
| R4 | `1YywoClXTZ1Q0jKfB2Y3Hgu0xh0lrDoBZ` | 106,969,021 | 263,693,219 |
| R5 | `1ah7nj5fyedMpOeaFgNVA7oMx3815D8BZ` | 56,834,610 | 128,972,329 |

  The total download is 823,299,636 bytes. Each zip has 32 entries: the
  directory `R<k>/` plus `R<k>/day_00.csv` .. `day_30.csv` (Deflate). The
  members are listed out of day order in the central directory.
- Columns (identical header in every member): `day, time, clusterName,
  funcName, userID, requestID, totalCost_cold_start, podAllocationCost,
  deployCodeCost, deployDependencyCost, schedulingCost, podID`. Rows are sorted
  by `time` (seconds since the start of day 0).

## License and attribution

The `sir-lab/data-release` README states: "Licensed under the Creative Commons
Attribution 4.0 International (CC BY 4.0) license." Attribute the SIR Lab
(Huawei Research UK, Edinburgh) and Huawei's YuanRong serverless platform team,
and cite:

> A. Joosen, A. Hassan, M. Asenov, R. Singh, L. Darlow, J. Wang, Q. Deng,
> A. Barker. *Serverless Cold Starts and Where to Find Them.* EuroSys 2025.
> doi:10.1145/3689031.3696073, arXiv:2410.06145.

## What is collected

- **Series `deploy_code_cost_ms_u16`**, from source column `deployCodeCost`.
- **Sample = one region-day member** `R<k>/day_<dd>.csv`, holding every cold
  start of that region on that day in native row (time) order, written to
  `samples/<id>/deploy_code_cost_ms_u16/R<k>_day_<dd>.bin`. Regions are
  never mixed. Small region-days (R3 has only about 3-5k cold starts per day)
  are kept as they are.
- **Conversion:** `uint16 = round(float(seconds) * 1000)`. The build asserts
  `|x*1000 - round(x*1000)| < 1e-6`, so the value is the platform's native
  integer millisecond. Verify checks exact decimal integrality.
- **Missing-value policy (build and verify):** a blank, NaN/Inf, negative,
  off-lattice or >65,535 ms cell is dropped and counted per reason in
  `filtered/<id>/build_stats.json`. The build fails if drops exceed 0.1% of all
  rows or 1% of any one file. Malformed rows, header mismatches and
  unparseable tokens are fatal.
- **Excluded columns:**
  - `deployDependencyCost`: a separate sparse regime, 40-80% zeros in the probes.
  - `podAllocationCost`: not on the ms lattice; nanosecond floats.
  - `totalCost_cold_start` and `schedulingCost`: micro- and nanosecond floats
    that would need 32 bits.
  - All IDs and timestamps.

## Probe statistics (first ~21k rows of day 28 per region, 2026-12-23)

Every probed row is on the ms lattice. Maximum 10,699 ms (R1). The top-value
share per region is below the 80% fill line:

| region | top values (share) | distinct |
|---|---|---|
| R1 | 2 ms (12.9%), 1 ms (12.6%) | 3,207 |
| R2 | 0 ms (11.1%), 1 ms (9.5%) | 1,036 |
| R3 | 1 ms (47.6%), 2 ms (9.9%) | 254 (first 3,751 rows of day 28; the full file has 8,754) |
| R4 | 2 ms (27.3%), 1 ms (10.4%) | 1,616 |
| R5 | 1 ms (51.3%), 2 ms (13.6%) | 693 |

## Realized build (2026-12-23)

155 samples (5 regions x 31 days), 11,913,857 values, 23,827,714 bytes of
uint16. Every one of the 11,913,857 source rows was kept: 0 blank, NaN,
negative, off-lattice or over-u16 cells, and 0 timestamp decreases in any file.
Values per sample: min 6,709, p10 10,251, median 47,701, p90 229,227, max
274,631.

| region | values | per-day values (min / median / max) | max ms | distinct | top values (share) |
|---|---|---|---|---|---|
| R1 | 7,107,399 | 208,071 / 229,227 / 274,631 | 30,874 | 10,786 | 1 ms (13.8%), 2 ms (12.4%), 3 ms (3.7%) |
| R2 | 2,072,823 | 57,548 / 67,898 / 77,467 | 43,750 | 4,460 | 0 ms (9.7%), 2 ms (3.9%), 1 ms (2.9%) |
| R3 | 308,605 | 6,709 / 10,251 / 11,671 | 3,262 | 959 | 1 ms (46.1%), 2 ms (9.8%), 17 ms (1.9%) |
| R4 | 1,619,285 | 39,282 / 47,701 / 78,180 | 26,092 | 6,529 | 2 ms (19.9%), 1 ms (10.1%), 3 ms (4.0%) |
| R5 | 805,745 | 25,097 / 25,909 / 26,962 | 16,597 | 1,720 | 1 ms (15.0%), 2 ms (3.7%), 41 ms (2.1%) |

The largest top-value share is 46% (R3), well below the 80% fill line. The
whole-sample maximum is 43,750 ms, inside uint16 range.

## Novelty

The only local recipe from this trace is
`huawei_cloud2025_serverless_request_latency_f64`. It uses the R5 day-30
*request table*, a different Drive object, and request-latency floats.
No recipe uses the cold-start event files, and no family covers serverless
cold-start or code-deployment latency at 16 bits.

## Scripts

- `download.sh` runs a one-byte liveness/interstitial probe, then a resumable
  curl into `.part`. It checks the size, the zip magic, EOCD, the
  central-directory SHA-256, the member layout, every member's CRC-32 and the
  CSV headers (`scripts/validate_zip.py`), and writes `download_inventory.json`.
- `build.sh` runs `scripts/build_samples.py`, which streams with zipfile + csv
  and writes the samples, `index/<id>/samples.jsonl` and `build_stats.json`.
- `verify.sh` runs `scripts/verify_samples.py`, an independent byte-split +
  Decimal re-derivation with byte-exact comparison.
