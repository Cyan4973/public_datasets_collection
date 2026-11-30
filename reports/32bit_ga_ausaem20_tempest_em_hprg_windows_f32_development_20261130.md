# AusAEM WA 2020-21 TEMPEST AEM HPRG window float32 development

## Outcome

Accepted `ga_ausaem20_tempest_em_hprg_windows_f32`. The recipe collects the contractor-final, HPRG-corrected X- and Z-component secondary-field decay windows of the Geoscience Australia / GSWA AusAEM WA 2020-21 TEMPEST survey, Eastern Goldfields and East Yilgarn blocks.

This is the first airborne time-domain electromagnetic material in the corpus. No AEM or TEM-decay family exists at any width, locally or downstream. The nearest local geophysics families are airborne gravimetry and ground or orbital magnetometers.

## Source and rights

- Source: GA eCat 144621, UUID `e0c85080-a1ab-4841-8bec-c0b060ca5809`. The archive is `https://d28rz98at9flks.cloudfront.net/144621/144621_00_0.zip` (4,537,897,542 B, Last-Modified 2021-02-03).
- Download pins:
  - The zip64 central directory is pinned by SHA-256 `7c68ad91…6e69c9c` (260,714 B tail).
  - Each of the six members is pinned by CRC-32, sizes and local-header offset (`members.tsv`).
- Members fetched by HTTP range:
  - `Eastern_Goldfields_AusAEM2020-WA_Final_EM.dat`: CRC `fb4fc68a`, 160,295,178 B compressed, 596,534,988 B inflated.
  - `East_Yilgarn_AusAEM2020-WA_Final_EM.dat`: CRC `d8c31be1`, 370,093,605 B compressed, 1,333,283,700 B inflated.
  - The `.dfn` and `.des` of each block.
  - Total download: 530,740,113 B.
- Licence: CC BY 4.0. The ISO 19115-3 record carries `mco:MD_LegalConstraints uuid="urn:ga-licences:232"` titled "Creative Commons Attribution 4.0 International Licence" (use and access constraints = license, classification unclassified). The distribution section of the same record links exactly this zip. The CGG disclaimer in the `.des` limits contractor liability only.

## Shape and conversion

- **Natural record:** one survey flight line (the `.dat` `Line` field) of one block.
- **Sample layout:** the fiducial × 15-window matrix (0.2 s fiducials, window centres 0.013-16.055 ms), fiducial-major and window-minor, as in the source rows.
- **Decoding:**
  - Each 1,216-character ASEG-GDF2 record is sliced at `.dfn`-derived columns: EMX_HPRG at characters 496-675 (tokens 51-65) and EMZ_HPRG at characters 946-1125 (tokens 90-104).
  - The slices are checked against the whitespace tokens of every row. A row without exactly 114 tokens or without CRLF is fatal.
  - Each F12.6 value is rounded once to IEEE-754 binary32 and written little-endian.
- **Selection:**
  - Traverse lines only, using the `.des` ranges: EG 2017001-2043001, EY 1001001-1043002.
  - Repeat lines (91xxxxxx) and pre/post high-altitude zero-calibration lines (902/905xxxxx) are excluded as a different regime: 80,477 of 1,584,416 rows.
  - A row is dropped from both series if any of its 30 HPRG values equals the NULL `-999.999999`. No row did.
- **Not emitted:** the NonHPRG duplicates and the sferics, low-frequency, powerline, VLF, primary-field and geometry-factor channels.
- **Precision:** no realized value has |v| ≥ 16 fT, so the 2^-20 float32 ulp preserves all six published decimals exactly.

## Accepted output

- Primary series: `emz_hprg_f32` and `emx_hprg_f32`, row-aligned.
- Samples: 91 per series (27 Eastern Goldfields + 64 East Yilgarn), 182 in total.
- Fiducial rows: 1,503,939 per series.
- Values: 22,559,085 per series, 45,118,170 in total.
- Bytes: 90,236,340 per series, 180,472,680 in total.
- Sample size: minimum 68,355, median 240,810, maximum 434,790 values.
- Value ranges:
  - Z: -3.032 to 12.681 fT, 1.98 % negative, 296 exact zeros.
  - X: -0.696 to 14.816 fT, 3.33 % negative, 386 exact zeros.
- Coverage: 57 flights, 2020-08-14 to 2020-10-30.
- Aggregate SHA-256 over samples in index order: `50c0018a604516642f86f66696b346ca28b3d29a3de238810f8eb5c086fa40e0`.
- `samples.jsonl` SHA-256: `e0e664cea34053e499c4e519ef517437733b5bb8f930dd2ba9a463968635a0ea`.

## Judge checks

- **Gate:** `gate.py` reports PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it reported OK (39.5 s). The independent tokenizer + `struct.pack` re-derivation reproduces all 182 samples byte for byte. The index and manifest counts are exact.
- **Bytes against source:** my own stream-inflate of the EY `.dat` matches the first- and last-row Z bytes and the first-row X bytes for 9 lines, including every split part.
- **Split lines:** 1008002/3/4, 1026001/2 and 1039001/2/3 cover adjacent, mostly disjoint Easting segments flown on different flights. They are line segments, not re-flights.
- **Distributions:**
  - Per-window means decay smoothly over the 15 windows, for example from 10.24 to 0.107 fT for L1001001 Z.
  - The float32 exponent histogram spans 2^-13 to 2^3.
  - Each sample has 150k to 354k distinct values, and the most frequent value appears at most 31 times.
  - All 182 sample hashes are unique, there are no fill warnings, and zlsim mode_share is 0.0001.
- **Rights:** I read the eCat XML myself and confirmed the CC BY 4.0 licence (urn:ga-licences:232) and the exact zip link. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --url` (both URLs) and `--terms` (tempest, ausaem, airborne electromagnetic, AEM, EMZ_HPRG, the host) find only this draft, plus unrelated "aem" and "time-domain" hits (AEMO prices, NMR FID, MEG).
  - `--type/--instrument/--archive` returns 0/0/0.
  - Downstream has no matches.
- **Breadth:** zlsim OK. The nearest family for both series is msd_feat_011, at 0.100 for X and 0.116 for Z.
- **Noted and accepted:**
  - X and Z come from the same receiver at the same fiducials. They are physically distinct coil components, each independently novel.
  - The provenance is a single survey, which gives homogeneity rather than a defect.
  - The values are decimal-rounded six-place F12.6 published values. This has precedent in KGS LAS and GRAV-D.
