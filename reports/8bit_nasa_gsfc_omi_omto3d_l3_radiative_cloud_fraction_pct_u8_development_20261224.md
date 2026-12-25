# Aura OMI OMTO3d Level-3 daily radiative cloud fraction uint8 development

## Outcome

Accepted `nasa_gsfc_omi_omto3d_l3_radiative_cloud_fraction_pct_u8`: daily global grids of radiative cloud fraction (RCF) from the Ozone Monitoring Instrument (OMI) on NASA's Aura satellite.
- Product: OMTO3d Collection 4, v004, ascending overpass at about 13:40 local time (header `OMI TO3 STD RCF ... Asc`).
- Algorithm: RCF is produced by the TOMS-V8-type OMTO3 total-ozone retrieval. It is the fraction of the 331 nm backscattered radiance that comes from the cloudy part of the scene, clipped to 0..100 %.

This is the first OMI, OMTO3 or Aura family in the local corpus, and the downstream corpus has none either. The closest family by provenance is `nasa_gsfc_toms_nimbus7_l3_reflectivity_pct_i8`, from the same GSFC archive and ASCII convention. It differs in instrument (Nimbus-7 TOMS, 1978-1993), quantity (unclipped 360 nm LER) and grid (1x1.25 deg). Strict v2 does not place it among the 5 nearest families.

Strict v2 verdict: OK. The nearest family is `nasa_pds_mgs_mola_aedr_shot_energy_u8`, at fdist 0.338, d_bf 14.8% and c_top3 15.1%.

## Source and rights

- **Source:** NASA GSFC Atmospheric Chemistry and Dynamics Laboratory anonymous archive, `https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/radiative_cloud_fraction/Y<yyyy>/OMI-Aura_L3-OMTO3drcf_<yyyy>m<mmdd>_v004-<prod>.txt`. Every file is exactly 202,743 bytes.
- **Population:** 7,704 daily files from 2004-10-01 to 2025-12-31, with real outage gaps. Y2026 (near-real-time), `Collection3_OLD/` and the OMTO3e 0.25-deg files are never requested.
- **Selection:** every 3rd entry of the date-sorted listing (index 0, 3, ..., 7701). That is 2,568 files and 520,644,024 bytes.
  - All 2,568 sha256 values are pinned in `scripts/plan.tsv`.
  - `download.sh` requires every planned name, including its production timestamp, to be in the live listing. A future reprocessing therefore stops the run cleanly instead of substituting files.
- **Licence:** CC0 1.0 under the NASA Earthdata Data Use Guidance: "Unless the content is marked with a use restriction or license, data provided from a NASA-led mission are licensed as Creative Commons Zero (CC0)."
  - Aura is a NASA-led EOS mission.
  - The NASA CMR collection record for OMTO3d v004 (DOI 10.5067/Aura/OMI/DATA3401) has no access constraint. Its use constraint points to that guidance.
  - The archive's Collection-4 README carries no restriction.
  - The README discloses that the OMI hardware was contributed by NSO/KNMI (Netherlands) and FMI (Finland).
  - Credit: NASA/GSFC TOMS/OMI Ozone Processing Team.

## Shape and conversion

Each natural record is one daily global grid file:
- 3 header lines;
- then 180 latitude bands, from 89.5 S to 89.5 N;
- each band is 14 lines of `(1X,25I3)` and one line of `(1X,10I3)` followed by a `lat =` label, giving 360 codes per band and 64,800 per file.

Codes are cut as fixed 3-character fields and never split on whitespace, because fill codes run together as `999999`. The decoder asserts:
- the product, node, date and day-of-year in the header, and `GEN:yy:ddd` against the production timestamp in the file name;
- the verbatim longitude and latitude grid headers;
- 2,703 lines with exact line lengths;
- 180 matching `lat =` labels;
- 64,800 codes per file, each either 999 or in 0..100.

Each kept day becomes one uint8 [180][360] sample, row-major in stored order. Nothing is rescaled.

