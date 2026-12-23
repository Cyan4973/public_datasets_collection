# Yohkoh SXT daily full-sun soft X-ray images, native 8-bit log-scaled quick-look codes (DARTS)

Daily full-frame soft X-ray images of the Sun taken by the Yohkoh Soft X-ray
Telescope (SXT, ISAS + NASA, 1991-2001). They are archived by ISAS/JAXA DARTS in
`pub/yohkoh/isas-origin/sxt_daily1/<YYYY>/<MM>/sfd<YYYYMMDD>.gif` as 512x512
GIF87a rasters. Each sample is one complete daily image: its 262,144
colour-table indices are written unchanged as raw `uint8`, row-major, top row
first. The palette is never applied.

## Source and selection

- Listing (2026-12-22): 3,638 `sfdYYYYMMDD.gif` files, 1991-09-15..2001-12-14.
  The month directories contain no other entries.
- `discover.sh` re-derives `sources.tsv`. It sorts all files by date and takes
  indices 0, 7, 14, ..., which gives 520 files (13 in 1991, 49-52 in each later
  year, 87,466,677 bytes). Days missing from the archive are simply not listed.
  Exact sizes come from HEAD requests. SHA-256 sums are written at download time
  (`downloads/<id>/SHA256SUMS`) and re-checked by `verify.sh`.
- Only `sxt_daily1/` is used. `sxt_daily1_carrington/` holds *different*
  exposures (for example 1996-06-15 12:11:02 UT there, against 01:30:20 UT in
  `sxt_daily1`), re-centred, and carries a restrictive 2001 notice.
  `sxt_synoptic/` holds derived strips. Neither directory is used.

## What the values are

- The 768-byte global colour table is identical in every probed file from 1991
  to 2001 (MD5 `b103f36a4a1615b2c7fc1d4514bc34e7`). It is a monotonic
  black -> red -> orange -> white ramp: (0,0,0), (1,0,0), (2,0,0), (4,0,0) ...
  (185,15,0) at 128 ... (255,255,255) at 255. Every file is checked against
  this MD5.
- The DARTS 00readme describes the SXT full-frame composites as "a composite
  of long and short exposures and displayed with the standard SXT logarithmic
  compression", with FFI pixel size 4.9" or 9.8". This text sits under the
  sibling `sxt_daily1_carrington/` entry. For `sxt_daily1/` the readme says
  only "Daily SXT full-frame images (FFIs)". The `sfd` prefix, the identical
  palette and the image appearance suggest the same kind of SFD rendering, but
  "composite of long and short exposures" and "standard SXT logarithmic
  compression" are **inferred, not documented** for `sxt_daily1`. **The analysis filter of the `sxt_daily1` frames is not
  documented by DARTS** (the carrington set states Al/Mg/Mn "Dagwood"). This
  recipe does not claim a specific filter.
- The palette is fixed and monotonic, but the intensity-to-code scaling is
  **anchored per frame** at the frame's brightest pixel. Realized evidence over
  the 505 kept frames (rows 0..479, outside the label band):
  - every frame has at least one code-255 pixel there, and exactly one in 300
    of 505 frames: an on-disk pixel whose neighbours sit at about 251-253;
  - code 254 is absent in 448 of 505 frames;
  - the highest code below 255 is >= 245 in 491 of 505 frames, and its
    per-year median is 252-254 in every year, including the 1996 minimum
    (252), the same as at solar maximum.

  So equal codes in different frames do not mean equal intensity. The codes
  are display levels, monotonic within a frame, not calibrated DN.
- Code 0 is the display floor: dark sky and coronal holes, and in some
  minimum-year frames also quiet-disk areas that the per-frame top anchor
  pushes below the floor (1996-06-02: 78.7% code 0, a near-black disk). Over
  the kept frames it covers 0.03%-78.7% of a frame (median 21%); the 80.9%
  frame 1996-06-16 is dropped by the keep rule. Bright active-region cores
  reach the 240s-250s.

## Burned-in annotation (documented, not masked)

Every frame carries two labels drawn into the raster as code-255 glyphs:
"Yohkoh/SXT" at the bottom left (x 10..143) and the observation date and time
at the bottom right (for example "15-JUN-96 01:30:20UT", x ~259..506). Both sit
in rows 485..505. The glyphs cover about 1,300-1,400 pixels per frame, 0.5% of
the 262,144. Elsewhere code 255 is almost absent (1-6 pixels per probe frame).
The labels are small and confined to one band, so they are kept as part of the
archived raster and are not masked. `build.sh` records the code-255 count of
rows 480..511 per sample (`label_band_255_pixels`). Column 0 also carries an
edge artefact: it is brighter than column 1 in later years (probe means 75-88
against 1-50).

## Plate scale and homogeneity

The FFIs come at two scales, both drawn in the same 512 grid:

- **4.9"/px (native)**: the disk is about 390 px across. Probe limb fits gave
  r = 185-199 px; 960"/4.9" is about 196 px.
- **9.8"/px (half resolution)**: the same disk size, but every 2x2 block is a
  replicated pixel. In probe 1994-01-01, 100% of the aligned 2x2 blocks are
  equal; native frames give 0.0003-0.005.

Upsampled half-resolution frames compress very differently, so they are
dropped (`rep2x2 >= 0.90`). A value between 0.30 and 0.90 is fatal, to force a
review. Only native 4.9" frames are collected. The disk centre is not
re-centred in `sxt_daily1`; probe centres vary by roughly 25 px. The limb fit
is recorded per sample as a diagnostic. It is not used as a filter.

Build result (2026-12-22): the replication test separates the two scales
cleanly. 14 of the 520 frames give exactly 1.000 and are dropped; every kept
frame is at most 0.008, and nothing falls in the ambiguous 0.30-0.90 band.

