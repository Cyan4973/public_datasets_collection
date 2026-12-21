# Polar VIS Earth Camera far-UV compressed counts uint8 development

## Outcome

Accepted `spdf_polar_vis_earth_camera_compressed_counts_u8`. The source is the NASA SPDF/CDAWeb product `po_earth-camera-full_vis`: daily CDFs of the Polar (ISTP) Visible Imaging System Earth Camera. This is the far-ultraviolet global auroral and dayglow imager of the University of Iowa (PI L. A. Frank).

This is the first Earth-auroral orbital imager in the corpus. 8-bit raw space-camera frames already exist (IUE SWP, Voyager ISS, Cassini ISS LUT8, JunoCam, Viking lander), so the novelty is labelled `new_source`, not a new modality. Strict v2 measured `OK`:
- best_bf 1.594, top op `zl.sparse_num`, production gap -1.42%;
- nearest family local `boreas_velodyne_alpha_prime_intensity_u8`: fdist 0.237, d_bf 0.063, c_top3 0.246, not a clone;
- no redundant, sibling, fill or interleave warnings.

## Source and rights

- Source: 12 whole daily CDFs, the June 1 file of each year 1996-2007, from `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/polar/vis/vis_earth-camera-full/YYYY/`. This is NASA's anonymous HelioCloud mirror of `https://spdf.gsfc.nasa.gov/pub/data/polar/vis/vis_earth-camera-full/`.
- Bytes: 536,551,020 in total, from 4.1 MB (2006) to 78.2 MB (1998). Each file is pinned by size, MD5 (equal to its single-part ETag) and LastModified in `sources.tsv`, whose SHA-256 the scripts enforce.
- Format: CDF v3.4, single file, NETWORK (big-endian) encoding, column-major, per-variable GZIP compression.
- License: CC0-1.0. The raw "full" product has no DOI of its own. The evidence is:
  - the NASA Science Data license page, under which data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data" unless the file carries a restrictive notice. The CDF global attributes carry none.
  - the DataCite records of two sibling SPDF products from the same camera and PI, 10.48322/ma2e-tm75 (Calibrated E0) and 10.48322/acg3-wk97 (Key Parameters), both `rightsIdentifier cc0-1.0`.
  - `download.sh` re-fetches all three documents and checks them.
  - The same basis was accepted for the FAST ESA and RBSP EMFISIS SPDF recipes.

## Shape and conversion

Each natural record is one Earth-camera exposure: one `Image_Counts` record, CDF_UINT1 `[256 image_column, 256 image_row]`. Each GZIP CVVR is inflated to exactly 65,536 bytes, which are written unchanged as one sample. Stored order has the column index fastest, which is raster order, declared as axes `[image_row, image_column]`. The values are the instrument's on-board quasi-logarithmic codes: codes 0-63 are exact counts, then each 32-code octave doubles its step. They are not expanded through `ExpandedCount` or `Intens_Table`. The table is checked identical in all 12 files.

Frame policy, applied in record order:
1. Sensor must be 0 (file level).
2. Filter must be 0 (UV).
3. D_Qual must be 0: bits 0 frame sync, 1 frame counters, 2 fill frame, per the in-file TEXT.
4. At most 2,048 pixels may hold 255. Code 255 is the FILLVAL, but per VAR_NOTES it serves as the overflow code.
5. Mode share must be below 0.80 and the frame must hold at least 32 distinct codes.

Passing frames are then thinned to at most 160 evenly spaced frames per day. The bright leftmost instrument column and in-frame overflow 255s are kept as native content.

## Accepted output

- Source records: 11,198
- Dropped for D_Qual: 434 (270 of them on 2000-06-01)
- Dropped as fill blocks: 28
- Dropped by the filter rule or the flat rule: 0
- Candidates: 10,736
- Primary samples: 1,783, all SHA-256 distinct
- Per year: 160 for 1996-2004 and 2007, 112 for 2005, 71 for 2006
- Primary values and bytes: 116,850,688 (uint8)
- Sample size: 65,536 values (256 x 256), every sample
- Pooled top codes: 19 (2.94%), 18 (2.79%), 17 (2.71%), 16 (2.51%)
- Frame distinct codes: 115-256
- Maximum frame mode share: 0.538
- Int_Time_Half: 18,000 ms (1996-97), 16,250 ms (1998-2004), 25,250 ms (2005-07), kept as index fields

## Judge checks

- `python3 tools/autocollect/gate.py staging/spdf_polar_vis_earth_camera_compressed_counts_u8`: PASS, no warnings.
- `bash staging/.../verify.sh`: run by the judge, succeeded in 27 s. Its checks:
  - the self-test, with 8 rejection cases;
  - an independent CDF walk (`verify_samples.py` imports neither `cdfrange` nor `polar_vis`) that re-derives and byte-compares all 1,783 samples;
  - every index field, the ingest totals, the 12-year coverage and the manifest totals.
- `build.sh` uses local files only. The scripts contain no network or credential code.
- Byte inspection (stdlib, scratch under `/tmp/autocollect/`):
  - Orientation: the bright marker is at offsets k*256 (column 0), not in row 0, confirming column-fastest order.
  - ASCII thumbnails show the sunlit Earth disk and dayglow.
  - Histograms show the quasi-log signature: the flat plateau over codes 64-95 confirms native codes, not a remap.
  - 255 pixels in frames with high counts are scattered (longest run 6 or less, no full rows) next to bright neighbours (mean 175-199): genuine saturation, not partial fill.
  - Consecutive kept frames, including the 1-minute-spaced frames of 2002 and 2004-06, are not near-duplicates: 2.6-12.7% identical pixels and about 0 gain from pairwise xz.
  - Epochs are monotone.
- Native late-era artifact, noted here: in 2005-07 the code histogram has an even/odd sawtooth (odd-code share 0.35-0.40 in 2005-06, 0.77 in 2007, against about 0.50 earlier), plus row banding and a higher background. This fits LSB bias from instrument aging under the same sensor, filter and compression table. It is native source content, not a regime mix.
- Rights: the judge opened the downloaded DataCite JSON (both cc0-1.0, publisher SPDF), the NASA license HTML (CC0 sentence present) and the CDF global attributes (no restrictive notice).
- Novelty: the grep and `novelty.py --terms`, `--type`, `--instrument` and `--archive` show no prior Polar VIS use locally, in the registry or downstream. `novelty.py --url` crashed on an unrelated recipe URL on the same host; this is a tool bug, and the direct manifest grep covered it.
