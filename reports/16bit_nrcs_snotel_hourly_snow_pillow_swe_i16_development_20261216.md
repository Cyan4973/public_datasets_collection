# NRCS SNOTEL hourly snow-pillow SWE int16 development

## Outcome

Accepted `nrcs_snotel_hourly_snow_pillow_swe_i16`. It holds hourly snow water equivalent from the snow pillows of the USDA NRCS SNOTEL (SNTL) network, in tenths of an inch: element `WTEQ`, the instantaneous start-of-period value, measured by a fluid-filled pillow with a pressure transducer. There is one signed int16 sample per station and water year, for WY2022 to WY2024, at the native hourly cadence.

How it relates to nearby families:

| | This recipe | `nrcs_snotel_hourly_snow_depth_u8` | `noaa_ghcn_daily_wesd_by_station` | downstream `ghcn_wesd` |
|---|---|---|---|---|
| Quantity | SWE (pillow) | Snow depth (ultrasonic) | SWE | SWE |
| Stations | SNOTEL | SNOTEL | 83 airport USW stations, no SNOTEL | GHCN-Daily, includes SNOTEL |
| Cadence | Hourly | Hourly | Daily | Daily |
| Unit | 0.1 in | 1 in | GHCN tenths of mm | GHCN tenths of mm |
| Width | int16 | uint8 | int16 | int16 |

WTEQ is fetched with separate per-station requests (`.../WTEQ::value`), so this is not a column slice of the sibling's SNWD files. SWE station series already exist downstream at daily cadence, so the novelty kind is `new_content_same_modality`: the native hourly pillow regime, with long flat runs, ±1-tenth dither and transducer noise. The card's `new_quantity` overclaims.

## Source and rights

- **Endpoint:** NRCS Report Generator `view_csv`, `customSingleStationReport/hourly/start_of_period/<id>:<ST>:SNTL|id=""|name/2021-10-01,2024-09-30/WTEQ::value`. There is one anonymous GET per station, with 1 s spacing.
- **Station list:** 934 SNTL stations pinned as `sntl_stations_20261216.csv`, sha256 `c6af534e…b6b4`, byte-identical to the sibling's pin. The live list at download time matched it, with 0 additions and 0 removals.
- **Live data, no upstream checksum:** responses are live and provisional. `download.sh` records the size and sha256 of each response in `download_plan.tsv`, and `verify.sh` re-checks them.
- **Download (driver run 2026-12-16, 6,212 s):** 877 stations returned hourly WTEQ and 57 returned none. Total 429,576,406 bytes; 0 files were reused from cache.
- **The 57 nodata replies:** all are header-only. Small probes of 1204:NV, 991:WA and 1071:AK show they publish daily SNWD but no WTEQ at any cadence, so they are genuinely pillow-less, not truncated replies.
- **License:** the catalog.data.gov entry "SNOwpack TELemetry Network (SNOTEL)" (publisher NRCS, USDA) declares License `https://www.usa.gov/publicdomain/label/1.0/` and Access Level public. The data is a U.S. federal government work.
- **Safety:** no credentials, no personal data.

## Shape and conversion

Each natural record is one station × one water year (Oct 1 to Sep 30) of hourly WTEQ values.

Conversion:
1. Skip `#` lines and require the header `Date,Snow Water Equivalent (in)`.
2. Parse each `YYYY-MM-DD HH:MM,value` row and assign it to its water year.
3. Drop empty or absent hours.
4. Compute `code = value × 10`, asserted exactly integral (float tolerance in build, `decimal.Decimal` in verify).
5. Write the codes as little-endian int16, in time order.

Nothing is clamped, rounded or filled. An auxiliary uint16 series stores the hours since Oct 1 for alignment and is excluded from acceptance.

Inclusion rules were fixed before the download and are applied per station-year:
- at least 1,000 valid hours
- every value an exact tenth with an int16 code; any violation excludes the whole station-year
- at least 2 distinct values
- mode share at most 0.80

Station-year decisions:

| Decision | Count |
|---|---|
| Included | 2,574 |
| Too few hours | 53 |
| Mode-dominated | 4 |
| Non-tenth or out of range | 0 |
| Station with no hourly WTEQ | 57 stations |

## Accepted output

