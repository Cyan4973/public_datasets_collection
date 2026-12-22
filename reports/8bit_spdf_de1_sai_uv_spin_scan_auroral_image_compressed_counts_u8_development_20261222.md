# DE-1 SAI vacuum-UV spin-scan auroral images, compressed counts uint8 development

## Outcome

Accepted `spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8`.

**Source.** The NASA SPDF/CDAWeb product `uv_sai_cdaweb` v01: daily CDFs of the Dynamics Explorer 1 Spin-scan Auroral Imager (SAI) vacuum-ultraviolet photometer (University of Iowa, PI L. A. Frank, 1981-1991).

**Novelty.** UV auroral imaging with quasi-logarithmic u8 count codes already exists locally (`spdf_polar_vis_earth_camera_compressed_counts_u8`), and the 16-bit IMAGE WIC family is a close relative. The novelty is therefore labelled `new_content_same_modality`: a different instrument, decade, 7-bit compression table and spin-scan geometry.

**Strict v2.** Measured `OK`:
- best_bf 2.10, top op `zl.delta_int`, production gap -2.25%;
- nearest family local `openscore_string_quartets_mscx_note_pitch_u8`: fdist 0.275, d_bf 0.20, c_top3 0.20, not a clone;
- Polar VIS is not among the 10 nearest;
- no redundant, sibling, fill or interleave warnings.

## Source and rights

- **Source.** 400 daily files `de_uv_sai_YYYYMMDD_v01.cdf`, evenly spaced over the 1,861 archived days (1981-09-23..1991-02-18): indexes floor((2j+1)·1861/800).
- **Location.** NASA's anonymous HelioCloud mirror `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/de/de1/images_sai/uv_sai_cdaweb/`, which mirrors `https://spdf.gsfc.nasa.gov/pub/data/de/de1/images_sai/uv_sai_cdaweb/`.
- **Pinning.** Each key is pinned by size, S3 ETag and LastModified in `sources.tsv`. The scripts enforce its SHA-256, `e57fd8da…5a5f`.
- **Access.** Only the needed 16 KiB blocks are fetched: CDF structure, plus the Image_Counts, Filter, Epoch and ExpandedCount leaves. Every range GET carries `If-Match` with the pinned ETag and must return 206 with the pinned total size in Content-Range.
- **Download.** The realized range cache is 191,663,342 bytes, against 3,980,395,875 bytes for whole files.
- **Format.** CDF v2.6, single file, NETWORK encoding, column-major, per-variable GZIP compression (CVVR).
- **License: CC0-1.0.** The NASA Science Data license page says that, unless a file is marked with a restrictive notice, data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data". `download.sh` re-fetches the page and checks the sentence.
  - DE-1 was a NASA Explorer mission. The CDF global attributes carry no restrictive notice, and both readers reject such wording.
  - No DOI or SPASE rights record exists for this product. Many accepted NASA recipes (HEASARC, IMAP, MAST, GOLD, PDS) already rest on this page alone.

## Shape and conversion

Each natural record is one spin-scan image: one `Image_Counts` record, CDF_UINT1 `[121 image_column, 150 image_row]`.

**Image geometry.** The image is built one scan line per 6 s spacecraft spin, as the mirror steps 0.25° per rotation. Most images use 120 columns. Some 1986 images are reduced-width scans, and the CDF stores zeros in their unused columns; these native zeros are kept.

**Conversion.** The GZIP CVVR is inflated, and each record's 18,150 bytes are written unchanged as one sample. Storage has the column index fastest, which is raster order, declared as axes `[image_row, image_column]`.

**Values.** They are the instrument's on-board quasi-logarithmic codes: 0-32 are exact counts, then 16-code groups whose step doubles, up to code 127 = 1984 counts. They are not expanded through `ExpandedCount` or `Intens_Tables`. The table is pinned and checked identical in all 400 files.

**Frame policy**, applied in record order:
1. Filter must be (12, 1300 Å).
2. Epoch must be valid and inside the file's UTC day.
3. No code may exceed 127. Codes above 127 are documented overflow, and 255 is the FILLVAL; such frames are dropped whole.
4. Mode share must be below 0.80, and the frame must hold at least 16 distinct codes.
5. No byte-identical repeat within the day.

