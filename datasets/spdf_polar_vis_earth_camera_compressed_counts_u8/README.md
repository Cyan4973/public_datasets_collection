# Polar VIS Earth Camera: Native 8-bit Quasi-log Far-UV Image Counts, 256 x 256 per Exposure, UInt8

This recipe collects native `CDF_UINT1` image counts from the Earth Camera of
the Visible Imaging System (VIS) on NASA's Polar spacecraft (ISTP, PI L. A.
Frank, University of Iowa). The Earth Camera is a far-ultraviolet imager with
a single UV filter ("filter 0", peak 1304 A, about 124-149 nm) and a field of
view of about 20 x 20 degrees. It imaged the auroral oval, the polar cap and
the sunlit dayglow from high-latitude apogee. Each sample is one 256 x 256
exposure of the instrument's on-board quasi-logarithmic 8-bit count codes,
copied unchanged.

## Source

- Bucket: NASA GSFC HelioCloud,
  `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/polar/vis/vis_earth-camera-full/YYYY/po_earth-camera-full_vis_YYYYMMDD_vNN.cdf`.
  It is an anonymous mirror of `https://spdf.gsfc.nasa.gov/pub/data/polar/vis/vis_earth-camera-full/`,
  not requester-pays. `spdf.gsfc.nasa.gov` times out through the authoring
  proxy. The same host serves the accepted FAST ESA, ISIS-2, ICON IVM and
  RBSP REPT recipes, which cover other missions and instruments.
- Holdings, listed 2026-12-20: one file per day from 1996-04-30 to
  2008-04-28.
  - 1996-2001: 13.8-18.9 GB per year, about 50-78 MB per day.
  - 2002: 10.7 GB. 2003: 13.1 GB.
  - 2004-2006: 1.4-2.4 GB per year, about 4-11 MB per day.
  - 2007: 5.6 GB.

  File versions run from `v01` to `v07` and vary by day, so each file is
  pinned exactly. Every pinned object has a single-part S3 ETag, which is its
  MD5.
- File layout, checked for every file:
  - CDF v3 (v3.4 in the probes), uncompressed, single file.
  - **Encoding 1** (NETWORK, big-endian values), **column-major**.
  - Per-variable GZIP compression. Image_Counts is stored one record per
    CVVR. Tiny non-record-varying variables such as `Sensor` sit in plain
    VVRs.
- Variables used:
  - `Image_Counts`: `CDF_UINT1 [256,256]`, `DEPEND_1 = image_column`,
    `DEPEND_2 = image_row`, FILLVAL 255, CATDESC "256 x 256 Ultra-Violet
    Image (quasi-logarithmically compressed counts)".
  - `Sensor`: non-record-varying, 0 means Earth camera.
  - Per-record: `Epoch` (CDF_EPOCH), `D_Qual` (CDF_INT4), `Filter`
    (CDF_INT4 [2], number and wavelength) and `Int_Time_Half` (CDF_DOUBLE, ms).
  - `ExpandedCount`: CDF_REAL4 [256], the compression table.

## Selection

- **Days.** June 1 of every year from 1996 to 2007. Among the calendar days
  checked, 06-01 is the only one that exists and holds more than a token
  amount of data in all twelve years (other dates have near-empty files of
  about 0.1 MB in some years). The twelve files total 536,551,020 bytes,
  from 4.1 MB (2006) to 78.2 MB (1998). They are pinned in `sources.tsv`,
  whose SHA-256 the scripts enforce.
- **Frame policy**, applied in record order and identical in build and
  verify:
  1. `Sensor` must be 0 (file level).
  2. Filter number must be 0 (UV); otherwise `dropped_filter`.
  3. `D_Qual` must be 0. Its bits are 0 = frame sync error, 1 = frame
     counters error and 2 = image data fill frame, per the file TEXT. The
     D_Qual FILLVAL is rejected too. Otherwise `dropped_quality`.
  4. At most 2,048 pixels (3.1%) may hold code 255; otherwise
     `dropped_fill_block`. In the 2006 probe, a frame flagged D_Qual = 4 had
     4,242 such pixels. Unflagged frames have about 160-275.
  5. The most frequent code must cover less than 80% of pixels, and the frame
     must hold at least 32 distinct codes; otherwise `dropped_flat`. This
     removes all-dark and near-constant frames.
  6. `Epoch` must fall inside the file's day (fatal otherwise).
- **Thinning.** The passing frames of a day are thinned to at most 160, at
  indexes `floor((2j+1)*n/320)` for j = 0..159. If 160 or fewer pass, all are
  kept. Consecutive frames are about 54-64 s apart and nearly identical, so
  thinning spreads the samples across the day.
