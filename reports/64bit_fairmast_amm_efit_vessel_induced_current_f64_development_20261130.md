# FAIR-MAST EFIT wall-model induced passive-structure currents (amm) float64 development

## Outcome

Accepted `fairmast_amm_efit_vessel_induced_current_f64` from the UKAEA FAIR-MAST level-1 Zarr archive.

This is the fourth FAIR-MAST family, and it is a different material from the other three:
- `fairmast_rba_photron_fast_camera_u8` and `fairmast_rgb_bremsstrahlung_camera_u16` are camera movies.
- `fairmast_xsx_tcam_soft_xray_f32` is soft-X-ray photodiode voltages on an ADC lattice.

This recipe collects the `amm` IDA3 signal group: the output of EFIT's wall (circuit) model, i.e. the toroidal eddy currents that the measured coil currents induce in MAST's vacuum vessel and passive structure. These are smooth, full-mantissa model-computed doubles, archived natively as `<f8`. They are the first tokamak passive-structure current or equilibrium-input family at any width.

## Source and rights

- Source: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/amm/`, anonymous HTTPS, documented at https://ukaea.github.io/fair-mast/.
- Group attributes: `name=amm`, `format=IDA3`, `signal_type=Analysed`, `file_name=ammNNNN.NN`, description "Output from EFIT's wall model: calculated induced currents in toroidal vessel elements for input to EFIT".
- Pinned objects: 5,450 (109 per shot), with size and S3-ETag MD5 each in `sources.tsv`; 390,627,360 bytes in total.
- License: CC BY-SA 4.0. The FAIR-MAST License section says: "Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License."
  - This is the same basis as the three accepted FAIR-MAST recipes.
  - Share-alike and attribution obligations are documented in the README.

## Shape and conversion

Each natural record is one shot's amm IDA3 file. A sample is the whole group as one channel-major `(78, n_time)` little-endian float64 array.

**Channels.** The 21 element arrays come in fixed alphabetical order: botcol, endcrown_l/u, incon[10], lhorw[6], mid[12], P2 armour and divertor plates (10 single channels), ring[10], rodgr[12], topcol, uhorw[6], vertw[8].

**Decoding.**
- Chunks are Blosc1 frames (LZ4, byte shuffle, typesize 8).
- The decoder is a copy of the accepted `fairmast_xsx_tcam` decoder with the decode path unchanged; only the self-test cases differ.
- The values are copied bit-for-bit.

**Trimming.**
- EFIT computes only up to `amm/tcutoff`, and every value after it is exactly +0.0.
- Each channel keeps indices 0..i_cut, with i_cut = round((tcutoff − t0)/0.0002). The nominal grid is used because the float32 time base drifts by about 0.4 ms near the cut-off.
- 62,255,544 tail zeros were removed, and verify confirms every removed byte is 0x00.
- Index 0 of each channel is the model's 0.0 initial condition and is kept as part of the native record.

**Excluded from the primary series.** `time`, `tcutoff`, `tolerance`, `substeps`, `passnumber` and the `*_channel` arrays.

**Selection.**
- Of 1,580 amm shots, 438 have tcutoff = 0 (the model was not run) and 2 have a cut-off below 0.2 s.
- The remaining 1,140 shots (28593–30471) are split into 50 equal-rank windows.
- The first shot of each window passed every metadata and data check, so no shot was skipped and no amplitude filter was applied.

## Accepted output

| Item | Value |
|---|---|
| Samples | 50 (shots 28593–30447) |
| Primary values | 54,744,456 |
| Primary bytes | 437,955,648 |
| Sample size | 861,744 to 1,173,978 values; median 1,099,254 |
| n_time | 11,048 to 15,051 |
| Global range | −25.9086 to 23.7004 kA |
| Zero values | 3,900 (78 per shot, all at t0) |
| Time origin | −2.0000 s in 49 shots, −1.9999 s in shot 28593 |
| Download | 390,627,360 bytes in 5,450 objects |
| zlsim | OK; nearest `downstream:nasa_gravity_harmonics_f64` at 0.0596 |

## Judge checks

**Mechanics and reproducibility**
- `gate.py staging/<id>` passes with no warnings.
- I re-ran `verify.sh` myself and it exited 0 with "verify ok samples=50 bytes=437955648".
  - It re-decodes through the pure-Python LZ4 path.
  - It uses its own trim and placement code and does not import `amm_common.py`.
  - It byte-compares every sample and checks the zero tail.
- `build.sh` and `verify.sh` read only `.data/downloads`; there is no network I/O in either.
- The `blosc_lz4.py` diff against the accepted copy adds only typesize-8 self-test cases.

**Bytes**, inspected with `array('d')` and `struct` on shots 28593, 28943 and 29724:
- Float32-exact share is 0.00007–0.00009, and those values are exactly the t0 zeros.
- The low mantissa byte covers all 256 values about uniformly, and binary exponents run from 2^-33 to 2^5. These are genuine doubles, not widened float32.
- Each shot has a quiet pre-charge (rms 0.001–0.006 kA, non-zero), then the plasma phase at several kA, then a decay.
- There are no NaNs and no exact duplicate channel hashes within a shot or across all 3,900 channels.
- High inter-channel correlation in the centre column is physical, not duplication.

**Selection**
- `selected_shots.tsv` is internally consistent: the windows are non-overlapping, every selected shot is the first of its window, and n_keep matches tcutoff and t0 for all 50 shots.
- Live probes agree with it: 28450 has no amm (404), 28600 has tcutoff 0 and is excluded, and 28749 is eligible and sits in window 0.

**Rights**
- I fetched the FAIR-MAST License section and it covers "the data hosted in the archive", with no noted exception.
- There are no credentials and no personal data.

**Novelty**
- `novelty.py --url` matches only the three FAIR-MAST siblings, which are other IDA groups, widths and quantities.
- The terms amm, efit, eddy and passive and the type and instrument keys find nothing comparable locally or downstream, so the label is `new_quantity`.

**Accepted caveats**
- The data are model output (`signal_type` Analysed), but they are the native archived IDA3 product with no local derivation.
- Three shots have low amplitude; they are kept, which avoids cherry-picking.
- The archive's channel descriptions have copy-paste quirks; they are kept verbatim, and the recipe orders channels by array name.