There is no thinning. Geolocation arrays, scan and image headers, orbit and attitude vectors, and lookup tables are excluded.

## Accepted output

- Source records in the 400 files: 20,186
  - Source filters: 12/1300 8,001; 2/1310 7,443; 1/1500 3,431; 3/1250 1,045; others 266
- Dropped:
  - other filters: 12,185
  - overflow: 39
  - flat: 58
  - time: 0
  - duplicates: 0
- Primary samples: 7,904, all SHA-256 distinct, from 278 of the 400 days
  - Epochs: 1981-09-25T11:45Z to 1990-10-06T11:11Z
  - Per year: 1981 106, 1982 386, 1983 1,103, 1984 1,275, 1985 1,487, 1986 1,509, 1987 1,351, 1988 517, 1989 165, 1990 5
  - Frames per day: 1-103, median 25
- Primary values and bytes: 143,457,600 (uint8)
- Sample size: 18,150 values (150 × 121), every sample
- Pooled top codes: 0 (18.1%), 1 (9.7%), 2 (7.7%), 3 (5.7%)
- Per-frame statistics:
  - maximum code: median 70, max 127
  - distinct codes: 16-109, median 68
  - mode share: max 0.792
- Aggregate SHA-256 of samples in index order: `5261eabed0e182df9478c13599f31f0ff2fbe0979f917d710867143947de8337`

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8`: PASS, no warnings.
- **Verify.** I ran `bash staging/.../verify.sh`; it succeeded in 13 s. Its checks:
  - the synthetic self-test;
  - `verify_samples.py`, an independent CDF v2 walk with no code shared with `cdf2.py`/`sai.py` and the gzip module instead of zlib, which re-derives and byte-compares all 7,904 samples;
  - every index field, the ingest totals, cross-day duplicates, the pooled mode, scope (278 days, 1981-1990) and the manifest totals.
- **Local build and no secrets.** `build.sh` uses local files only. The scripts contain no network or credential code; only `download.sh` and the authoring-only `discover.sh` use curl.
- **Byte inspection** (stdlib, scratch under `/tmp/autocollect/`):
  - Orientation: lag-1 and lag-121 autocorrelations are both about 0.93, and lag-150 is low, which confirms 121-wide rows. An ASCII thumbnail shows the sunlit disk with a bright dayglow limb.
  - Native codes: the histogram jumps at codes 33 and 48, where the table's step doubles (172 frames have mode 33). This signature means the codes are native, not a remap.
  - Near-duplicates: consecutive frames of a day share a median of 13% identical pixels (p90 35%, max 74%), with mean absolute difference 4.3 codes. They are not near-duplicates.
  - Reduced-width scans: about 15% of frames have 20 or more all-zero columns, in clusters of 21, 41, 61 and 81. These are mostly 1986 images; the rest are genuinely dark columns. All-zero columns total 7.2% of output bytes. They are source-stored zeros, not added by the recipe, and the fill check does not trigger.
  - Year-to-year variation: median mean code ranges from 49 (1981) to 4.6 (1986) and zero share from 0.03 to 0.33. This is illumination and orbit-precession variation within one instrument, filter and code lattice, not a regime mix.
- **Rights.** I read the downloaded NASA license HTML (CC0 sentence present). I dumped the global and variable attributes of `de_uv_sai_19840211_v01.cdf`: no restrictive notice. The VAR_NOTES confirm the quasi-log compression, the ExpandedCount meaning and overflow above 127. Probes for SPASE and CDAS metadata failed: hpde.io now redirects to a parked lander, and cdaweb.gsfc.nasa.gov times out through the proxy.
- **Novelty.** `novelty.py --terms`, `--type`, `--instrument` and `--archive` found no prior DE-1 use. A manual grep of datasets/, staging/, attempts/ and pipeline/ agrees. `novelty.py --url` crashes on an unrelated malformed recipe URL; this is a tool bug, and the grep covered it.
- **Documentation note.** The manifest title's "400 Days Evenly Spaced 1981-1991" describes the pinned selection. The realized output (278 days, 1981-09..1990-10) is stated in the README scope paragraph and the filtering text. The manifest describes the unused column only as "the 121st column in most frames"; the reduced-width 1986 scans are recorded in this report.
