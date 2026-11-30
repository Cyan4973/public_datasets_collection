# MMS1 FPI DES fast-survey electron distribution float32 development

## Outcome

Accepted `spdf_mms1_fpi_des_fast_dist_f32` after one repair cycle.

This is the first calibrated plasma velocity-distribution family in the corpus. Its nearest physical relatives:
- `nasa_spdf_fast_esa_ees_raw_counts_u8` holds raw 8-bit electron ESA count codes from another mission (FAST).
- `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64` holds relativistic MeV pitch-angle flux.

This recipe instead keeps the full 3-D phase-space density f(E, theta, phi) of the MMS Fast Plasma Investigation's Dual Electron Spectrometers, as published in the Level-2 product.

The first judge review asked for one fix. Five samples had been taken on the low-energy table `energies_des_12-14.txt` (4.4-868 eV), which forms its own regime by exponent histogram. The repaired recipe excludes that table, and correction tables with `mask` in their name, at selection time. Build and verify enforce the same rule.

## Source and rights

- Source: NASA SPDF/CDAWeb `mms/mms1/fpi/fast/l2/des-dist/`, read from NASA GSFC's public HelioCloud S3 bucket `gov-nasa-hdrl-data1` (anonymous HTTPS, not requester-pays).
- Product version: v3.4.0 only. Each pinned file is the only version of its segment on S3. 2018 is absent because its files are v3.3.0; a live listing of the first 1,000 2018 keys showed 1,000 at v3.3.0.
- Pinning: 54 keys in `sources.tsv` (SHA-256 `b646a1d8...f722`). Each file's size, S3 ETag (MD5 or 8 MiB multipart) and CDF MD5 trailer are checked, along with its identity attributes, energy and correction table names, and variable schema.
- Download: 674,400,458 bytes.
- License: CC0-1.0.
  - The DataCite record of this exact product, DOI 10.48322/cygs-gx59 (`MMS1_FPI_FAST_L2_DES-DIST`), gives rights identifier `cc0-1.0`.
  - The NASA Science Data license page says data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - `download.sh` re-checks both documents.
  - The in-file `Rules_of_use` points to the FPI release notes, which carry usage caveats only.

## Shape and conversion

- Natural record: one fast-survey segment CDF. Sample: that file's complete `mms1_des_dist_fast` zVariable.
- Storage: CDF_FLOAT in IBMPC encoding inside GZIP CVVR leaves, column-major dims (phi 32, theta 16, energy 32). In C order each sample is `[record][energy 32][theta 16][phi 32]`.
- Conversion: the inflated float32 bytes are copied unchanged, using a pure-stdlib CDF reader that tolerates the MD5 trailer.
- Missing values: a record containing FILLVAL (float32 -1e31) would be dropped whole; none occurs.
- Zeros: exact 0.0 means no counts and is kept.
- Error flags: counted per sample in the index, not applied.
- Excluded: `mms1_des_disterr_fast`, DIS ions, burst mode and all support variables.
- Selection: whole short segments (8-15 MB, at least 40,000 bytes per record), 6 per year evenly spaced in time, out of 146 eligible files. Full 2 h segments are about 186 MB each and would cover only a few days. This over-represents the edges of fast-survey intervals, as the README documents.

## Accepted output

- Primary samples: 54 (6 per year: 2015, 2016, 2017, 2019-2024)
- Records: 5,720 (67-131 per sample); fill records dropped: 0; files skipped: 0
- Primary values: 93,716,480
- Primary bytes: 374,865,920
- Sample size: 4,390,912-8,585,216 bytes; median 1,884,160 values
- Energy tables:
  - `energies_des_3-5`: 27 samples, 6.52 eV-27,525 eV
  - `energies_des_15-17`: 19 samples, 6.52 eV-27,525 eV
  - `energies_des_0-2`: 8 samples (all of 2015 plus two from early 2016), 11.66 eV-25,923.9 eV
- Positive range: 2.55e-35 to 1.49e-24 s^3/cm^6
- Exact zeros: 1,970,412 (2.10%); per sample 0-21.7%, median 0.47%
- Distinct nonzero values per sample: 1,009,031 to 2,009,834
- Error flags: 73 flagged records, all in `20151129220000` (bit 0 on all 73, bit 1 on 14; bit 2 never set)
- zlsim: OK. Nearest family `the_well_post_neutron_star_merger_density_f32` at distance 0.09 (loss 0.013); mode_share 0.0509; no fill warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Reproducibility:**
  - `verify.sh`, run by me, passed in 37 s.
  - `verify_samples.py` decodes independently. It has its own CDF walk and does not import the build reader. It re-checks the ETag and MD5 trailer, reads the table attributes through its own ADR/AEDR walk, decodes the energy variable and checks it is constant per file, byte-compares every sample, and recomputes all index fields and manifest totals.
  - `build.sh` and its scripts make no network calls.
  - A live HEAD of a pinned object matches its pinned size and ETag.
- **Bytes** (stdlib array/struct over all 54 samples):
  - No NaN, inf, negative, subnormal or fill values.
  - Biased exponents 12-47.
  - Low-byte entropy 8.00 bits in every sample, so the width is honest.
  - No duplicate records within any file.
  - Axis order confirmed: log PSD is smooth along phi and theta (mean |dlog10| 0.02-0.10) and steps steadily down in energy (0.26-0.32 per step, from about 1e-25 to about 1e-34). Zeros sit in the high energy steps.
- **Homogeneity:** exponent-histogram TV distance to the nearest 3-5/15-17 sample:
  - 3-5: 0.096-0.229
  - 15-17: 0.057-0.178
  - 0-2: 0.116-0.214

  This is one envelope with no outlying cluster. The flagged 2015 file sits at 0.182, inside the envelope.
- **Rights:**
  - Read the saved DataCite JSON (cc0-1.0 for this exact product) and the NASA CC0 sentence.
  - Fetched the FPI release-notes page; it contains no license or restriction text.
  - No credentials in any script.
- **Novelty:**
  - `novelty.py` on the SPDF and HDRL paths matches only other SPDF missions.
  - The distinctive terms match nothing in the registry, ledger or downstream.
  - Breadth keys: type and instrument each match 0 entries; the archive matches 1 (EMFISIS wave PSD, a different quantity).
- **Volume:** 54 samples and 375 MB from a population of about 19,000 multi-hundred-MB keys, a justified cap. The download-to-primary ratio is good.
- **Housekeeping (not a defect):** the download directory still holds 14 superseded CDFs (about 185 MB) from the pre-repair selection. Build reads only the pinned files, and `scripts/__pycache__` is gitignored.
