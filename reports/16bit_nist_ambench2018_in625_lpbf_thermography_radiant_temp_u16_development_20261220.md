# NIST AM-Bench 2018 IN625 LPBF thermography radiant-temperature uint16 development

## Outcome

I accepted `nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16`. It holds per-frame radiant-temperature images from NIST's off-axis high-speed thermal camera (1,800 frames/s). The camera recorded the two AM-Bench 2018 commercial laser powder bed fusion builds of IN625 bridge structures (195 W, 800 mm/s, 20 µm layers, 0.1 mm hatch).

The family is a sparse, structured 16-bit regime. Each frame is mostly the source's "not measurable" zero, with melt-pool, cooling-track and spatter blobs on a 1 °C integer lattice from 545 to 1194 °C. It differs from the accepted:
- `zenodo_flir_vue_iceberg_thermal_u16`: dense, near-ambient microbolometer scene temperature.
- `nist_ammt_overhang_x16_meltpool_camera_u8`: 8-bit visible coaxial melt-pool camera.
- `nist_ambench2022_ti64_photron_keyhole_xray_frames_u16`: dense X-ray DN.

Strict v2 is STRONG. The nearest family is `tr_ood:vacv_core_segmentation_volume_u16` at fdist 0.6005, d_bf 7.8%, not a clone. The best depth-3 ratio is 50x, the top operation is `zl.sparse_num`, and gap_pct is +2.46.

## Source and rights

- Record: NIST Public Data Repository `ark:/88434/mds11dn8h01j`, version 1.1.1, doi:10.18434/M31935. Heigel, Lane, Levine et al., "In situ thermography of the metal bridge structures fabricated for AM-Bench 2018".
- License: NIST open license (https://www.nist.gov/open/license). Works of NIST employees are not subject to US copyright (17 U.S.C. 105). The page grants rights to publish, distribute and prepare derivatives, and asks for attribution. The record is not Standard Reference Data. The RMM record declares this license and `accessLevel = public`, and `download.sh` re-checks both on every run, along with each pinned zip's size, sha256 and download URL.
- Value semantics: NIST's own `MATLAB functions.zip` (4,890 bytes, sha256 `6abbee23…f34b`). `ConvertToTrueTemp.m` inverts Sakuma-Hattori on `double(RadiantTemp)+273.15` and keeps the "not measurable" 0 at 0. `MakeRadiantTempThermalVideo.m` labels the data "Radiant temperature (°C)".

## Shape and conversion

- Natural record: one camera frame, `Layer.RadiantTemp(:,:,k)`, written as raw little-endian uint16 in column-major order (camera row fastest). Values are copied bit for bit, with no remap, crop, transpose or emissivity correction.
- Two published file formats:
  - MAT v5 (`miCOMPRESSED` struct, `miUINT16`, 126×360×N): Build 1 layers 5–575, 58 layers.
  - MAT v7.3/HDF5 (deflate-chunked `/Layer/RadiantTemp`, 127×360×N): Build 1 tabs and all of Build 2, 57 layers.
  - `sample_shape` is recorded per index row. The 127th row is genuine image data.
- Acquisition: 115 HTTP Range requests fetch exactly one `.mat` local file record per zip (layer number ending in 5). Each record is CRC32- and size-checked against the central directory. The MP4s are never downloaded.
- Exclusions: 9 of the 122 layer zips (4 with no Range support, 5 with no RMM size/sha256), which leaves gaps at Build 1 layers 585/595 and Build 2 layers 215–275.
- Selection: a frame is active when at least 1% of its pixels are nonzero. From each layer's active list, 12 frames are picked by the midpoint rule.

## Accepted output

- Layers: 115 of 115 pinned (Build 1: 60; Build 2: 55; LEGS 46, OVERHANGS 17, BRIDGE 48, TABS 4)
- Source frames in these layers: 325,535, of which 150,104 are active
- Primary samples: 1,380 (12 per layer)
- Primary values: 62,843,040
- Primary bytes: 125,686,080 (90,720 or 91,440 bytes per frame)
- Pinned download: 548,535,890 bytes of `.mat` member records
- Zero fraction: 0.9657 overall, 0.877–0.990 per frame
- Nonzero range: 545..1194; 650 distinct values
- Aggregate SHA-256 of the samples concatenated in index order: `3634ecd166598c59b8b1b1da09a0baccbd35c292842745f3062b14f8abc7e112`

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **verify.sh.** I ran `verify.sh` myself: exit 0 in 2m51s, 115/115 layers, and every frame re-derived byte for byte by the independent `verify_lib.py`.
- **build.sh.** It reads only local records. The download log shows the driver's license, semantics, range-fetch and CRC checks all passed.
- **Independent decode.** For Build 1 layer 255, I raw-inflated the zip record, inflated `miCOMPRESSED`, and located the single miUINT16 element of 2·126·360·3411 bytes immediately after the dims `[126,360,3411]`. All 12 emitted frames match that buffer byte for byte.
- **Bytes and layout.**
  - ASCII renders of v5 and v7.3 frames show coherent melt-pool, cooling-track and spatter structure with no shear, which confirms the column-major stride.
  - The v7.3 127th row has the same value distribution as the other rows.
  - Nonzero deciles (≈557..908 °C) and the 545 floor agree across builds, formats and regions: one calibration, one unit.
  - Within-layer identical-pixel overlap is essentially zero (median 0.0, max 0.0035).
- **Fill.** The 0.987 mode share in Strict v2 is NIST's documented below-calibration 0, kept as published. It is comparable to the accepted AMMT melt-pool camera's source zero fill, and the 16-bit campaign priorities ask explicitly for sparse regimes.
- **Rights.** I read the RMM record (license, accessLevel) and the NIST open license page myself. There are no credentials in any script and no personal data.
- **Novelty.**
  - `novelty.py --terms` found no prior use in recipes, the registry or downstream.
  - `novelty.py --url` crashes on a malformed URL in an existing manifest, so I grepped for the record IDs instead; only this candidate appears.
  - Labelled `new_source`, not `new_modality`, because 16-bit thermal camera imagery already exists (FLIR Vue iceberg).
- **Documentation nit, not blocking.** README and the builder summary say "Seven zips are excluded". The listed exclusions (Build 2 211–230 and 251–270; Build 1 581–600; Build 2 231–250 and 271–280) are nine zips. The realized scope statements (115 layers, exact layer lists) are correct.
