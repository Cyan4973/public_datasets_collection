# pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8

Native 8-bit grey-level microscope images of single fossil planktonic foraminifer shells
(menardiform globorotalids: *Globorotalia menardii*, *limbata*, *multicamerata* and related
forms). The AMOR robot of the Natural History Museum Basel turned each shell into keel
(profile) view and imaged it. One sample per specimen image: 640x480 = 307,200 uint8 pixels,
row-major, stored exactly as in the TIFF.

- Source: Knappertsbusch, M. W. (2015), *TIFF and Raw images of menardiform globorotalids
  from ODP Holes 154-925B and 154-926A*, Naturhistorisches Museum Basel, PANGAEA,
  <https://doi.org/10.1594/PANGAEA.855899> (supplement to Knappertsbusch 2016, Swiss J.
  Palaeontology, doi:10.1007/s13358-016-0113-6).
- License: CC BY 3.0. The PANGAEA textfile header reads `License: Creative Commons
  Attribution 3.0 Unported (CC-BY-3.0)`. download.sh and build.sh re-check that line.
  Attribution: Knappertsbusch 2015 / NMB Basel and the DOI.
- Documentation: <https://store.pangaea.de/Publications/KnappertsbuschM_2016/Contents.htm>
  says "Tiff images are 640 x 480 pixels in size, at 8 bit (=256 grey-levels)". In the file
  names, characters 12-13 give the field number in the slide and characters 14-15 the
  specimen number in that field, so each TIFF holds one specimen.

## Selection

The PANGAEA table has 140 slide rows: 136 from Hole 925B and 4 from Hole 926A. The recipe
takes every 4th data row in table order (0-based rows 0, 4, ..., 136), which gives 35
slides. Row 136 is 926A slide a, so both holes are kept together: same robot, same format,
same protocol. Only the 6th-column `*_Tiff.zip` archive of each row is fetched. Never
fetched:

- `*_Raw.zip`: its `.r` files are binary silhouettes thresholded from these TIFFs, a
  derived mask sibling
- the per-slide `.txt` analysis files

The later AMOR image sets (Hole 806C, PANGAEA.932498; DSDP 502/503) are not mixed in.

`scripts/selection.tsv` pins each archive's:

- byte size and ETag
- whole-file SHA-256 (column `sha256`, from the author-time download of 2026-12-25)
- SHA-256 of the zip central directory, which fixes every member's name, CRC-32 and sizes
- TIFF and auxiliary member counts

`scripts/discover.py` produced the file at author time (2026-12-25) from a HEAD request and
a 64 KiB tail range request per archive. PANGAEA publishes no checksums, so the whole-file
SHA-256 column was filled in from the first full download. download.sh (`check-zip`) rejects
an archive whose SHA-256 differs from its pin; build.sh and verify_samples.py compare every
archive with the selection.tsv pin, besides the `SHA256SUMS` that download.sh writes. Totals: 35 archives, 104,680,465 bytes, 1,864 TIFF members.

## Decode and keep rule

- Each TIFF member must be a classic little-endian (`II`) TIFF with:
  - a single IFD
  - 640x480, BitsPerSample 8, Compression 1, Photometric 1 (BlackIsZero), SamplesPerPixel 1
  - one strip: StripOffsets as SHORT or LONG, StripByteCounts 307,200
  - no predictor, colormap or extra samples

  Anything else fails the download (no coercion).
