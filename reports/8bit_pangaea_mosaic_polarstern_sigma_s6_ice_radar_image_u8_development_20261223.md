# Polarstern Sigma S6 ice-radar image uint8 development

## Outcome

Accepted `pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8`: native 8-bit X-band marine (ice) radar echo-intensity images from RV Polarstern's Sigma S6 digitiser, recorded during the MOSAiC drift (PS122/1–5, October 2019 to October 2020).

This is the first shipborne navigation/ice-radar image family in the corpus. The nearest 8-bit radar families are different:

- `fomo_navtech_cir304h_radar_polar_u8`: a 77 GHz FMCW robotics radar in native polar format.
- `nasa_pds_magellan_fmidr_sar_u8` and `nasa_pds_cassini_radar_bidr_sigma0_u8`: SAR backscatter.

Scanning-radar intensity imagery already exists at 8 bits, so this is labelled a new source, not a new modality.

## Source and rights

Five PANGAEA datasets, one per leg, each titled "Ice radar raw data (sigma S6 ice radar) of RV POLARSTERN during cruise PS122/n" (Krumpen et al., 2021):

| leg | DOI | images in leg | selected |
|-----|-----|--------------:|---------:|
| PS122/1 | 10.1594/PANGAEA.929434 | 19,760 | 37 |
| PS122/2 | 10.1594/PANGAEA.929435 | 19,886 | 36 |
| PS122/3 | 10.1594/PANGAEA.929438 | 28,175 | 51 |
| PS122/4 | 10.1594/PANGAEA.929439 | 17,582 | 32 |
| PS122/5 | 10.1594/PANGAEA.929440 | 10,168 | 20 |

- **Licence:** each leg's `?format=textfile` header reads `License: Creative Commons Attribution 4.0 International (CC-BY-4.0)`. `download.sh` fails unless that exact line is present.
- **Coverage:** the TIFFs are the `Binary` data objects of those datasets, so the licence covers them.
- **Citations:** all five are reproduced verbatim in the manifest and README.
- **Access:** anonymous per-file GETs from `download.pangaea.de/dataset/<id>/files/`, with patient handling of tape staging (HTTP 503). The login-gated allfiles bundle is not used.
- **Pinning:** all 176 source files are 1,051,674 bytes and SHA-256-pinned in `files.tsv`.

## Shape and conversion

- **Natural record:** one complete `S6_OUT0_YYYYMMDD_HHMMSS.tif`. That is a little-endian classic TIFF with one IFD, 1024x1024, 8 bits per sample, uncompressed, palette photometric, 128 strips of 8 rows, and GDAL_NODATA "0".
- **Palette:** the ColorMap is checked to be R=G=B=i*257 in every file, so the palette index is the intensity.
- **Conversion:** the 128 strips are concatenated in StripOffsets order and written unchanged as one row-major uint8 sample. Nothing is remapped, masked or tiled.
- **Metadata:** GeoTIFF scale and tiepoint, time and position go to `samples.jsonl` only.
- **Selection:** canonical file names only (temporary `_copying` and `.S6_*` names and duplicate rows are dropped). Keep days with an even day index since 2019-10-02 and, on each, the image nearest 12:00 UTC. Days without images are skipped, never padded. `build.sh` re-derives the selection from the local leg matrices and must match `files.tsv`.
- **Value semantics:**
  - Value 0 is the fixed corner mask outside the ~511.5 px range circle (0.217761 in 167 of 176 images).
  - Each image has a heading-dependent blind-sector wedge of ~70–80° at the receiver noise floor (values 10–12). It is native output and is kept.

## Accepted output

- Primary samples: 176 (one series, `sigma_s6_radar_intensity_u8`)
- Primary values = bytes: 184,549,376
- Sample size: 1,048,576 values each (1024x1024)
- Time span: 2019-10-02T05:49:53 to 2020-10-04T07:44:44 UTC
- Timing: 168 images within 1 h of noon; the other 8 are partial days at leg starts and ends (up to 6.17 h from noon)
- Location: 12 images south of 80°N (Svalbard, Fram Strait)
- Zero fraction min/median/max: 0.217761 / 0.217761 / 0.217946
- Dominant-value share: at most 0.366147
- Distinct values per image: 133–256
- Per-image maximum: 138–255
- Global H0: 5.33 bits
- Download: 191,889,267 bytes (TIFFs plus about 6.7 MB of leg matrices)
- Aggregate decoded SHA-256 (samples concatenated in index order): `9ee46a015e3e37c3c447962a0a8bf521cfba0c39a75abced93fbf3f947a9f7a5`
- Strict v2: STRONG
  - best_bf 2.765 via `zl.sparse_num`, gap_pct -0.51
  - nearest family `tr_ood:meped_tel90_p1_codes_u8` at fdist 0.406
  - no redundant series, sibling clones, fill warnings or interleave warnings

Known caveats:

- The images are the radar processor's scan-converted Cartesian product, not polar raw video.
- About 22 % of each image is the fixed zero mask, and about 17 % more is the noise-floor wedge.
- Images two days apart correlate at a median of 0.71, because the ship was moored in the same ice field. The images still differ substantially: the median mean absolute difference is 13.5 per pixel, the correlation falls to 0.32 at an 80-day lag, and every image is distinct.
- The README "Values" section understates two ranges. It says 167–256 distinct values and maxima of 181–255; the realized figures are 133–256 and 138–255. The lowest image is `S6_OUT0_20200819_093627`, taken in transit near the North Pole, and it is genuine radar texture.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself: "verify ok: 176 samples, 184549376 bytes".
- **Download log:** the current `download.sh` ran at 13:49 and its log ends "all 176 files valid", with each file re-checked against size, SHA-256 and the TIFF invariants.
- **Local-only build:** `build.sh`, `verify.sh` and the three helper scripts contain no network calls.
- **Independent decode:** my own struct-based TIFF parse of 7 samples (indices 0, 30, 60, 90, 120, 150 and 175, across all legs) matched the emitted samples byte for byte.
- **Tags:** I dumped every tag. SampleFormat is 1 (unsigned), GDAL_METADATA holds only COLORINTERP=Palette, and no tag carries a scale, offset or dB law.
- **Index checks:** the ColorMap is i*257 in all 176 index rows. The latitude pixel step is identical in all 176 (fixed 3 nmi range), and the ground pixel is ~10.87 m in all 176.
- **Visual check:** I rendered 9 thumbnails. They show real sea-ice radar scenes: ridges, melt ponds and leads, the rotating blind-sector wedge, and Svalbard land. None is degenerate.
- **Duplicates:** consecutive-image correlation and mean absolute difference were measured over all 175 pairs. All 176 sample sha256 values are unique.
- **Licence:** I read the License and Citation lines in all five local leg-matrix headers and compared them with the manifest citations.
- **Novelty:** novelty.py fails on `--url` (ValueError from a malformed URL elsewhere in the recipe set, a tooling bug), so I grepped all `datasets/*/manifest.toml`, the registry and the ledger for the PANGAEA IDs instead. Term search for "sigma s6", "ice radar", "marine radar", "navigation radar" and "PS122" found nothing locally or downstream. `--type/--instrument/--archive` returned 0/0/0.
- **Breadth:** the driver's Strict v2 output was reviewed; all four flag lists are empty.
