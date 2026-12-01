# IRRMC SSRL BL12-2 PILATUS 6M CBF diffraction frames int32 development

## Outcome

Accepted `irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32` after one text-only repair cycle.

The family holds raw rotation-method X-ray diffraction images of protein crystals from a hybrid photon-counting pixel-array detector. All frames come from one DECTRIS PILATUS 6M unit, S/N 60-0101, at SSRL BL12-2, deposited by the Joint Center for Structural Genomics (JCSG).

It is distinct from the accepted `irrmc_aps19id_adsc_q315_diffraction_frames_u16`:
- The ADSC recipe is a CCD at APS 19-ID with uint16 values, a 40 ADU pedestal, read noise and CSGID tarballs.
- This recipe has native signed 32-bit photon counts, no pedestal and no read noise, a Poisson background of a few counts, and -1/-2 detector sentinels on a fixed module-gap lattice. It uses the CBF byte-offset format and JCSG tarballs.

The two recipes share no source file. Novelty kind: new content in a known modality (spot diffraction).

## Source and rights

- Portal: IRRMC (proteindiffraction.org, University of Virginia), JCSG tarballs under `https://data.proteindiffraction.org/jcsg/deposited/psi_biology/<year>/`.
- Selection: the IRRMC search `beamline=BL12-2` returned 82 projects, 52 of them JCSG `.tz`/`.tar.gz` links.
  - Kept: 29 projects whose first `.cbf` header matches the regime exactly.
  - Excluded: 10 MarCCD archives from 2009, 2 on S/N 60-0113, and 11 S/N 60-0101 frames with a blank `Trim_directory` line.
- Pins: `scripts/projects.tsv` pins, per project, the URL, archive size, ETag, DOI, member name and size, per-frame header values, `X-Binary-Size` and `Content-MD5`.
- Licence: the IRRMC home page says "Data downloaded from IRRMC may be freely used under the Creative Commons license CC0 ( Public Domain Dedication Waiver)." download.sh and build.sh both enforce the sentence. The accepted ADSC recipe relies on the same grant.

## Shape and conversion

- Natural record: one complete 2463x2527 PILATUS 6M frame per crystal project, taken as the first regular `.cbf` member of the tarball.
- Download: a bounded gzip prefix of each archive (4 MiB for 26 archives, 5 MiB for 3), fetched as exact 206 ranges against the pinned archive size.
- Decode path:
  1. Inflate the prefix and walk the tar headers, verifying checksums, to the pinned member.
  2. Require every header regime line exactly once and match every per-frame pin.
  3. Check the Content-MD5 of the binary section.
  4. Decode the CBF byte-offset stream (int8 deltas, then 0x80 to int16, 0x8000 to int32, 0x80000000 to int64 escapes) to exactly 6,224,001 values in exactly `X-Binary-Size` bytes.
  5. Write the values unchanged as little-endian int32, in the stored slow-axis-first order.
- Kept as stored: -1 fills the inter-module gaps and -2 marks pixels excluded by the bad-pixel mask. Unmasked hot pixels are also kept. Nothing is remapped, masked, cropped or clipped.
- Width: int32 is the type the header declares.
  - The sentinels rule out any unsigned type.
  - Raw values exceed 65,535 in 26 of 29 frames, mostly at hot pixels.
  - Genuine, spot-like reflections exceed 32,767 in 9 frames, which rules out int16.
  - The upper byte lanes are essentially sign extension (0x00, or 0xFF on gaps and bad pixels).

## Accepted output

- Primary samples: 29 (one series, `pilatus6m_sn60_0101_diffraction_frame_i32`)
- Values per sample: 6,224,001 (2527 x 2463); total 180,496,029
- Primary bytes: 721,984,116 (24,896,004 per frame)
- Download: 124,780,544 bytes of range prefixes, out of 110.9 GB of archives (125,277,027 B including HTML pages)
- Global min / max: -2 / 1,086,845
- Per frame:
  - -1 count: 526,101 (8.45%)
  - -2 count: 1,238-1,784, equal to the header `N_excluded_pixels` in every frame
- Background: median active-pixel count 3-215; distinct values 199-1,960 per frame
- Acquisition ranges: exposure 0.197-2.998 s, wavelength 0.7514-1.0395 A, distance 0.20-0.58 m, oscillation 0.2-1.0 deg; timestamps 2011-02-05 to 2015-01-16
- Values above 65,535: 253 pixels in 26 frames
  - 218 at 63 recurring hot-pixel positions (78 recurring positions in total)
  - 27 spot-like frame-unique pixels, in 4 frames
  - 8 isolated pixels of unclear origin
- zlsim: OK. Nearest family is downstream `cms__collection22._0.Tau_jetIdx` at distance 0.0782, loss 0.0621; own ratio 7.08.

## Judge checks

- `python3 tools/autocollect/gate.py staging/irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32`: PASS. It warns of a possible hollow width (subsampled range -2..25994). The full-data census answers it: values reach 1,086,845, exceed 65,535 in 26 of 29 frames, and include negative sentinels, all in the header-declared int32.
- `bash staging/irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32/verify.sh`: rc=0, 29 frames verified by the independent tarfile and byte-by-byte decoder, with byte-identical samples.
- build.sh uses only `.data/downloads`. The scripts contain no network calls and no credentials.
- I read both decoders and the tar walker; the escape handling is correct per CBFlib.
- Recomputed sample SHA-256 matches the index for all 29 frames.
- My own stdlib scans:
  - value histograms and percentiles, frame by frame;
  - byte-lane distributions;
  - the -1 count equals the gap-lattice count (11x17x2463 + 28x2340 = 526,101) in every frame;
  - the -2 count equals `N_excluded_pixels` in every frame.
- Hot-pixel census: I recomputed it with my own script and ran the builder's `scripts/hot_pixel_census.py` from /tmp. Every figure in the README and manifest reproduces: 253 / 218 / 63 / 78 / 35 / 27 / 9 frames / 101 frame-unique pixels / 1-32 recurring positions per frame. Merging adjacent positions gives 67 clusters, which explains the earlier judge's lower count.
- 5x5 neighbourhood checks:
  - CP20730B (176,254 with neighbours of 54k-162k) and SP7919F (114,912 inside a 3x5 spot) are genuine Bragg profiles.
  - (121,718) at 617,099 and (267,722) at 385,462 have neighbours of about 30-190, so they are hot pixels, as the text now says.
- Rights: I read the saved IRRMC home page (CC0 sentence present) and a saved project page (no conflicting terms).
- Novelty: `novelty.py --url` (data.proteindiffraction.org/jcsg/, proteindiffraction.org) matches the host only. The ADSC recipe reads `csgid/`. `--type spot_diffraction` lists 8- and 16-bit members only. `--vocabulary` shows the 32-bit `empiar_13137_empad` electron 4D-STEM f32 family, which the README now acknowledges.
- Non-blocking notes:
  - The manifest `semantic_meaning` says the -2 count matches `N_excluded_pixels` "as build and verify both check". In fact both only record or print the two values side by side. The equality holds in all 29 frames, and the frames are pinned byte-exactly by Content-MD5 and SHA-256, so the missing check has no practical effect.
  - The README's "4-6 MiB" prefix range was realized as 4-5 MiB.
