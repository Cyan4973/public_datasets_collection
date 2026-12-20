# Fermi GBM trigger rsp2 NaI-n0 CSPEC response-matrix float32 development

## Outcome

Accepted `heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32`: native IEEE float32 detector-response elements (effective area, cm²) from 300 Fermi GBM trigger time-sequenced response files `glg_cspec_n0_bnYYMMDDFFF_vNN.rsp2`. All are for NaI detector n0 and the CSPEC data type.

This family differs from the accepted GBM recipes:
- `fermi_gbm_daily_cspec_nai_channel_counts_u16` holds measured CSPEC photon count spectra from the `daily/` tree.
- `fermi_gbm_tte_nai_photon_arrival_times_f64` holds measured TTE event times from the `bursts/` tree.

This recipe holds the instrument response from the `triggers/` tree. The GBM Response Generator computes it from the GBM detector-response database for each source direction and pointing step. No local or downstream family holds response or redistribution matrices.

Novelty is labelled `new_quantity` (same archive, new quantity). Strict v2 verdict: OK.

## Source and rights

- Source: NASA HEASARC Fermi GBM trigger archive, via the anonymous nasa-heasarc S3 mirror `https://nasa-heasarc.s3.amazonaws.com/fermi/data/gbm/triggers/`. It mirrors `heasarc.gsfc.nasa.gov/FTP/fermi/data/gbm/triggers/`.
- Selection: 300 evenly spaced members of the 5,322 triggers (out of 13,173 listed, bn080714086..bn261130840) whose `current/` holds an n0 CSPEC rsp2, taking the highest vNN in each.
  - Each object is pinned in `sources.tsv` by key, exact size, single-part S3 ETag (MD5) and DRM_NUM.
  - Inventory SHA-256: `6ccf675e7483e0041837b2836eacf9e27149bccbbac6ea810a6b4b692218890b`.
  - No skips or shifts were needed.
- Downloaded: 340,007,040 bytes (175,680-3,185,280 per file).
- License: CC0-1.0. The NASA Science Data license page (saved copy sha256 `a17febeb...`) says data from NASA-led missions "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero", unless marked otherwise. No header in the 300 files carries a restrictive notice.

## Shape and conversion

- One sample is one rsp2 file, the archive's natural unit: one trigger, one detector, one data type.
- For each `SPECRESP MATRIX` HDU (RSP_NUM 1..DRM_NUM), and for each of its 140 energy rows, the decoder reads the `MATRIX` PE(128) heap descriptor (count, offset).
  - THEAP is honoured.
  - The count must equal `sum(N_CHAN[:N_GRP])`. N_GRP is 1 in every file.
  - The big-endian float32 elements are byte-swapped to little-endian, bit-exact.
- The OGIP grouped-sparse layout is kept as stored:
  - full 128-channel runs, whose zero upper triangle lies above the incident energy;
  - single 0.0 elements for below-threshold and edge rows.
- Nothing is densified, rebinned or normalised.
- ENERG_LO/HI, F_CHAN/N_CHAN and EBOUNDS are not emitted.
- The card's "FLT_MIN fill" came from slicing the heap wholesale, which reads each row's int16 F_CHAN/N_CHAN pair as a float. It is absent from the output.
- Homogeneity:
  - Held fixed: detector NAI_00, CSPEC, 140x128, cm², one 5 keV-50 MeV energy grid, response database GBMDRMdb002.
  - Generator versions: GBMRSP V2.0 for 290 files, V1.9/V1.81 for 10.
  - MAT_TYPE: 'Summed' (direct plus atmospheric scattering) for 288 files, 'Direct' for 12 GRB files. No file mixes the two.
  - OBJECT: GRB 181, SFLARE 80, SGR 25, TRANSNT 14.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 300 |
| Matrices | 4,085 (2-38 per file) |
| Primary values | 70,677,497 |
| Primary bytes | 282,709,988 |
| Minimum sample | 33,793 values |
| Median sample | 219,752 values |
| Maximum sample | 670,128 values |
| Exact zeros | 30.9 % of all values (25.6-32.6 % per sample) |
| Distinct 32-bit words | 32,296,670 |
| Value range | 0 to 33.98 cm² (no negatives, NaN, Inf or denormals) |
| Years | 2008-2016: 41 files; 2017-2026: 259 (at least 2 per year) |
| Aggregate SHA-256 of samples, in sample_path order | `784cadd5097fec9921c922ccee7b8c59295b9c5b7038cd9dfd6dfd1c5a96475a` |

Strict v2:
- best_bf 2.08, top op `zl.sparse_num`, gap -4.51 %.
- Nearest family: local `glw4_2015_da_heads_per_cell_f32` at fdist 0.396 (d_bf 0.455, c_top3 0.478).
- No redundant, sibling, fill or interleave warnings.

## Judge checks

1. **Gate:** `gate.py` PASS with no warnings.
2. **verify.sh:** my own run passed (39 s). It is a separate parser that checks byte equality with the source elements, every index statistic, the inventory and the manifest totals.
3. **Independent decode:** I wrote a third FITS decoder. It matched the sample bytes exactly on 12 files covering every CREATOR/generator variant, and those files share one identical 140-bin energy grid.
4. **Physics:**
   - The zero upper triangle and the single-element threshold rows are as expected.
   - Row sums are tens of cm² for a 126 cm² NaI detector viewed off-axis (DET_ANG 38-141°).
   - Low mantissa bytes are uniform and exponents run from 2^-38 to 2^2.
5. **Redundancy:**
   - All 4,085 matrix hashes are unique, both within files and across files.
   - Consecutive pointing-step matrices share about 31 % of words, essentially the zeros. Their non-zero elements differ by a median 1.2 % relative (range 0.3-12 %).
6. **Rights:** I read the saved license page text myself and grepped all 300 headers for license or restriction cards. I found no credentials in the scripts.
7. **Novelty:**
   - `novelty.py --terms` matched only this staging recipe; type/instrument/archive matches were 0/0/0.
   - `novelty.py --url` crashed on a malformed URL in another manifest (a tool issue), so I grepped by hand. No recipe uses `fermi/data/gbm/triggers`.
8. **Scope claims checked against the index:**
   - Creator counts: 285 / 6 / 4 / 4 / 1.
   - OBJECT mix, year spread, and values-per-sample range all match.
   - Minor wording: the README says "285 of 300 files are V2.0". 285 counts only the GBM_RSP_Gen.pl-1.12 runs; 290 files are GBMRSP V2.0 in total, as the manifest says.
9. **Builder's caveats:**
   - Simulation-derived calibration product: covered by precedent for official computed archive products, such as The Well GRMHD dumps, ECMWF IFS forecasts and NAIF SPICE kernels.
   - Near-repeat matrices: measured, not exact.
   - Recent-year dominance: the natural population.
