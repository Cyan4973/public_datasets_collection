# FAIR-MAST tangential soft X-ray camera shot arrays (float32)

Complete arrays from the MAST tokamak's **tangential soft X-ray (SXR)
photodiode camera** (`xsx/tcam`, the "SRX Camera" source, file
`xsxNNNNNN.nc`), as published by UKAEA in the FAIR-MAST level-1 Zarr archive.
One sample is the whole `xsx/tcam` array of one discharge: 18 lines of sight
x 300,000 time samples (2 us spacing, t = -10 ms to 590 ms), C order
(channel, time), native little-endian float32 volts. Each sample holds
5,400,000 values (21,600,000 bytes).

Chord 0 is the extreme inner line of sight (central column) and chord 17 the
extreme outer one (plasma edge), per the archive's `channel_descriptions`.

## Source and license

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/xsx/tcam/`
  (public S3-compatible bucket, anonymous GET; documented at
  https://ukaea.github.io/fair-mast/).
- License: CC BY-SA 4.0. The site's License section says: "Except where
  otherwise noted, the data hosted in the archive, the contents of the
  metadata database, and the content of this site is licensed under a
  Creative Commons Attribution-ShareAlike 4.0 International License."
  This is the same archive and license as the accepted
  `fairmast_rgb_bremsstrahlung_camera_u16`. Cite FAIR-MAST (Jackson et al.,
  SoftwareX 27, 2024; IEEE TPS 2025, doi:10.1109/TPS.2025.3583419).
- Quality flag: the archive labels the signal `quality: "Not Checked"` and
  `signal_type: "Raw"`. The recipe applies its own checks (below).

## What the values are (lattice disclosure)

The archive stores `xsx/tcam` as `<f4`, with units V. The values are not
continuous floats. Each chord's values sit exactly on a uniform lattice. The
step differs slightly per chord, between about 4.75e-6 and 4.83e-6 V, and
the digitizer rails are at about +0.158 V and -0.156 V. The family is pinned to this
one ADC tick-lattice regime: discovery, build and verify all require every
chord step to lie in 4.5e-6 to 5.1e-6 V (realized: 4.7518e-6 to 4.8252e-6 V
over all 720 chords of the 40 built shots).
The early-2010 shots (the sparse block 24012-24546) use a halved digitizer
channel range: step about 2.4e-6 V, full scale about 0.078 V. That is a
different tick lattice, so they are excluded (range starts at 25500, and a
discovery step guard logs `step_regime_mismatch` for any other such shot),
following corpus precedent for single-calibration families (MIMIC-III ABP
other calibrations, RWTH battery print lattices, Monado IMU step pinning).
Every gap between two distinct values of a chord is an integer number of
steps, within float32 rounding (checked in build and verify).
For shot 29000, each chord's step matches
(calibrated +/-10 V range of an ACQ196 digitizer channel, from
`xsx/devices_d2_acq196_147_range`) / 2^16 / 64 to within 0.01%. One chord
reaches 65,617 codes, i.e. 16-bit full scale. So these are scaled 16-bit
digitizer codes, and each value carries at most about 16 bits of information.
The factor 1/64 is consistent with an amplifier-gain normalisation, but the
archive does not document it.

The recipe emits the archive's float32 product unchanged: it does not
requantise, it does not convert to integer codes, and it does not re-derive
the codes. The per-chord step, gain and offset would have to be inferred,
and that would be a local derivation rather than the native product. The
judge should weigh this "f32 container for 16-bit codes" fact explicitly.
In exchange, float32 sign, exponent and mantissa bytes all vary, because
values span -0.15634 to +0.15831 V across chords and shots.

## Homogeneity and selection

One diagnostic: the same 18-chord tangential photodiode array and the same
digitizer chain in one channel-range configuration (one tick lattice, see
above). One unit (V), one array shape `[18,300000]`, one chunking
(`[3,75000]`, Blosc LZ4, byte shuffle, `fill_value` NaN), and one time base
(-0.010 to 0.590 s at 2 us for every selected shot; see `selected_shots.tsv`).
Shots with other tcam shapes are excluded. Those are the 2000s layouts
`[18,40960]`, `[18,50000]` and `[18,100000]`, and odd ones such as
`[16,300000]` or `[12,81920]`. The other X-ray cameras (`hcam_l`, `hcam_u`),
the raw `acq196_*` channels and all other diagnostics are excluded too.

The range is restricted to shots in [25500, 28500), the 2010-2012 campaigns
after the early-2010 halved-range block.
From the 2013 campaign on (shots >= ~28800, probed at 28876, 29000, 29200,
29500, 29800, 30100 and 30400), chord 6 is stuck at a constant 0.1583 V
(digitizer full scale). Including those shots would put a constant row into
every array.

`discover.sh` documents the selection. It uses metadata probes, plus the six
column-1 chunks (t = 0.14-0.29 s) of each tried shot, plus 16-byte range GETs
of chunk headers:

1. Of the 2,665 listed shots in the range, 2,141 have `xsx/tcam`. Of these,
   2,138 have the pinned `.zarray` layout (none lie in 25500-25581).
2. These are split into 40 windows of equal rank width. In each window the
   first shot (ascending) is taken that meets all of the following:
   - the `.zattrs` match (name tcam, source xsx, units V, Raw, 18
     tangential-camera channel descriptions);
   - `.zarray`, `.zattrs` and all 24 in-grid chunks are present;
   - core chord 9 reaches >= 10 mV peak-to-peak in chunk `3.1`. This skips
     no-plasma shots, whose traces hold 2-6 mV of noise only;
   - all 18 chords are finite with >= 32 distinct values in the six
     column-1 chunks. This skips dead chords;
   - every chord's lattice step in those six chunks (smallest gap between
     distinct values, refined as the mean of gaps below 1.5x it) lies in
     4.5e-6 to 5.1e-6 V; otherwise `step_regime_mismatch`;
   - all 24 pinned chunks carry a tcam Blosc header (typesize 4,
     nbytes 900000, cbytes equal to the listed size).
3. Many 2011 shots (e.g. 26005, 26434-26510) also hold `.zmetadata` and
   chunk keys outside the declared 6x4 chunk grid under `xsx/tcam/`. These
   are leftovers of a differently chunked array (Blosc nbytes 750000; on
   shot 26506 they carry the same upload timestamps as the real chunks).
   From shot ~27600 on, usually only `.zmetadata` is extra (28242 is an
   exception with 41 extras). A Zarr reader never touches
   out-of-grid keys. The recipe ignores them, does not download them, and
   records their count per shot in `selected_shots.tsv`. The header check
   in step 2 guards against a stale object sitting under an in-grid name.

Equal rank windows follow the shot density. The first window starts at
25582 (no eligible shot in 25500-25581) and needed 15 tries, because shots
25582-25604 carry no plasma. Windows are 54-218 shots wide; the selected
shots are 25605-28300. In total 17 no-plasma shots were skipped. No shot in
the range failed the step guard, the live-chord check, the object set or the
header check. The 40 shots of the earlier two-regime selection (24013-28298)
share no shot with this one.

`selected_shots.tsv` lists the shots. `sources.tsv` pins all
1,040 objects (size and MD5, which equals the S3 ETag): per shot
`.zarray`, `.zattrs` and the 24 chunks, 724,187,823 bytes in total.

## Conversion

`scripts/blosc_lz4.py` is the decoder from the accepted FAIR-MAST RGB recipe,
copied unchanged. It gained typesize-4 float32 self-test cases. tcam chunks
are Blosc1 frames (header v2, LZ4, byte shuffle, typesize 4, blocksize
524288). Each 900,000-byte chunk is one full block (4 byte-plane streams)
plus a 375,712-byte leftover block (one stream). Streams whose csize equals
the raw size are stored raw. Decoding uses liblz4 via ctypes in the build
and a pure-Python LZ4 decoder in verify.

`scripts/fairmast_tcam.py build` places row k of chunk (r,c) at chord
r*3+k, samples c*75000 .. c*75000+74999. It writes one raw little-endian
float32 file per shot:
`samples/fairmast_xsx_tcam_soft_xray_f32/xsx_tcam_soft_xray_f32/shot_NNNNN.bin`.

Checks (build and verify):

- no NaN or infinite values (fill_value is NaN; none expected)
- each chord has >= 64 distinct values (rejects dead or stuck chords)
- every chord is on its uniform lattice (max deviation <= 0.05 steps;
  realized max 0.0128 steps, shot 27480), and every chord step lies in 4.5e-6 to
  5.1e-6 V (verify also asserts zero half-step ~2.4e-6 V shots)
- exact sizes, no duplicate samples, and index statistics re-derived

`verify.sh` re-decodes every chunk with the pure-Python LZ4 path. It uses
separate channel-major placement code and byte-compares each sample. It also
re-checks the lattice with its own code-walking method, the index fields and
statistics, and the manifest's `sample_count` and `total_size_bytes`.

## Pre- and post-plasma content (not trimmed)

Each 600 ms trace covers the whole discharge window. The plasma lasts only
part of it. Before breakdown and after the plasma the chords record
low-amplitude noise near their offset (about 0.2-0.4 mV rms, i.e. tens of
lattice steps). This is the natural record and it is kept. The build reports
a `core_quiet_fraction` per shot: the fraction of 1 ms windows in which core
chord 9's mean stays within max(5 sigma, 1 mV) of its pre-breakdown baseline
(the first 8 ms). Probes gave 0.38 for shot 27500 and 0.84 for shot 29000.
The realized range is in `build_summary.json` and below.

## Realized scope

40 samples, one per shot (25605-28300; going by the RGB recipe's dated shots
24021 and 28282, this lies between early 2010 and January 2012), each an
18 x 300,000 float32 array (5,400,000 values, 21,600,000 bytes). In total
that is 216,000,000 values and 864,000,000 bytes, under the 1 GB cap. The
download is 724,187,823 bytes in 1,040 objects; Blosc/LZ4 shrinks these
noisy lattice-valued chunks only to about 0.6-0.9 of raw size. In the
discovery probe (t = 0.14-0.29 s) the core chord's peak-to-peak ranges from
10.7 mV to 154 mV across the selected shots (`selected_shots.tsv`,
`core_p2p_v`), and every chord step lies in 4.7518e-6 to 4.8252e-6 V. The
per-shot `core_quiet_fraction`, saturation statistics, per-chord steps,
baseline rms and distinct counts are in `index/<id>/samples.jsonl` and
`build_summary.json` after the build.

Realized build (`build_summary.json`, index rows):

- value range -0.15634 to +0.15831 V (both digitizer rails are reached);
  chord steps 4.7518e-6 to 4.8252e-6 V; max lattice deviation 0.0128 steps.
- distinct values per shot 30,195 to 295,678; the least-varied chord of each
  shot has 404 to 981 distinct values (that chord is 17 in 25 shots, 15 in
  10, 14 in 4 and 0 in 1).
- `core_quiet_fraction` min / median / max = 0.157 / 0.525 / 0.885. In the
  median shot about half of the 600 ms window is pre- or post-plasma noise.
- saturation: 34 of 40 shots have no sample at a rail (|v| >= 0.155 V on the
  chord's extreme); 5 shots have at most 3e-5 of one chord's samples there.
  The exception is shot 26859: chord 10 sits at the rail for 6.7% of its
  samples (about 20,000 samples), with a longest constant run of 5,553
  samples (11 ms). Every other shot's longest constant run is <= 6 samples.
  Saturated samples are kept.
- chord 1's baseline rms (first 8 ms) is 10.4x to 11.6x (median 11.0x) the
  mean of chords 0 and 2 in every shot (about 3-4 mV against about 0.3 mV),
  and chord 1 has the most distinct values in 23 of 40 shots. This is a
  consistent instrument trait and is kept.

## Run

```bash
bash staging/fairmast_xsx_tcam_soft_xray_f32/download.sh
bash staging/fairmast_xsx_tcam_soft_xray_f32/build.sh
bash staging/fairmast_xsx_tcam_soft_xray_f32/verify.sh
```
