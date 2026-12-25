# MMS-1 FEEPS burst L2 electron count-rate float64 development

## Outcome

Accepted `cdaweb_mms1_feeps_brst_electron_count_rate_f64`: native float64
energetic-electron count rates from the Fly's Eye Energetic Particle
Spectrometer (FEEPS) on NASA's Magnetospheric Multiscale spacecraft 1. The
source is the Level-2 burst-mode electron product, file version v7.1.1, from
MMS Phase 1 (2015-09-01 to 2016-04-30).

No FEEPS material exists anywhere in the local or downstream corpus. The
existing MMS families are different instruments and quantities:
`cdaweb_mms1_hpca_brst_hplus_flux_f64` holds HPCA H+ differential flux, and
`spdf_mms1_fpi_des_fast_dist_f32` holds the FPI electron distribution at
32-bit. Strict v2 measured the family as STRONG.

## Source and rights

- Source: NASA SPDF/CDAWeb,
  `https://cdaweb.gsfc.nasa.gov/pub/data/mms/mms1/feeps/brst/l2/electron/YYYY/MM/`
- Pinned files: 234 v7.1.1 burst CDFs, the first v7.1.1-only burst of each
  UTC day with burst data. The list was discovered from the anonymous
  HelioCloud S3 mirror listing.
- Download size: 863,952,614 bytes.
- `sources.tsv` SHA-256: `c97a18f79a7a648a7264b292e637029fccb101497774804e7dc0e094fee4438d`
- Per-file integrity: exact size, the HelioCloud S3 ETag (MD5, or
  MD5-of-MD5s over 8 MiB parts), and the CDF's internal MD5 trailer.
- License: CC0-1.0.
  - The DataCite record of the exact product, DOI `10.48322/9h93-nj07`
    (titles include `MMS1_FEEPS_BRST_L2_ELECTRON`), has a single rightsList
    entry, "Creative Commons Zero v1.0 Universal" (`cc0-1.0`).
  - The NASA Science Data license page applies CC0 to data from NASA-led
    missions unless a file carries a restrictive notice. The files carry no
    Rules_of_use attribute and no restrictive notice.
  - `download.sh` re-checks both documents on every run.

## Shape and conversion

Each natural record is one burst CDF. A sample holds the 18 electron
`count_rate` zVariables of that file:

- variable names `mms1_epd_feeps_brst_l2_electron_{top,bottom}_count_rate_sensorid_{1,2,3,4,5,9,10,11,12}`
- stored type CDF_DOUBLE, shape [epoch][16 energy channels], unit counts/s
- written C-order as `[18 eyes][kept records][16 channels]`, with the eyes in
  stored variable order

The stored IBMPC little-endian binary64 bytes are copied unchanged.

Record policy: a record is dropped from all 18 blocks if its epoch is fill,
if any of its values is FILLVAL -1e31, or if any value is NaN, infinite or
negative. Nothing is substituted or interpolated.

Burst policy: a burst is skipped if fewer than 100 records survive, if 80% or
more of its values are exact 0.0, or if it has fewer than 100 distinct values.
This is the same 80% zero rule as the accepted HPCA recipe.

Not emitted: intensity (a rescaling of the same counts), percent error,
quality, sector-mask and energy tables, and epoch. The period is restricted to
Phase 1 because the later epochs have a different accumulation constant and
are dominated by dead eyes and zeros.

## Accepted output

- Files pinned and validated: 234
- Primary samples: 123
- Skipped files: 111
  - 106 with 80% or more exact zeros
  - 5 with fewer than 100 records
- Records dropped: 3 for a negative or non-finite value (`count_rate_invalid`);
  no epoch or count-rate fill
- Primary values: 16,741,728
- Primary bytes: 133,933,824
- Sample size: minimum 28,800, median 114,048, maximum 552,384 values
- Kept samples per month: 2015-09 21, 10 19, 11 18, 12 15; 2016-01 3,
  02 8, 03 21, 04 18
- Zero fraction of kept values: 0.599 pooled, 0.090 to 0.7985 per sample
- Nonzero values exactly representable as float32: 126 in total
- Combined SHA-256 over the per-sample SHA-256 values, in index order:
  `dd392df2254a3c4a8315aaac235c36827fe1ef0fc18fbdaf84a132adb9db862d`
- Strict v2: STRONG. The nearest family is
  `oedi_pvdaq_simon_solar_string_dc_current_f64` (fdist 0.6615, d_bf 0.033,
  c_top3 0.201); `gap_pct` is -1.85. No redundant series, sibling clones,
  fill warning or interleave warning.

## Judge checks

- **Mechanics and reproducibility**
  - `gate.py` passed with no warnings.
  - I ran `verify.sh` myself and it passed. It ran the synthetic self-test,
    then an independent CDF walker re-derived all 123 samples byte for byte.
    It also re-checked size, ETag and MD5 trailer for all 234 files, plus the
    skip list, index fields and manifest totals.
  - `build.sh` and `verify.sh` contain no network calls.
  - The download log is newer than the last edits to `download.sh` and
    `sources.tsv`, and the `sources.tsv` hash matches its pin.
- **Bytes** (four samples decoded across the period with `struct`)
  - The minimum nonzero value is 3.3077 or 3.3133 s^-1 in 119 of 123 samples.
  - Levels are k·c with small per-value corrections. Only 0.3-21% of
    nonzeros are exact multiples of the minimum, so the values do not form a
    clean integer lattice.
  - Channel means fall monotonically from channel 0 to channel 15
    (49-570 keV centroids), as expected for an electron spectrum.
  - The mantissa is fully used, so this is not widened float32.
  - Samples are distinct bursts with unique hashes.
- **Caveats** (all of these are stored instrument values, not substitutions)
  - Bottom eye 1 is all zero in 92 of 123 samples, a dead eye. 95 of the
    2,214 eye blocks are all zero.
  - 7.7% of sensor-records carry quality indicator 3 ("NOT VALID FOR
    SCIENCE"), most of them with nonzero values. The recipe keeps them by
    design: quality is reported in the index but not used for filtering. The
    manifest's remark that quality was all 0 describes only the six Phase-1
    probe files, not the realized output.
  - 0.45% of values exceed 5e4 counts/s. 96% of those come from bottom
    eye 11, channels 0-1 (noisy low-energy channels).
- **Rights**
  - I opened the downloaded DataCite JSON and the NASA license page myself;
    both are quoted above.
  - The CDF global attributes carry no restrictive notice.
  - No credentials appear in any script, and the data contains no personal
    data.
- **Novelty**
  - The `novelty.py` term search for feeps, mms1_epd_feeps, the DOI and
    "fly's eye" finds only this candidate.
  - `novelty.py --url` crashes on an unrelated manifest URL ("Invalid IPv6
    URL", a tool bug). A manual grep found no manifest in `datasets/` or
    `staging/` that references `mms/mms1/feeps`.
  - The type, instrument and archive query finds no family with the same
    measurement type or instrument line.
  - Label: `new_source`, a new instrument in a known modality (space-physics
    particle count rates).
