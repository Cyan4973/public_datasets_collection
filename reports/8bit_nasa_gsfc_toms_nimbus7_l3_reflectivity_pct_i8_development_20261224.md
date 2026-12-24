# Nimbus-7 TOMS Level-3 daily 360 nm reflectivity int8 development

## Outcome

Accepted `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`: daily global grids of Lambert-equivalent scene reflectivity (LER) at 360 nm. They come from the Nimbus-7 Total Ozone Mapping Spectrometer, the backscatter-UV instrument NASA flew from November 1978 to May 1993, in Version 8 Level-3 processing (header `NIMBUS-7/TOMS NRT REFLECT GEN:04.119 V8`).

This is the first TOMS or backscatter-UV family in the local corpus, and the downstream corpus has none either. The nearest 8-bit global satellite grids are both cloud products from different instruments: PATMOS-x AVHRR cloud probability and ISCCP-H cloud-top pressure codes. Strict v2 measured this family as OK (novel). The nearest family is `nsidc_g10022_poes_film_vis_brightness_counts_u8`, at fdist 0.3212, d_bf 4.76% and c_top3 17.7%, so it is not a clone.

## Source and rights

- Source: NASA GSFC Atmospheric Chemistry and Dynamics Laboratory anonymous archive, `https://acd-ext.gsfc.nasa.gov/anonftp/toms/nimbus7/data/reflectivity/Y<yyyy>/L3_reflc_n7t_<yyyymmdd>.txt`. Each file is exactly 162,783 bytes and was last modified 2004-04-29.
- Population: 5,265 daily files (1978-11-01 .. 1993-05-06), with real instrument gaps.
- Selection: every 5th entry of the sorted listing (index 0, 5, ..., 5260), 1,053 files and 171,410,499 bytes. All 1,053 sha256 values are pinned in `scripts/plan.tsv`. `download.sh` re-checks the live listing against the plan.
- Licence: CC0 1.0 under the NASA Earthdata Data Use Guidance: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data, data users are very strongly urged to cite the data used in their work products." Nimbus-7 TOMS is a NASA GSFC mission. Neither archive README carries a restriction; both only ask for credit to the NASA/GSFC TOMS Ozone Processing Team.

## Shape and conversion

Each natural record is one daily global grid file: 3 header lines, then 180 latitude bands (89.5 S to 89.5 N). Each band holds 288 longitude codes, written by Fortran `(1X,25I3)` x 11 + `(1X,13I3,A17)`. Codes are cut as fixed 3-character I3 fields and never split on whitespace, because fill codes run together as `999999`. The decoder asserts:

- the header product, version, date and day-of-year;
- the grid headers;
- 2,163 lines;
- 180 matching `lat =` labels;
- 51,840 codes per file.

Each kept day becomes one int8 [180][288] sample, row-major in stored order. Nothing is rescaled.

Missing-value policy:

- Fill 999 is kept in place as -128, which no I3 field can hold.
- Any other code outside -99..998 is fatal.
- Days holding any code above 127 are dropped whole, never clipped. There were 12 such days, each with 1-12 isolated pixels and maxima of 129..209.
- Days with fill of 80% or more are dropped: 19800320 and 19910428.

## Accepted output

- Planned files: 1,053. Kept: 1,039. Dropped: 12 for codes above 127, 2 for heavy fill.
- Primary series: `ler_360nm_pct_i8` (int8, native_numeric, role primary)
- Samples: 1,039, each 51,840 values (min = median = max)
- Primary values and bytes: 53,861,760
- Years covered: all 16, 1978..1993
- Valid code range: -98..126. Negative pixels 0.04%; 332 pixels above 100.
- Overall fill: 12.94%. Per-day fill fraction: p10 0.068, p50 0.132, p90 0.170, p99 0.262.
- Aggregate SHA-256 of the samples concatenated in index order: `b33d5ad715c38caedac697a43c5749b0b3df308ef2f44d6b526b778b648228e2`

## Judge checks

- `gate.py staging/nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`: PASS, with no warnings.
- `verify.sh` rerun by the judge: verified 1,039 samples, bytes, the drop lists, range -98..126, fill 0.1294 and 16 years. `verify_toms.py` is an independent digit-by-digit I3 decoder that compares every sample byte for byte against a re-decode of the pinned source.
- `build.sh` reads only local `.data/downloads`. There is no network code in the build or Python scripts and no credentials anywhere.
- Bytes, checked with stdlib Python:
  - Band 90 of 19830214 matches the raw ASCII exactly, including the 13-code last line.
  - Seven samples across 1978-1993 look physically sensible: 7-13% clear-scene modes, 93-97% polar ice, 98-111 distinct codes, zlib 1.75-1.95x.
  - All 1,039 sample hashes are unique, and samples 5 days apart share only a median 17.6% of cells.
  - Each of the 20 deep-negative days has only 1-40 isolated or footprint-replicated pixels.
- Rights:
  - Fetched the Earthdata guidance page with curl and confirmed the CC0 sentence verbatim.
  - Read both `nimbus7/1README.txt` and `data/1README.txt`; each has only a credit request.
- Novelty:
  - `novelty.py --terms` finds no TOMS, Nimbus-7 or `acd-ext` match in recipes, registry, ledger or downstream; the hits are substrings such as "atoms".
  - `--type`, `--instrument` and `--archive` each return 0.
  - `--url` crashes on a malformed URL in another recipe, a tool bug; a manual grep confirms no other recipe uses the host.
  - The driver's Strict v2 run reports no redundant series, sibling clones, fill warnings or interleave warnings.
- Homogeneity: one instrument, one algorithm version enforced per file by the header regex, one grid, one unit. Sibling instruments and other products are excluded.
