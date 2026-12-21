# SMHI lightning-archive stroke time uint64 development

## Outcome

`smhi_lightning_archive_stroke_time_ns_u64` is accepted. It collects the time of every located lightning stroke in the SMHI open-data lightning archive (Blixtdata; Swedish lightning location system, TLP central processor). Each time is stored as a little-endian uint64 count of nanoseconds since 1970-01-01 UTC, with one sample per UTC day.

The material is new content in a modality the corpus already has. 64-bit epoch event-timestamp families already exist: HiSPARC shower triggers, RouteViews BGP arrivals, Google clusterdata, DAVIS event cameras, OLMo phase starts, MAVEN ion events and photon timetags. This recipe adds a new source and a distinct process.
- Strokes cluster at three scales: tens of microseconds within a flash, seconds within a storm, and hours between storms.
- Times sit on an exact 256 ns step.
- Files are sorted to the whole second, and the ns field stays in source order within each second.

## Source and rights

- Source: the SMHI lightning download API, `https://opendata-download-lightning.smhi.se/api/version/latest`, walked year → month → day.
- Data files: `…/year/Y/month/M/day/D/data.csv`, UALF semicolon CSV with 25 columns.
- Download: 2,101 day files (288,702,267 bytes) and 75 JSON listings (1,244,513 bytes). Rows, bytes and sha256 for every file are recorded in `download_inventory.tsv`.
- License: Creative Commons Erkännande 4.0 SE (CC BY 4.0).
  - The SMHI terms page `villkor-for-anvandning` (updated 2026-06-15) permits copying, distribution, derivative works and commercial use, provided SMHI is named as the source and modifications are stated.
  - The dataset's ISO 19139 record (`976ce831-f136-4ace-9b2e-826f1bce9625`, "Blixtdata - historiska arkivdata") links those terms for anyone downloading the data.
  - The README includes a modification notice.

## Shape and conversion

- Natural record: one UTC day file from the archive. The sample is that day's stroke times in published row order, with shape [strokes].
- Conversion: `timegm(year, month, day, hours, minutes, seconds) * 10**9 + nanoseconds`, in exact Python integers, written as `array('Q')` little-endian.
  - No sorting, deduplication, delta coding or offset.
  - There are no leap seconds in the era, and a `seconds = 60` row is fatal.
- Era pin: the range starts 2021-03-01.
  - The last day with full 1-ns resolution is 2021-01-31, and February 2021 has no strokes.
  - From 2021-03-01 every value is a multiple of 256 ns. verify checks this for every value, and no day had to be excluded.
- Selection: days with fewer than 1,000 strokes are skipped and listed: 1,773 days, 1,213 of them header-only, at most 978 strokes each.
- Only the time is emitted. Latitude, longitude, current, ellipse and sensor fields are short decimals or small integers and are left out.

## Accepted output

- Days scanned: 2,101 (2021-03-01..2026-11-30)
- Strokes scanned: 3,015,393
- Primary samples: 328 (2021: 48, 2022: 39, 2023: 64, 2024: 64, 2025: 60, 2026: 53)
- Primary values: 2,928,402, which is 97.1% of the strokes in the era
- Primary bytes: 23,427,216
- Values per sample: minimum 1,002, median 4,404, maximum 72,418
- Value range: 1,620,870,329,825,625,600 to 1,789,859,961,323,529,984
- Order inversions kept: 299,377
- Distinct values: at least 99.48% of each sample
- Strict v2: STRONG
  - best_bf 2.64, top op `zl.range_pack`, production gap -12.46%
  - Nearest family: `crossref_indexed_ts_u64`, fdist 0.474, d_bf 0.156
  - Next nearest: HiSPARC (fdist 0.527), `jpl_cad_jd` (0.544), OLMo phase-start (0.553)

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it reported verify OK: 328 samples, 1,773 days skipped, 0 excluded.
  - It is a separate implementation (byte parsing, Hinnant date arithmetic, struct packing).
  - It checks byte equality, every index field, the inventory sha256 for all 2,101 files, the 256 ns step, the UTC-day bounds and the manifest totals.
- **Bytes**, read with `struct` from scripts in `/tmp/autocollect/<id>/`:
  - Six samples across 2021-2026 decode to the correct UTC dates.
  - The lowest set bit is never below bit 8.
  - In every one of the 328 samples, 47-54% of values have the 256 bit set. The step is exactly 256 ns everywhere, with no coarser stretch.
  - Gaps between consecutive strokes: p10 35 us to 2.3 ms, p50 2 ms to 376 ms, p90 1.8 s to 66 s.
  - Every backward jump is under 1 s (max 0.994 s). The files are sorted by second, with the ns field in source order within each second.
  - Of 2,111 duplicate timestamps, 2,110 are distinct rows with different positions and currents. Only one is a fully identical row.
  - All 328 sample hashes are unique.
- **Third re-derivation:** I rebuilt 2021-06-12 and 2024-07-28 from the CSV with `datetime.timestamp` and got byte-equal output.
- **Rights:** I opened the SMHI terms page and fetched the ISO record myself. There are no credentials in any script, and the data has no personal content.
- **Novelty:** `novelty.py` found no URL or term matches beyond this recipe. GOES GLM is a different instrument and quantity. The type, instrument and archive keys match 0 families.
- **Notes that do not block acceptance:**
  - SMHI documents the LP2000→TLP date two ways: 2014-03-25 in the current ISO record, 2014-06-18 06:59:59 UTC in the text the scout quoted. Both are outside the pinned era.
  - The `native_numeric` label is borderline. The source publishes calendar fields as text, so `derived_operational_numeric` would be more precise. The lossless epoch-ns representation is acceptable either way, as in the HiSPARC and RouteViews precedents.
  - The resource sha256 fields are empty because each resource is many files. Per-file hashes are in the inventory, and verify checks them.