The automatic limb fit (the largest outward brightness rise over 48 rays,
radius searched over 150..240 px) is **a weak diagnostic**. It returns 185-199 px
for 446 of 505 kept frames and 150-184 px for the other 59. The low values are
fit failures, not a third scale. They cluster in quiet-Sun years, where a
coronal-hole boundary or a faint limb wins the score. The search range also
cannot see a ~97 px disk. So the plate scale was checked visually instead: all
505 kept frames were rendered as 64 px thumbnails, and every one shows the same
~390 px disk, with no half-size disk. Six odd frames were inspected at
256 px. All are real native-scale images and are kept as archived:

- 1993-07-05 and 1993-08-23: heavy speckle noise
- 1993-11-17: disk off-centre
- 1995-10-26: spacecraft off-pointed (disk at the top edge, partly cut off),
  with a stray-light background, so the modal code is 65, not 0
- 1995-12-17: faint, low contrast, 87 distinct codes
- 1998-06-28: bright background

1997-05-04 also shows a vertical seam through the disk. Further anomalies
seen in review and kept as archived: a seam on 1996-05-25, a CCD bleed streak
on 2000-11-09, and a near-black disk on 1996-06-02 (78.7% code 0).

## Keep rule

Rows 480..511 hold the labels and are excluded from the tests.

1. Strict GIF validation, fatal on any failure: exact pinned size, palette
   MD5, 512x512, a single frame, no local colour table, not interlaced, LZW
   minimum code size 8, exactly 262,144 indices, no bytes after the trailer.
2. `rep2x2 >= 0.90` -> `drop_half_res_9p8_replicated`.
3. One code covering 80% or more of the frame -> `drop_dominant_value`.
4. A decoded raster identical to an earlier one -> `drop_duplicate_of_<date>`.

All decisions go to `filtered/<id>/selection.tsv`.

## Realized output (build 2026-12-22)

- 520 pinned files: 505 kept, 14 dropped as half resolution, 1 dropped as
  dominant value (1996-06-16, 80.9% code 0), 0 duplicates.
- 505 samples x 262,144 bytes = 132,382,720 bytes, one series
  `sxt_sfd_log_dn_u8`. Kept frames per year: 13 in 1991, 46-51 in each later
  year.
- Code 0 per frame: median 21%, range 0.03%-78.7%, 65 frames at 50% or more.
  Across all frames code 0 is 24.8%, code 255 is 0.52% (mostly the labels),
  and all 256 codes occur.
- Modal code per frame: 0 in most frames. In stray-light or bright-background
  frames it ranges from 33 to 95, at most 7.9% of the frame.
- Code-255 pixels in the label band: 1,201-1,498 per frame.

## Decoder

`scripts/sxt_gif.py` is a pure-stdlib GIF/LZW reader. It uses 9..12-bit
LSB-first codes, clear code 256 and end code 257. The code width grows when the
next free slot reaches 2^width (no early change). The table freezes at 4,096
entries until the next clear (deferred clear), and the KwKwK case is handled.
`scripts/selftest_sxt_gif.py` runs at the start of every build. It round-trips
synthetic 512x512 GIFs through a reference encoder: noise with clear-at-full,
noise with deferred clear, constant runs (KwKwK), a disk-like image, no initial
clear, GIF89a, and runs mixed with noise. It also checks every refusal.

During authoring, ffmpeg decoded the synthetic GIFs identically to the reference
encoder. ffmpeg's output on 8 real files (1991-2001), mapped back through the
palette, was byte-identical to `sxt_gif.py`. `scripts/verify_sxt.py` uses a
separate giflib-style prefix/suffix decoder and does not import the build code.

## Rights

- The DARTS dataset record `darts:yohkoh-isas-origin` names the ISAS/JAXA data
  policy (https://www.isas.jaxa.jp/en/researchers/data-policy/) as its license.
  Open data "can be used free of charge, either for commercial or
  non-commercial purposes. They may be copied, forwarded or modified". The
  rules "are compatible with Creative Commons BY 4.0".
  Attribution: "ISAS/JAXA" and "Yohkoh/SXT, a joint project of ISAS and NASA".
- `sxt_daily1/notice.txt` returned 404 (checked 2026-12-22). The sibling
  `sxt_daily1_carrington/notice.txt` (S. Kubo and H. Hara, 16-Dec-2001) reads:
  "The images and movies on this page are open to any academic, scientific or
  educational purposes ... acknowledge the source of the data as Yohkoh/SXT, a
  joint project of ISAS and NASA". It covers that directory, which this recipe
  does not use. A reviewer should confirm that it does not extend to
  `sxt_daily1`.

## Caveats

- These are ISAS "QL images": rendered quick-look displays, not calibrated
  DN. The palette is fixed, but the log display scaling is anchored per frame
  (see "What the values are"), so codes are not comparable across frames.
- The long/short-exposure composite and the standard SXT log compression are
  documented by DARTS only for `sxt_daily1_carrington`; for `sxt_daily1` they
  are inferred.
- The burned-in labels and the column-0 artefact are present in every sample
  (see above).
- The analysis filter of `sxt_daily1` is undocumented (see above).

## Scripts

- `download.sh`: paced, resumable curl fetch of the 520 pinned files. Each
  body is checked for its pinned size, the GIF header and the palette MD5, then
  fully decoded, and SHA256SUMS is written.
- `build.sh`: self-test, then decode, keep rule, samples, `selection.tsv` and
  `samples.jsonl`.
- `verify.sh`: independent re-decode and re-derivation, byte comparison,
  checksums, index fields, degeneracy guards, floors and manifest totals.
- `discover.sh`: re-derives `sources.tsv` from the listings. It is not part of
  the download path.

Logs go to `${DATA_DIR:-.data}/logs/darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8/`.
