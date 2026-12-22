# Coats Island thick-billed murre Lotek LAT2800S external temperature int16 development

## Outcome

Accepted `movebank_coats_murre_lotek_lat2800_external_temp_centi_i16` after one repair cycle.

This is the first animal-borne temperature family at any width, locally or downstream. Other Movebank-hosted families cover acceleration (u16), barometric pressure (u16), dive depth (i16), wet count (u8), light level (u8), GPS (f64), collar activity (u8) and Argos frequency (f64). The nearest temperature families, in situ soil and water temperature, are slower and smoother processes. Strict v2 measured the series STRONG: nearest family local `sparc_33_human_colon_hrm_organ_bath_pressure_i16` at fdist 0.441, best_bf 6.68, gap_pct 4.74.

The first judge review found that deployment-winter 2019|687|99696840 replays the memory of tag 687's first deployment (2018|687|99696848). Its values [233280:777600] are byte-identical to the 2018 record's [0:544320], at a constant lag of 27 days (a +392-day clock shift). The repair:
- excludes it through a pinned, evidence-rechecked rule;
- adds a cross-sample duplicate guard to verify;
- corrects the manifest and documentation.

## Source and rights

- Source: Movebank Data Repository package 10255/move.1543, doi:10.5441/001/1.81bs0nf7 (Patterson, Gilchrist, Robertson, Hedd, Fifield & Elliott 2022, supplement to *Movement Ecology* 10:45).
- Reference data: item 10255/move.1570, doi:10.5441/001/1.81bs0nf7/5.
- Four winter-half CSV zips, 402,695,193 bytes in total:

  | Zip | Bytes | Published MD5 |
  |---|---:|---|
  | 2018-01-01..02-14 | 128,636,311 | e3d22b89… |
  | 2018-02-15..03-31 | 132,703,542 | 77710160… |
  | 2019-01-01..02-14 | 70,077,353 | eed2bec1… |
  | 2019-02-15..03-31 | 71,277,987 | 69045982… |

  Each zip is pinned by size, published MD5, SHA-256 and the member's CRC32.
- License: CC0 1.0. dc.rights 'CC0 1.0 Universal' and dc.rights.uri http://creativecommons.org/publicdomain/zero/1.0/ are on both DSpace items. README.txt says 'This data file is licensed by the Creative Commons Zero (CC0 1.0) license.' check-meta re-checks this on every build.

## Shape and conversion

One natural record is one tag deployment (tag-local-identifier, individual-local-identifier) over one published winter window (Jan 1..Mar 31).

**Rows and parsing**
- The two half-winter CSV members are streamed, never extracted, joined per deployment, and sorted by (timestamp, event-id).
- Rows kept: `solar-geolocator-raw`, `visible=true`, non-empty `external-temperature`, inside the reference deploy window.
- The wet column is not used for filtering.

**Values**
- The published decimal degC is converted exactly to integer centi-degC.
- Every code is even, because the tag step is 0.02 degC; this is asserted.
- Cadence is native 10 s. Gaps are recorded in the index, never filled.

**Columns**
- Depth, pressure, light and wet state are not emitted. Depth and light are already covered by the dive-depth and light-level families.

**Exclusions**
- The fixed rules (under 1,000 values, under 10 distinct codes, a mode share of 80% or more) excluded nothing.
- The pinned duplicate rule excludes 2019|687|99696840. Its evidence is re-checked on every build and verify; failure is fatal.

**Anomalies kept as published, documented and not filtered**
- 242 values at exactly -20.00 degC (sensor-floor clipping).
- About 300 isolated corrupted readings (about 0.0008% of values) that jump by multiples of about 20.48 degC. They are concentrated in 2019/808, 814 and 817 and include all 248 values at +40 degC or above (max +61.90).

## Accepted output

- Deployment-winters with rows: 52 (34 for 2018, 18 for 2019). Every reference deployment has rows.
- Excluded: 1 (2019|687|99696840, publisher-side duplicate).
- Primary samples: 51 (34 for 2018, 17 for 2019).
- Primary values: 39,346,707.
- Primary bytes: 78,693,414 (int16 LE).
- Sample size:

  | Minimum | Median | Maximum |
  |---:|---:|---:|
  | 580,426 values (2019/814) | 777,600 values | 777,600 values |

- Complete 777,600-value winters: 47 of 51.
- Incomplete samples:
  - 2018/698 ends 2018-03-19 with 666,546 values.
  - 808, 814 and 817 have 17 non-10 s steps between them.
- Value range: -2000..6190 centi-degC. Per-sample maxima are mostly +22..+39 degC.
- Aggregate decoded SHA-256 (samples concatenated in sorted path order): `632a900ef850230442d9f306284e0c4f7312aa15a68747477447a98a9c2766fd`

## Judge checks

- **gate.py:** PASS, no warnings (51 samples, 39,346,707 values, 78,693,414 bytes, median 777,600).
- **verify.sh** (run by the judge):
  - exit 0 in 3 min 49 s;
  - independent reparse gave 26,327,346 rows (2018) and 13,796,961 rows (2019), with 0 malformed and 0 duplicates;
  - all 51 samples matched byte for byte with every index statistic;
  - the duplicate guard reported 1,020 seeded windows clean;
  - the manifest totals matched.
- **Repair code:** reviewed `duplicate_reason` and `select_samples`. The evidence is re-checked even when another rule fires. A missing partner, a partner excluded too, a changed overlap or unequal values are all fatal. Verify applies the same function and compares the excluded set against `ingest_stats.json`.
- **Bytes:**
  - 0 odd codes;
  - all 51 index SHA-256 values match the files;
  - in normal samples, the spacing between distinct values is 2 or 4 centi in every temperature band;
  - the anomaly counts (242 at -20.00, 248 at +40 or above) and the gap and short-record figures match the docs.
- **Duplicate scan** (judge's own content-defined anchors, exact values and deltas): 0 cross-sample and 0 within-sample shared 64-value windows. The scan found a synthetic shifted replay with 2,846 hits.
- **Rights:** read dc.rights and dc.rights.uri in both downloaded item JSONs and README.txt line 24 myself.
- **Novelty:** the stock novelty.py crashes on a bracketed URL in some existing manifest. A patched copy in /tmp, plus `--type`, `--instrument`, `--archive` and `--vocabulary`, show:
  - no use of move.1543 or 81bs0nf7;
  - 0 families of type animal_borne_temperature;
  - 0 families on the same instrument line;
  - only the two other Movebank 16-bit families (acceleration and pressure) on the same archive.
