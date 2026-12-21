# HTAN-HMS t-CyCIF RareCyte channel frames (uint16)

Native 16-bit epifluorescence camera counts from the **HTAN-HMS** collection of
the NCI Imaging Data Commons (IDC): 16 tissue-based cyclic immunofluorescence
(t-CyCIF) whole-slide images of colorectal adenocarcinoma resections (one per
patient). They were imaged on a RareCyte CyteFinder at 20x (0.65 um/px), with
36 channels per slide, and converted by IDC to DICOM VL Whole Slide
Microscopy. Each channel is a separate DICOM instance with an uncompressed
(explicit VR little endian) TILED_FULL pyramid. The full-resolution level is
stored as 1024x1024 uint16 frames.

## License

CC BY 4.0. Evidence:

- IDC v3 API `GET /v3/collections/htan_hms` returns
  `"licenses": [{"license_short_name": "CC BY 4.0", "series": 31, "size_TB": 1.233}]`.
  All 31 series of the collection are CC BY 4.0.
- IDC v3 `/sql` on table `index` returns `license_short_name = 'CC BY 4.0'`
  and `source_DOI = 10.5281/zenodo.12666872` for each of the 16 SM series used.

`download.sh` re-fetches both responses and aborts unless they still say
CC BY 4.0. Attribute HTAN-HMS (Harvard Medical School HTAN Atlas Center), the
IDC DICOM conversion (doi:10.5281/zenodo.12666872) and IDC
(Fedorov et al., RadioGraphics 2023).

## Sample unit: one stored DICOM frame

A full-resolution channel instance is 1.08 to 2.06 GB (for example
31137 x 25051 px, 775 frames), so a single channel image exceeds the 1 GB
recipe cap. The bounded natural record is therefore the source's own atomic
stored unit: one **stored DICOM WSI frame**. In a TILED_FULL native instance,
frame `k` is the contiguous byte range `PixelData + k * 2,097,152` of length
2,097,152. It is tile row `k // tile_cols` and tile column `k % tile_cols`.
Each sample is exactly one such frame, copied byte for byte. No frame is
re-cut, cropped, concatenated, rescaled or resampled. RESAMPLED pyramid
levels are never emitted. Only complete tiles are used (the last row and
column of tiles are padded in DICOM).

## Series

| series | content | samples | bytes |
|---|---|---|---|
| `tcycif_dna_hoechst_frame_u16` | cycle-1 DNA (Hoechst) counterstain, 4 interior tissue frames per slide | 64 | 134,217,728 |
| `tcycif_antibody_marker_frame_u16` | 6 antibody markers (Pan-cytokeratin, Aortic smooth muscle actin, CD45, CD68, Antigen Ki67, CD31), each once per slide | 96 | 201,326,592 |

Total: 160 samples, each 1,048,576 uint16 values (2 MiB), 335,544,320 bytes.

The two series are kept separate because they are distinct staining regimes.
The DNA dye gives dense nuclear texture over the full 16-bit range, with
saturated nuclei and an authoring probe zlib ratio of about 1.07. The antibody
channels show a background/autofluorescence floor plus sparse or structured
specific signal, with zlib ratios of about 1.2 to 1.7. Excluded:

- the 8 later DNA cycles, which re-image the same nuclei and would be sibling
  clones;
- the 3 `Control-*nm` background channels;
- the remaining 18 antibody channels, left out to bound the volume.

## Selection (pinned in `frames.tsv`)

`scripts/select_frames.py` documents the rule. It was run once on 2026-12-21
on small metadata probes. Inputs:

- IDC `/sql` instance lists;
- 32 KiB header prefixes of all 576 full-resolution instances;
- the single 1024x1024 frame of the smallest DNA pyramid level per slide,
  used only as a tissue map.

Rule:

1. Only complete 1024x1024 tiles are eligible.
2. A tile is *interior tissue* when two conditions hold. First, its footprint
   on the DNA overview has a 10th percentile of at least 4x the slide
   background, where background is the 10th percentile of the whole overview.
   Second, all 8 neighbouring tiles have a footprint mean of at least 4x the
   background. This rules out empty glass, tissue borders and slide edges.
3. Interior tiles (136 to 541 per slide) are sorted by frame index. Four
   positions are taken at ranks `floor((i + 0.5) * N / 4)`.
4. DNA: the cycle-1 DNA frame at all 4 positions. Markers: marker `j` of
   slide `s` (0..15 in PatientID order) is taken at position `(j + s) % 4`.

## Homogeneity checks

All 576 full-resolution instances (16 slides x 36 channels) share:

- the same panel in the same optical-path order;
- Manufacturer RareCyte, SeriesDescription t-CyCIF;
- ImageType `DERIVED\PRIMARY\VOLUME\NONE`;
- transfer syntax 1.2.840.10008.1.2.1;
- Rows = Columns = 1024, BitsAllocated = BitsStored = 16, HighBit 15,
  PixelRepresentation 0, MONOCHROME2;
- TILED_FULL organisation, one focal plane, one epifluorescence optical path;
- a PixelData length of NumberOfFrames x 2 MiB.

`download.sh` and `build.sh` re-check all of this for every instance used,
plus the pinned SOPInstanceUID, PatientID, optical path id/name, matrix size,
frame count and PixelData offset. They abort on any deviation.

## Scripts

- `download.sh` runs in two steps:
  - **License evidence:** the two small IDC API calls above.
  - **Per instance (112):** a 32 KiB range GET. The HTTP 206 Content-Range
    total and the ETag must equal the pinned object size and the S3 ETag
    (single-part MD5). The header is then parsed.
  - **Per frame (160):** a single 2 MiB range GET (`--max-filesize` guards
    against a non-range 200 reply). The frame is rejected if it is short or
    degenerate (fewer than 256 distinct values, or one value filling at least
    50%). Its SHA-256 is recorded in `frames.sha256`.
  - About 339 MB in total.
- `build.sh`: local files only. It re-parses each header with
  `scripts/dicom_sm.py` (element walker, self-tested on synthetic instances)
  and re-checks frame SHA-256s. It writes
  `samples/<id>/<series>/<patient>_<marker>_k<frame>_r<row>c<col>.bin` and
  `index/<id>/samples.jsonl`.
- `verify.sh`: `scripts/verify_frames.py` is independent of the build code.
  It re-checks headers by direct byte-pattern lookup, compares every sample
  byte for byte with its downloaded frame, recomputes statistics from a full
  histogram, and checks degeneracy, duplicates, the per-slide channel mix and
  the manifest counts and sizes.

## Caveats

- Frames are a bounded subset: 160 of the 432,360 stored full-resolution frames in
  the collection. Whole channel images are out of scope because of the cap.
- Marker brightness differs between markers. CD45 and CD68 are sparse, while
  Pan-cytokeratin and smooth muscle actin are dense where present. All are the
  same camera signal, unit and lattice.
- The DICOM conversion is labelled DERIVED (TIFF to DICOM by PixelMed).
  However, the full-resolution level holds the original stitched 16-bit pixel
  values without rescaling.
