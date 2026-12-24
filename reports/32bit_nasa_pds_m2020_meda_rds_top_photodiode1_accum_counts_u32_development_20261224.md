# Mars 2020 MEDA RDS top-mount photodiode 1 raw accumulated counts uint32 development

## Outcome

Accepted `nasa_pds_m2020_meda_rds_top_photodiode1_accum_counts_u32`. Each sample is one Mars sol of the raw, uncalibrated accumulated ADC counts from the zenith-looking top-mount photodiode 1 of the MEDA Radiation and Dust Sensor (RDS) on Perseverance.

This is a new quantity from an archive already in the corpus. The accepted MEDA recipes `nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32` and `nasa_pds_m2020_meda_ats_thermocouple_raw_counts_u16` read the separate ESD_PS and ESD_ATS products. This recipe reads only the ESD_RDS product, which measures sky radiometry rather than pressure or temperature.

## Source and rights

- Source: NASA PDS Atmospheres Node, bundle `urn:nasa:pds:mars2020_meda`, collection `data_raw_env`, files `WE__<sol>___________ESD_RDS_________________J<nn>.CSV` (PDS4 Table_Delimited, 98 fields, CRLF).
- Pinned files: 155 (144 at version 1.0, 11 at version 2.0). `files.tsv` pins the size, label MD5, record count and version of each file.
- Pinned bytes: 3,069,264,475. Records: 7,440,833.
- Selection: highest J<nn> per sol, sorted by sol, every 12th of the 1,860 sols with an ESD_RDS product (sols 1–1968, all 17 sol-range folders). The rule was fixed before any values were examined. The stride only keeps the download under the 5 GB driver cap.
- License: CC0 1.0 under the NASA science data license (science.data.nasa.gov/about/license), which covers data from NASA-led missions unless a file is marked with a restrictive notice. Neither the ESD_RDS labels nor the bundle.xml or readme.txt carry such a notice. MEDA was contributed by CAB (INTA-CSIC) to the NASA/JPL Mars 2020 mission. This is the same basis as the accepted MEDA PS and ATS recipes.

## Shape and conversion

- Natural record: one sol's ESD_RDS EDR table.
- Kept field: `RDS_TOP_SE_1_ACCUM` (field 22, ASCII_Integer, flight channel RDS_CHANNEL_9_ACCUM).
- Accumulation: only rows with `RDS_CUMULATE_NUMBER` = `32` are kept. The label's equivalence table maps 32 to 1024 accumulated samples.
- Encoding: each integer is written exactly as little-endian uint32, in stored SCLK order. There is no calibration, scaling, resampling or gap filling.
- Dropped rows:
  - 3,559,467 empty nominal cells (night rows, when the high-gain columns are logged instead);
  - 506 filled rows with an empty cumulate number (496 of them on sol 703).
- Skipped sols, whole:
  - any filled row at another accumulation: sol 1, logged at cumulate 8;
  - fewer than 1,000 values: sol 431, with 350;
  - one value filling 80% or more: none.
- Data checks: no row has both the nominal and high-gain columns filled, and no SCLK step goes backwards. The 2,259 session gaps over 10 s are left unfilled.
- Early sols: sols 28–64 log the nominal column on every record, night included. The night values there are the same column at the same gain and accumulation, so these sols are kept.
- Excluded columns:
  - the other 15 nominal photodiodes, which would be sibling clones;
  - all 16 high-gain columns, a different gain;
  - the PSTD columns;
  - temperatures, housekeeping and timestamps.

## Accepted output

- Series: `meda_rds_top_se1_accum_counts_u32` (uint, 32-bit, little-endian, primary).
- Samples: 153. Values: 3,863,453. Bytes: 15,453,812.
- Values per sample: minimum 3,450, median 25,220, maximum 58,104.
- Global value range: 8,039,346 to 56,036,848.
- Value distribution:
  - 92.3% in 8.0–9.5e6;
  - 4.0% from 9.5e6 to below 2^24;
  - 3.7% at or above 2^24.
- Aggregate SHA-256 of the samples in sorted order: `a308bf2bc4e261dc48ead6a32d5c22ecac780b8bed5e501d8870636cbc714211`
- Strict v2: OK.
  - best_bf 1.936 (zl.range_pack), gap_pct -0.86.
  - Nearest family: `zenodo_powder_xrd_patterns_f32`, fdist 0.176, not a clone.
  - The redundant, sibling, fill and interleave lists are all empty.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` (run by the judge): exit 0, 153 samples matching byte for byte, skip counts as above.
- Bytes: I decoded 12 sols spread across the span with `struct`.
  - Dark/sky level is about 8.3–8.5e6 (14-bit midscale × 1024 ≈ 2^23), and midday peaks reach up to 5.6e7.
  - Low 3 bits are uniform and the gcd is 1, so nothing is widened or quantized.
  - Width is honest: the top byte takes values 0–3, and the dark level alone needs more than 16 bits.
  - No duplicate SHA-256 across samples. Sols 970 and 982 have equal lengths but differ at all but 1 position.
- Independent parse: I split the sol-994 CSV myself and it reproduces the sample exactly. Nominal values fall at 06–18 LTST and peak at 11–13 LTST; high-gain values fall at 18–06 LTST.
- Label (fetched by the judge for sol 950): field 22 is the nominal-mode Top Mount Photodiode 1, and the cumulate table says 32 => 1024. The label, bundle.xml and readme.txt contain no license, rights or restrict text.
- License page: opened by the judge. It confirms CC0 for NASA-led mission data unless a file carries a restrictive notice.
- Novelty: the repo novelty.py crashes with 'Invalid IPv6 URL', so I ran a patched copy in /tmp.
  - URL search: matches only the MEDA PS and ATS recipes, which read different products.
  - Term search (ESD_RDS, Radiation and Dust Sensor, RDS_TOP, dust sensor): no other recipe, registry or downstream matches.
  - `--type` and `--instrument` queries: 0 members.
- Scripts: no credentials. `build.sh` reads local files only.
- Minor note, not blocking: the manifest `representation_notes` say direct sun reaches about 4.2e7, but the realized maximum is 5.6e7. The README gives the correct number.
