# EMPIAR RELION refinement particle Euler angles float64 development

## Outcome

Accepted `empiar_relion_refine3d_particle_euler_angles_f64`. The recipe holds the per-particle 3-D orientation estimates (ZYZ Euler angles `_rlnAngleRot`, `_rlnAngleTilt`, `_rlnAnglePsi`, in degrees) that RELION's expectation-maximisation refinement assigned to cryo-EM particle images. They come from 25 deposited particle tables (STAR files) in 22 EMPIAR entries.

No other local, staging or downstream family holds cryo-EM particle orientations. Orientation-angle material already exists elsewhere: NIST EBSD Euler-angle rasters at 32 bits and MRO attitude quaternions at 64 bits. This recipe is therefore a new quantity from an archive already in the corpus (EMPIAR images and detector frames), not a new modality. The zlsim breadth gate measured OK; psi is nearest to the MINFLUX localizations at distance 0.055 with loss 0.46.

## Source and rights

- **Source:** official EMPIAR archive, `https://ftp.ebi.ac.uk/empiar/world_availability/<entry>/data/...`, 25 files from 22 entries released 2020-11 to 2025-12. One file (12450) was re-curated on 2026-10-02.
- **Pinning:** the files are pinned in `scripts/star_files.tsv` by exact size, Last-Modified, SHA-256 of the first 64 KiB and whole-file SHA-256. They total 2,964,351,324 bytes and range from 20,689,931 to 335,532,268 bytes per file.
- **License:** CC0. The EMPIAR FAQ states: "All data in EMPIAR is freely and publicly available to the global community under the CC0 license". `download.sh` re-checks this sentence at download time; EMPIAR serves it only to a non-default User-Agent. The same evidence backs the accepted recipe `empiar_10017_falcon_integrated_micrograph_f32`.
- **Safety:** the particles are purified macromolecules. Image and micrograph path strings are parsed for token counting only and never emitted.

## Shape and conversion

Each natural record is one deposited RELION refinement particle table. The recipe takes the single `loop_` that carries all three angle labels: `data_particles` for RELION ≥ 3.1, or the bare `data_` block for RELION ≤ 3.0; `data_optics` is skipped.

- Column positions come from each file's own header.
- The token count of every row must equal the label count; any malformed row is fatal.
- Each token goes through `float()` and is written as `<d`. Values stay in file row order.
- Each file gives one sample per angle, so there are three series of 25 samples.

Inclusion rules:

- Each file must pass a tilt float32 round-trip guard: fewer than 50 % of tilt tokens may survive a float32 round trip at printed decimals. This rejects float32-sourced cryoSPARC/pyem exports.
- Excluded: helical refinements, subtomogram tables, files with −999 placeholders, the mixed-export study 13104–13106, and redundant re-refinements or iterations of a particle set already kept.
- 10641 was dropped after download because its coarse HEALPix order-4 grid fails the pre-declared rule of at least 5,000 distinct values per sample.

## Accepted output

| | Value |
|---|---|
| Series | `angle_rot_f64`, `angle_tilt_f64`, `angle_psi_f64` (primary, float64 LE, IEEE-754) |
| Samples | 25 per series, 75 total |
| Particles (values per series) | 6,010,653 |
| Primary values | 18,031,959 |
| Primary bytes | 144,255,672 (48,085,224 per series) |
| Sample sizes | min 58,577, median 123,413, max 739,042 values |
| Download | 2,964,351,324 bytes of STAR text plus the 44,045-byte FAQ page |
| Tilt guard (share of tilt tokens float32-reproducible, per file) | 0.128–0.231 |
| Float32-reproducible at printed precision (share of tokens, per file) | tilt 12.8–23.1 %, psi 25.1–59.3 %, rot 6.9–89.6 % |
| Bitwise float32-exact stored values | ≤ 0.16 % in every sample |
| Distinct (rot, tilt) pairs per row | 0.020 (10714) to 0.791 (11559) |
| Largest single-value share | 0.42 % (12875 prepore rot) |

## Judge checks

- **Gate:** `tools/autocollect/gate.py` PASS, no warnings (values=18,031,959, median=123,413, widths=[64]).
- **Verify:** `verify.sh` re-run by the judge passed: 25 files, 75 samples, byte-compared against the second Decimal-based reader.
- **Bytes:**
  - An independent stdlib parse of e10667, e12450 and e11573 matches every stored double (0 mismatches over more than 2,000,000 values, including 80 scientific-notation tokens). Little-endian byte order was confirmed from the hex.
  - Ranges are physical: rot and psi within [−180, 180], tilt within [0.32, 179.74].
  - Restricted ranges match specimen symmetry: 13110 is a D6 dodecamer, 11570–11574 have rot within ±37, and 11559 is a carboxysome shell with tilt 58–122.
- **Generation process:**
  - All 25 files carry relion_refine output columns (`_rlnLogLikeliContribution`, `_rlnMaxValueProbDistribution`, `_rlnNrOfSignificantSamples`).
  - All 25 show discrete HEALPix (rot, tilt) repeats, which continuous cryoSPARC poses would not. The angles were therefore assigned by RELION, including files with cryoSPARC-style names (11572 J158, 12875 j913/j459).
- **Duplicates:**
  - No (rot, tilt, psi) triplet is shared between any two files, including the correlated pairs 10975 ds0/ds1, 12272 job1409/job1468, 12875 pore/prepore and 11570–11574.
  - Within 10401, 16.7 % of rows are consecutive duplicates. Only `_rlnImageName` differs, so the depositor extracted the same coordinates twice. This is source content and is kept.
- **Print format (documentation correction):** a tabulation of the token decimals by sign in every file shows that RELION 3.x–5.x writes non-negative angles with 6 decimals and negative angles with 5, at any magnitude (for example `123.298728` but `-17.12356`). 10667 (RELION ≤ 3.0, no version tag) writes 6 decimals for both signs. The recipe's README and manifest instead attribute the 5-decimal tokens to magnitude ≥ 100 in a 12-character field; that explanation is wrong. The measured width statistics are unaffected. Tilt is always non-negative, so it always keeps 6 decimals, which is why it needs float64 most.
- **Rights:** the CC0 sentence was confirmed in context in the downloaded FAQ ("Under what license is EMPIAR data available?").
- **Novelty:** `novelty.py --url https://ftp.ebi.ac.uk/empiar/world_availability/` matches only EMPIAR image and detector families. `--type cryoem_particle_orientation --instrument relion_3d_refine_star_particle_tables` returns 0 matches. The vocabulary already lists `crystal_orientation_map` (EBSD, f32) and `spacecraft_attitude` (f64), so the novelty is labelled new_quantity.
- **Breadth (driver-measured zlsim):** OK. Nearest neighbours: rot to `sensorless_drive_diagnosis_uci:sdd_feat_008` at 0.069, tilt to `mast_kepler_fgs_guide_star_centroid_f64` at 0.068, psi to `bia_sbiad608_minflux_kinesin_localization_xy_f64` at 0.055 with loss 0.46.
