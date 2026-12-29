# Aura OMI OMTO3d Level-3 UV aerosol index uint8 development

## Outcome

Accepted `nasa_gsfc_omi_omto3d_l3_uv_aerosol_index_x10_u8`: daily global Level-3 grids of the OMI UV absorbing-aerosol index (AI) from the OMTO3d Collection-4 (v004) product. The source is the NASA GSFC Atmospheric Chemistry and Dynamics Laboratory anonymous archive.

This is the third family from this archive, after `nasa_gsfc_omi_omto3d_l3_radiative_cloud_fraction_pct_u8` and `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`, but it collects a different quantity:
- **Siblings:** dense 0..100 percent lattices.
- **This family:** a thresholded, sentinel-heavy aerosol field, with spatially coherent smoke/dust/ash plumes and a heavy tail.

It also uses a disjoint day set from the RCF sibling: listing indices 1, 4, 7, ... against 0, 3, 6, ...

## Source and rights

- **Source:** `https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/aerosol/Y<yyyy>/OMI-Aura_L3-OMTO3daer_<date>_v004-<prod>.txt`.
  - One fixed-width ASCII file per day, each exactly 202,743 bytes.
  - `scripts/plan.tsv` pins 2,568 exact file names, including production timestamps.
  - Every file is checked for its pinned size and fully parsed. Source sha256 values are recorded in `files.tsv` and the index.
- **Download:** 2,568 files plus 22 listings and 2 READMEs, 522,914,378 bytes on disk.
- **License:** CC0 1.0 under the NASA Earthdata Data Use Guidance: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0). While there are no restrictions on the use of these data ...".
  - Aura is NASA-led, and OMTO3d is a NASA GSFC product (GES DISC `OMTO3d_004`).
  - Neither the files nor the Collection-4 README carry a restriction.
  - Same basis as the accepted RCF sibling.

## Shape and conversion

- **Natural record:** one daily ASCII grid. It has 3 header lines, then 180 latitude bands (89.5S..89.5N), each of 14 lines of 25 I3 codes plus one line of 10 codes and a `lat =` label.
- **Decoding:** codes are cut as fixed 3-character fields, never whitespace-split, because sentinels touch (`999888888`).
- **Code policy:**
  - AI x 10 codes 1..254 are kept unchanged (realized 5..183).
  - `888` (retrieval present, AI < 0.5) → 0.
  - `999` (no retrieval) → 255.
  - Raw 0 or any other code is fatal.
- **Output:** one uint8 [180][360] sample per day, in stored order. Days with a 999 fraction ≥ 0.80 are dropped by the same rule in build and verify.
- **888 meaning:** inferred, not documented. The TOMS aerosol README and format page define only 999. The builder cross-checked 24 probe days against same-day RCF grids, and the judge confirmed this on 2 days (see below).
- **Limitation:** the series is a producer-thresholded AI field. Negative AI is not available in the ASCII product.

## Accepted output

- **Files:** 2,568 planned and fetched. 2 dropped: 2004-11-16 (999 fraction 0.899) and 2016-06-13 (0.954).
- **Samples:** 2,566 primary samples of 64,800 uint8 values each, giving **166,276,800 values and bytes**.
- **Years:** all 22 years 2004..2025 present (2004: 25 samples; other years 116-122).
- **Stored shares:** 255 at 41.25%, 0 (888) at 42.20%, reported AI at 16.56%. Codes 1..4 never occur; the maximum code is 183 (2017-08-14).
- **Per kept day:** 999 fraction 0.23-0.79, 888 fraction 0.13-0.59, AI fraction 0.034-0.33.
- **Strict v2:** STRONG.
  - best_bf 5.876 (`zl.field_lz`), gap +0.43%, mode share 0.51.
  - Nearest family: `ices_datras_ca_otolith_age_rings_i8` at fdist 0.506.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it and it passed: `verified samples=2566 ... max_code=183 years=22`. verify_aer.py is an independent digit-by-digit decoder that re-derives every byte.
- **Local-only build:** build.sh and verify.sh read only `.data/downloads`.
- **Download log:** 2,568/2,568 files fetched, 0 invalid, and the live listing matched the plan index-exact.
- **Bytes:** I inspected 8 samples across the years with stdlib Python.
  - Winter-pole fill flips with season (Jun 2006: S-pole 1.00, N-pole 0.00; Jan 2013: S 0.01, N 1.00).
  - Tropical fill of 0.2-0.4 after 2008 matches the row anomaly.
  - 69-82% of AI cells have an AI east neighbour, so plumes are coherent.
  - The value tail is geometric-like.
  - Per-day maxima match known fire events (2017-08 BC pyroCb, 2020-01 Australia, 2020-09 US West, 2023 Canada).
  - No duplicate sample or source sha256. Consecutive samples agree on only 42-59% of cells.
  - 0 date overlap with the RCF sibling.
- **888 cross-check:** I fetched same-day RCF grids for 2019-08-16 and 2013-01-24 into /tmp.
  - 0 cells coded 888 or AI fall on RCF fill, and every RCF fill cell is AI 999.
  - The extra AI 999 cells sit at high solar zenith in the winter hemisphere.
  - This confirms 888 = valid retrieval below the 0.5 threshold.
- **Rights:** I fetched the Earthdata Data Use Guidance and confirmed the CC0 quote. No credentials in any script; no personal data.
- **Novelty:** `novelty.py` crashed on an IPv6-URL parse error from another recipe's URL; this is a tool bug, and I worked around it with a patched copy in /tmp.
  - The terms search found no aerosol-index match in recipes, registry or downstream.
  - The type/instrument/archive lookups returned 0 matches.
  - The URL check matched only the shared archive prefix of the siblings, whose product files are different.
- **Non-blocking note:** per-file sha256 values are not pinned in `plan.tsv`, though the RCF sibling pins them. Pinning them from `files.tsv` would harden reproducibility.
