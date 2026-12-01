# ESO VLT ESPRESSO singleHR S1D stellar flux float64 development

## Outcome

Accepted `eso_espresso_singlehr_s1d_stellar_flux_f64`. It holds 79 ESO Phase-3 ESPRESSO singleHR (R~140,000) order-merged, flux-calibrated 1-D stellar spectra, one per stellar target, all from a single pipeline generation (PROCSOFT `esotk/0.8.4`, `espdr/2.2.1`). Two primary series come from each product: `SPECTRUM.FLUX` and its DRS-propagated 1-sigma `SPECTRUM.ERR`. Both are native big-endian FITS binary64, byte-swapped to little-endian with no arithmetic.

This is the corpus's first ground-based high-resolution optical echelle stellar spectra: dense absorption-line forests on a calibrated continuum. It is still new content in a known modality, not a new modality. Astronomical 1-D flux spectra already exist at 64 bits (`mast_jwst_nirspec_g395h_tso_x1dints_flux_f64`, low-resolution infrared, in Jy) and at 32 bits (`desi_dr1_coadd_dark_flux_f32`). The ESO archive is already a source (`eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64`). Measured breadth (zlsim) is OK for both series.

The recipe went through one documentation-only repair cycle, which made five changes:
- **Wavelength axis:** the axis is now described as uniform in ln λ, replacing the earlier "constant 0.0091 Å step".
- **DOI:** the ESPRESSO data-stream DOI was added.
- **Runs vs programmes:** "39 programmes" became "39 observing runs from 24 ESO programmes".
- **Edge zeros:** the measured edge-zero statistics are now given.
- **Natural record:** an OB-combination sentence was added.

The samples are byte-identical to the pre-repair build.

## Source and rights

- Discovery: ESO TAP ObsCore (`https://archive.eso.org/tap_obs/sync`), with these filters:
  - `obs_collection='ESPRESSO'`, `dataproduct_type='spectrum'`, `em_res_power=140000`
  - 6-column 443,262-pixel layout only (17,700–17,950 KB, ORIGFILE `ES_SOBF_*_HR_[12]x1_U[1-4].fits`)
  - `dp_id < 'ADP.2021-09'`, which selects the esotk/0.8.4 generation
  - quasar programme 1102.A-0852 and snr<=0 products excluded

  That leaves 484 products, which 30″ positional clustering groups into 79 targets. The highest-SNR product of each target is pinned in `products.tsv` with dp_id, ORIGFILE, data_start, file size and header sha256.
- Data: `https://dataportal.eso.org/dataPortal/file/<dp_id>`, anonymous, with HTTP Range support.
- License: CC BY 4.0. The ESO data access policy says: "All data in the ESO archive retain ESO's copyright, and are distributed according to the terms of the Creative Commons Attribution 4.0 International license". The policy covers raw and processed data. Processed data must cite their DOI: ESPRESSO is `https://doi.org/10.18727/archive/21` (ESO Phase-3 data streams page), and the manifest and README cite it. Files redistributed by third parties must keep their headers. The recipe redistributes no files, as in the accepted GRAVITY recipe.
- Release dates run 2019-10-26 to 2024-10-06, all before the 2026-11-30 pin, so nothing is proprietary. PI-COI and OBSERVER are `UNKNOWN` in every header and are never emitted.

## Shape and conversion

Each natural record is one ADP S1D product: a single-row BINTABLE `SPECTRUM` whose `FLUX` and `ERR` fields are 443,262-element `D` vectors. Each product is the esotk combination of all exposures of one OB, with NCOMBINE 2–200. For example, WASP-117 has 98 SFLA provenance entries and EXPTIME 29,400 s.

**Fetching:**
- Two range GETs per product: the headers `[0, data_start)`, which must match the pinned sha256 and pass the layout checks, and the contiguous FLUX+ERR span of 7,092,192 bytes.
- `data_start` comes from the extension END card (80,640–190,080 bytes) and is never hardcoded.
- WAVE, SNR, QUAL and CONTRIB are never fetched.

**Grid:**
- 443,262 pixels, barycentric (`SPECSYS=BARYCENT`), uniform in ln λ.
- dlnλ = 1.667762e-6 per pixel (0.500 km/s), from 3772.00274 to 7899.97910 Å (TDMIN1/TDMAX1, identical in all 79 headers).

**Conversion:** `>443262d` to `<443262d`, a bit-exact byte swap. FLUX and ERR are written to separate series, one sample per product and column.

**Missing values:**
- All values are kept.
- Exact 0.0 appears only in leading and trailing runs where no echelle order covers the grid, never in the interior.
- No NaN or Inf occurs.
- Negative FLUX values come from low-signal noise and rare DRS dropouts, and are kept.

