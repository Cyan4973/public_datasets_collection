# cdaweb_mms1_hpca_brst_hplus_flux_f64

MMS-1 Hot Plasma Composition Analyzer (HPCA) burst-mode Level-2 H+
differential particle flux: native float64 (CDF_REAL8) values in
1/(cm^2 s sr eV), 16 polar anodes x 63 energy steps per 0.625 s sweep.

## What is collected

- Source: NASA SPDF/CDAWeb `mms/mms1/hpca/brst/l2/ion/`, read from the public
  HelioCloud S3 mirror `gov-nasa-hdrl-data1` (anonymous HTTPS). The SPDF HTTPS
  host timed out from the proxy during scouting. The S3 mirror was reliable.
- One month and one software version: **January 2017, v4.1.0**. The month
  lists 1,277 keys (two ListObjectsV2 pages): 1,276 v4.1.0 and one v4.1.1
  (`20170118235953`), whose start time matches no v4.1.0 key and which is
  excluded. No burst start time has two versions. Other software eras (v4.1.1
  in 2018, v4.2.0 in 2020, v4.3.x from 2022) are not mixed in.
- Selection: the 1,276 v4.1.0 bursts sorted by start time, every 6th
  (index `i % 6 == 3`). That gives 213 files, 247,148,198 bytes and 38,616
  flux records (47 to 480 per burst). `discover.sh` pins key, size, ETag,
  LastModified and the `mms1_hpca_hplus_flux` record count. The count is read
  from the first 64 KiB of each object, where all zVDRs sit.
- Natural record: one burst file. Sample = that burst's complete
  `mms1_hpca_hplus_flux` variable (kept sweeps x 1,008 float64), in stored
  order.
- Only one primary series. Excluded:
  - phase-space density, a deterministic rescaling of the same counts;
  - He+, He++ and O+ flux and PSD (other species). O+ had 103 nonzero values
    in a 161,280-value probe file.
  - B-field averages, angle tables and support variables.

## Single instrument configuration

Records are kept only if:
- H+ data quality is 2 ("Good, RF on, Bkgd on");
- science mode is 2 and sweep table is 3;
- all three decimation factors are 1.

Every kept file must carry the same 63-step energy table, 1.355 eV to
37,593.1 eV, pinned by the SHA-256 of its stored float32 bytes. All 1,743
records of the 11-burst probe met these conditions.

## Missing values, zeros, skips

- FILLVAL is -1e31. VALIDMIN is 0 and VALIDMAX is 1e9. A record is dropped
  whole if it contains FILLVAL, NaN, inf, a negative value or a value above
  1e9. Nothing is substituted. Probe: no such record.
- Exact 0.0 means no counts and is kept.
- A burst is skipped, and recorded in `filtered/<id>/ingest_stats.json`, if
  any of these holds:
  - its energy table differs from the pinned one;
  - no record survives;
  - more than **80%** of its values are 0.0;
  - it has fewer than 1,000 distinct nonzero values.

  The 80% rule drops near-empty, low-density bursts and keeps any single value
  under an 80% share. Zeros are counting statistics, not fill. In the probe,
  per-burst zero fractions were 35-88%, and 3 of 11 bursts (85.6%, 88.1%,
  88.4%) would be skipped. The rule is a deliberate bias toward denser
  plasma intervals.
- Realized scope (build of 2026-12-16): **173 of 213 bursts kept**, 40
  skipped, all for the 80% zero rule (zero fractions 0.802-0.996). There were
  no fill, invalid or configuration drops in all 38,616 records. Output:
  31,514 sweeps, 31,766,112 float64 values, **254,128,896 bytes**.
  - Samples range from 379,008 to 3,612,672 bytes (47 to 448 sweeps).
  - Zero fraction is 0.604 overall and 0.36-0.80 per sample.
  - Positive values range from 28.76 to 1.68e7.
  - None of the 12,568,146 nonzero values is float32-exact.

## Layout and conversion

The CDF is row-major with dims (anode, energy), so energy varies fastest. In
C order each sample is `[sweep][anode 16][energy 63]`. The stored
little-endian float64 bytes are copied unchanged. Output path:
`samples/<id>/hpca_hplus_flux_f64/mms1_hpca_hplus_flux_<start>_v4.1.0.bin`.

Width honesty: in the probe, no nonzero value was float32-exact. The only
float32-exact values were the zeros. Each value is counts times a per-bin
calibration factor, so these are genuine doubles, not widened integers.

## Integrity

`download.sh` checks:
- the pinned `sources.tsv` SHA-256;
- the license documents;
- each file's size and S3 ETag (all objects are single-part MD5);
- identity attributes: Logical_source, Logical_file_id (a whole-minute burst
  segment time, usually the truncated start but sometimes the next minute,
  e.g. `105923` -> `110000`; required within 5 minutes of the file start), Data_version `v4.1.0`, Data_type, MMS1, HPCA,
  0.625 s;
- the variable schema: CDF_REAL8 [16,63], GZIP, units, DEPENDs,
  FILLVAL/VALIDMIN/VALIDMAX, the pinned record count, and the types and
  record counts of the configuration variables.

`verify.sh` re-decodes every file with an independent CDF walk and re-applies
the record policy with bit-level tests. It byte-compares every sample and
recomputes the index, the skip list and the ingest totals. It rejects
constant, duplicate or collapsed samples and checks the manifest totals.

## Rights

The DataCite record of this exact product, DOI
[10.48322/ek80-vc69](https://doi.org/10.48322/ek80-vc69)
(`MMS1_HPCA_BRST_L2_ION`), has rights identifier `cc0-1.0`. The NASA Science
Data license page says data from NASA-led missions "are licensed as Creative
Commons Zero. There are no restrictions on the usage of these data."
`download.sh` re-checks both. The in-file `Rules_of_use` is "PI determined",
with no restrictive notice. Cite Young et al. (2016), Space Sci Rev
199:407, and the DOI.

## Files

- `sources.tsv`: the 213 pinned keys, written by `discover.sh` on 2026-12-16.
- `scripts/cdfread.py`: local copy of the CDF v3 reader from
  `spdf_mms1_fpi_des_fast_dist_f32`. It handles row-major files and files
  without an MD5 trailer.
- `scripts/hpca.py`: license check, ETag check, per-file validation, build.
- `scripts/verify_samples.py`: independent decoder and verifier.
- `scripts/selftest.py`: synthetic CDF self-test, run by every script. It
  embeds the real energy table.
- `scripts/discover.py`, `discover.sh`: author-time selection. They are not
  part of the download/build/verify path.

## Novelty and similarity

The nearest local relatives:
- `spdf_mms1_fpi_des_fast_dist_f32`: same mission and archive, but a different
  instrument (FPI electrons), quantity (phase-space density) and width.
- `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`: relativistic electron
  flux.

This is the first 64-bit plasma velocity-distribution family. On the realized
173 samples, Strict v2 gives STRONG with no redundant series, sibling clones,
fill warnings or interleave warnings. The nearest family is REPT f64 at
fdist 0.410, d_bf 0.469, which is not a clone. Next come the ground-irradiance
f64 families at fdist 0.474. The best OpenZL ratio is 4.21 (`zl.sparse_num`),
and the mode share is 0.79.
