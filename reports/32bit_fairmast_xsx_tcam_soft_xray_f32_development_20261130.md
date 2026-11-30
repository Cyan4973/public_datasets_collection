# FAIR-MAST tangential soft X-ray camera float32 development

## Outcome

Accepted `fairmast_xsx_tcam_soft_xray_f32` from the UKAEA FAIR-MAST level-1
Zarr archive, after one repair cycle.

This family is distinct from the accepted `fairmast_rgb_bremsstrahlung_camera_u16`.
That recipe holds visible-light fast-camera movies (2D uint16 frames). This one
holds the 18-chord tangential soft X-ray photodiode array (`xsx/tcam`): a
multichannel fast time series of line-integrated plasma soft X-ray emission,
in volts, sampled every 2 us over the whole discharge. Novelty kind: new
quantity from a source already in the corpus.

The repair cycle fixed a single homogeneity defect. The first build mixed
three early-2010 shots (24013, 24129, 24312) into the family. Those shots used
a halved digitizer range: step about 2.4e-6 V, full scale about 0.078 V. The
other 37 shots used about 4.8e-6 V and 0.158 V. The recipe is now pinned to
one tick lattice: the range starts at shot 25500, discovery has a step guard,
and build and verify enforce the step band.

## Source and rights

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/xsx/tcam/`
  (public S3-compatible bucket on the STFC Echo object store, anonymous GET)
- Objects: 1,040 pinned in `sources.tsv`. Per shot: `.zarray`, `.zattrs`
  and the 24 Blosc/LZ4 chunks. Size and MD5 are pinned for each object (the
  MD5 equals the S3 ETag).
- Download bytes: 724,187,823
- License: CC BY-SA 4.0

The FAIR-MAST site's License section says: "Except where otherwise noted, the
data hosted in the archive, the contents of the metadata database, and the
content of this site is licensed under a Creative Commons
Attribution-ShareAlike 4.0 International License." The `xsx/tcam` arrays are
data hosted in that archive. Citation: Jackson et al., SoftwareX 27 (2024);
IEEE TPS (2025), doi:10.1109/TPS.2025.3583419.

## Shape and conversion

Each natural record is the complete `xsx/tcam` array of one MAST discharge:
`[18, 300000]` `<f4`, chunks `[3, 75000]`, Blosc1 LZ4 with byte shuffle.
Decoding goes as follows:

- Each chunk is decoded with the pure-stdlib Blosc/LZ4 decoder from the
  accepted RGB recipe. It is unchanged, apart from added typesize-4 self-tests.
- Chunk `(r,c)` row `k` is placed at chord `r*3+k`, samples `c*75000` and on.
- The array is written as raw little-endian float32 in C order
  (channel, time).

Values are copied bit-for-bit: no requantisation, no trimming, no channel
selection.

The values are scaled 16-bit digitizer codes held in float32. Each chord sits
on a uniform lattice of about 4.75e-6 to 4.83e-6 V. This float32 product is
the archive's only representation: the raw `acq196_*` arrays in the same
`xsx` group are also `<f4` volts, so no integer-code version exists. As in
`dandi_000020_patchseq_current_clamp_f32`, this is the native product, not a
local widening.

Selection (`discover.sh`):

- 2,665 shots are listed in [25500, 28500). 2,141 have `xsx/tcam`, and 2,138
  have the pinned layout.
- These are split into 40 windows of equal rank width. In each window the
  first shot is taken that passes all of these checks: attributes, the
  complete 24-chunk set, Blosc headers, a plasma signal on core chord 9
  (≥ 10 mV peak-to-peak), 18 live chords, and every chord step within
  4.5e-6 to 5.1e-6 V.
- 17 no-plasma shots were skipped. No shot failed the step guard, and every
  window yielded a shot.

Two blocks are excluded:

- Shots from 28500 on, because chord 6 is stuck at the rail.
- The early-2010 halved-range block.

## Accepted output

- Primary samples: 40 (shots 25605-28300, one per window)
- Values per sample: 5,400,000 (18 x 300,000); bytes per sample: 21,600,000
- Primary values: 216,000,000
- Primary bytes: 864,000,000
- Value range: -0.15634 to +0.15831 V (both digitizer rails are reached)
- Chord lattice steps: 4.751849e-6 to 4.825214e-6 V. Maximum lattice
  deviation is 0.0128 steps by the build method and at most 0.0019 by the
  verify method.
- Distinct values per shot: 30,195 to 295,678. The least-varied chord in each
  shot still has 404 to 981 distinct values.
- `core_quiet_fraction` (min / median / max): 0.157 / 0.525 / 0.885.
  Pre- and post-plasma noise is kept as part of the natural record.
- Saturation: shot 26859 has chord 10 at the rail for 6.7093% of its
  samples, with a longest constant run of 5,553 samples. Every other shot has
  a rail fraction of 3e-5 or less and a longest run of 6 or less. Saturated
  samples are kept.
- Chord 1's baseline rms is 10.4x to 11.6x that of chords 0 and 2 in every
  shot. It is on the same lattice step and is kept as an instrument trait.
- Aggregate decoded SHA-256:
  `d250a12b7ce26d7701d059cd65bcb73019db0609cbe508f0cd0e3ff974401d73`
- zlsim breadth: OK. The nearest family is `zenodo_lodopab_ct_sinograms_f32`
  at distance 0.0742. `noaa_goes16_xrs_1s_flux_f32` (XRS-A) is at distance
  0.0852 with loss 0.0197; it is close on compression but not on statistics.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- Ran `verify.sh` independently: exit 0 in 86.7 s. Every sample
  byte-matches a pure-Python LZ4 re-decode with separate placement code. The
  run confirms 0 half-step shots, chord steps of 4.7518e-6 to 4.8252e-6 V,
  and manifest totals of 40 samples and 864,000,000 bytes. The build and
  verify paths contain no network calls.
- MD5 spot-check of 40 random downloaded objects against `sources.tsv`:
  0 mismatches. The download dir holds exactly the 40 pinned shots
  (724,195,433 bytes on disk).
- Byte inspection with `array`/`struct` on shots 25605, 26417, 26859, 27480
  and 28300:
  - Values are physical: plasma emission of 1-30 mV over sub-mV baselines.
  - Float32 exponents span 2^-15 to 2^-4, and both signs occur.
  - No NaN, inf or fill (mode share 0.0044).
- Independent lattice fit on every 4th shot, all chords: worst deviation
  0.0016 steps, and code spans of at most 65,535, i.e. 16-bit codes.
- Per-chord signal-to-baseline across all 40 shots: chords 0-15 carry
  plasma signal. Chords 16 and 17, the outermost lines of sight, stay at the
  noise floor in every shot (median shift 0.1-0.2 sigma). They are live,
  non-degenerate traces with 475+ distinct values, and they are kept as part
  of the published array. The README does not state this; it is recorded
  here.
- Width honesty: probed `level1/shots/27480.zarr/xsx/`. The raw
  `acq196_147_96` is `<f4` V too, so the archive has no integer-code
  version.
- License: read the live FAIR-MAST License section myself. CC BY-SA 4.0
  covers the archive data.
- Novelty: `novelty.py --url`/`--terms`/`--type`/`--instrument`/`--archive`/`--vocabulary`
  find only the accepted FAIR-MAST RGB camera (u16, different diagnostic),
  plus unrelated term collisions. No tokamak time-series family exists
  locally or downstream. The card's `new_modality` claim is downgraded to
  `new_quantity`.