- **Realized yearly balance** (build of 2026-12-20, 1,783 frames total):

  | year | records | dropped D_Qual | dropped fill block | candidates | kept |
  |---|---|---|---|---|---|
  | 1996 | 1427 | 30 | 0 | 1397 | 160 |
  | 1997 | 1334 | 22 | 0 | 1312 | 160 |
  | 1998 | 1534 | 10 | 0 | 1524 | 160 |
  | 1999 | 1478 | 8 | 0 | 1470 | 160 |
  | 2000 | 1513 | 270 | 5 | 1238 | 160 |
  | 2001 | 1549 | 9 | 10 | 1530 | 160 |
  | 2002 | 266 | 0 | 0 | 266 | 160 |
  | 2003 | 1151 | 19 | 5 | 1127 | 160 |
  | 2004 | 213 | 43 | 2 | 168 | 160 |
  | 2005 | 113 | 1 | 0 | 112 | 112 |
  | 2006 | 77 | 6 | 0 | 71 | 71 |
  | 2007 | 543 | 16 | 6 | 521 | 160 |

  No frame was dropped by the filter rule or the flat rule. 2006 is the
  thinnest year, at 71 frames (44% of a full year), and 2005 has 112.

## What is emitted

The recipe emits one primary series, `polar_vis_earth_camera_uv_image_counts_u8`,
with one sample per frame: 65,536 bytes, uint8.

- **Order.** Stored order is the CDF column-major order of dims
  `[image_column, image_row]`, so the column index varies fastest. Each 256
  consecutive bytes are one image row, from column 1 to column 256, and the
  rows run 1..256. For sensor 0 the file TEXT gives the display convention:
  row 1 at the top, column 1 on the left. No flip, transpose or crop is
  applied.
- **Values are compressed codes, not counts.** `ExpandedCount` is identical
  in every file, and the build checks this. Codes 0-63 are exact counts.
  Each further block of 32 codes doubles the step: 2, 4, 8, 16, 32, then 64.
  Examples: code 64 = 64.5, 80 = 96.5, 128 = 259.5, 192 = 1039.5 and
  255 = 4063.5, so a 12-bit count range is mapped onto 8 bits. The recipe
  does **not** expand through this table or through `Intens_Table` (kR).
- **Leftmost-column marker.** Column 1 of every frame is a bright instrument
  column: 184-187 in 1997-06-01 frames, 255 in 2006-06-01 frames (about 256
  of the frame's 255-valued pixels). It is native content and is kept, not
  cropped.
- **Code 255** is the declared FILLVAL. Image_Counts VAR_NOTES says: "The
  appearance of the actual count value 255 is rare. When displaying an image,
  it works best to use the fill value as an overflow (i.e. brightest) value."
  The recipe keeps it inside frames (overflow plus marker column) and drops
  frames that carry fill blocks (rule 4).
- **Value character in the probes.**
  - 1997-06-01: frame modes about 27, 186-236 distinct codes, minimum 0,
    maximum up to 255.
  - 2006-06-01: dayside frames have modes 19-66 with about 5% mode share.
    Nightside frames have mode 0 with an 11-54% share. 115-170 distinct
    codes.
  - The scout's 1997-01-01 probe: modes 85-87.

  - Realized output, per-year median frame mode: 17 (1996), 27, 19, 23, 32,
    23, 19, 0 (2003), 19, 128 (2005), 48 (2006), 91 (2007). The highest
    per-frame mode share is 0.538 (a 2006 nightside frame). Per-year maxima
    are below 0.26 in every other year. Frames hold 115-256 distinct codes.
    Code 255 appears in about 0-2 pixels per frame up to 2004. From 2005 on
    it appears in about 255-270 pixels, the leftmost-column marker.
  - Pooled over all 116,850,688 output bytes, the top codes are 19 (2.94%),
    18 (2.79%), 17 (2.71%) and 16 (2.51%), so no single value comes close to
    80%. The "bias mode about 86" seen in the scout's 1997-01-01 probe is not
    a dominant code on these June days.

  The background level thus varies with date, viewing geometry and dayglow.
  Integration times differ by era. In the realized output, `Int_Time_Half` is
  18,000 ms in 1996-1997, 16,250 ms in 1998-2004 and 25,250 ms in 2005-2007.
  The values are kept as index fields and are not normalized.
- **Index fields:** the required keys, plus `sample_shape`, `sample_axes`,
  `year`, `date`, `record`, `epoch_utc`, `int_time_half_ms`,
  `filter_wavelength_angstrom`, `source_key`, `source_variable`,
  `distinct_values`, `min`, `max`, `mode_value`, `mode_fraction`,
  `count_255` and `sha256`.
- **`filtered/<id>/ingest_stats.json`** holds the per-file drop counts,
  candidates and selected frames, their totals, and the pooled top codes with
  their shares (for the bias-mode share check).
- **Not emitted:** `Headers`, `Pix15Lat`/`Pix15Lng`, `Look_Dir_Vctr`,
  `Rotatn_Matrix`, spacecraft vectors, color tables, `ExpandedCount`,
  `Intens_Table`, and the low/medium resolution visible cameras (a separate
  product, `vis_visible-imager-full`).

## Homogeneity

The series is one coherent material:
- one instrument (the Polar VIS Earth Camera, sensor 0);
- one filter (UV, 1304 A; checked per frame);
- one on-board compression table (checked per file);
- one 256 x 256 geometry;
- one product, `vis_earth-camera-full`.

It covers solar-cycle and seasonal variation across 1996-2007 within that
single encoding. One representative series is emitted, and there are no
sibling channels.

## Rights

- The raw "full" product has **no DOI or SPASE record of its own**. Probed
  SPASE paths under `NASA/NumericalData/POLAR/VIS/EarthCamera*` returned 404.
- DataCite record of DOI 10.48322/ma2e-tm75, "Polar Visible Imaging System
  (VIS) Earth Camera Images, Calibrated (E0), 4 min Data" (Frank, L. A.;
  Candey, R. M.; publisher Space Physics Data Facility): `rightsList`
  "Creative Commons Zero v1.0 Universal", `rightsIdentifier` `cc0-1.0`. Its
  SPASE page declares `https://spdx.org/licenses/CC0-1.0.html`.
