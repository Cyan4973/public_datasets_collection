# FAIR-MAST Photron bullet camera A (rba) uint8 development

## Outcome

Accepted `fairmast_rba_photron_fast_camera_u8`. The recipe collects complete native 8-bit movies from the MAST tokamak's Photron bullet camera A (`rba`), as published in the UKAEA FAIR-MAST level-1 Zarr archive. The configuration is fixed: port HM02, 25 mm lens, HeII 468 nm filter, 1000 us exposure, gain [4,0], and a 256x512 window at left 257 / top 353.

This family is distinct from the accepted FAIR-MAST siblings:
- `fairmast_rgb_bremsstrahlung_camera_u16` is a different camera and Zarr group: the 12-bit RBG visible-bremsstrahlung colour-mosaic imager, at 16-bit width.
- `fairmast_xsx_tcam_soft_xray_f32` is soft X-ray photodiode voltages.

`rba` is its own set of objects (original files `rba0NNNNN.ipx`), not a width or column slice of either sibling's source. Novelty kind: `new_content_same_modality`. Tokamak camera frames already exist at 16 bits, and nothing tokamak-related exists at 8 bits locally or downstream. zlsim measured breadth OK, with the nearest family `downstream:material_roughness_u8` at distance 0.0485.

## Source and rights

- Source: FAIR-MAST level-1 archive, `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/rba/`. This is a public STFC Echo S3 bucket with anonymous GET; objects were last modified 2025-01-30.
- Objects: 674 (per shot: `rba/.zattrs`, `rba/data/.zarray` and every Blosc/LZ4 chunk of the grid), totalling 465,119,308 bytes. Each object's size and MD5 (equal to the S3 ETag) is pinned in `sources.tsv`.
- License: CC BY-SA 4.0. The License section of https://ukaea.github.io/fair-mast/ (opened by the judge) reads: "Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License." ShareAlike and the citation (Jackson et al., SoftwareX 27, 2024; IEEE TPS 2025) are recorded in the manifest.
- Provenance caveat: the original IPX-1 files used a JP2 codec (`codex: JP2`), possibly lossy. The level-1 pixels are taken as published, following the precedent of the accepted rgb sibling.

## Shape and conversion

`rba` was reconfigured almost every campaign. `discover.sh` scanned `rba/.zattrs` for all 17,111 listed level-1 shots (6,155 have `rba`) and pinned 22 attribute fields. Exactly 23 shots match, 28988-29018 (2013-06-11/12), and only `n_frames` varies, following the discharge length. Two of the 23 are excluded:
- 28992 is a no-plasma movie: centre-chunk mean 0.7 DN, 61% zeros.
- 29017 is a garbled speckle movie: mid-frame neighbour difference about 22 DN against 1.3-1.6 DN for the kept shots, and frame 0 already lit before the plasma.

Also excluded: the same view at 2000 us (29019-29029), the 608x768 window, all 10-bit (`<u2`) shots, and every other camera group.

Each natural record is one shot's whole `rba/data` array, `(n_frames, 256, 512)` in C order: three sparse pre-frames (t = 1, 101, 201 ms), then a 1 kHz burst. Conversion steps:
- Decode each Blosc1 v2 LZ4 typesize-1 chunk. Every kept chunk has flags 0x21; the shuffle flag is the identity for 1-byte items.
- Place the chunk using that shot's own chunk shape and drop the Zarr edge padding.
- Write raw uint8 with no remap. `fill_value` is null, so a missing chunk is fatal.

Zero and 255 pixels (dark pre-plasma and post-discharge frames, disruption flashes) are kept, and each movie's zero and saturated fractions are recorded in the index.

## Accepted output

- Primary samples: 21 (one per shot)
- Frames: 4,126 of 256 x 512
- Primary values = bytes: 540,803,072
- Minimum sample: 3,670,016 values (28 frames, shot 29000)
- Median sample: 27,787,264 values (212 frames)
- Maximum sample: 33,292,288 values (254 frames)
- Whole-movie means: 8.97-28.13 DN; 15 of 21 movies reach 255, with at most 0.595% saturated pixels
- Largest zero fraction: 13.5% (29008, post-discharge dark frames)
- Aggregate decoded SHA-256: `cb2bc9c956b98f3135bc0e17f0cbe78490beee4f37a73cd846a833c641a845b5`

Minor documentation nit, left unrepaired: the README says "14 of the 21 movies reach 255", but the build log shows 15.

## Judge checks

- `gate.py staging/fairmast_rba_photron_fast_camera_u8` passes with no warnings.
- I re-ran `verify.sh` myself: exit 0, `verify ok samples=21 bytes=540803072`. It re-decodes every chunk with the pure-Python LZ4 path and independent destination-driven placement, and byte-compares every sample. It also checks sha256, index fields and manifest totals, and re-applies the dark, saturated, garbled and degenerate rules with its own statistics. `build.sh` uses only local files.
- Read the decoder: header and flag validation, bitshuffle and non-LZ4 rejection, the stream-extent tiling check, and self-tests covering memcpyed frames and stored streams.
- Byte inspection with my own stdlib scripts:
  - Per-shot histograms are smooth and contiguous, with no lattice or gaps. The low distinct counts in 28989 and 28996 come from dim scenes plus a few isolated bright pixels.
  - Per-frame means show a dark frame 0, a lit burst, and disruption flashes or dark tails where expected.
  - I rendered the middle frames of six shots: coherent X-point/HeII plasma views with consistent geometry and no chunk seams.
- Near-duplicate check on the closest consecutive pairs (28990/28991, 29011/29012, 28997/28998, 29004/29005): cross-shot frame differences exceed within-shot frame-to-frame noise, and only 6-19% of bytes are equal. These are distinct discharges.
- `IMAGE_SUBCLASS=IMAGE_INDEXED` also appears on the accepted 12-bit rgb sibling. It is a blanket conversion tag, not a palette.
- I opened the FAIR-MAST license page myself and confirmed that CC BY-SA 4.0 covers the archive data. No credentials appear in any script.
- `novelty.py` (URL, terms, vocabulary, breadth keys): only the two accepted FAIR-MAST siblings share the bucket, both with different groups and widths. There is no registry or ledger row for `rba`.
