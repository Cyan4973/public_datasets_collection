# TfL Santander Cycles journey duration (ms) uint32: development report

## Outcome

Accepted `tfl_santander_cycles_journey_duration_ms_u32`. It holds every journey's published `Total duration (ms)` from the TfL Santander Cycles (London Cycle Hire) JourneyDataExtract CSVs covering the calendar years 2023-2025, as native little-endian uint32, with one sample per publisher extract file.

This is the corpus's first family of human trip durations. The existing bike-share families hold Citi Bike station IDs (u16), Citi Bike trip coordinates (f64) and Bicing dock availability (u8); none holds durations. The nearest local millisecond-duration family, `azure_aks_pod2026_lifetime_ms_u32`, is not among the Strict v2 nearest neighbours.

## Source and rights

- Source: the public anonymous S3 bucket behind <https://cycling.data.tfl.gov.uk/usage-stats/>.
- Files: 85 JourneyDataExtract CSVs numbered 351..434. Number 378 is used twice (01-14 Aug and 15-31 Aug 2023), so files are keyed by name.
- Pinning: `sources.tsv` pins every file by S3 key, size, ETag and multipart part size (17,179,870 bytes). `download.sh` recomputes the ETag locally and records each file's SHA-256 in `download_plan.tsv`.
- Download: 4,348,435,514 bytes.
- Licence: TfL Transport Data Service licence. It is "based on version 2.0 of the Open Government Licence" and says "You are free to: Copy, publish, distribute and transmit the Information; Adapt the Information; Exploit the Information commercially and non-commercially". It requires the attribution "Powered by TfL Open Data".
- Coverage: TfL's open-data page says "Data for all Santander Cycle Hire journeys by week since September 2015 can be found at cycling.data.tfl.gov.uk" and "Using our data is subject to our terms and conditions", which links to that licence.
- Anti-scraping clause: the licence's exemption concerns the Oyster, Congestion Charging and Santander Cycles *websites*, not this bucket.
- Personal data: none emitted. Only durations are written; journey numbers, bike numbers, station fields and timestamps are not.

## Shape and conversion

- Natural record: one publisher extract file. Files 351..374 are weekly and 375..434 half-monthly. Each sample is that file's duration column in publisher row order (latest start first). A single journey is one scalar, so it cannot be a sample.
- Scope: the new 11-column schema with millisecond durations starts at file 335. The whole new-schema range, 335..444, is 5.37 GB, over the download cap.
- Window: whole calendar years 2023-2025. File 350 straddles 2022/2023 and is excluded, so 2023-01-01 is missing. Files 334 and earlier (old schema, second-resolution durations) are excluded by an exact header check.
- Parsing: `csv.reader`, columns located by name (file 434 reorders them), `int(field)` checked 0 <= v < 2^32, written with `array('I')` little-endian.
- Dropped and counted: 184 blank durations and 191 durations of 2^32 ms or more (over 49.7 days, lost bikes; the largest is 18,086,112,839 ms). Most are in files 421, 422 and 426, at most 0.026% of any file. More than 0.1% dropped in a file is fatal.
- Cross-check: every kept value was compared with the `Total duration` text ("1h 27m 29s") to within 1 s, with 0 mismatches.
- Population: CLASSIC and PBSC_EBIKE journeys are kept together as one population, with the same unit and the same dock-to-dock process. The e-bike share drifts from 6.4% to 20.7% over the window.

## Accepted output

- Samples: 85
- Source rows: 26,327,791
- Kept values: 26,327,416
- Primary bytes: 105,309,664
- Smallest sample: 98,609 values (351, 02-08 Jan 2023)
- Median sample: 341,375 values
- Largest sample: 602,120 values (403, 27 Aug-17 Sep 2024)
- Value range: 196 ms (file 416) to 4,275,486,945 ms (file 375); 46 files have a maximum above 2^31
- Per-file median duration: 686,485 to 904,057 ms
- Distinct values per sample: at least 95,848
- Strict v2: verdict OK. best_bf 1.4793, top op `zl.range_pack`, gap_pct -9.5%. Nearest family is `zenodo_imat_neutron_projections_f32` (fdist 0.1749, d_bf 0.0635, c_top3 0.0545). No redundant-series, sibling, fill or interleave flags.

Known documentation flaw (cosmetic, does not affect bytes): README lines 56-57 state per-file minimums of "369-1,759 ms" and a top kept value of "4,244,198,824 ms". The realized values are 196-2,534 ms and 4,275,486,945 ms (file 375). Correct this on the next touch of the recipe.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: exit 0 in 87 s. It independently re-derives all 85 samples through `csv.DictReader` and matches them byte-for-byte, and checks the index min/max/sha256 and the manifest totals.
- I confirmed that `build.sh` and `verify.sh` read only `.data/downloads/<id>/csv` and make no network calls, and that no script holds credentials.
- Bytes, via stdlib `struct`/`array` over all 85 samples:
  - Uniform millisecond resolution: 9.8-10.2% of values are divisible by 10 and 0.08-0.11% by 1000, in every file.
  - Distribution: log2 histograms peak between 2^18 and 2^20 with heavy multi-day tails; per-file medians are stable.
  - No degenerate samples, and no duplicate samples by sha256.
  - Width honesty: about 99% of values exceed u16, and the far tail reaches 2^32.
- Cross-file overlap: I parsed all 85 CSVs. Neighbouring files share no journey `Number`. Every file's start dates fall inside its named period, allowing a next-day 00:00 minute rounding (dates parsed in both formats, ISO and the DD/MM/YYYY used by files 401-404).
- Homogeneity: the medians of CLASSIC and e-bike journeys differ by only about 10-20% within a file; same unit, same measurement process.
- Rights: I fetched the TfL licence page and TfL's open-data page myself and confirmed the quoted grant and that it covers cycling.data.tfl.gov.uk.
- Novelty: I ran a patched copy of `novelty.py` from /tmp (the repo copy crashes in `urlparse` on a malformed URL in another recipe).
  - URL check: the only match for cycling.data.tfl.gov.uk is this staging recipe.
  - `--type`/`--instrument`/`--archive`: 0 matches.
  - Registry and ledger: no prior TfL attempt.
  - Downstream: no trip-duration family; `le-u32/bike_weather` holds only weather columns.