- Primary samples: 2,574
- Primary values: 20,057,249
- Primary bytes: 40,114,498
- Sample length: minimum 1,242, median 8,341, maximum 8,784 values
- By water year: WY2022 853, WY2023 859, WY2024 862
- States (13): UT 409, CO 343, MT 282, WY 264, ID 255, OR 242, WA 231, AK 147, NV 136, CA 103, NM 87, AZ 69, SD 6
- Value percentiles (tenths of an inch): p50 19, p75 97, p90 193, p99 447, p99.9 733. Global range 0 to 12,759, no negatives, 1,222 distinct codes, zero share 26.2%.
- Mode share per sample: median 0.249, p90 0.432, maximum 0.768. The mode is 0 in 2,249 samples.
- Steps: 79.6% zero, 17.8% ±1, 2.4% between 2 and 5, 0.27% above 5
- Auxiliary hour-offset output: 2,574 samples, 40,114,498 bytes
- Aggregate SHA-256 of the primary samples, concatenated in sorted name order: `6385e61e16aad095bbda6ca1137e9dea1935378737ff41f3d6a698c563c9edf6`
- Strict v2 verdict STRONG. Nearest family is `tr_ood:statsbomb_event_possession` at fdist 0.424 (d_bf 0.94, c_top3 1.05). best_bf is 15.01 with top operation `zl.range_pack`, and gap_pct is -1.4. There are no redundant series, sibling clones, fill warnings or interleave warnings.

**Caveats:** the data are provisional, and pillow glitches are kept as published:
- UT_1113 WY2024 has one hour at 1275.9 in; its p99 is 15.0 in.
- OR_0651 WY2024 (Mt Hood Test Site) has an August spell around 450 in.
- OR_1314 WY2023 has isolated spikes over a 0.5 in baseline.
- Steps of 50 tenths or more are only 0.012% of all steps.
- 1.08% of values follow a missing-hour gap. Three short samples (about 2,000-2,500 values) are mostly daily-gapped.
- The live source can drift on re-download; verify pins the hashes recorded at download time.

## Judge checks

- **Gate:** `gate.py` passed with 0 warnings.
- **verify.sh:** I re-ran it and it passed in 39.6 s. It uses a separate code path (csv module, Decimal, ordinal-minute arithmetic). It re-checks all 934 response hashes, re-derives every decision and compares all 5,148 files byte for byte. The decision counts match the README and manifest.
- **Build uses local files only:** `build.sh`, `verify.sh` and `snotel_wteq.py` contain no curl, urllib or socket use. The download log confirms the driver's fresh full fetch.
- **Raw format:** I read a raw CSV myself. The metadata reads "Snow Water Equivalent, Value, Instantaneous, Inches, WTEQ", and the rows are one-decimal inches.
- **Independent re-parse:** I wrote my own integer-split parser and ran it on 679:WA WY2023 (7,194 values), 1113:UT WY2024 (8,645) and 503:NV WY2023 (8,760). All three matched the bins exactly, including the published 1275.9 in spike.
- **Full byte scan with stdlib, all samples:** step and percentile statistics are listed above. There are no exact duplicates and no collisions of a coarse every-97th-value signature. The three closest block-profile look-alikes are distinct stations with only 32-40% equal hours, mostly shared summer zeros.
- **Spike review:** I inspected every sample with a maximum above 100 in. The CA, WA and OR deep-snow years are smooth and plausible. Only UT_1113 WY2024, OR_0651 WY2024 and OR_1314 WY2023 carry glitch values, which the declared policy keeps.
- **Nodata audit:** all 57 nodata replies are header-only. 29 of these stations had SNWD data in the sibling's plan. My probes showed that three of them publish daily SNWD but blank WTEQ.
- **Rights:** I opened the data.gov entry and confirmed the public-domain label and the NRCS publisher. No script contains credentials.
- **Novelty:** URL search found no matches. The breadth-key query returned 0 same type, 0 same instrument and 0 same archive. Term hits were the SNWD sibling, the GHCN WESD airport family, SNODAS and downstream `ghcn_wesd`. I relabelled the novelty kind from `new_quantity` to `new_content_same_modality`.
- **Housekeeping:** there is no `__pycache__` in the staging recipe.
