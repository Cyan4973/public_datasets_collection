# HTAN-WUSTL IMC Histone H3 ion-count images, uint16: development report

## Outcome

Accepted `idc_htan_wustl_imc_marker_ion_counts_u16`. It holds native 16-bit Imaging Mass Cytometry (IMC) per-pixel ion counts of the anti-Histone H3 antibody channel, a nuclear marker, for every IMC region of interest (ROI) in the HTAN-WUSTL collection of the NCI Imaging Data Commons (IDC). The tissue is human pancreatic ductal adenocarcinoma, acquired by laser ablation with CyTOF time-of-flight ion counting (Hyperion-class).

Novelty: this is a new source (`new_source`) within 16-bit multiplexed tissue imaging.
- The local 16-bit fluorescence families measure camera photon counts: `bbbc021_microscopy_tiff_u16`, `bbbc039_microscopy_tiff_u16` and `idc_htan_hms_tcycif_rarecyte_channel_frames_u16`.
- IMC measures metal-isotope ion counts by mass spectrometry.
- No IMC family exists locally or downstream at any width. The only attempt, `bia_sbiad3694_imc_kidney_ion_counts_f32`, was rejected as a 32-bit clone of h1_dx44.

The recipe differs from the candidate card. The card proposed the 8 coded antibody markers (CD3, CD4, CD20, CD45, CD45RO, Ki-67, Vimentin, SMA). The builder's probes showed those are 8-bit-range data in a 16-bit container:
- 81% zeros;
- only 17 of 6.5 M probed values above 255;
- near-certain fill warnings.

Histone H3 is the dense channel that genuinely uses 16 bits, and it is present once in every ROI of both panels. The dataset id keeps the word "marker"; this is acceptable because Histone H3 is an antibody marker channel.

## Source and rights

- Source: the IDC AWS Open Data bucket `idc-open-data`, one whole `.dcm` object per channel instance at `<crdc_series_uuid>/<crdc_instance_uuid>.dcm`, fetched by anonymous HTTPS.
- Instance list: pinned once with IDC v3 `/sql` plus header probes to identify the uncoded Histone H3 channel, and committed as `instances.tsv`.
- Pins: object size and S3 ETag (single-part MD5) for each of the 78 objects, 90,265,594 bytes in total. `download.sh` fails on any mismatch.
- License: CC BY 4.0. Evidence:
  - `GET /v3/collections/htan_wustl` reports `licenses = [{CC BY 4.0, series: 228}]`, the whole collection.
  - `/sql` reports `license_short_name = 'CC BY 4.0'`, `source_DOI = 10.5281/zenodo.12689993` for 78 of 78 pinned series.
  - `download.sh` re-fetches both responses and fails unless they still say CC BY 4.0; `verify.sh` re-checks them.
  - The Zenodo landing page returns 403 from this network and was not read. This is the same evidence path as the accepted `idc_htan_hms_tcycif_rarecyte_channel_frames_u16`, `idc_ea1141_ge_pristina_dbt_raw_projection_u16` and `idc_pancancer_nuclei_seg_ann_polygon_x_f32`.
- Attribution: HTAN-WUSTL (Washington University in St. Louis HTAN Atlas Center), the IDC DICOM conversion (doi:10.5281/zenodo.12689993), and IDC (Fedorov et al., RadioGraphics 2023).

## Shape and conversion

Each natural record is one IMC ROI channel image: a single-frame DICOM VL Whole Slide Microscopy instance whose one frame equals the total pixel matrix.

The headers are validated as follows:
- PixelMed TIFFToDicom from `HTAN-WUSTL/IMC_Final/*.ome.tiff`;
- explicit VR little endian, uncompressed;
- MONOCHROME2, BitsAllocated/BitsStored 16, PixelRepresentation 0;
- a single optical path (45, 'Histone H3');
- OW PixelData of exactly 2 × Rows × Columns bytes, followed only by a (FFFC,FFFC) padding element.

The bytes `[pixel_offset, pixel_offset + 2·Rows·Columns)` are written unchanged as one row-major little-endian uint16 sample per ROI. Rescale is identity (slope 1, intercept 0). There is no remap, narrowing, cropping or concatenation.