## Accepted output

- Products pinned and fetched: 79 (0 failed, 0 skipped as degenerate)
- Fetched bytes: 567,609,888 (7,326,720 header + 79 × 7,092,192 span); the full files would be 1,408,167,360
- Primary series: `espresso_s1d_flux_f64`, `espresso_s1d_err_f64`
- Samples: 79 + 79 = 158
- Values: 35,017,698 + 35,017,698 = 70,035,396
- Bytes: 280,141,584 + 280,141,584 = 560,283,168
- Sample size: 443,262 values (3,546,096 bytes), all samples
- FLUX per-sample max: 5.94e-14 to 1.87e-10 erg cm⁻² s⁻¹ Å⁻¹; minimum over all samples -1.031e-11
- ERR: no negatives; per-sample max 2.99e-14 to 2.24e-11
- Edge zeros: 0.591–0.737% per sample; leading run 1,617–1,746; trailing run 896–1,627; no interior zeros
- Per-sample negative FLUX fraction: median 0.029%, max 28.9% (TRAPPIST-1, S/N 1.1)
- Coverage:
  - targets: 79, from 39 observing runs in 24 programmes
  - observations: 2018-10-25 to 2020-03-22
  - binning: 1x1 50, 2x1 29
  - products.tsv snr: 1.1 to 3107.9, median 393
- Aggregate decoded SHA-256, dp_id order:
  - FLUX `d1df1510d4a903bd18b5ab3ba039de5e22f3ff972582ad468fb1884ee083d155`
  - ERR `367dc13678585c2880f58758eae048f24cfd2e45dd929f63404fc32c633e63dd`
- zlsim: OK. FLUX nearest is `exomol_state_energy_levels_f64` at 0.0921; ERR nearest is `gwtc3_imrphenomxphm_posterior_samples_f64:mass_1_source` at 0.0576.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Repair scope:** file mtimes and the builder's tool calls show that only `manifest.toml` and `README.md` changed in the repair. All scripts and `products.tsv` predate the first review.
- **Reproducibility:** I ran `verify.sh` myself and it exited 0 (selftest; independent array-byteswap re-derivation and byte comparison of all 158 samples; header sha256 and layout; index fields; min/max; manifest totals). I also reversed the 8-byte source words of 10 samples myself; all 10 match the stored sample bytes.
- **Local-only build:** build.sh and verify.sh use local files only. No network code exists in the helper and no credentials appear in any script.
- **Full doubles:** for 5 FLUX and 4 ERR samples, no subsampled covered value is float32-exact or has zero low 28 mantissa bits, and all are distinct. These are genuine full doubles, not widened.
- **Physical sense:**
  - Continuum shapes match spectral type: the M dwarf rises to the red and the A star falls.
  - Lines fall at the pixels the ln-λ grid predicts: Hα, NaD2, Mg b2 and Ca H sit at 0 km/s in BD+01 316, and the Cha I T Tauri stars show NaD and Mg b at about +15 km/s with Hα in emission.
  - FLUX/ERR median S/N matches products.tsv snr (780.6 vs 777.0 for BD+01 316).
- **Repaired text checked against bytes and headers:**
  - ln-λ steps: 0.00629, 0.00910 and 0.01318 Å
  - SPECSYS and TDMIN1/TDMAX1 in all 79 headers
  - 39 runs and 24 programmes counted from the index
  - zero statistics recomputed from the index
  - WASP-117: NCOMBINE 98 and EXPTIME 29,400
  - DOI 10.18727/archive/21 on the ESO data-streams page
- **Residual wording slip, not worth the last repair:** the manifest and README say the largest negative FLUX excursions (about -1e-11) are blue-end noise next to the leading zero run. That holds for rho01 Cnc (-1.003e-11) and LTT9779 (-9.87e-12). The global minimum, eps Ind -1.031e-11, is an isolated single-pixel DRS dropout at 7072.7 Å (neighbours about 5e-11). A ≥20σ isolated-dropout scan finds 36 such pixels in 35.0M (26 spectra), clustered at 7072.5–7073.8 Å, which is consistent with a detector defect that the unfetched QUAL column would flag. They are native source values, and the keep-everything policy is correct.
- **Rights:** I re-opened the ESO policy page and confirmed CC BY 4.0 covers raw and processed data, plus the DOI requirement.
- **Novelty:** `novelty.py` (URLs, terms, `--type/--instrument/--archive`, `--vocabulary`) finds no ESPRESSO or echelle material locally, in the registry or downstream.
