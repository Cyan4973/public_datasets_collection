# DANDI:001851 free-flight Drosophila wing and body kinematics float64 development

## Outcome

Accepted `dandi_001851_fly_freeflight_wing_body_kinematics_f64` from the published, immutable DANDI:001851 version 0.260521.0237. The dataset is "A multi-muscular, redundant strategy for free-flight roll stability behavioral data archive" by Ludlow, Whitehead, Teoh and Cohen (Cornell).

Each trial films a freely flying fruit fly with three orthogonal 8000 fps high-speed cameras around a magnetic or optogenetic roll perturbation. The Cohen lab's hull reconstruction gives three Euler angles per wing (stroke, deviation, pitch) and the body's roll, pitch and yaw for every frame, all in degrees.

This is the first insect-flight kinematics material in the corpus (`new_quantity`). The nearest local relatives are `dandi_000013_whisker_base_angle_f64` (1 kHz video-tracked mouse whisker angle) and the mocap marker families. There is no comparable family downstream at any width.

The recipe passed on its first judge pass. The builder had already fixed a duplicate-sample stop (see "Shape and conversion").

## Source and rights

- Source: DANDI Archive dandiset 001851, version 0.260521.0237 (DOI 10.48324/dandi.001851/0.260521.0237).
- Listing: 1,663 assets, 866 trial NWB files plus 797 `.mp4` videos.
- Fetched: only the 866 NWB files, 268,161,831 bytes, 270,592-310,776 bytes each. Each is pinned in `assets.tsv` by asset id, blob id, size, sha2-256 and dandi-etag. The 34.5 GB of video is never fetched.
- License: CC BY 4.0. The version record states `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`. The citation is preserved verbatim. `download.sh` re-checks identifier, version, name, license, access and citation on every run.
- Safety: laboratory *Drosophila melanogaster* behaviour, no personal data.

## Shape and conversion

Each natural record is one flight trial, that is, one NWB file.

Per trial, the recipe reads `/acquisition/WingAngles` and `/acquisition/BodyOrientation` (CompassDirection) with the repository's accepted pure-stdlib reader `datasets/dandi_000013_whisker_base_angle_f64/scripts/nwb_hdf5.py`, imported unchanged. It inflates each SpatialSeries `data` chunk (one deflate chunk of N `H5T_IEEE_F64LE` values) and writes two samples:

- `wing_angles_deg_f64`: channel-major `[6, N]` in the order LeftWingStroke, LeftWingDeviation, LeftWingPitch, RightWingStroke, RightWingDeviation, RightWingPitch.
- `body_orientation_deg_f64`: channel-major `[3, N]` in the order BodyRoll, BodyPitch, BodyYaw.

Values are not rounded, re-signed, unwrapped or filled.

The shared timestamps sit on an exact 1/8000 s grid within −10..+40 ms. They are validated and used only for index fields. The OptogeneticSeries (constant laser power) is excluded.

The structure checks are strict: member sets, descriptions, unit, conversion and offset, dtype, deflate-only filter, and byte-identical timestamps across all 9 channels. Any deviation is fatal.

**Upstream duplicates.** The pinned version publishes 69 trials twice, in the same `sub-fly-<date>-<NNN>/` folder under two driver-line labels:

| driver-line pair | trials |
|---|---|
| SS010162 / SS37246 | 47 |
| SS37246 / SS41039 | 21 |
| SS37246 / SS98650 | 1 |

Both files of a pair have byte-identical wing and body series.

- The first file in path order is kept and its twin is skipped.
- Skipped files are listed in `ingest_stats.json`, and each kept row names its twin in `duplicate_source_paths`.
- A partial or cross-folder duplicate is fatal.

866 − 69 = 797, which equals the number of companion videos.

## Accepted output

| series | samples | values | bytes | min / median / max values |
|---|---|---|---|---|
| `wing_angles_deg_f64` | 797 | 1,882,194 | 15,057,552 | 198 / 2,406 / 2,406 |
| `body_orientation_deg_f64` | 797 | 941,097 | 7,528,776 | 99 / 1,203 / 1,203 |

- Total primary: 1,594 samples, 2,823,291 values, 22,586,328 bytes. The gate median is 1,203 values.
- Trial lengths: 730 trials have 401 frames. The other 67 cover 55 lengths from 33 to 399 frames; these are truncated tracking windows (33 frames run +36..+40 ms, 79 frames run −10..−0.25 ms).
- NaN: 0. Float32-exact values: 0. Excluded trials: 0.
- Sessions by year: 2014: 15, 2018: 81, 2019: 323, 2021: 151, 2024: 212, 2025: 15.
- Channel ranges (deg): stroke −194..298, deviation −209..115, pitch −57..402, body roll −372..138, body pitch −30..152, body yaw −261..361.
- 11 of 7,794 traces are stored unwrapped past ±360°. They are kept under a ±720° fatal limit.
- Breadth (driver zlsim): OK.
  - `body_orientation_deg_f64` is novel: nearest `hf_coilstellaration regcoil_coil_curvatures_f64`, distance 0.0545, loss 0.249.
  - `wing_angles_deg_f64` is individually redundant with the same family (distance 0.041, loss 0.0099; near-incompressible full-mantissa doubles, own ratio about 1.21). It is kept beside the novel series per precedent.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/dandi_001851_fly_freeflight_wing_body_kinematics_f64` gave PASS with no warnings.
- **Verify:** `bash staging/.../verify.sh` reported "verify ok" in 4.7 s: 866 trials, 0 excluded, 69 upstream duplicates, 0 NaN, totals equal to the manifest. The self-test passed its 13 corruption-rejection cases on both parsers.
- **Third-parser check:** a container-agnostic scan of raw zlib streams in 6 NWB files (4 random plus the 33- and 79-frame trials) found 19 streams each. All 9 channels of each sample matched a stream byte for byte.
- **Byte statistics:**
  - Trailing-zero mantissa bits are geometric (48% / 26% / 13% for 0 / 1 / 2). There are 0 float32-exact values, and none is float32-exact even after conversion to radians, so float64 is honest.
  - All 2,823,291 values are distinct within and across samples. Channel-mean fingerprints have no collisions, so there is no hidden near-duplicate.
  - The right-stroke period is 35.2 frames, about 227 Hz.
  - Smoothness metrics match across all six session years: wing d2/d1 0.12-0.17, body roll d3/d1 about 0.001. This supports a single generation process.
- **Sign quirk:** 57 trials, exactly the trials of 17 GtACR1 session dates in 2021-2025, store LeftWingStroke as a pure mirror (L/R correlation −0.98, L+R ≈ 0). Keeping it as stored is correct, since re-signing would be a local remap. The manifest's representation_notes calls this "one probed trial". That minor documentation understatement was not worth a repair.
- **Rights:** I fetched the live version record myself. It matches the cached one: CC-BY-4.0, OpenAccess, pinned citation. The dandiset record shows OPEN and a Valid published version. No script contains credentials, and the build and verify paths make no network calls.
- **Novelty:** `novelty.py --url https://dandiarchive.org/dandiset/001851` matches only this recipe. Term searches hit only BBBC007 microscopy. The type/instrument/archive check gives 0/0/0. No downstream hits.