- DataCite record of DOI 10.48322/acg3-wk97, "Polar Visible Imaging System
  Earth Camera Key Parameters" (Frank, L. A.; SPDF): `cc0-1.0`.
- NASA Science Data license page (<https://science.data.nasa.gov/about/license>):
  "Unless the data file is marked with a restrictive notice or license, data
  that is provided from a NASA-led mission including observations,
  engineering, calibration, and auxiliary data are licensed as Creative
  Commons Zero. There are no restrictions on the usage of these data." Polar
  was a NASA ISTP mission, and the files carry no restrictive notice.
- `download.sh` re-fetches all three documents and fails unless the CC0
  statements are still present. The same rationale (SPDF DOI CC0 plus NASA
  policy) was accepted for `nasa_spdf_fast_esa_ees_raw_counts_u8`.

## Scripts

- `download.sh`
  1. Runs the self-test.
  2. Fetches and checks the license evidence.
  3. Does a one-byte liveness GET.
  4. Fetches each pinned file whole into a `.part` file with
     `curl -C - --speed-limit 1024 --speed-time 120 --retry 10`. Before
     renaming, it checks the size, the MD5 and the CDF v3 magic.
  5. Re-checks every MD5.
  6. Runs `polar_vis.py inventory`, which applies every identity and layout
     check and fully decodes and policy-filters all 12 files.

  Expected transfer is 536,551,020 bytes, plus about 0.1 MB of license
  documents.
- `build.sh`: runs the self-test, then `polar_vis.py build`, using local
  files only.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`.
  1. Re-derives every sample with its own minimal CDF walk, independent of
     `cdfrange.py`.
  2. Byte-compares every sample and recomputes every index field and the
     ingest totals.
  3. Rejects degenerate and duplicate frames.
  4. Requires all 12 years.
  5. Checks that no code reaches 80% of the pooled output, and checks the
     manifest totals.
- `scripts/cdfrange.py`: adapted from the FAST ESA recipe's reader. It now
  accepts Encoding 1 (values decoded big-endian) and plain VVR leaves inside
  compressed variables. Its synthetic writer gained column-major and
  non-record-varying options.
- `scripts/selftest.py`: builds synthetic Polar-VIS-like CDFs (NETWORK,
  column-major, GZIP CVVRs, 200 frames). They exercise every policy branch,
  the 160-frame thinning, and a plain VVR variant. The extractor and the
  verifier must agree byte for byte and field for field. It also checks
  rejection of:
  - Sensor 1;
  - IBMPC encoding;
  - a row-major file;
  - wrong dims;
  - a wrong CATDESC;
  - another ExpandedCount table;
  - an Epoch outside the day;
  - a corrupted gzip member.

## Notes

- **Novelty.** `tools/autocollect/novelty.py --terms polar_vis earth-camera "Polar VIS" vis_earth`
  matches nothing in recipes, the registry or downstream, only this
  candidate's ledger row. No recipe uses `polar/vis`. 8-bit raw space frames
  in the corpus are planetary or astronomical cameras (IUE, Cassini ISS,
  Voyager, Viking lander, JunoCam). None images Earth's aurora from orbit
  with an on-board quasi-log code. The scout's Strict v2 probe on 39
  1997-01-01 frames returned OK (nearest `vel3d_beam_amplitude_u8`, fdist
  0.29). On the realized 1,783-frame build (all 12 years), the build-phase
  run of `tools/autocollect/strict_v2.py gate` returned verdict OK:
  - best_bf 1.594, top op `zl.sparse_num`, gap -1.42%;
  - nearest `boreas_velodyne_alpha_prime_intensity_u8`: fdist 0.237,
    d_bf 0.063, c_top3 0.246, not a clone;
  - next nearest: `statlog_landsat_satellite_u8` (fdist 0.309) and SIFT
    descriptors (0.328);
  - sampled mode share 0.080;
  - no fill or interleave warnings, and no siblings.
- **Validation.** The extractor and the independent verifier were checked on
  the real pinned 2006-06-01 file (4,124,948 bytes, MD5 = ETag). Both found
  77 records, 6 dropped for D_Qual (all six had D_Qual = 4, the fill-frame bit) and 71 identical
  frames. The 1997-06-01 file's identity attributes, variable types and
  ExpandedCount table were checked from a sparse head-plus-tail probe.
