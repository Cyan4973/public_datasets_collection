# MSL / Mars 2020 rover surface-localization SPK X position float64 development

## Outcome

Accepted `naif_msl_m2020_surf_rover_loc_spk_position_x_f64`. It holds the localized surface positions of the Curiosity (MSL) and Perseverance (Mars 2020) rovers, as stored in NAIF's surface rover-location SPK kernels. The emitted value is the Mars-centred, body-fixed (IAU_MARS) X coordinate in km, with one series per rover.

This family is distinct from the accepted `naif_msl_m2020_rsm_mast_gimbal_quaternion_f64`. That recipe reads the `ck/` mast-gimbal kernels of the same PDS archives. This one reads the `spk/` `*_surf_rover_loc_*` kernels and a different quantity: discrete rover position fixes. It is also distinct from the other NAIF SPK families, `nasa_naif_de440s_spk_coefficients_f64` and `naif_juno_rec_orbit_spk_mda_records_f64`, which hold ephemeris and orbit coefficients rather than surface fixes. It belongs to the known trajectory-positions modality (nearest accepted: comma2k19 ECEF and CSB vessel tracks), but Strict v2 measures it as far from all of them.

## Source and rights

- MSL: NASA PDS `MSL-M-SPICE-6-V1.0` / `MSLSP_1000`, `data/spk/`. 26 kernels `msl_surf_rover_loc_SSSS_EEEE_v1.bsp`, sols 0-4967, including the SPKMERGE `0000_2003`. PDS3 publishes no checksums, so all 26 SHA-256 values are pinned.
- Mars 2020: NASA PDS4 bundle `urn:nasa:pds:mars2020_spice`, `spice_kernels/spk/`. 17 kernels `m2020_surf_rover_loc_SSSS_EEEE_v1.bsp`, sols 0-1979. The PDS4 label MD5 and SHA-256 are pinned for each.
- Downloaded kernel bytes: 16,627,712 (16,751,831 bytes with labels).
- License: NASA science data policy (https://science.data.nasa.gov/about/license). Data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data", are CC0 unless marked otherwise, and the kernels are unmarked.
- NAIF rules (https://naif.jpl.nasa.gov/naif/rules.html): kernels "may be downloaded and used by anyone", and "No fees or licensing are required".

## Shape and conversion

- **Natural record:** one SPK kernel, i.e. one sample.
- **Decoding:** a pure-stdlib DAF reader reads LOCFMT per file. MSL files are BIG-IEEE throughout; M2020 files are BIG-IEEE for sols 0-299 and LTL-IEEE after.
- **Segment selection:** the reader walks the full summary chain and selects every segment whose target is the rover (-76 or -168). Each must be centre 499, frame 10014, type 9. The 32/10/1 kernels with 1, 2 and 5 such segments are all pinned in `segments.tsv`.
- **Checks:**
  - the type-9 layout (length equation, non-decreasing epochs, epoch directory, degree 1);
  - zero velocities;
  - radius between 3300 and 3450 km;
  - exact abutment, with the shared boundary state stored in both segments.
- **Emitted value:** state word 1 (X, km), copied bit-exactly (byte swap only), rover segments in time order, with no deduplication.
- **Excluded:** site segments, Y and Z (symmetric siblings), velocities (all zero) and epochs.
- **Provenance:** the kernel comments confirm that NAIF's `msl/m2020_rover_loc2spk.pl` ran MKSPK on STATES in metres from the OPGS PLACES `localized_interp` view. That is why values sit on a 1e-9 km lattice, and why every stop appears as a start/end pair of identical states.

## Accepted output

| Series | Samples | Values | Bytes | Median values | Distinct | Top-value fraction | X range (km) |
|---|---|---|---|---|---|---|---|
| `msl_rover_position_x_f64` | 26 | 99,849 | 798,792 | 2,104.5 | 47,863 | 0.0043 | -2490.158667 to -2486.023248 |
| `m2020_rover_position_x_f64` | 17 | 61,500 | 492,000 | 3,366 | 34,098 | 0.0003 | 698.391446 to 712.154125 |

- Total: 43 samples, 161,349 values, 1,290,792 bytes.
- Sample sizes: minimum 541 values, median 2,421, maximum 45,403 (SPKMERGE `0000_2003`, 5 segments). 5 of the 43 natural records hold fewer than 1,000 values.
- Aggregate SHA-256 of the samples in sorted-path order: `b29dd53571deb325fe373c6d8ded08b7327f3540667178af3af48031a749a8ce`
- Strict v2 (driver):
  - MSL: STRONG, best_bf 3.78 (`zl.tokenize_numeric`), gap -7.05%, nearest `tr_train:csb_vessel_track_lonlat_f64` at fdist 0.595.
  - M2020: best_bf 3.09 (`zl.range_pack`), gap -4.73%, nearest `heasarc_nustar_mast_aspect_metrology_f64:mast_t_fbob_y_mm_f64` at fdist 0.497.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- The material is small (1.29 MB), but it is the entire documented population of both archives.
- About half the values are exact repeats of the previous value (stop start/end pairs), which is native to the kernels.
- The README table describes the M2020 X range as "about 699 to 702 km", but the realized range is 698.39 to 712.15 km. The manifest and verify.sh carry the correct bounds. The candidate card's "1e-10 km lattice" is also wrong: the manifest's 1e-9 km is correct.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`, run by me: passes. Its independent re-decode matches all 43 sample files byte for byte, and the SHA-256 and MD5 pins hold.
- Bytes (struct scripts under `/tmp/autocollect/<id>/`):
  - per-sample ranges, distinct counts and step sizes all checked;
  - all values fit a 1e-9 km decimal lattice, and none is float32-exact (so the width is honest);
  - run lengths are dominated by 2;
  - consecutive kernels share at most 139 X values, so there is no cross-sample duplication.
- Provenance: I read the DAF comment areas of one MSL and one M2020 kernel (MKSPK setup, metres, type 9, degree 1, PLACES `localized_interp`).
- Build isolation: grep confirms no network calls in `build.sh` or the scripts it runs.
- Rights: I opened both license pages myself (the quotes are above).
- Novelty:
  - `novelty.py --url/--terms`, run through a scratch wrapper because the tool crashes on a malformed URL inside another recipe: no prior rover-localization material.
  - `--type/--instrument/--archive`: 0 matches.
  - `--vocabulary`: 10 `trajectory_positions` families, hence `new_content_same_modality`.
- Size precedent: `reports/accepted_recipe_audit.tsv` lists accepted recipes of 0.9-1.4 MB (csiro_ppta_dr3 TOA f64, bitcoin output amounts i64).