- The sample is `tiff[StripOffsets : StripOffsets + 307200]`, written without changes.
- Kept frames have a base name in the AMOR convention of `Contents.htm` ("The name of each
  Tiff image is always 15 characters long"; character 11 = `K` for keel view), i.e.
  `^[0-9]{3}[0-9A-Z]{6}[a-z]K[0-9]{4}\.tif$`, starting with the slide stem (zip name minus
  `_Tiff.zip`). Other names are excluded as `nonstandard_name`. One such frame exists:
  `925075072aK2701keelpainted.tif`, a hand-edited frame with a flat 641-pixel patch of grey
  level 1 painted over the keel tip (rows ~60-90, cols ~110-145, inside a background of
  18-40), saved at 09:37 against 08:16-08:19 for its neighbours.
- Kept frames also carry the AMOR camera writer's Software tag, `National Instruments IMAQ`.
  Frames re-saved by other software are excluded as `foreign_writer`. One such frame exists:
  `925146131cK5901.tif`, re-saved by Adobe Photoshop 7.0 in 2011 with EXIF, XMP and
  Photoshop blocks, so its pixels may have been edited.
- Constant frames and byte-identical repeats of an earlier kept frame would also be
  excluded; none were found in the full build. All exclusions are listed in
  `filtered/<id>/ingest_stats.json`.
- The AMOR `log.txt` gives each frame a status:
  - "object detected / sample ok"
  - "manual sampling"
  - "not sampled / disabled"
  - "no record in log"

  On the probed slides every one of these frames is a normal single-specimen keel-view image
  (no blank, overview or calibration frames, and frame 0101 is ordinary). All are kept, and
  the status and AMOR zoom are recorded in the index.

Expected output: 1,862 samples (1,864 TIFF members minus the 2 exclusions above),
572,006,400 bytes, one primary series `amor_keel_view_grey_u8`.

## Character of the data

- About 24-43% (median 33%) of every image is exact zero. This is not the slide background: AMOR's
  "expanded to 640x480" step pads the narrower rotated camera frame with zeros (roughly the
  right-hand 200 columns plus small rotation wedges). The padding is kept as stored.
- The dark mount background sits at grey levels of about 1-20. The shell is a small bright
  textured object (image mean 3.3-37, median 13.6; max 230-254).
- Magnification (AMOR zoom 1.6-4.0) varies per specimen within the one instrument regime.

## Breadth check (full build)

Strict v2 (`zlsim.py gate`) on the full build (then 1,863 samples, before the keelpainted
frame was excluded) returned **OK**, with no
sibling, fill or interleave warnings. best_bf 6.89 (top op `zl.sparse_num`), production gap
+1.13%:

- nearest: FIVES fundus green channel u8, fdist 0.378, d_bf 0.40, c_top3 0.46
- next: NEXRAD Level-3 radial bins u8 (local and Transformer training), fdist 0.405
- then OLCI IWV codes (0.416) and Cassini ISS LUT8 DN (0.418); none is a clone

## Breadth check (author time)

Strict v2 (`zlsim.py gate`) on the 180 frames of 3 probe slides returned **OK**:

- nearest family: HC18 fetal-head ultrasound u8, fdist 0.367
- next: FIVES fundus green channel, fdist 0.367, d_bf 2%, c_top3 8%, so not a clone because
  fdist ≥ 0.15
- the OOI IFCB ROIs, CASA sperm frames, RSTN SRS spectra and EBSD Kikuchi patterns were not
  among the 8 nearest families

## Scripts

- `download.sh`: table plus 35 archives. Uses curl `-C -` with a stall-based abort (no
  `--max-time`). Checks size, whole-file SHA-256 pin, central-directory SHA-256, zip CRCs, the member whitelist and
  the TIFF structure of every member.
- `build.sh`: local files only. Re-derives the selection from the table, checks
  `SHA256SUMS` and the selection.tsv whole-file pins, and runs `scripts/build_samples.py`.
- `verify.sh`: `scripts/verify_samples.py` re-reads every archive with its own TIFF tag
  reader and re-applies the keep rule. It then compares bytes, index fields and manifest
  totals, and fails on degenerate images or regime drift (median zero fraction outside
  0.15-0.5).
- `scripts/amor.py`: shared parser, with a self-test on synthetic TIFFs (SHORT and LONG
  StripOffsets, strip before or after the IFD, inline and offset Software tag), synthetic
  zips, a synthetic table, and accepting/rejecting AMOR file names.
