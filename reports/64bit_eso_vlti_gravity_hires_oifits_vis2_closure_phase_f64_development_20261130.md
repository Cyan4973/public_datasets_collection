# ESO VLTI GRAVITY HIGH-resolution VIS2DATA / T3PHI float64 development

## Outcome

Accepted `eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64`. The recipe draws on every public ESO Phase-3 GRAVITY calibrated, single-field, HIGH-resolution, combined-polarization visibility product of the 2019–2026 instrument epoch. That epoch has `em_res_power` 4133.7 and 1,628 science-spectrometer channels.

This is the corpus's first optical/near-infrared long-baseline interferometry family and its first ESO Science Archive source. It is not a new modality: the accepted `eht_public_uvfits_visibilities_f32` already holds radio interferometric visibilities, as complex real/imag/weight float32 values from 5 observations. This recipe adds a different source, wavelength regime and pair of quantities:
- calibrated squared visibility |V|² spectra
- closure-phase spectra in degrees

## Source and rights

- Discovery: ESO TAP ObsCore (`https://archive.eso.org/tap_obs/sync`). The query is recorded in `discover.sh`, and its result is pinned as `products.tsv` (1,591 rows).
- Selection:
  - `instrument_name='GRAVITY'`, `dataproduct_type='visibility'`, `dataproduct_subtype='calibrated'`
  - `4133 < em_res_power < 4134`
  - ORIGFILE `GR_SVCS_*_[AU]1234_SINGLE_HI_COMB.fits`
  - `obs_release_date < 2026-11-30T00:00:00Z`
- Data: `https://dataportal.eso.org/dataPortal/file/<dp_id>`, anonymous, with HTTP Range support. All products come from the 2026 IDP reprocessing (ADP.2026-10-06 .. ADP.2026-11-28, pipeline `gravity/1.9.7`).
- License: CC BY 4.0. The ESO data access policy states: "All data in the ESO archive retain ESO's copyright, and are distributed according to the terms of the Creative Commons Attribution 4.0 International license". Processed data require the DOI acknowledgement, which the manifest and README carry: "Based on data obtained from the ESO Science Archive Facility with DOI: https://doi.org/10.18727/archive/101", plus GRAVITY Collaboration 2017, A&A 602, A94.
- Proprietary data: none. Every listed product was released by 2026-11-29.
- Courtesy: `download.sh` respects ESO's request for at most five concurrent downloads (4 workers, hard cap 5).

## Shape and conversion

**Download.** `download.sh` fetches only byte ranges:
1. A 384 KiB prefix plus header-sized ranges drive a pure-stdlib FITS HDU walk.
2. The exact `OI_VIS2` and `OI_T3` extensions with `INSNAME=GRAVITY_SC` are fetched, header plus 2880-padded data.

Every response must be 206 with the exact Content-Range and a stable total size. `finalize` then validates:
- the primary identity keywords: INSTRUME, ORIGFILE, ARCFILE, PRODCATG, ESO PRO CATG, INS SPEC RES=HIGH, INS POLA MODE=COMBINED
- the OI_WAVELENGTH NWAVE
- TFORM repeat == NWAVE for the data and FLAG columns
- row width == NAXIS1
- extension size == header + padded data

The fringe-tracker tables, OI_VIS and the large `IMAGING_DATA_ACQ` image are never fetched.

**Natural record.** One calibrated observation product, and within it one table.

**Sample layout.** Each sample is a `[rows_kept, 1628]` row-major matrix:
- VIS2: rows are 6 baselines × frames
- T3: rows are 4 triangles × frames

**Conversion.** The columns `VIS2DATA` and `T3PHI` (TUNIT `deg`) are TFORM `1628D`, big-endian IEEE binary64. They are byteswapped to little-endian with no arithmetic.

