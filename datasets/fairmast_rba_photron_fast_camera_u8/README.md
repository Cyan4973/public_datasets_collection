# FAIR-MAST Photron bullet camera A (rba) fast-camera shot movies (uint8)

Complete movies from the MAST tokamak's **Photron bullet camera A** (`rba`,
original IPX-1 files `rba0NNNNN.ipx`), as published by UKAEA in the FAIR-MAST
level-1 Zarr archive. One sample is the whole `rba/data` array of one
discharge: `n_frames x 256 x 512` native 8-bit pixel counts (`|u1`), viewing
the plasma through port HM02 with a 25 mm lens and a HeII 468 nm
interference filter, at 1000 us exposure.

## Source and license

- Archive: `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/rba/`
  (public S3-compatible bucket, anonymous GET; documented at
  https://ukaea.github.io/fair-mast/).
- License: CC BY-SA 4.0. The site's License section says: "Except where
  otherwise noted, the data hosted in the archive, the contents of the
  metadata database, and the content of this site is licensed under a
  Creative Commons Attribution-ShareAlike 4.0 International License."
  (re-checked 2026-11-30). ShareAlike: redistributions of derived material
  must keep CC BY-SA 4.0 and attribute UKAEA / FAIR-MAST. Cite FAIR-MAST
  (Jackson et al., SoftwareX 27, 2024; IEEE TPS 2025,
  doi:10.1109/TPS.2025.3583419).
- Value provenance: the original MAST IPX-1 camera files used a JP2 codec
  (`codex: JP2` in `.zattrs`), which may have been lossy; this cannot be
  checked from the archive. The emitted values are the FAIR-MAST level-1
  pixels as published (`units: pixels`), copied unchanged from `rba/data`.
  Nothing is re-derived from the IPX files. The accepted
  `fairmast_rgb_bremsstrahlung_camera_u16` sibling has the same provenance.

## Relation to other FAIR-MAST recipes

`rba` is its own camera, Zarr group and set of objects. It is not a slice of
the objects behind `fairmast_rgb_bremsstrahlung_camera_u16` (the 12-bit RBG
bremsstrahlung imager, group `rgb`) or `fairmast_xsx_tcam_soft_xray_f32`
(soft X-ray photodiodes, group `xsx`). Photron camera B (`rbb`), the colour
Phantom (`rco`) and every other group are excluded.

## Homogeneity and selection

`rba` was reconfigured almost every campaign: view, filter, lens, exposure
(1-20000 us), gain, window and even digitizer depth (8 or 10 bit; the 10-bit
shots are stored as `<u2`). `discover.sh` reads `rba/.zattrs` for every
listed shot. Of the 17,111 listed level-1 shots (11695-30473), 6,155 have
`rba`. The most common configurations are listed at the end of
`discover.latest.log`. The largest ones are HM02 Upper-Xpt + HeII at
608 x 768 and 1000 us (359 shots), HL07 + HeII at 10-bit (252), and HM02 +
50 mm + HeII at 1024 x 1024 (192). Each pinned line's movies run 75-170 MB
(median), so a 400-600 MB budget would hold only 3-7 movies and a small
fraction of that line. This recipe instead pins one configuration whose
whole population fits:

| field | pinned value |
|---|---|
| view | `HM02 + 25mm lens + HeII 468nm filter` |
| depth | 8 (array dtype `\|u1`) |
| exposure | 1000.0 us |
| gain / offset | `[4.0, 0.0]` / `[0.0, 0.0]` |
| window | 256 x 512 (left 257, top 353, right 768, bottom 608), no binning |
| trigger, pre_exp, orientation, is_color | -0.1 s, 0, 0, 0 |
| file format / codex | IPX-1 / JP2 |

Only `n_frames` varies, and it follows the discharge length. Every movie
has the same time base (from `rba/time`): three sparse pre-frames at
t = 1, 101 and 201 ms, then a 1 kHz burst from 251 ms until the recording
stops. The burst is 24-250 frames, so movies are 28-254 frames long.

All 23 shots with this configuration are 28988-29018, recorded on
2013-06-11/12. Of these, 21 are taken. Shot 28992 is skipped because it is a
no-plasma movie: its centre chunk mean is 0.7 DN with 61% zeros, and its
frame means stay at 0.3-3.5 DN. Shot 29017 is skipped because its level-1
movie is garbled. It is a speckle pattern, not a plasma image: the mean
|row-neighbour difference| is 24.6 DN in the centre chunk (22.1 DN in the
middle frame), against 1.25-1.81 DN for every other shot. Frame 0
(t = 1 ms, before the plasma) is already lit at 10.8 DN, against 0.3-0.8 DN
elsewhere. 31% of its pixels are 0, and 8 of its 32 chunks were
incompressible, so Blosc stored them memcpyed. The ctypes-liblz4 and the
pure-Python decoders produce the same bytes, so the corruption appears to be
upstream (IPX/JP2 to level-1 conversion or the camera), not in the decode.
It was found at build time (it was included in the first build) and is now
rejected by a texture rule in discovery, build and verify. Discovery
requires the complete chunk set and a lit, coherent centre chunk (mean >= 5 DN,
<= 50% zeros, mean |row-neighbour difference| <= 6 DN). The 9 shots 29019-29029 have the
same view and window but 2000 us exposure. They are a different
exposure regime and are excluded. So are the larger-window (608 x 768) shots
of the same view string.

`selected_shots.tsv` lists the shots with their Zarr chunk shapes.
`sources.tsv` pins every object (size and MD5, which equals the S3 ETag):
`rba/.zattrs`, `rba/data/.zarray` and every chunk of each shot's grid.

## Conversion

The Zarr chunk shape differs per shot (Zarr auto-chunking, e.g.
`[64,64,256]` for 254 frames, `[39,64,256]` for 154 frames,
`[14,128,256]` for 28 frames). It is read from each shot's `.zarray` and must
equal the pinned value in `selected_shots.tsv`.

`scripts/blosc_lz4.py` is the decoder of the accepted u16 sibling, with
self-tests extended to typesize 1. The real chunks are Blosc1 frames
(header version 2, LZ4, typesize 1, blocksize 131072) with flags `0x21`
(byte-shuffle flag set, which is the identity for 1-byte items; every chunk
of the 21 kept shots) or `0x23` (memcpyed: stored raw after the header; seen
only in the excluded shot 29017, still supported and self-tested). With
typesize 1 every block is a single stream, and a stream whose csize equals
its raw size is stored raw. The decoder uses liblz4 via ctypes, with a
pure-Python LZ4 block decoder as the independent path. Its self-test covers
both flag variants, dont-split, stored streams, leftover blocks, memcpyed
frames, reversed block order and corrupt-frame rejection.

`scripts/fairmast_rba.py build` places chunk `(t,y,x)` at frames `t*ct..`,
rows `y*cy..` and columns `x*cx..` of the C-order `(n_frames,256,512)`
array. Zarr edge padding beyond the array shape is dropped (for example, the
last time chunk of a 154-frame movie with 39-frame chunks holds 37 real
frames). The output is one raw uint8 file per shot:
`samples/fairmast_rba_photron_fast_camera_u8/rba_camera_frames_u8/shot_NNNNN.bin`,
with `sample_shape` recorded in the index.

Checks (build and verify):
- every chunk of the grid is present; the Zarr `fill_value` is null, so a
  missing chunk is fatal rather than filled
- not dark: at least half of the frames have mean >= 5 DN, and at most 50% of
  pixels are 0
- not saturated: at most 50% of pixels are 255
- not garbled: the middle frame's mean |row-neighbour difference| is <= 6 DN
  (kept shots: 1.29-1.63 DN), and frame 0 (t = 1 ms, pre-plasma) has mean
  <= 5 DN (kept shots: 0.31-0.81 DN)
- not degenerate: >= 16 distinct values
- exact sizes, no duplicate samples

Zero and 255 pixels are genuine camera output and are kept. The first frame
(t = 1 ms, before the plasma) is dark in every movie. Short discharges end in
a disruption flash followed by dark frames (shot 29000: frame 24 is 12%
saturated, and its last two frames are 24-51% zeros). The index records each
movie's zero and saturated fractions.

`verify.sh` re-decodes every chunk with the pure-Python LZ4 path. It uses
destination-driven placement code (each output row is looked up in its
source chunk) and byte-compares each sample. It re-applies the dark,
saturated, garbled and degenerate rules (with its own texture computation) and checks the index fields, statistics and
the manifest's `sample_count` and `total_size_bytes`.

Both parsers were self-tested before use. They reproduced real shot 29000
(8 chunks) identically, and a synthetic `[5,256,512]` array with
`[2,100,300]` chunks (padding on all three axes, mixed shuffle-flag and
memcpyed frames) byte-exactly against a reference hash.

## Realized scope

21 samples, one per shot: 4,126 frames of 256 x 512 in total,
540,803,072 values and bytes (28 to 254 frames, 3.7-33.3 MB per movie).
That is under the 1 GB cap. It is above the ~400 MB first suggested at
screening because it is the whole population of the pinned configuration,
and trimming it would mean dropping natural records arbitrarily. The
download is 674 objects, 465,119,308 bytes. The driver's original download
also fetched the 34 objects (32.7 MB) of shot 29017; they are no longer
pinned. Blosc/LZ4 barely compresses
these noisy frames.

The scope is narrow in time: one experimental session of two days in June
2013, one view. That is the price of strict homogeneity. Any wider set means
another exposure, window or view, which is a different regime. The frames
are dim: whole-movie means are 9-28 DN. 14 of the 21 movies reach 255,
but at most 0.6% of their pixels are saturated (bright features and
disruption flashes). Four movies never exceed 81 DN (29009, 28989, 29011,
29012, the last two at 39-40 DN). Most of the information therefore sits in
the low 5-6 bits.

## Run

```bash
bash staging/fairmast_rba_photron_fast_camera_u8/download.sh
bash staging/fairmast_rba_photron_fast_camera_u8/build.sh
bash staging/fairmast_rba_photron_fast_camera_u8/verify.sh
```

`discover.sh` (not needed for the run) re-derives `selected_shots.tsv` and
`sources.tsv` from metadata probes.