Missing-value policy:
- Fill 999 is kept in place as 255, which no valid code can reach.
- Any other out-of-range code is fatal.
- Days with 80% fill or more are dropped. Only one day was: 2004-11-15, at 81.5%.

## Accepted output

- Planned files: 2,568. Kept: 2,567. Dropped: 1 (fill of 80% or more).
- Primary series: `rcf_pct_u8` (uint8, native_numeric, role primary)
- Samples: 2,567, each 64,800 values (min = median = max)
- Primary values and bytes: 166,341,600
- Years: all 22, 2004..2025. 2004 has 25 days; the other years have 117-122.
- Valid code range: 0..100, with all 101 codes present in every sample.
- Overall: fill 27.09%, zero 23.34%, value 100 0.91%.
- Per-day fill fraction over the planned days: p10 0.134, p50 0.277, p90 0.347, p99 0.661, max 0.815. Per-year median fill is 0.13-0.14 for 2004-2008 and 0.27-0.33 from 2009 on (OMI row anomaly).
- Aggregate SHA-256 of the samples concatenated in index order: `0bd331ea0c8197bb9bd8271f209bdba40a2712f0fc0a3b9d58f9b45888de297f`
- Strict v2: best_bf 2.18 (`zl.delta_int`), gap -0.96%, nearest fdist 0.338. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py staging/nasa_gsfc_omi_omto3d_l3_radiative_cloud_fraction_pct_u8` passed with no warnings.
- **verify.sh**, re-run by the judge: verified 2,567 samples and 166,341,600 bytes, with drop list 20041115, fill 0.2709, zero 0.2334, value 100 0.0091 and 22 years. `verify_omi.py` is an independent digit-by-digit I3 decoder. It compares every sample byte for byte against a re-decode of the pinned sources and checks the index and manifest totals.
- **Local and safe:** `build.sh` reads only local `.data/downloads`. There is no network code in the build, verify or Python scripts and no credentials anywhere. `discover.sh` is authoring-only.
- **Bytes**, checked with stdlib Python:
  - My own fixed-field decode of 5 random days (2010-11-09, 2011-07-30, 2017-09-18, 2018-06-30, 2025-01-30) matches the stored samples exactly. Band labels run from -89.5 to 89.5.
  - Over all 2,567 samples: 101 distinct valid codes per day, nothing in 101..254, and 24-43% zeros among valid cells per day.
  - Ten spot days have valid means of 26-30%, entropy (H0) of 4.4-5.4 bits and mean horizontal |dx| of 5.7-6.9.
  - ASCII maps look physically right: southern polar night in May, row-anomaly diagonal stripes in 2015 but not in 2005, and orbit gaps.
  - All sample hashes are unique. Samples 3 days apart share only a median 1.6% (max 3.1%) of the same nonzero value per cell.
- **Rights:**
  - Fetched the Earthdata guidance with curl and confirmed the CC0 sentence verbatim.
  - Queried NASA CMR for `OMTO3d` v004: no access constraint, and the use constraint points to that guidance.
  - Read the archive's Collection-4 README: no restriction.
- **Novelty:**
  - `novelty.py --terms`: no OMI, OMTO3 or Aura match. The hits are substrings such as "genomic".
  - `--type`, `--instrument` and `--archive`: 0 matches each.
  - `--url`: crashes on a malformed URL in another recipe, a tool bug. A manual grep finds only the TOMS Nimbus-7 recipe on the same host.
  - Downstream: no OMI or TOMS family by name, and a content grep for `acd-ext.gsfc`, `OMTO3` and `omi-aura` finds nothing.
- **Homogeneity:** one product, collection, node, grid, unit and fill code, enforced per file by the header regex. Sibling ozone, aerosol and overpass products, Collection 3 and OMTO3e are excluded. Row-anomaly fill is instrument coverage, not a change of regime.
- **Minor note:** the README and manifest give 522,562,275 bytes on disk. The driver's download run logged 522,853,535. The ~0.3 MB difference comes from listings and `files.tsv` that vary between runs and has no effect on the payload.
