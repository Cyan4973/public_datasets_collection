# Huawei Cloud 2025 cold-start code-deployment time, uint16 development

## Outcome

Accepted `huawei_cloud2025_cold_start_deploy_code_ms_u16` from the Huawei Public Cloud Trace 2025 cold-start event tables.

The only other recipe from this release is `huawei_cloud2025_serverless_request_latency_f64`, and this family is distinct from it:

- **The f64 recipe:** decodes per-request latencies (frontend, worker, runtime and bus) from one Region 5 day-30 *request table*, Drive object `102AFIHk…`.
- **This recipe:** decodes the per-cold-start function-code deployment time (`deployCodeCost`) from five other Drive objects, the *cold-start event* zips R1-R5. It covers every cold start in all 5 regions over 31 days.

## Source and rights

- **Release:** <https://github.com/sir-lab/data-release>, file `README_data_release_2025.md`, section "Huawei Public cold starts".
- **Resources:** five anonymous Google Drive objects (`drive.usercontent.google.com/download?id=<id>&export=download&confirm=t`):

| region | Drive id | bytes | whole-file SHA-256 |
|---|---|---|---|
| R1 | `1mMQtfZNtg-EPmGmGYuOzC5KPbZoXRd8e` | 489,658,856 | `643976e1…4af823` |
| R2 | `1qjnBBH_yEOnxAG5vFPQwx6xyITZrrP8L` | 149,200,756 | `b5bb9105…59a4c5` |
| R3 | `1WlUk-tQLao6mU0FoMx9YO2-HIMevEDjX` | 20,636,393 | `3cf5cea4…8f5a49c` |
| R4 | `1YywoClXTZ1Q0jKfB2Y3Hgu0xh0lrDoBZ` | 106,969,021 | `d69cb19f…6b135ba` |
| R5 | `1ah7nj5fyedMpOeaFgNVA7oMx3815D8BZ` | 56,834,610 | `dadea4f0…e8bf0` |

- **Total download:** 823,299,636 bytes.
- **Pinning:** `download.sh` pins each zip's byte size and the SHA-256 of its central directory, which fixes every member name, size and CRC-32. It also pins the whole-file SHA-256. It rejects an HTML interstitial with a one-byte probe and a `PK\x03\x04` magic check, and CRC-checks every member.
- **License:** CC BY 4.0. The repository README states: "These traces and associated research result from a collaboration between the Systems Infrastructure Research (SIR) lab in Edinburgh … Licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license."
- **Citation:** Joosen et al., *Serverless Cold Starts and Where to Find Them*, EuroSys 2025, doi:10.1145/3689031.3696073.
- **Personal data:** none emitted. User, function, request and pod identifiers are anonymized upstream.

## Shape and conversion

- **Natural record and sample:** the natural record is one region-day cold-start file, `R<k>/day_<dd>.csv`. It holds every cold start of that region on that day, sorted by timestamp. One sample is that file's `deployCodeCost` column in native row order.
- **Quantity:** the upstream schema defines `deployCodeCost` as "time to download, extract, and deploy function code", in seconds. It is logged as decimal seconds on an exact 0.001 s lattice.
- **Conversion:** `uint16 = round(seconds × 1000)`, little-endian. The build asserts the lattice with a 1e-6 tolerance, and verify checks exact `Decimal` integrality.
- **Missing-value policy:** cells that are blank, NaN or Inf, negative, off-lattice or above 65,535 are dropped and counted, with caps of 0.1% overall and 1% per file. Malformed rows are fatal. None occurred.
- **Excluded columns:**
  - `deployDependencyCost`: 59-74% zeros in the judge's probes of R1, R2 and R4, a separate sparse regime.
  - `podAllocationCost`, `schedulingCost` and `totalCost_cold_start`: ns or µs floats that are not on the ms lattice.
  - All ID and timestamp columns.
- **Regions:** never concatenated. Small R3 days are kept as they are.

