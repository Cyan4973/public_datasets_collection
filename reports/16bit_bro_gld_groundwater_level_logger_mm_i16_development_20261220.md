# BRO GLD groundwater-level logger heads int16 development

## Outcome

Accepted `bro_gld_groundwater_level_logger_mm_i16`. Each sample is one Dutch BRO groundwater-level dossier, meaning one monitoring-well filter tube. A sample holds that tube's fully assessed hourly groundwater head from an automatic pressure logger, stored as little-endian int16 millimetres relative to NAP.

This is the first observed groundwater-level family in the corpus at any width. The only other groundwater family is `sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64`: simulated MODFLOW heads at 64 bits, with a different generation process and width. The accepted `bro_cpt_iso22476_cone_resistance_f32` uses the same BRO licence basis, but it comes from a different register and a different quantity (CPT cone resistance).

## Source and rights

- Dossier index: PDOK OGC API Features collection `gm_gld` (`api.pdok.nl/tno/bro-grondwatermonitoring-in-samenhang-karakteristieken`).
  - The index was walked by cursor only: 120 pages, 120,000 dossiers, snapshot 2026-12-20 15:35 UTC.
  - That gives a 63,959-dossier pool (pool.tsv sha256 `d89c0b85...306c0d`).
- Selection: the pool was probed in sha256(bro_id) order.
  - A dossier needs at least 365 days of assessed regular observations, and a 2-day TVP probe window must show a median spacing of 45 to 75 min.
  - At most 6 dossiers per delivering party.
  - Result: 320 dossiers from 108 parties, pinned as `sources.tsv` (sha256 `a0e6366d4ba3df3f202a3259f89836fe83431d8852cf7e2bff14e0cb5dd4e3f7`).
- Payload: `https://publiek.broservices.nl/gm/gld/v1/seriesAsCsv/{broId}`, BRO GLD API v1.
  - 320 of 320 files downloaded, 482,166,242 bytes, 0 withdrawn.
  - Size and SHA-256 per file are recorded in `download_manifest.tsv`.
  - Dossiers grow upstream, so the file hashes cannot be pinned before download.
- Licence: CC0 1.0.
  - The data.overheid.nl record `6e306416-a05e-4b71-87c7-c3bcff14d3a8`, "BRO - Grondwaterstandonderzoek (GLD) as-is" (TNO, modified 2026-08-19), declares `license_id` `http://creativecommons.org/publicdomain/zero/1.0/deed.nl`, "CC-0 (1.0)".
  - The PDOK index record `b5a04905` is also CC-0.
  - All access is anonymous; no credentials are used.

## Shape and conversion

- Natural record: one GLD dossier, the complete assessed record of one tube, restricted to its hourly logger regime.
- Field: only column 4 of seriesAsCsv, `Beoordeelde Waarde [m]`, the regulier_beoordeeld (fully assessed) tier. The preliminary, control and unknown tiers are never read.
- Rows whose assessed comment is `afgekeurd` are dropped.
- Each 3-decimal metre string becomes integer mm exactly, from its digits. A sub-mm digit would exclude the dossier; none occurred.
- Rows are stable-sorted by epoch-ms. Repeated timestamps keep the first row; none occurred in the kept dossiers.
- Cadence trim: a value is kept if the gap to its previous or next assessed value is 45 to 75 min. This removes 1-minute campaigns, 15-minute stretches and daily or manual readings.
- A dossier is kept only if all of these hold:
  - at least 8,000 hourly values;
  - hourly values are at least 50% of its assessed values;
  - every value is within int16;
  - no aligned 168-value week consists only of multiples of 10 mm, so 1 cm resolution segments exclude the dossier;
  - the most frequent value covers less than 80%;
  - at least 10 distinct values;
  - its bytes are not identical to another dossier's.
- Time gaps are not filled.

## Accepted output

- Dossiers pinned: 320.
- Outcomes:
  - kept: 244
  - excluded for a 1 cm lattice segment: 53
  - out of int16 range: 10 (heads of about 31 to 60 m NAP)
  - hourly not dominant: 9
  - too few hourly values: 4
- Primary samples: 244, from 88 delivering parties.
- Primary values: 9,520,942.
- Primary bytes: 19,041,884.
- Values per sample: minimum 8,754, median 33,850.5, maximum 109,301.
- Time span per sample: 1.03 to 13.6 years (median 4.35).
- Value range: -6,322 to 32,705 mm NAP.
- Aggregate decoded SHA-256 (samples concatenated in index order): `1774bbeca5ce4cf2c3d4dcda392dc5be2e8ba5cb1ab9074e91e69ba510e1c3e0`.
- Strict v2: STRONG. best_bf 4.31 (`zl.sparse_num`), gap -0.25%, mode_share 0.006. Nearest is `contact_engineering_nanoscope_afm_height_codes_i16` at fdist 0.427 (d_bf 0.38, c_top3 0.47). No redundant series, sibling clones, fill warnings or interleave warnings.

Known limitations, all documented in the README:
- Excluding out-of-int16 dossiers biases the selection towards lowland tubes. About 3% of the pinned dossiers were excluded for this.
- The selection is metadata-based, not a random sample of all hourly loggers.
- A later re-download picks up upstream growth, so the manifest counts would need re-pinning.

## Judge checks

- `gate.py staging/bro_gld_groundwater_level_logger_mm_i16`: PASS, no warnings.
- `verify.sh` run by the judge: VERIFY OK.
  - The independent re-derivation (line split plus `decimal.Decimal`) reproduced the same outcome counts.
  - Sample bytes, index rows and manifest counts all match.
  - build.sh reads only local files; the download log shows 320/320 fetched and 0 failed.
- Bytes: I decoded all 244 samples with `struct '<h'`.
  - The share of multiples of 10 is about 0.10 in every sample, and the GCD of first differences is 1 in all samples, so the native 1 mm lattice is confirmed. Only 172 of 56,546 weekly blocks (4 samples) move in 7 mm steps, from logger resolution.
  - The largest single-value share is at most 1.6%, with 240 to 2,548 distinct values per sample.
  - Typical hourly steps are 1 to 7 mm.
  - The largest jumps line up with time gaps, checked by re-deriving timestamps for 4 dossiers.
  - Single-point spikes above 300 mm occur in only 10 samples. 75 of the 100 are in one tube with metre-scale swings that look pumping-influenced, which is source behaviour.
  - Tube pairs from the same party with the same start time agree at a fixed offset at most 2.3% of the time, so there are no near-duplicates.
- Comments: kept dossiers carry only empty, `afgekeurd` (dropped), 167 `conflict-*` and one `afgekeurd;afgekeurd`. I confirmed the last one is removed by the cadence trim (its gap to the next row is 4 h) and does not appear in sample GLD000000094076.
- Rights: I fetched the data.overheid.nl package_search myself; the GLD record is CC-0 1.0. No credentials appear in any script.
- Novelty: `novelty.py` finds no URL match. The term, type, instrument and archive queries find only the simulated f64 MODFLOW heads. Nothing downstream.
