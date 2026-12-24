# THEMIS L1 onboard ESA-ion pres1 moment word int32 development

## Outcome

Accepted `themis_ssl_mom_l1_esa_ion_pressure_xx_word_i32`. It holds the raw onboard partial plasma moment that the THEMIS IDPU computes for the ESA ion distribution: the first diagonal component (`pres1`, ~Pxx) of the momentum-flux tensor. The word is telemetered as a 32-bit integer in ADC units, one per ~3 s spacecraft spin, and comes from the Level-1 daily moments CDFs of the inner probes A, D and E.

This family is distinct from the accepted `themis_ssl_sst_l1_electron_fdf_compressed_counts_u8`, which uses a different instrument (SST), a different quantity (8-bit compressed count codes) and different source files (`l1/sst`). No onboard plasma-moment or thermal-plasma-pressure family exists locally or downstream at any width.

## Source and rights

- Source: UC Berkeley SSL THEMIS data server, `{tha,thd,the}/l1/mom/YYYY/thX_l1_mom_YYYYMMDD_v01.cdf`.
- Pinning: 139 files in `sources.tsv` (size, Apache ETag, Last-Modified, record count). The SHA-256 of `sources.tsv` is enforced, and every ranged GET must return the pinned ETag and the exact Content-Range.
- Fetched: 803 MB on disk, consisting of descriptor blocks, the label/qf/time variables, the `thX_mom` VVR, and one whole control file. The whole files total 1.08 GB.
- License: CC0 1.0. The NASA Science Data license page applies CC0 to "data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data" unless the file carries a restrictive notice.
- SPASE: the records for THEMIS-A/D/E MOM PT3S (DOIs 10.48322/pfsr-hk98, ryqr-m277, x7y9-hx44) declare RightsIdentifier CC0-1.0 and state it applies to all publicly available NASA Heliophysics data products.
- In-file notice: all 139 files carry `Rules_of_use` = "Open Data for Scientific Use", which is not a restrictive notice.
- `download.sh` re-fetches and checks the NASA page and the three SPASE records.

## Shape and conversion

Each natural record is one probe-day L1 moments CDF.

**Decoding.**
- `thX_mom` is CDF_INT4 `[record][4 type][13 component]`, stored uncompressed and big-endian in one plain VVR.
- Only element `[0][4]` is kept (type `01=ESA-ions`, component `pres1`). It is re-encoded little-endian with no calibration or widening.
- The identity attributes, CATDESC, UNITS, FILLVAL and the label strings are all asserted.

**Record policy.** Fixed before the build; each failing record is dropped whole and counted:
- `qf` bit0 (ESA valid) clear: 11,926 records.
- Any of the undefined `qf` bits 2-7 set: 350 records.
- FILLVAL: 0 records.
- `pres1 <= 0`: 12,646 records.

**Day selection.** Fixed by rule before any value was read: target k = 2008-01-01 + 50·k days, probe (A, D, E)[k mod 3]. Six targets moved by 1-2 days for missing or thin files.

The other 51 words are excluded. The ESA-electron words sit on a pseudo-float lattice and the flux words are signed, so they are different regimes; the other pressure diagonals would be sibling clones.

## Accepted output

- Probe-days: 139 (tha 47, thd 46, the 46); every year 2008-2026 present; 0 skipped.
- Source records: 3,599,024; kept: 3,574,102.
- Primary values: 3,574,102; primary bytes: 14,296,408.
- Sample size: minimum 12,364 values, median 26,864, maximum 31,513.
- Value range: positive throughout, per-sample medians 1.05e6 to 6.4e7. 19.5% of values are >= 2^24 and 37 are >= 2^30; maximum 2.08e9.
- Strict v2: OK.
  - best_bf 1.498 (top op `zl.range_pack`), gap -0.02%.
  - Nearest family `tr_ood:rat_fus_intensity_sequence_f32`: fdist 0.119, d_bf 12.6%, c_top3 13.2%. Not a clone.

## Judge checks

**Mechanics and reproducibility**
- `gate.py` PASS with no warnings.
- `verify.sh` re-run myself, ok in 2.8 s. It uses an independent CDF walk, byte-compares all samples, recomputes every index field and requires the control file's whole-file decode to equal its range decode.
- `build.sh` reads only cached block runs. No network code exists on the build or verify path; `discover.py` is authoring-only.
- No credentials appear in any script.

**Bytes** (stdlib `struct` over all 139 samples)
- Sizes, min and max match the index.
- Bit-length histogram peaks at 22-23 bits. The trailing-zero counts halve at each step, so there is no lattice and the width is honest (32-bit, not a widened 16-bit code).
- Mode share is about 1e-4.

**Drop audit**
- Non-positive drops: 12,644 exact zeros, 12,592 of them in three contiguous runs on each of two days (an instrument mode with pres1=0), plus 2 corrupted negative spins.
- The pres1 word never wraps negative, so the `<= 0` filter removes no real data.

**Outliers**
- 34 of the 37 values >= 2^30 are a smooth natural high-pressure interval on the-2014-06-08.
- 3 isolated spikes remain, a negligible contamination documented in the README.

**Density wrap**
- The ESA-ion density word wraps as unsigned on 8,900 kept records.
- pres1 at those records is continuous with its neighbours (ratio p1-p99 0.978-1.024), so those records are valid.

**Homogeneity across the mission**
- The yearly mean log10 of daily median pres1 spans 6.59-6.97 and follows solar cycles 24/25. There is no persistent power-of-two step.
- The pres1/density ratio ranges overlap across all eras.

**Rights and novelty**
- I opened the NASA license page and the three SPASE records that `download.sh` fetched, and confirmed the CC0 statements and DOIs.
- `novelty.py`: 0 matches by type, instrument or archive. The URL search finds nothing on the l1/mom path. The only THEMIS-server recipe is the 8-bit SST one, which uses different files.

**Housekeeping**
- My inspection briefly created `scripts/__pycache__` in the recipe by importing its modules. I removed it, so the recipe is unchanged.
