# Movebank Gray Hawk Ornitela per-fix magnetometer int16 development

## Outcome

Accepted `movebank_grayhawk_ornitela_magnetometer_x_mgauss_i16` from the CC0 Movebank Data Repository package doi:10.5441/001/1.664 (handle 10255/move.3475; Stewart 2026, "Multi-Scale Spatial and Movement Ecology of Gray Hawks in a Fragmented Subtropical Landscape").

This is the corpus's first animal-borne magnetometer family. Earlier Movebank recipes cover activity, GLS light, wet counts, dive depth, pressure, temperature, acceleration, Argos frequency and GPS positions, but no magnetometer. At each GPS fix an Ornitela OrniTrack tag takes one raw tri-axial magnetometer snapshot. That snapshot is the projection of the geomagnetic field onto the tag frame plus a per-tag hard-iron offset, so it tracks the bird's heading and attitude. Magnetic-field components already exist at 16 bits: MESSENGER raw counts, Vectorview MEG and ReSkin MLX90393. The platform and generation regime here are new, so the honest label is new content in a known modality.

## Source and rights

- Study CSV: bitstream e4cea47c-b3e6-40b1-a17f-df8469761cba, 239,177,366 B, published MD5 `be2ed81cc3e0a4f6c9b46ecb83cbe891`, SHA-256 `4fc6a40df4eafd5f66f69d7b87d3b4afe9fc6774aabfd6c111d0a289b14a7343` (logged at download).
- Reference data CSV: 46,936 B, pinned by size, MD5 and SHA-256; 62 deployments: Ornitela OrniTrack-10E x33, OrniTrack-10 x28, CTT ES420 x1.
- README.txt: 33,963 B, pinned by size, MD5 and SHA-256.
- License: CC0 1.0. The item metadata has `dc.rights = 'CC0 1.0 Universal'` and `dc.rights.uri = http://creativecommons.org/publicdomain/zero/1.0/`. The README Terms of Use say: "As of the time of publication, this data package is licensed by the Creative Commons Zero (CC0 1.0) license". `check-meta` re-checks both on every download, build and verify, together with the exact set of ORIGINAL bitstreams (uuid, name, size, MD5).
- There is no personal data: only bird-borne sensor values are emitted.

## Shape and conversion

- One natural record is one tag deployment, keyed by (tag-local-identifier, individual-local-identifier); 18 tags were redeployed on a second bird.
- Values are in timestamp order. Gaps are never filled.
- Each published decimal token (nominally gauss, "units: not defined, may include an unknown offset") becomes an exact integer value*1000, written as little-endian int16. There is no calibration, offset removal, clipping or resampling.
- 1,260 of 2,139,972 tokens are float64 repr noise, such as `0.14400000000000002`. They are snapped to the 0.001 lattice point, all within 1e-16. Build and verify apply this rule independently.
- Row filters:
  - only gps-sensor rows of Ornitela OrniTrack-10/10E deployments are kept;
  - rows with visible != true are dropped (1,476 SMS duplicates);
  - rows with an outlier flag, an empty triplet or an all-zero triplet are dropped (0 occurred);
  - rows with an axis outside int16 are dropped, never clipped (0 occurred);
  - rows outside the deploy window are dropped (0 occurred);
  - one row per timestamp is kept (0 duplicates).
- Deployment rules: fewer than 1,000 fixes, more than 20% of steps under 600 s, or a degenerate axis means exclusion. 9 deployments were excluded, all as short (4-498 fixes).
- Z was measured as a Strict v2 sibling clone of X and is not emitted. X and Y are separate homogeneous series that share the same row set.

## Accepted output

- CSV rows: 718,529. CTT ES420 rows dropped: 3,729. Invisible rows dropped: 1,476.
- OrniTrack deployments: 61. Excluded: 9 (below 1,000 fixes). Kept: 52 (OrniTrack-10E x32, OrniTrack-10 x20).
- `ornitrack_gps_fix_mag_raw_x_milli_i16`:
  - 52 samples, 710,714 values, 1,421,428 B;
  - range -14,796..14,153;
  - aggregate SHA-256 `240b15e788eceebe1890009c77e1fdda96b992affbbf5f29a4a545e87c9875ff`.
- `ornitrack_gps_fix_mag_raw_y_milli_i16`:
  - 52 samples, 710,714 values, 1,421,428 B;
  - range -6,656..6,703;
  - aggregate SHA-256 `69161d928cb25c93a6fa92ba015ebacdf6139f231e25dd2a5bd11f3febf9b798`.
- Total primary: 104 samples, 1,421,428 values, 2,842,856 B.
- Sample size: minimum 1,140, median 10,025 and maximum 54,577 values per deployment.
- Per sample there are 519-1,362 distinct codes, and the maximum mode share is 0.9%.
- Inter-fix steps are mostly 30 min, then 15, 60 and 120 min.
- Strict v2: OK.
  - X: nearest family google_fonts glyf coordinates at fdist 0.201; best_bf 1.617; top op tokenize_numeric_sorted; gap -2.88%.
  - Y: nearest fdist 0.284; best_bf 1.618; top op range_pack; gap -0.51%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** re-run by me; OK in 19 s.
  - Its parser is independent: quote-aware splitter, integer arithmetic and timegm.
  - It re-derives the counters, exclusions, every byte and every index statistic, and checks the manifest totals.
- **Bytes against the source:** I decoded all 104 samples with `struct`. Deployment 223580/Red 1/2 matches the raw CSV exactly: X `-0.728, 0.1, 0.33` becomes `-728, 100, 330`, and Y `0.4, 0.356` becomes `400, 356`.
- **Physical plausibility:** raw |B| has a median of 0.84 G (p10 to p90: 0.44 to 1.37 G). That fits the ~0.47 G local field plus per-tag hard-iron offsets.
- **Width honesty:** the codes are not widened.
  - Occupancy of the p1..p99 integer range has a median of 0.92-1.0 for both tag models and both axes.
  - Even/odd shares are about 0.5, so there is no coarser hidden lattice.
- **Degeneracy:**
  - Constant runs are at most 3 values long, and the repeat share is at most 1%.
  - No sample hashes repeat.
  - Spikes beyond 10 MAD are 358 of 1.42M values (0.025%), native and unclipped.
- **Homogeneity across cadence:**
  - Lag-1 autocorrelation overlaps across the 900 / 1,800 / 3,600 s median-step groups, so the adaptive cadence mix is one regime.
  - Only one deployment has more than 5% sub-10-min steps (18%).
  - OrniTrack-10 and 10E show the same lattice statistics.
- **Rights:** I read `item.json` and README.txt myself. They give the CC0 dc.rights and the verbatim Terms-of-Use line. No scripts contain credentials, and build.sh reads only local files.
- **Novelty:**
  - `novelty.py --url` on the handle, bitstream uuid and DOI: no matches.
  - Terms ornitela, gray hawk, Buteo plagiatus: only this staging recipe.
  - `--type animal_borne_magnetometer` and the instrument line: 0 hits.
  - The Movebank archive has 10 accepted recipes, none of them magnetometer.
- **Residual notes:**
  - The dataset id keeps `_x_` from the card although Y is also emitted. The manifest and README disclose this, and it is cosmetic.
  - Units are officially "not defined", so the values are exact milli-units of the published values.
  - About 2.8 MB is kept from a 239 MB single-file download. That is the whole study population, raw per-fix values, and the only distribution format.