## Accepted output

- Samples: 155 (5 regions × 31 days)
- Source rows: 11,913,857, all kept (0 blank, NaN, negative, off-lattice or over-u16)
- Primary values: 11,913,857
- Primary bytes: 23,827,714
- Values per sample: min 6,709, p10 10,251, median 47,701, p90 229,227, max 274,631
- Value range: 0 to 43,750 ms
- Timestamp decreases within files: 0
- Aggregate decoded SHA-256 (index order): `c146976f03077cb875212c4ef8d9b2850e18f050785e1905f9b0f79c986bb230`

| region | values | distinct | max ms | top value (share) |
|---|---|---|---|---|
| R1 | 7,107,399 | 10,786 | 30,874 | 1 ms (13.8%) |
| R2 | 2,072,823 | 4,460 | 43,750 | 0 ms (9.7%) |
| R3 | 308,605 | 959 | 3,262 | 1 ms (46.1%) |
| R4 | 1,619,285 | 6,529 | 26,092 | 2 ms (19.9%) |
| R5 | 805,745 | 1,720 | 16,597 | 1 ms (15.0%) |

Strict v2 breadth: verdict **OK**.

- Best bruteforce ratio (`best_bf`): 2.229
- Top operation: `zl.tokenize_numeric_sorted`
- Production gap: -9.37%
- Nearest family: `nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16`, fdist 0.269, d_bf 6.0%, c_top3 6.0%
- No redundant, sibling-clone, fill or interleave warnings

## Judge checks

- **Gate:** ran `python3 tools/autocollect/gate.py staging/huawei_cloud2025_cold_start_deploy_code_ms_u16`. It passed with no warnings.
- **Verify:** ran `bash staging/huawei_cloud2025_cold_start_deploy_code_ms_u16/verify.sh` myself, which reported `verify_ok samples=155 values=11913857 bytes=23827714 dropped=0`. It is an independent byte-split and `Decimal` re-derivation with a byte-exact comparison against every stored sample.
- **Download log:** `download.latest.log` shows all five zips matching the pinned size, central-directory SHA-256 and whole-file SHA-256.
- **Raw rows vs stored bytes:** decoded the first rows of `R2/day_07.csv` from the zip (`deployCodeCost` = 0.859, 0.302, 0.112, 0.257, 0.209 s). They match the first stored uint16 values, 859, 302, 112, 257 and 209.
- **Sample statistics:** inspected 8 samples across all regions with `struct`.
  - Modes sit at 0-4 ms (cached) and around 20-60 ms, with a long tail to tens of seconds.
  - Lag-1 autocorrelation is 0.00-0.30, and zlib compresses 1.4-2.8x.
  - Nothing is constant, padded or duplicated.
  - u16 is the honest width: the maximum is 43,750 ms and 45% of R1 values exceed 255.
- **License:** fetched the sir-lab README and the 2025 release README myself. The CC BY 4.0 statement covers the traces, and the five Drive IDs are linked under "Huawei Public cold starts".
- **Credentials and network:** no credentials appear in any script. `build.sh` and `verify.sh` read only the local `.data/downloads` files.
- **Novelty:**
  - `novelty.py --terms` matches only the f64 request-latency sibling, which uses a different Drive object and quantity, and its downstream OOD entries.
  - `--type/--instrument/--archive` return 0/0/0.
  - The vocabulary has no cold-start or deploy-latency type.
  - `novelty.py --url` crashed on an unrelated malformed corpus URL (a tooling bug), so I grepped `datasets/` and `staging/` by hand for `sir-lab` and every Drive ID. None of the cold-start objects is reused.
- **Homogeneity:** one quantity, unit, lattice, platform and window. Regions behave like stations of one quantity and are kept as separate samples.
- **Minor discrepancy, no effect on acceptance:** the builder's summary quotes an 847,301,626-byte download. The pinned zips total 823,299,636 bytes, which matches the README and the download log.
