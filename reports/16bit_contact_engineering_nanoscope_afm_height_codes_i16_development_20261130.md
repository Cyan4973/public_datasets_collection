# contact.engineering Nanoscope AFM height codes int16 development

## Outcome

Accepted `contact_engineering_nanoscope_afm_height_codes_i16`. It holds the first Height image of each original Nanoscope-format (file versions 5.12-7.30) atomic-force-microscopy file uploaded to 28 CC BY 4.0 contact.engineering publications, stored as the native little-endian int16 Z codes copied verbatim.

This is the corpus's first scanning-probe material at any width. Same-host relative: `contact_engineering_bjp_in625_wyko_opd_height_f32`. It shares the measurement type, but it is a Bruker Contour GT-I white-light interferometer stored as float32, with different files and different instrument physics. An earlier screened-out idea, `contact_engineering_afm_nanoscope_height_maps_f64`, used the platform's derived detrended f64 NetCDF. This recipe is the native-width fix taken from the original files.

## Source and rights

- Surface list: `https://contact.engineering/manager/api/surface/?limit=400` lists 388 published surfaces, 370 Nanoscope (`di`) topographies on 59 surfaces.
- Data objects: 225 pinned original datafiles (`kind = raw`), 419,602,432 bytes. `sources.tsv` pins topography id, datafile id, filename, size and MD5 (the S3 single-part ETag). The signed S3 URLs are re-issued by the anonymous API on every `download.sh` run.
- License: every used publication (25-29, 39, 42-44, 193-196, 263-265, 270-273, 340, 342-345, 347, 349, 408) returns `"license": "ccby-4.0"`. Its DataCite record (resourceTypeGeneral `Dataset`) carries rightsList `CC-BY-4.0` (legalcode URI). `download.sh` re-checks the license for every publication on every run.
- Attribution: per-sample DOIs (`10.57703/ce-*`) appear in `samples.jsonl` and `sources.tsv`. Author groups are Thimons, Gujrati, Ma, Ugar, Cihan, Esawi and Persson et al.

## Shape and conversion

One natural record is one AFM scan: one file's first `\*Ciao image list` section, which must be `@2:Image Data: S [Height]` with 2 bytes/pixel. Its `Data length` bytes at `Data offset` (asserted equal to rows×cols×2 and to the header length) are copied unchanged, in file row order (bottom scan line first). The Z scale, sensitivity, scan size, plane-fit fields and rail counts are kept as per-sample metadata only.

The two series are split by code lattice, decided from header markers:

- `nanoscope_capture_height_codes_i16`: raw controller captures. Markers are `Offline planefit: None`, `Plane fit: 0 0 0 5` exactly, and a full-range hard scale. Codes sit on the fixed controller LSB (0.0050354 or 0.006713765 V/LSB, about 0.07-0.12 nm/code), and the per-line offsets are kept. Instruments: Dimension V (v7.20), Extended MultiMode and Extended BioScope (v5.12).
- `nanoscope_offline_planefit_height_codes_i16`: files saved after offline flattening and re-quantized per file to the int16 range (`Offline Planefit: Full`, `Plane fit ... 2`).
  - 32 maps are Bruker NanoScope outputs (Dimension V, Quadrexed D3100).
  - 51 maps (pubs 263-265 and 408) are Veeco diInnova exports written in Nanoscope format by SPMLab. The surface metadata reads "AFM model: veeco diinova" and the files are `*.flt.spm`. All 51 headers carry identical template constants (`Plane fit: 346 342 172.5 2`, `Zsens 402.7 nm/V`, hard 0.0050354 V/LSB). The scale formula code × soft/65536 × Zsens still reproduces contact.engineering's own `height_scale`.

Exclusions, all documented:

- 123 v9/v10 four-byte ZSensor files
- 15 v0x05320001 `*_mod` files with non-zero plane-fit coefficients (pubs 221/225/235/236)
- 4 files with a non-standard Z scale (pubs 286-289)
- 3 byte-identical re-uploads (pub 350)
- 7 capture maps with more than 1% of codes at the map minimum or maximum

## Accepted output

| series | maps | values | bytes | surfaces | shapes |
|---|---|---|---|---|---|
| capture | 135 | 35,389,440 | 70,778,880 | 12 | 135 × 512² |
| offline plane-fit | 83 | 59,703,296 | 119,406,592 | 16 | 49 × 1024², 31 × 512², 3 × 256² |
| total | 218 | 95,092,736 | 190,185,472 | 28 | |

- Pinned files: 225; maps dropped for saturation: 7 (29365, 31864, 31865, 31873, 31874, 31903, 31910)
- Sample sizes: minimum 65,536 values, median 262,144, maximum 1,048,576
- Capture versions: 0x05120000 × 75, 0x07200000 × 60. Realtime planefit is Line × 129 and Offset × 6. No capture map has zero row means.
- Offline versions: 0x07300000 × 54, 0x05120000 × 21, 0x05330001 × 8. 66 of 83 maps have zero row means. The first image is Retrace in 31 maps.
- Veeco diInnova SPMLab exports: 51 maps, 97,910,784 bytes (51.5% of the total)
- Aggregate SHA-256 of the samples in index order: `55db9162e35d28ef46332c60fd02f7db8effbd588e91c1e75dd0527ef5983658`
- Breadth (zlsim): OK
  - capture: nearest family `downstream:cov_elev`, distance 0.0878
  - offline: nearest family `physionet_mmgdb_sara_uterine_mmg_i16`, distance 0.0308, loss 0.133, so not compression-equivalent

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` and it passed: an independent parser confirmed byte equality, index fields, the dropped set and the manifest counts. `build.sh` and its scripts make no network calls.
- **Download:** the log shows 225/225 cache hits and `nanoscope_ok` checks, 419,602,432 bytes.
- **Bytes:** I decoded all 218 samples with `struct`. Ranges, distinct codes, rail counts and row-mean flags match the index.
  - Low-byte entropy is about 8.0 bits throughout. No value dominates any map (max mode fraction is about 0.7%).
  - The worst retained rails are 0.954% (31872 at +32766) and 0.795% (29364 at -32768).
  - Near-duplicates: horizontal-delta correlation fingerprints over all same-shape pairs peak at 0.51, so there are none.
  - Smooth capture scans (100-500 nm) have horizontal deltas of only -3..+4. That is natural oversampling.
  - Pub 29's 5 offline maps carry NanoScope's offline-rescale lattice: deltas fall in a few clusters, a gain of about 180-745 codes per original LSB plus the plane ramp. This is native upstream structure, not a recipe remap, and covers about 1.3 MB.
- **Headers:** I tallied every pinned file's header per publication. The marker classification holds. The SPMLab group's markers are template constants, and its regime assignment is backed by the observed full-range normalization and row flattening (47/51 maps) rather than by the header.
- **Rights:** I read the license field and the DataCite rightsList in the local publication JSONs, and a live GET of publication 263 returned `ccby-4.0`. No credentials appear in any script.
- **Novelty:** `novelty.py` (URL, terms, `--type`, `--instrument`, `--archive`) finds no AFM material locally, in the registry or ledger, or downstream. The same measurement type and archive appear only at 32 bits from an optical profiler. The label is `new_source`, not `new_modality`.
