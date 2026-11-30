# ESO VLT GRAVITY/CIAO adaptive-optics WFS gradients float32 development

## Outcome

Accepted `hf_eso_vlt_ciao_ao_wfs_gradients_f32`. It holds 64 complete 30 s closed-loop telemetry records from the CIAO Shack-Hartmann infrared wavefront sensors of GRAVITY on the four VLT Unit Telescopes. Each record is emitted as its native float32 `GRADIENTS` image.

This is the corpus's first adaptive-optics telemetry family at any width, locally or downstream: real-time wavefront-sensor slopes recorded by an AO controller correcting atmospheric turbulence. The only other ESO family, `eso_vlti_gravity_hires_oifits_vis2_closure_phase_f64`, holds Phase-3 interferometric visibility products, which are a different data object and a different quantity. Measured breadth (zlsim) is OK. The nearest family is `susy_uci:susy_feat_006` at distance 0.0781.

## Source and rights

- Source: Hugging Face dataset `Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry`, pinned revision `bae8db0a4f1989458f23bc8a8108925da846ea14`.
  - Not gated, not private, card license `cc-by-4.0`.
  - 4,500 ESO archive files `CIAO.<timestamp>.fits.gz` in 12 uncompressed tar shards (57.35 GB).
  - The repackager removed only the `PIXELS` extension from each file.
- Originator: ESO Science Archive Facility, programme 60.A-9278(C). The headers show `DPR CATG = 'CALIB'` and `DPR TYPE = 'AO-TELEM,AOT,CIAO'`.
- License: CC BY 4.0. The ESO Data Access Policy (https://archive.eso.org/cms/eso-data-access-policy.html, fetched by the judge) says:
  - "All data in the ESO archive retain ESO's copyright" and are "distributed according to the terms of the Creative Commons Attribution 4.0 International license".
  - ESO data files "may be distributed by third parties" with credit to ESO and preserved headers.
  - "All calibration data are public immediately after the observations."
- ESO provenance is credited in the manifest citation, the safety notes and the README. The upstream files, headers intact, are referenced per sample through `source_member`.
- Authenticity: in all 64 records the `GRADIENTS` HDU `DATASUM` recomputes exactly to the stored value. Those cards are stamped 2023-08-23/24 (ESO's AOT conversion), so the measurement bytes are unchanged by the third-party repackaging.

## Shape and conversion

- Natural record: one 30 s CIAO AOT telemetry record, i.e. one telescope and one closed-loop run.
- Payload: the `GRADIENTS` IMAGE HDU.
  - BITPIX -32, NAXIS1=68 subapertures (fastest), NAXIS2=2 slope axes (x/y), NAXIS3=15000 loop frames at about 500 Hz.
  - Big-endian IEEE binary32 with no BSCALE/BZERO.
- Decode:
  - Stdlib zlib inflate with gzip CRC32/ISIZE checked.
  - FITS HDU walk in 2880-byte blocks, with data size = |BITPIX|/8·GCOUNT·(PCOUNT+∏NAXIS).
  - Byte swap to little-endian with unchanged bit patterns.
- Selection, pinned in `members.tsv`:
  - The middle record of each night, cycling UT1→UT4 across nights, plus a second telescope on the 5 largest nights.
  - Each member is pinned by tar offsets, size and gzip trailer.
  - The download fetches exact byte ranges only and never whole shards.
- Record policy, applied in both build and verify:
  - HO and TT loops `Closed`.
  - |FRAMERATE−500| ≤ 1 Hz.
  - Exact shape and identity scaling.
  - All values finite, record not constant, at most 50% zeros.
  - No record was excluded.
- Not emitted: INTENSITIES (integer photon sums stored as float), HODM/ITTM mirror positions, control matrices and reference slopes, because each is a different quantity.

## Accepted output

- Records pinned / kept: 64 / 64, across 59 nights (2017-03-28 to 2018-11-17) and 12 shards.
- Records per telescope: UT1 16, UT2 16, UT3 16, UT4 16.
- Primary samples: 64, each 2,040,000 values (8,160,000 bytes).
- Primary values: 130,560,000.
- Primary bytes: 522,240,000.
- Downloaded member bytes: 815,988,133, plus labels.csv (278,908 bytes).
- Global range: [−1.607985, 1.765716] px.
- Global zero fraction: 8.04e-7.
- Global distinct values: 4,734,829. Per record: 1,109,163–1,570,825.
- HO frame rate: 499.893–500.336 Hz.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: `verify_ok samples=64 values=130560000 bytes=522240000`. It decodes independently (gzip module, its own card scanner, struct) and byte-compares every sample.
- `build.sh` and its Python modules contain no network calls. No credentials appear in any script.
- Bytes, from struct/array inspection of 5 samples in depth and all 64 in summary:
  - Slope sd is 0.101–0.252 px, and it tracks the labels.csv seeing and tau0 (sd 0.25 at tau0 1.4 ms, sd 0.10 at 0.32″ seeing).
  - Per-subaperture sd is ≥ 0.074, so no subaperture is dead.
  - There are 0 repeated consecutive frames and 15000 distinct frames per record.
  - Lag-1 autocorrelation is 0.81–0.94.
  - All 64 first frames are distinct.
- Width honesty:
  - 99.95% of values are exact multiples of 2^-22, and large-magnitude values fall on a 2^-23 grid. That is the float32 ULP signature of a centroid in pixel coordinates minus a reference position, i.e. native RTC arithmetic.
  - Integer codes would span about ±3.9M (~23 bits), so float32 is the honest width rather than a widened code.
- Authenticity: the GRADIENTS DATASUM recomputes in all 64 records.
- Rights: the ESO policy page was fetched and quoted. The record headers confirm CALIB data on programme 60.A-9278(C). The OBSERVER card holds the generic 'I, Condor' alias, and no header text is emitted.
- Novelty:
  - `novelty.py --url` matches only this staging recipe.
  - Terms match only generic 'turbulence' hits (PDEBench CFD, trotta simulation).
  - The `--type`, `--instrument` and `--archive` queries each return 0.
  - The vocabulary has no AO or wavefront category.
  - The ledger and registry have no other CIAO or AO candidates.
- Homogeneity: one quantity, geometry, cadence and lattice in all 64 records. The upstream low-flux coarse-lattice regime is absent from the pinned set, and the README documents this.
- Fill warnings: none (maximum per-record zero fraction 2e-6).
