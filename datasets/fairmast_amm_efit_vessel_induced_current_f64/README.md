# FAIR-MAST EFIT wall-model induced passive-structure currents (amm), float64

Each sample is the whole **amm** IDA3 signal group of one MAST tokamak discharge, from
the UKAEA FAIR-MAST level-1 Zarr archive. amm holds the output of EFIT's wall model:
"calculated induced currents in toroidal vessel elements for input to EFIT". These are
the toroidal eddy currents (kA) that the measured coil currents induce in the vacuum
vessel and passive structure. They are computed every 0.2 ms from t = -2 s, during the
coil pre-charge, up to the shot's EFIT cut-off time.

The format of one sample:
- 78 channels × n_time samples, channel-major, native little-endian float64, copied
  bit-for-bit.
- The 78 channels are the 21 element arrays in a fixed alphabetical order.
- n_time = i_cut + 1, where i_cut is the stored cut-off `amm/tcutoff` on the 0.2 ms
  grid. n_time is 11,048 to 15,051 in the selected shots.

## Source and license

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/amm/`. This is a
  public S3-compatible bucket with anonymous GET, documented at
  https://ukaea.github.io/fair-mast/.
- License: CC BY-SA 4.0. The License section of the site says: "Except where otherwise
  noted, the data hosted in the archive, the contents of the metadata database, and the
  content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0
  International License."
  - The accepted `fairmast_rgb_bremsstrahlung_camera_u16`,
    `fairmast_xsx_tcam_soft_xray_f32` and `fairmast_rba_photron_fast_camera_u8` use the
    same archive and the same license.
  - **Share-alike** applies: redistributed samples or derivatives must stay under CC
    BY-SA 4.0 and attribute UKAEA / FAIR-MAST.
  - Cite Jackson et al., SoftwareX 27 (2024), and IEEE TPS 2025,
    doi:10.1109/TPS.2025.3583419.
- Product status: the group `.zattrs` reads `signal_type: "Analysed"`, `format: "IDA3"`,
  `file_name: "ammNNNN.NN"` and `quality: "Not Checked"`.
  - This is model output, not a raw sensor. It is the archived native IDA3 product
    exactly as MAST's analysis chain stored it (`<f8` in the IDA file and in Zarr).
  - The recipe does no local derivation, resampling or widening.
  - FAIR-MAST level 2 also carries these currents (`pf_passive/*`), but resampled
    inside a widened pipeline, so it is not used here.

## The 78 channels

| array | channels | element (archive `channel_descriptions`) |
|---|---|---|
| botcol | 1 | Bottom of centre column, R=0.24 Z=2.03 |
| endcrown_l, endcrown_u | 1 + 1 | Lower / upper centre column end crown, R=0.16 Z=+2.46 / -2.46 |
| incon | 10 | Centre column inconel, R=0.17-0.18, Z=+1.80..-1.80 |
| lhorw | 6 | Lower horizontal wall, R=0.29-2.04, Z=-2.21 |
| mid | 12 | MAST Improved Divertor (MID) structure, R=0.79-1.66, Z=+-1.9..2.0 |
| p2larm1-3, p2uarm1-3 | 3 + 3 | Armour for the lower / upper P2 coil, R=0.35-0.68 |
| p2ldivpl1-2, p2udivpl1-2 | 2 + 2 | Divertor plates of the lower / upper P2 coil, R=0.49, 0.62 |
| ring | 10 | Centre column ring, R=0.15, Z=+2.25..-2.25 |
| rodgr | 12 | Rod graphite, R=0.23, Z=+1.65..-1.65 |
| topcol | 1 | Top of centre column, R=0.24 Z=2.03 |
| uhorw | 6 | Upper horizontal wall, R=0.29-2.04, Z=2.21 |
| vertw | 8 | (Outer) vertical wall, R=2.01, Z=+1.82..-1.82 |

The archive descriptions carry a few copy-paste quirks, which are kept verbatim in
`layout.json`:
- `endcrown_l` ("Lower") sits at Z=+2.46 and `endcrown_u` ("Upper") at Z=-2.46;
- `botcol` and `topcol` both read R=0.24 Z=2.03;
- `p2udivpl1-2` are described as "Divertor plate for the lower P2 coil", with the
  lower-coil coordinates.

The recipe uses array names, not descriptions, for the channel order.

Channels follow the table order (alphabetical by array name). Inside an array they keep
the archive's row order. `layout.json` pins the exact descriptions with R and Z, plus
the shapes and chunking. All 50 shots match it.

Excluded from the primary series:
- `amm/time`: the float32 time base, used only to locate the cut-off;
- `amm/tcutoff` and `amm/tolerance`: scalars;
- `amm/substeps`: int32 integrator step counts;
- `amm/passnumber`;
- the `*_channel` index arrays.

## Trimming at the EFIT cut-off

Every array has shape [*, 30000] (t = -2 s to about 4 s). EFIT computes only up to
`amm/tcutoff`, and every value after it is exactly +0.0. In shot 30420 that zero tail is
54% of the array. The recipe keeps samples 0..i_cut only.

The time base `amm/time` is float32 and carries accumulated rounding drift. In shot
30420, t[13691] = 0.73865 s, while the nominal grid gives 0.7382 s, which is exactly
`tcutoff`. A rule of `time <= tcutoff` would therefore drop the last 2 computed samples.
The cut-off index is taken on the nominal grid instead:
- t0 is `time[0]` rounded to 0.1 ms. It is -2.0000 s in 49 shots and -1.9999 s in
  shot 28593; early-2012 shots use the half-step origin.
- i_cut = round((tcutoff - t0) / 0.0002). It must lie within 0.01 step of an integer.

In the calibration shots (28631, 28688, 30420), every channel is non-zero from index 1
through i_cut and exactly zero from i_cut+1 on. Index 0, the initial condition, is 0.0.
Build and verify enforce the following:
- no NaN or inf anywhere in the full arrays;
- every value past i_cut is +0.0 (verify checks that every tail byte is 0);
- at least 90% of the channels are non-zero at i_cut, so the kept span ends on computed
  values;
- at most 1% exact zeros per channel inside the kept span;
- at least 1000 distinct values per channel.

If tcutoff is 1.0 s or later, the kept span reaches the second column chunk (`*.1`).
That happens in 3 shots: 29687, 30141 and 30281. The recipe downloads every in-grid
chunk anyway, including the tiny all-zero ones of about 1.5 kB, so verify can check the
complete tail.

## Homogeneity and selection

One generation process (the EFIT wall/circuit model), one quantity (induced toroidal
current per passive element), one unit (kA), one 0.2 ms grid, one array layout and one
era (shots 28593-30447, the 2012-2013 campaigns). The values are full-mantissa doubles
with no tick lattice. In the calibration shots every kept value of a channel is
distinct.

Magnitudes vary:
- by element: the centre-column inconel reaches about 10-20 kA, the centre-column rings stay under about 0.06 kA;
- by shot: the peak |incon| over rows 0-2, read from discovery's chunk `incon/0.0`, is
  0.57 kA in shot 28593, 1.2 kA in 28943 and 3.3 kA in 28875. The other 47 shots lie
  between about 11 and 20.6 kA, with a median of 12.8 kA.

The low-amplitude shots are kept: they come from the same model, driven by smaller coil
currents. There is no amplitude filter, so there is no cherry-picking.

`discover.sh` documents the selection. It uses metadata probes plus about 0.3-0.6 MB of
chunk data per tried shot:
1. Of the 2,102 listed shots in [28000, 30474), 1,580 have amm. None below 28412 do.
2. 438 of those carry tcutoff = 0: the wall model was not run and the arrays are empty.
   2 others have a cut-off below 0.2 s. The remaining 1,140 shots (28593-30471) are
   eligible.
3. The eligible shots are split into 50 windows of equal rank width. In each window the
   first shot (ascending) is taken that meets all of the following:
   - every pinned object is listed with a plain-MD5 ETag;
   - its metadata equals `layout.json`;
   - its time base is the 0.2 ms grid, with tcutoff on that grid;
   - incon rows 0-2 pass the data checks above;
   - every first-column chunk holds at least 3 compressed bytes per computed value
     (all-zero chunks are about 1.5 kB).

The first shot of every window passed, so no shot was skipped. The tcutoff = 0 shots,
excluded before windowing, are the ones where the model was not run. `selected_shots.tsv`
lists the 50 shots with their IDA file, t0, tcutoff and n_keep. `sources.tsv` pins all
5,450 objects (109 per shot, size and MD5), 390,627,360 bytes in total.

## Conversion

`scripts/blosc_lz4.py` is a copy of the decoder of the accepted
`fairmast_xsx_tcam_soft_xray_f32` recipe. The decode path is unchanged; this copy adds
typesize-8 float64 self-test cases, and both build and verify run the self-test. The
amm chunks are Blosc1 frames: header v2, LZ4, byte shuffle, typesize 8, one block per
chunk. Streams whose csize equals the raw size are stored raw.

`scripts/amm_common.py build` decodes the chunks with liblz4. It places row k of chunk
(r,c) at channel r*rows+k, dropping the padding rows of edge chunks, and samples
c*15000.. onward. It trims at i_cut, applies the checks, and writes
`samples/<id>/amm_efit_vessel_induced_current_f64/shot_NNNNN.bin`.
`scripts/verify_amm.py` is independent of `amm_common.py`:
- it uses the pure-Python LZ4 path;
- it has its own trim computation and its own column-chunk-wise placement;
- it byte-compares each sample and its sha256;
- it re-checks the zero tail and the zero, NaN and distinct policy, the index rows (min
  and max taken from the stored doubles), and the manifest totals.

## Realized scope

50 samples, one per shot (28593-30447). Each sample is 78 × n_time float64 values,
n_time 11,048-15,051. In total that is 54,744,456 values and 437,955,648 bytes. The
download is 390,627,360 bytes in 5,450 objects.

## Run

```bash
bash staging/fairmast_amm_efit_vessel_induced_current_f64/download.sh
bash staging/fairmast_amm_efit_vessel_induced_current_f64/build.sh
bash staging/fairmast_amm_efit_vessel_induced_current_f64/verify.sh
```
