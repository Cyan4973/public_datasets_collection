# USGS HVO Kilauea HOVL continuous relative gravity float64 development

## Outcome

Accepted `usgs_hvo_kilauea_aliod_continuous_gravity_mgal_f64` after one repair cycle.

The recipe holds the raw, unfiltered relative gravity streamed by the LaCoste & Romberg G-721 spring gravimeter with Aliod-100 electronic feedback at station HOVL, on the east rim of Halema'uma'u Crater, Kilauea. Each value is in milligals on a 0.001 mGal (1 µGal) decimal lattice, with earth tides not removed. It is the first ground-based spring/feedback gravimeter on an active volcano in the corpus. The nearest gravity families are `earthscope_sg_igets_superconducting_gravimeter_lgz_counts_i32` (superconducting meter counts, 32-bit), `r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16` and `noaa_ngs_gravd_airborne_full_field_gravity_f64` (about 978,000 mGal full-field values). This one differs in instrument, site, signal and representation, but it stays in the gravimeter time-series modality, so it is labelled `new_content_same_modality`.

The first round asked for a repair. 1,067 hourly samples were fragmented logging, but the manifest described every sample as continuous ~1.86 Hz streaming:
- duty-cycled bursts from Feb 12 to Mar 26 2015, about 17 readings followed by about 47 s of silence;
- failing-logger hours in May/June 2015 and on 2016-01-14..16.

The repaired build excludes any hour with 20 or more forward timestamp gaps over 5 s, and verify re-derives that rule independently.

## Source and rights

- Source: USGS ScienceBase item `5f73e77082cef8d1839962c7`, "Continuous gravity data from Kīlauea Volcano, Hawaiʻi" (Poland, 2020), doi:10.5066/P9PP5LX1.
- Resources, fetched whole because ScienceBase ignores Range:

| file | bytes | MD5 | SHA-256 |
|---|---:|---|---|
| HOVL_2015.zip | 160,826,598 | `f00c8408830d5bdad0e11275257cd2fe` | `4d2cc4a9…8db9` |
| HOVL_2016.zip | 18,794,899 | `e655f6149b223a5572af46fbe3708ffc` | `3351090f…2e4982` |
| HOVL_2018.zip | 47,533,012 | `4ab97f4ceef1f2dc5db3131c548268e7` | `58609d70…a869d72` |
| data dictionary .docx | 17,798 | | |

- Total download: 227.2 MB.
- License: U.S. Government work, public domain. The FGDC metadata `Metadata_Continuous_gravity.xml` has `accconst none` and `useconst none`, with USGS as publisher, and says "approved for release and publication by the U.S. Geological Survey". USGS asks to be acknowledged.

## Shape and conversion

- One natural record is one GPS-timed hourly CSV, `HOVL_<year>/<doy>/HOVL<yyyymmddhh>.csv`. Each sample is that file's complete column 2 ("Gravity (milligals)"), in published row order, stored as `float(token) + 0.0` packed as IEEE-754 binary64 little-endian.
- The `+ 0.0` turns the 16,080 kept `-0.000` tokens into +0.0.
- Not emitted: timestamps, level counts, meter temperature and battery voltage.
- Rows are dropped and counted when they don't have exactly 6 comma fields, or when the timestamp or the 3-decimal gravity token is malformed. The Jan-2018 5-field variant is split into the same 6 fields.
- Hour rules are applied in this order, and the first match is the recorded reason:
  1. short: fewer than 1,000 rows;
  2. fragmented: 20 or more forward gaps over 5 s;
  3. fill: one value covers 80% or more of the rows.
- Excluded:
  - 2015: 13 short and 1,060 fragmented (408 in February and 642 in March from the burst regime, plus 10 in May/June);
  - 2016: 29 fragmented;
  - 2018: 1 fill (flat at -50.000).
- Kept as published:
  - Aliod range-limit readings: 3,360 values of -50.000 in 3 hours;
  - out-of-order rows at line splits: 1,628 backward steps in 427 hours;
  - steps, tides and the May 2018 collapse signal.
- Width: the source is decimal text, and f64 is its faithful parse. This follows `usgs_hvo_agi722_analog_tiltmeter_xtilt_volt_f64` and `wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64`. The recipe discloses honestly that the values would also fit an int32 µGal count.

## Accepted output

- Station-years: HOVL 2015 (2,815 hours), 2016 (334), 2018 (656)
- Source hours scanned: 4,908. Excluded: 13 short, 1,089 fragmented, 1 fill
- Primary samples: 3,805
- Primary values: 25,310,629
- Primary bytes: 202,485,032
- Values per sample: min 1,519, median 6,695, max 6,707
- Global range: -50.000 to 13.322 mGal (8,115 distinct µGal values)
- Hours with no gap over 5 s: 3,502. The other 303 have 1–19 isolated outage gaps, mostly 43–49 s each
- Strict v2: OK. best_bf 16.32, top op `zl.tokenize_numeric_sorted`, gap_pct 1.35, nearest `local:beijing_air_quality_uci:air_pres` at fdist 0.368. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself. verify=ok, 3,805 samples, excluded {short 13, fragmented 1,089, fill 1}. It re-derives every sample byte-for-byte with integer µGal arithmetic and strptime timestamps, applies the same rule order, and compares per-hour gap counts and exclusion totals.
- **Local-only build:** build.sh and the scripts make no network calls.
- **Checksums:** the manifest sha256 values equal `download_status.tsv`.
- **Byte scan of all 25.31M doubles:**
  - no value off the lattice, non-finite or negative zero;
  - index min/max match the stored doubles;
  - no duplicate hashes;
  - monthly medians drift smoothly;
  - the 2016 kept hours hold 686 distinct values from -6.672 to 4.343, as the README states.
- **The repair itself:**
  - no kept hour lies in Feb or Mar 2015;
  - 1,050 excluded hours have 60–69 gaps (burst regime);
  - kept-hour gaps are isolated ~47 s outages with a median of 689 streaming rows between them;
  - 13 kept rows carry unlocked-GPS dates (1980 or 2085) but continuous gravity values. Time is not emitted, so this is harmless.
- **Homogeneity:**
  - Same ~6,695 rows per hour in every year.
  - The diff s.d. floor is 2.5–3.5 µGal in 2015, 2016 and 2018 up to May 7.
  - The variability from May 4 to May 15 2018 is the M6.9 earthquake and the summit-collapse swarm recorded by the same instrument, not a regime change.
- **Rights:** I fetched the FGDC XML and the item JSON myself (all contacts USGS, `useconst none`).
- **Novelty:**
  - `novelty.py --url 10.5066/P9PP5LX1` returns nothing.
  - `--terms` matches only the SG (32-bit) and marine (16-bit) gravimeter families.
  - The breadth-key check finds 0 matches for the type, instrument and archive.