**Missing values.** Rows whose FLAG is True on all 1,628 channels are dropped; these are 0.0 or NaN fill, or frames the pipeline rejected. Partly flagged rows are kept whole, so flagged channels keep their stored values. Edge-channel VIS2 outliers stay as stored and are documented. 9 OI_T3 tables had every row flagged and are listed in `ingest_stats.json`; their VIS2 samples are kept.

## Accepted output

- Products: 1,591 of 1,591 fetched, 0 failed
  - 1,532,798,772 retained extension bytes (about 2.2 GB transferred, against 37.7 GB of full files)
  - 1,380 `ESO-VLTI-A1234` and 211 `ESO-VLTI-U1234`
  - 453 FITS OBJECT names (451 ObsCore target names) and 162 programmes
  - MJD 58815.17–61235.20
- `gravity_sc_vis2data_f64`:
  - 1,591 samples, 22,992 rows kept (672 fully flagged rows dropped)
  - 37,430,976 values, 299,447,808 bytes
  - sample size 1,628 to 87,912 values, median 19,536
  - no non-finite values; 5,907 exact zeros
  - 14,151 values with |VIS2| > 10 (extremes -1.71e23 and 7.73e23)
- `gravity_sc_t3phi_f64`:
  - 1,582 samples, 15,119 rows kept (597 dropped)
  - 24,613,732 values, 196,909,856 bytes
  - sample size 1,628 to 58,608 values, median 13,024
  - range -180.0 to 180.0 deg; no non-finite values or zeros
- Primary total: 3,173 samples, 62,044,708 values, 496,357,664 bytes
- Breadth (zlsim, driver-measured): OK
  - VIS2 nearest distance 0.0745 (gas_sensor_array_drift_uci), novel
  - T3PHI redundant with `mace_mp_foundation_model_weights_f64:mace_radial_mlp_weight_f64` (distance 0.0415, loss 0.006)

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 3,173 samples, median 19,536 values, width 64.
- **verify.sh:** re-run by me, exit 0. The synthetic self-test passes, all 3,173 samples are re-derived by the second decoder and byte-compared, and the manifest totals match.
- **build.sh:** reads only `.data/downloads`. The helper imports no network module.
- **Independent decode:** a separate struct-based FITS parser (`>1628d` per row, dropping rows where FLAG is all 'T') matched 40 random stored samples byte for byte.
- **Full byte scan:**
  - The fraction of values with the low 29 mantissa bits zero equals the exact-zero count (VIS2 0.000158, T3 0.0), so the values are genuine float64, not widened f32.
  - There are 0 duplicate rows and 0 duplicate samples; the per-sample distinct ratio is at least 0.994.
  - VIS2 peaks in 0.8–1.0, with 0.36% of values outside [-0.5, 1.5].
  - Those outliers are concentrated in the edge channels (first and last ~200) and in 19 low-quality products with more than 10% out-of-range values. They are genuine stored output and are honestly documented.
  - T3PHI is 92% within ±30°, with tails to ±180°.
- **Product consistency:** all 1,591 `product.json` files show NWAVE 1628, PIPE ID `gravity/1.9.7`, and HIGH / COMBINED / SINGLE_SCI_VIS_CALIBRATED.
- **Rights:** I opened the ESO data access policy and confirmed CC BY 4.0 for all archive data, including processed products, with DOI acknowledgement.
  - No credentials appear in any script.
  - There are no personal fields; target names and programme IDs only.
- **Novelty:** `novelty.py` (URL, terms, type, instrument, archive, vocabulary) found no ESO, OIFITS or optical-interferometry family locally or downstream. The nearest vocabulary entry is radio_visibilities (EHT, f32), so the label is `new_source`, not `new_modality`.
- **Partial redundancy:** T3PHI's zlsim redundancy is acceptable by policy. A recipe is WEAK only if every series is redundant, and 8 accepted recipes keep a redundant series alongside novel ones (e.g. `grail_lgrs_kbr1c_ka_band_ranging_f64`, `noaa20_cris_fsr_sdr_radiance_spectra_f32`).
