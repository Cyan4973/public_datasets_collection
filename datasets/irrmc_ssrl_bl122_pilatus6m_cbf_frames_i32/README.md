# IRRMC JCSG X-ray diffraction frames, SSRL BL12-2 PILATUS 6M S/N 60-0101 (int32)

The recipe collects 29 raw rotation-method X-ray diffraction images of protein crystals, one frame per
structure-determination project. Each frame is the native 2463x2527 `signed 32-bit integer` array of a
DECTRIS PILATUS 6M CBF file, decoded from CBF byte-offset compression. The sources are the Joint Center
for Structural Genomics (JCSG) project archives on the Integrated Resource for Reproducibility in
Macromolecular Crystallography (IRRMC, <https://proteindiffraction.org/>).

## Source and licence

- Portal: IRRMC, University of Virginia, which holds the raw images behind PDB depositions of the
  structural-genomics centres. JCSG project tarballs live at
  `https://data.proteindiffraction.org/jcsg/deposited/psi_biology/<year>/<project>.tz` (or `.tar.gz`).
  They are 0.5-11 GB gzip-compressed tar files, served anonymously with byte ranges (`206`).
- Licence: the IRRMC home page says *"Data downloaded from IRRMC may be freely used under the Creative
  Commons license CC0 ( Public Domain Dedication Waiver)."* `download.sh` fetches the page and fails if
  the sentence is gone, and `build.sh` re-checks the saved copy. IRRMC asks users to cite IRRMC and the
  dataset DOIs. That is a request, not a licence condition. The DOIs are pinned in
  `scripts/projects.tsv` and copied into the index.

## What is collected

| | |
|---|---|
| Detector | DECTRIS PILATUS 6M, **S/N 60-0101**, 5x12 modules, 172 um pixels, 320 um Si sensor, hybrid photon counting |
| Beamline | SSRL BL12-2 (header `Detector: PILATUS 6M, S/N 60-0101 SSRL`; project pages: "BL12-2 at SSRL") |
| Frames | 29, one per project (29 different crystals), collected 2011-02 to 2015-01 |
| Geometry | 2527 rows x 2463 columns, int32, slow axis first, little-endian |
| Acquisition | exposure 0.197-2.998 s, oscillation 0.2-1.0 degree, wavelength 0.751-1.040 A, distance 200-580 mm |
| Output | 29 x 24,896,004 B = 721,984,116 B (180,496,029 values) |
| Download | gzip prefix of 4-6 MiB per project: 124,780,544 B of prefixes realized on 2026-11-30 (125.3 MB including HTML pages), out of 110.9 GB of archives |
| Width use | Header-declared signed 32-bit. 26 of 29 frames hold raw values above 65,535 (253 pixels, at most 26 per frame, fraction <= 4.2e-6; global max 1,086,845), mostly at unmasked hot pixels at fixed positions; genuine reflections exceed 32,767 in 9 frames. The -1/-2 sentinels rule out unsigned types. The upper byte lanes are essentially 0x00, or 0xFF on the gap lattice and bad pixels |

**Homogeneity.** The recipe pins one detector regime. Each of these CBF header lines must occur exactly
once:
- the CBFlib v0.7.8 SLS/DECTRIS banner and `header_convention "SLS_1.0"`
- `Detector: PILATUS 6M, S/N 60-0101 SSRL`, `Pixel_size 172e-6 m x 172e-6 m`, `Silicon sensor, thickness 0.000320 m`
- `Tau = 110.0e-09 s` (rate-correction dead time), **`Threshold_setting 6000 eV`**
- `Excluded_pixels: badpix_mask.tif`, `Flat_field: (nil)`
- **`Trim_directory: p6m0101_T8p0_vrf_m0p3_090729`**
- `Energy_range (0, 0) eV`, `Detector_Voffset 0`, `Detector_2theta 0`, `Polarization 0.990`,
  `Oscillation_axis X, CW`, `N_oscillations 1`
- MIME: `x-CBF_BYTE_OFFSET`, `BINARY`, `X-Binary-ID: 1`, `"signed 32-bit integer"`, `LITTLE_ENDIAN`,
  6224001 elements, 2463 x 2527, padding 4095

The SSRL 60-0101 headers carry no `Gain_setting` line. Threshold and trim directory are the gain/trim
state the header records, and both are identical for all 29 frames.

The following vary per frame. They are pinned in `projects.tsv`, checked on download, build and verify,
and copied into the index:
- timestamp, exposure time and period
- count cutoff (895,232-1,670,339; the camserver derives it from the exposure time)
- excluded-pixel count (1238 in 2011, 1685 in 2012-13, 1778-1784 in 2014-15, as the bad-pixel mask grew)
- wavelength, distance, beam centre (constant 1231.5, 1263.5), start angle and increment
- `X-Binary-Size` and `Content-MD5`

Per-frame background levels vary with exposure (0.2-3 s), which is the same within-regime spread as
the 1-10 s range of the accepted ADSC recipe.

## Selection (discover.sh, scripts/discover_pins.py)

1. On the IRRMC search `beamline=BL12-2` (82 projects, a single page on 2026-11-30), collect the 52
   `jcsg/*.tz|*.tar.gz` links and byte-sort them. The `other`, `pandda1` and `ssgcid` links are ignored.
2. Probe every link with one 262,144-byte range. That is enough to inflate the tar headers and the CBF
   text header of the first `.cbf` member.
3. Keep **every** project whose first `.cbf` header matches the regime: 29 of 52. There is no
   subsampling. The 23 excluded:
   - **10** 2009 archives (PSI2): the first member is a MarCCD `.mccd` frame. That is another detector
     and format.
   - **2** archives on PILATUS 6M **S/N 60-0113** (GS14034A_4dgu, MA16109D_4djn). That is a
     different detector unit, with threshold 5300 eV, mid gain, trim `p6m0113_E10600_T5300_vrf_m0p20.bin`
     and a different header layout.
   - **11** archives on S/N 60-0101 whose header has an **empty `Trim_directory:` line**. All were
     collected 2012-02-28 to 2012-03-11, with the same threshold of 6000 eV. Frames from Jan 2012 and May
     2012 name the pinned trim directory, so this is most likely a camserver metadata gap rather than a
     different trim. They are still excluded, so that every kept frame states the same trim. Admitting
     them would raise the count to 40 frames (995,840,160 B, just under the cap).

`scripts/projects.tsv` pins the following for each project:
- URL, archive size (Content-Range total), Last-Modified and ETag
- DOI
- first `.cbf` member name and size
- the per-frame header values listed above, including `Content-MD5`

The frame payload is therefore pinned before the first download.

## Bounded download

`download.sh` never fetches whole archives. For each project it requests ranges from byte 0, growing
the prefix from 4 MiB in 1 MiB steps up to a 16 MiB cap. It stops as soon as the first `.cbf` member
inflates completely. The final length depends only on the archive bytes, not on how the transfer was
interrupted. The CBF members are 6.23-6.27 MB and inflate from about 4 MB of gzip.

Each chunk must be an exact `206` whose `Content-Range` total is the pinned archive size and whose
`Content-Length` is the requested length. Partial chunks are kept and resumed. Transfers are
stall-bounded (`--speed-limit 1024 --speed-time 120`) and have no `--max-time`. A prefix is accepted
only if all of the following pass:
- tar header checksums
- the pinned member name and size
- the CBF regime and pinned header values
- the Content-MD5 of the binary section
- a full decode to exactly 6,224,001 int32 values

## Decoding

- **gzip/tar**: `zlib.decompressobj(31)`, looping over `unused_data` (multi-member safe). The tar walker
  verifies header checksums. It skips directories (`./`), symlinks, hard links, pax headers and non-CBF
  files such as `.IsUploaded`, and honours GNU `L` long names.
- **CBF**: the text header ends at the `0C 1A 04 D5` marker. The binary section is `X-Binary-Size`
  bytes and is followed by 4095 bytes of padding.
- **Byte offset**: running sum from 0 of int8 deltas. `0x80` escapes to an int16, an int16 of `0x8000`
  escapes to an int32, and an int32 of `0x80000000` escapes to an int64. The stream must yield exactly
  6,224,001 values in exactly `X-Binary-Size` bytes, all within int32.
- **Output**: the values are written as little-endian int32, unchanged. Sentinels are not remapped,
  and nothing is masked, cropped or flipped.

`scripts/selftest.py`, which `build.sh` runs first, checks both decoders (build and verify) on synthetic
input:
- every escape class at its exact boundaries: deltas ±127, -128, +128, ±32767, -32768, 32768,
  2^31-1, -2^31, 2^31 and -(2^32-1)
- truncated streams, trailing bytes and int32 overflow, which must be rejected
- a full-size synthetic frame in a GNU tar.gz with a directory, a symlink, a non-CBF file and a GNU
  long-name `.cbf` member, which must decode byte-exactly
- a truncated prefix, which must be reported incomplete
- a corrupted binary, which must fail the Content-MD5 check, and a 60-0113 header, which must be rejected

## Pixel content and missing-value policy

Checked on the probe frame `WS20613E_4j5o` (`./C8_6/C8_6_9_00011.cbf`, 0.198 s, 0.8265 A, 200 mm):

- Min -2, max 159,775, 1,362 distinct values, active-pixel median 8 counts.
- **-1** (526,101 pixels, 8.45%) is exactly the inter-module gap lattice: 11 bands of 17 rows and
  4 bands of 7 columns, with no -1 inside the modules. build.sh and verify.sh require every gap pixel
  to be -1 in every frame. This doubles as a geometry check.
- **-2** (1,685 pixels) are the excluded pixels of `badpix_mask.tif`. The count equals the header's
  `N_excluded_pixels = 1685`.
- 15 pixels above 32,767 and 7 above 65,535. All 7 above 65,535 (including the frame maximum 159,775 at
  y=567, x=1196) are at recurring hot-pixel positions (see below); 3 of the pixels above 32,767 are
  frame-unique and spot-like, i.e. genuine reflections.

Both sentinels are detector-native values and are **kept as stored**. Per frame, the index records
`count_minus1`, `fraction_minus1`, `count_minus2`, `pixels_gt_65535` and `fraction_gt_65535`, next to
`n_excluded_pixels` from the header. No other negative value is allowed. The degeneracy floor, applied
identically in build and verify:
- values >= -2
- at least 128 distinct values and a modal fraction of at most 0.5
- at least 85% of pixels >= 0
- every gap pixel equal to -1
- max >= 256, with at least 20 pixels >= 100
- at most 16 constant rows outside the 187 gap rows
- no duplicate frames

**Hot pixels and width honesty.** Values above 65,535 are mostly not Bragg peaks. They are unmasked
hot or defective pixels at fixed detector positions, which the header's bad-pixel mask does not
exclude. `scripts/hot_pixel_census.py` (documentation only; build and verify do not run it) uses these
definitions: a position is *recurring* if its value exceeds 32,767 in two or more of the 29 frames; a
high pixel elsewhere is *frame-unique*; a pixel is *spot-like* if any of its 8 neighbours is at least
2% of its value. On the built samples:

- 78 recurring positions. Every frame has between 1 and 32 of them above 32,767. The most frequent are
  (y=2428, x=286) in 15 frames, (567, 1196) and (2429, 286) in 12, and (267, 718), (310, 807),
  (782, 1247) and (1034, 929) in 11. The global maximum, 1,086,845 in `SP18005A_4l1n`, and the
  159,775 maximum of `WS20613E_4j5o` are the same pixel (567, 1196).
- 253 pixels above 65,535 in 26 frames. 218 of them lie at 63 recurring positions (58 of the 218 touch
  a -2 excluded pixel). The other 35 are frame-unique: 27 are spot-like, in 4 frames
  (`CP20730B_3snk` 12, `SP7919F_4yod` 7, `WS.A20810A.DMAP1_4iej` 7, `CL5305C_4r0k` 1), and 8 are
  isolated pixels of unclear origin.
- Frame-unique, spot-like pixels above 32,767 (genuine strong reflections) occur in 9 frames, 101
  frame-unique pixels above 32,767 in total.

The hot pixels are detector-native output and are kept as stored, like the sentinels; nothing is
masked, clipped or flagged.

int32 is justified as follows:
- every CBF header declares `signed 32-bit integer`;
- the -1/-2 sentinels rule out any unsigned type;
- raw stored values exceed 65,535 in 26 of 29 frames, mostly at hot pixels;
- genuine reflections exceed 32,767 in 9 frames, which rules out int16;
- any narrower type would need a remap or clipping, which the protocol forbids.

Most pixels are small background counts, so the upper byte lanes are essentially `00`, or `FF` on the
gap lattice and bad pixels. Values above 65,535 are a tiny fraction (at most 26 of 6.2 M pixels per
frame), and the index reports `pixels_gt_65535` and `fraction_gt_65535` for every frame.

## Build and verify

- `build.sh` runs the self-test and checks the saved licence page. It then decodes every prefix with
  `scripts/irrmc_cbf.py` (segment-wise byte-offset decoder) and writes
  `samples/<id>/pilatus6m_sn60_0101_diffraction_frame_i32/<project>__<frame>.i32le` and
  `index/<id>/samples.jsonl`, which carries DOI, member, CBF metadata, sentinel and high-count
  statistics and the SHA-256. It also writes `filtered/<id>/ingest_stats.json` with the realized prefix
  lengths.
- `verify.sh` (`scripts/verify_frames.py`) does not import the build module. It re-derives each frame
  with `gzip.GzipFile` and the `tarfile` module in streaming mode, and parses the header with its own
  code. It decodes with an independent byte-by-byte decoder and byte-compares each sample. It
  recomputes the statistics, index fields and degeneracy floor, and checks the sample-directory/index
  match, the manifest counts and the 1 GB cap.

## Relation to existing families

- `irrmc_aps19id_adsc_q315_diffraction_frames_u16` uses the same portal and the same measurement type,
  but none of the same files, and different detector physics. It is a fibre-optic-taper **CCD** (ADSC
  Q315r) at APS 19-ID: uint16 with a 40 ADU pedestal, read noise, a smooth non-zero background and
  saturation at 65535. This family is a **hybrid photon-counting pixel array** at SSRL BL12-2, in the
  JCSG consortium: native int32, no pedestal or read noise, a Poisson background of a few counts,
  negative gap and bad-pixel sentinels in a fixed lattice, and raw values beyond 16 bits (mostly hot
  pixels). The format is CBF byte-offset, not SMV.
- `empiar_10318_microed_diffraction_frames_u16` is electron diffraction on a CMOS camera (uint16).
- `empiar_13137_empad_ptychography_diffraction_f32` is the accepted 32-bit diffraction family: 32-bit
  float, background-subtracted 128x128 EMPAD pixel-array frames of convergent-beam electron 4D-STEM
  diffraction. This recipe differs in content and representation: X-ray Bragg spots from protein
  crystals, raw integer photon counts with no background subtraction, native int32 with negative gap
  and bad-pixel sentinels, and a 2463x2527 multi-module lattice.
- Novelty kind: new content in a known modality (spot diffraction). The main breadth risk is that `zlsim` finds these
  frames close to another sparse-count int32 family. That will only be known after the build.

## Known limitations

- The first `.cbf` member in tar order is often not exposure 00001 (e.g. `_00505`, `_01430`). It is an
  arbitrary frame of a sweep, which is fine for one-frame-per-crystal sampling. Some are MAD/SAD
  energy sweeps (`_E1_`/`_E2_` in the name).
- `WS20613E_4j5o` is a room-temperature, multi-crystal project. Its frame is one ordinary rotation image.
- `CL5305C_4r0k`, `MI15778A_3r4k` and `MJ10610B_3rh7` were collected on the same day (2011-02-05) and
  are different targets.
- Search results and archives can drift. discover.sh reports whether a fresh run still reproduces the
  pins, and the pinned Content-MD5 makes any changed frame fail loudly.
