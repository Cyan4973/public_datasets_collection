# HTAN-HMS t-CyCIF RareCyte channel frames uint16 development

## Outcome

Accepted `idc_htan_hms_tcycif_rarecyte_channel_frames_u16`. It holds native 16-bit epifluorescence camera counts from the full-resolution channel images of the 16 HTAN-HMS tissue-based cyclic immunofluorescence (t-CyCIF) whole-slide images of colorectal adenocarcinoma. The slides were imaged on a RareCyte CyteFinder at 20x (0.65 µm/px) and are hosted by the NCI Imaging Data Commons (IDC) as DICOM VL Whole Slide Microscopy.

This is a new source (`new_source`) within 16-bit fluorescence microscopy. The local 16-bit fluorescence families are `bbbc021_microscopy_tiff_u16` and `bbbc039_microscopy_tiff_u16`: widefield cell-culture images from the Broad BBBC archive. Neither the multiplexed whole-slide tissue imaging, the RareCyte instrument line nor the IDC HTAN collection exists locally or downstream.

## Source and rights

- Source: the IDC AWS Open Data bucket `idc-open-data`, one `.dcm` object per channel instance at `<crdc_series_uuid>/<crdc_instance_uuid>.dcm`. Access is anonymous HTTPS byte-range GETs.
- Pins: object size and S3 ETag (single-part MD5) for each of the 112 instances used, checked on every header GET. A SHA-256 is recorded for each frame at download time. Objects (1.08–2.06 GB) are never fetched whole.
- License: CC BY 4.0. Evidence:
  - The IDC v3 API `GET /v3/collections/htan_hms` reports `licenses = [{CC BY 4.0, series: 31}]`.
  - IDC v3 `/sql` reports `license_short_name = 'CC BY 4.0'` and `source_DOI = 10.5281/zenodo.12666872` for all 16 pinned SM series.
  - IDC's licensing documentation says `license_short_name` is the series-level license attribute to read.
  - `download.sh` re-fetches both responses and fails unless they still say CC BY 4.0.
  - The Zenodo landing page is blocked from this network and was not read.
- Attribution: HTAN-HMS (Harvard Medical School HTAN Atlas Center), the IDC DICOM conversion (doi:10.5281/zenodo.12666872), and IDC (Fedorov et al., RadioGraphics 2023).

## Shape and conversion

A full-resolution channel instance (for example 31137 × 25051 px, 775 frames) is 1.08–2.06 GB, above the 1 GB recipe cap. The sample unit is therefore the source's own atomic stored unit: one 1024 × 1024 DICOM TILED_FULL frame. It is the contiguous range `PixelData + k × 2,097,152`, copied verbatim from uncompressed explicit-VR-little-endian PixelData (BitsStored 16, PixelRepresentation 0, MONOCHROME2).

- No re-cutting, cropping, concatenation, rescaling or byte swapping.
- Only complete, unpadded tiles are used.
- RESAMPLED pyramid levels are never emitted. The smallest DNA level was used once, at authoring time, as a tissue map.

Selection is pinned in `frames.tsv`; the rule is documented in `scripts/select_frames.py`.

- Interior tissue tiles are those whose DNA footprint has a 10th percentile at least 4× the slide background, with all 8 neighbours at a mean at least 4× background.
- Four positions per slide are taken at evenly spaced ranks of the interior tiles.
- DNA (cycle 1) is taken at all four positions.
- Marker *j* of slide *s* is taken at position *(j+s) mod 4*.

The series are split by staining regime. DNA is dense nuclear texture. The marker series covers six antibody stains: Pan-cytokeratin, aSMA, CD45, CD68, Ki67 and CD31.

Excluded:
- the 8 later DNA cycles (the same nuclei re-imaged);
- the 3 control (autofluorescence) channels;
- the remaining 18 markers.

## Accepted output

| Series | Samples | Values | Bytes |
|---|---|---|---|
| `tcycif_dna_hoechst_frame_u16` | 64 | 67,108,864 | 134,217,728 |
| `tcycif_antibody_marker_frame_u16` | 96 | 100,663,296 | 201,326,592 |
| **Total** | **160** | **167,772,160** | **335,544,320** |

- Every sample is 1,048,576 uint16 values (2 MiB). The median sample is 1,048,576 values.
- Slides: 16 of 16, with 10 frames each.
- Download: about 339 MB (160 frames, 112 × 32 KiB headers, license JSON).
- DNA frames: mean 1,847–22,697, distinct values 16,219–64,719, saturation at most 3.3%.
- Marker frames: mean 322–16,059, distinct values 865–64,073, largest single-value share at most 1.9%.
- Strict v2 verdict OK:
  - DNA: best_bf 1.42 (`delta_int`). Nearest family is `mmgdb_sara_uterine_mmg_codes_i16` at fdist 0.18, d_bf 0.85.
  - Markers: best_bf 1.79 (`tokenize_numeric_sorted`). Nearest family is the OOD family `scanarray_cy5_scan_u16` at fdist 0.25, d_bf 0.18.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings. `verify.sh`, re-run by me: verify ok (160 samples, 112 headers, 16 slides). The verifier is independent of the build code: it parses headers by byte pattern and compares every sample byte for byte with its downloaded frame.
- `build.sh` / `recipe.py build`: reads only `.data/downloads` (frames, header prefixes, saved HTTP response headers) and re-checks SHA-256s. No network calls and no credentials anywhere in the recipe.
- Live reproducibility probe: 64-byte head and tail range GETs of 3 pinned frames (DNA, Ki67, CD31 on different slides) match the local samples exactly.
- Byte inspection (stdlib `array`, 15 samples):
  - No zeros; the background floor is about 200–2,900 counts; saturation at 65535 is real.
  - Lag-1 correlation is 0.92–0.97 and lag-1024 is 0.91–0.97, above lag-1023 (0.86–0.95), while lag-512 is about 0. This confirms correct alignment and a 1024-wide row-major tile.
  - All 160 SHA-256s are unique.
  - Cross-channel correlation at shared positions is −0.13 to 0.50, so there are no near-duplicates.
- Homogeneity: within-marker variation across slides is as large as between-marker variation, and the unit, lattice and camera are the same. Pooling the six markers is therefore one regime.
- Rights: I opened the downloaded IDC collection and per-series SQL responses (CC BY 4.0, 16 of 16 series; colon adenocarcinoma) and IDC's licensing page.
- Novelty:
  - `novelty.py --terms`: no matches.
  - `--type`/`--instrument`/`--archive`: only bbbc007, bbbc021 and bbbc039 share the measurement type; no other family shares the instrument line or archive.
  - `novelty.py --url` crashes on a malformed URL in another recipe, so I replaced it with a grep: the only other IDC recipes are `idc_pancancer_nuclei_seg_ann_polygon_x_f32` (accepted, 32-bit polygons) and an EA1141 mammography draft.
- Minor, non-blocking documentation imprecisions:
  - The README quotes a DNA zlib ratio of about 1.07; I measured 1.09–1.16.
  - The DNA `semantic_meaning` gives a floor of "~500"; the lowest frame minimum is 205.