Degenerate images (fewer than 16 distinct values, or one value filling 80% or more) are fatal in both the build and verify.

Excluded:
- the other 26–27 channels of each ROI: the sparse 8-bit-range markers, and the DNA intercalators, which are a different staining process.

## Accepted output

| Series | Samples | Values | Bytes |
|---|---|---|---|
| `imc_histone_h3_ion_counts_u16` | 78 | 44,821,530 | 89,643,060 |

- Scope: all 78 HTAN-WUSTL IMC ROIs (37 from the 27-channel panel, 41 from the 28-channel panel) from 9 patients. No ROI is filtered out.
- Sample size: median 395,676 values; minimum 4,536 (a complete 54×84 ROI); maximum 1,806,915 (1551×1165).
- Values:
  - per-ROI maxima 75–27,222;
  - 3,041,557 values (6.79%) above 255;
  - three ROIs have a maximum of 255 or less and are kept as natural records;
  - no value is 65535.
- Per-ROI statistics:
  - mean 1.45–211;
  - distinct values 49–3,085;
  - zero share 0.07%–53.9% (7.46% overall);
  - largest mode share 0.539.
- Download: 90,265,594 bytes plus a few KB of license JSON.
- Strict v2 verdict OK:
  - best_bf 2.40 (`zl.delta_int`), production gap −0.65%, mode share 0.20.
  - Nearest families: MESSENGER FIPS PHA time-of-flight (fdist 0.176, d_bf 0.167); bbbc039 microscopy (fdist 0.187, d_bf 0.048, c_top3 0.054; it compresses similarly but is separated by features); azure_llm2024 tokens (fdist 0.190); GBM CSPEC counts (fdist 0.199).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, re-run by me: verify ok (78 samples, 89,643,060 bytes, median 395,676, 3,041,557 values above 255).
  - `verify_samples.py` is independent of the build code. It finds PixelData by byte search, compares every sample byte for byte, and recomputes all index statistics and the manifest counts.
  - It also checks the license JSON and that no patient ID appears in the index.
- Build locality: `build.sh` and `recipe.py build` read only `.data/downloads`. There are no network calls (grep finds no curl or urllib in the build or verify code) and no credentials anywhere in the recipe.
- Independent byte check: I wrote my own tag search to locate the OW PixelData in each `.dcm` file. The result equals the sample bytes for all 78 ROIs.
- Byte inspection (stdlib `array`, 10 samples covering both panels and all three ROIs with max ≤ 255):
  - Dense ROIs have a contiguous integer lattice with no gaps below 200, so the data was not rescaled.
  - Distributions are heavy-tailed count distributions.
  - Lag-1 correlation is 0.56–0.89 horizontally and vertically, and about 0 at random lags, which confirms row-major alignment.
- Near-duplicates: all 78 SHA-256s are unique. The 78 source OME-TIFF paths in the headers are distinct, and no two ROIs share a shape.
- Homogeneity: the two panels overlap.
  - zlib ratio quartiles: 1.80–2.09 (27-channel) against 1.83–2.36 (28-channel).
  - p99 quartiles: 413–632 against 221–451.
  - Zero share and share above 255 ranges also overlap.
  - It is one stain, one unit and one instrument and conversion pipeline.
- Rights:
  - I opened both saved IDC license responses and re-fetched the collection endpoint live (CC BY 4.0, 228 series).
  - De-identified HTAN participant IDs appear only in the committed pin list, as in the accepted HTAN-HMS `frames.tsv`.
- Novelty:
  - `novelty.py --url` finds no matches.
  - `--terms` finds no IMC family other than the rejected BIA f32 attempt.
  - `--type`/`--instrument`/`--archive` return 0/0/0.
  - In the vocabulary, 16-bit fluorescence microscopy already exists, hence `new_source` rather than `new_modality`.
- Minor, non-blocking documentation imprecisions:
  - The manifest says "DICOM has no RescaleSlope/Intercept". The headers carry RescaleIntercept 0 and RescaleSlope 1, which is identity.
  - "typical per-ROI means 5-270" should read 1.45–211.
