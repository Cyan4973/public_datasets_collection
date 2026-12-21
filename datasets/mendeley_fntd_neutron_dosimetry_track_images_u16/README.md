# FNTD neutron-dosimetry confocal readout images (uint16)

Raw 16-bit readout images of **fluorescent nuclear track detectors (FNTDs)**
from Mendeley Data [pwh8tph424 v3](https://data.mendeley.com/datasets/pwh8tph424/3)
(CC BY 4.0, DOI 10.17632/pwh8tph424.3), deposited by DKFZ / Heidelberg
University Hospital. The data were first produced for Schmidt et al. 2025,
*Med. Phys.* 52:e17799 (doi:10.1002/mp.17799) and reused by Thai et al. 2026,
*Radiat. Meas.* 107662 (nnU-Net recoil-proton segmentation;
[code](https://github.com/DKFZ-OpenMedPhys/deep-learning-for-neutron-dosimetry-with-FNTDs)).

## Material

- Al2O3:C,Mg FNTD crystals (Landauer, 8 x 4 x 0.5 mm) behind a 1 mm
  polyethylene converter, irradiated in six mono-energetic neutron fields at
  PTB: 1.2, 2.5, 5.0, 6.5, 14.8 and 19.0 MeV. Per energy, 3 detectors with
  100 fields each (1.0 mm² per detector), so 300 images per energy and 1,800
  in total. The detector list and energies come from the authors' `All_data.xlsx`.
- Readout (paper, section 2.2.2): Landauer **FXR-700RG** automated confocal
  FNTD reader, focal plane 2 µm below the polished face, 100 µm field side,
  512-pixel scan lines at about 38 µs dwell. The authors' MATLAB preparation for
  nnU-Net turned the readouts into the deposited 504x504 16-bit greyscale PNGs
  (`imagesTr/PTB_all_energies_1mm_no_background_NNNN_0000.png`). The exact
  preparation steps (an edge crop from 512 is likely) are in the paper's
  supplement, which I could not access. "no_background" is the authors' dataset name. From
  `All_data.xlsx` it most likely means that unirradiated background detectors
  are absent from this training set. Pixel values clearly sit on the crystal
  fluorescence pedestal (about 800-1,500) and have not been subtracted to zero.
- Content: sparse bright recoil-proton track spots on a noisy, row-anisotropic
  crystal fluorescence background. Track density changes with energy, and
  that is the physics signal. The six energies have the same detector type,
  reader, geometry, scale and value lattice. Probed frames use even values
  only (LSB 0), apart from rare 0 and 65535 pixels and a handful of odd values.
  The full build confirms this: of 457,228,800 pixels, 35 are 0, 58 are 65535
  and 35 are other odd values, all confined to 3 of the 1,800 frames
  (`ingest_stats.json`).

## Scope

All 1,800 imagesTr raw images, one sample per image:
1,800 x 504 x 504 uint16 = **914,457,600 bytes**. The geometry is fixed, so
this is exact and stays under the 1 GB cap.

The recipe leaves out:
- `labelsTr`/`labelsTs` binary masks: annotations, not measurements.
- `imagesTs`: 241Am-Be source irradiations at seven H*(10) levels (0-100 mSv).
  This is a different neutron spectrum and irradiation campaign, and it would
  take the output to about 1.98 GB.

## Access and download

The Mendeley per-file endpoint returns a Cloudflare 403 challenge to curl, so
the recipe uses only the bulk zip endpoint
`https://data.mendeley.com/public-api/zip/pwh8tph424/download/3`. That endpoint
answers 302 to a presigned S3 URL (`pwh8tph424-3.zip`, 1,080,829,436 bytes,
`X-Amz-Expires=300`).
Probing the central directory showed that the 1,800 imagesTr members lie
contiguously at the start of the zip (bytes 0-494,510,149). `download.sh`
therefore fetches only:

| file | bytes | check |
|---|---|---|
| `pwh8tph424-3.cd_tail.bin` (central directory + EOCD) | 1,139,722 | sha256 pinned |
| `pwh8tph424-3.imagesTr_prefix.bin` | 494,510,150 | every member CRC32/size/IHDR against the CD; sha256 pinned (0cd0b8ba…) |
| `dataset_v3.json` (API record) | ~6 KB | id, version, DOI, licence CC BY 4.0 |

The prefix arrives in 32 MiB ranged chunks. Each chunk goes back to the API
URL, which re-resolves the 300 s presign, and must return a 206 with the exact
`Content-Range: bytes a-b/1080829436`. A re-run resumes at the last complete
chunk.

## Build and verify

- `build.sh`: runs the self-test, then reader A (central-directory driven) and
  decoder A (strict 16-bit grey PNG; SWAR fast path for the Up filter and
  per-byte loops for Sub, Average and Paeth). It writes
  `samples/<id>/fntd_readout_intensity_u16/PTB_all_energies_1mm_no_background_NNNN.bin`,
  the index `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then walker B (a sequential local-header
  walk that ends each member at the deflate stream end and cross-checks the
  central directory) and the separately written decoder B. It byte-compares
  every sample and recomputes min, max, distinct values, mode share, zero and
  65535 counts, and sha256. It also checks the index, the ingest stats, the
  sample directory and the manifest totals.
- Missing values: no sentinel exists. 0 and 65535 pixels are kept. A decode
  failure, a degenerate frame (constant, fewer than 64 distinct values, mode
  above 50 %) or a duplicate frame is fatal.

## Notes and caveats

- Width honesty: the data are native 16-bit PNGs. Content spans roughly
  10-11 significant bits on an even lattice, comparable to MSB-aligned
  10/12-bit camera families. Values are stored unchanged, with no shift.
- An early Strict v2 gate on 12 probe frames (cases 1, 151, ..., 1651) returned
  STRONG (nearest family fdist 0.425: census PUMS person weight u16;
  production gap -0.02 %). The Strict v2 gate on the full build (its own 12
  evenly spaced samples) is also STRONG: nearest fdist 0.439
  (noaa_ndbc_adcp_current_speed_tenth_cms_u16), then census PUMS person weight
  (0.444) and darpa_ih_bbswir_ingaas_frames_u16 (0.483). best_bf 2.163,
  top op zl.delta_int, production gap -0.02 %, mode share 0.9 %, no fill or
  interleave warnings.
