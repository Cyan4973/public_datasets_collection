# PhysioNet myocardial perfusion CZT SPECT int16 development

## Outcome

Accepted `physionet_mps_czt_spect_volume_i16`: every reconstructed cardiac SPECT volume in the PhysioNet *Myocardial perfusion scintigraphy image database* 1.0.0, emitted as native signed 16-bit DICOM Pixel Data.

It is the first single-photon emission tomography (gamma camera) family in the corpus. Emission-tomography volumes already exist locally and downstream as whole-body PET (`tcia_lung_pet_ct_dx_u16`, downstream `whole_body_pet_activity_u16`), so the novelty is a new source and instrument line (a CZT multi-pinhole cardiac camera), not a new modality.

## Source and rights

- Source: https://physionet.org/content/myocardial-perfusion-spect/1.0.0/ (DOI 10.13026/ce2z-dw74, the only version, published 2025-09-09; UFG / Hospital Israelita Albert Einstein)
- Files: 103 `DICOM/<SOPInstanceUID>.dcm` objects, 50,744,236 B total. Each is pinned by name, size and sha256 in `scripts/dicom_pins.tsv`, and the pins are cross-checked against the upstream `SHA256SUMS.txt`, whose own sha256 is `9b5512a4…0eea4`.
- License: Open Data Commons Open Database License v1.0 (`LICENSE.txt`, sha256 `bcdfcd4f…12017`). The project page's access policy reads: "Anyone can access the files, as long as they conform to the terms of the specified license". There is no DUA and no credentialing. ODbL material has been accepted before (`physionet_mimic3wdb_abp_i8`, `openflights_airports`).
- Privacy: the depositors de-identified the files under DICOM profiles 113100/113101/113107. Only voxel values are emitted. `demographics.csv`, the NIfTI volumes and masks, and the helper script are never downloaded.

## Shape and conversion

- Natural record: one DICOM NM Image Storage object, multi-frame, implicit-VR little-endian, holding one 50 x 70 x 70 volume at 4.0 mm.
- Decode: a strict pure-stdlib parser checks the DICM magic, the transfer syntax, the SOP class, modality NM, GE manufacturer, RECON TOMO/EMISSION, VNA-NORMATIZADOR, MONOCHROME2, 70/70/50 geometry, 16/16/15 bits and PixelRepresentation 1. Pixel Data (7FE0,0010) must be the final element and exactly 490,000 B; it is copied byte-for-byte as little-endian int16 in slice-row-column order.
- RescaleSlope/Intercept are absent in all 103 files and none is applied. Nothing is cropped, masked or remapped.
- Values: the upstream archive normaliser (VNA-NORMATIZADOR v0.1.0) scaled each volume to 0..32767. The Smallest/Largest tags read 0/32767, and the observed max is 32767 in all 103 volumes.
- Zeros: 50.5–54.7% per volume (median 52.2%), formed by the circular reconstruction support plus four fully empty end slices. They are kept as real stored values.
- Acquisition labels: the project page says rest-only, but the per-file ImageID tag reads 81 `ReconRest`, 2 `ReconRest-1`, 6 `ReconRest prone`, 8 `ReconStress gate` and 6 `ReconStress pron`. All labels share the camera, collimator, tracer, grid, normaliser and value statistics, so they form one series. The label is recorded per sample as `image_id` in the index.

## Accepted output

- Pinned DICOM files decoded: 103
- Exact pixel duplicates dropped: 0
- Primary samples: 103 (series `mibi_czt_spect_volume_i16`)
- Primary values: 25,235,000
- Primary bytes: 50,470,000
- Sample size: 245,000 values (490,000 B) each
- Distinct values per volume: min 2,339, median 14,207, max 19,374
- Zero fraction per volume: 0.5046 / 0.5218 / 0.5468 (min / median / max)
- Header census: 81 distinct PatientIDs; 40 same-patient pairs, each differing in 45.7–49.5% of voxels
- Aggregate SHA-256 of the samples, concatenated in sorted path order: `05b4885886c57863438c74ed4965a5e0b4c62bc62807ffcf20ba4eb7ff7655d8`
- zlsim: OK, nearest `downstream:openf1_rpm` at distance 0.0962 (loss 0.0551), mode share 0.5345

## Judge checks

- `python3 tools/autocollect/gate.py staging/physionet_mps_czt_spect_volume_i16`: PASS, no warnings.
- `bash staging/physionet_mps_czt_spect_volume_i16/verify.sh`: verify=ok, 103 samples, 50,470,000 B. build.sh, verify.sh and the parser contain no network calls.
- Independent header dump (my own parser) on one file: confirmed transfer syntax 1.2.840.10008.1.2, NM, MPH_27_45 pinhole collimator, Tc99m window 126.45–154.55 keV, 16/16/15 signed, window 16383/32767, and Pixel Data ending exactly at EOF (492,648 B).
- Value structure on 5 volumes across all label groups: gcd 1 and mostly unit gaps between distinct values, so no widened code lattice; all 256 low-byte values occur. An ASCII rendering of a central slice shows the LV myocardial ring inside a circular support. Zero counts per slice are 4,900 at both ends and about 2,003 in central slices.
- Near-duplicates: 5^3 block-mean correlations over all 5,253 pairs reach at most 0.961 (median 0.786). Voxel-level checks of the top pairs give corr 0.934 for a same-patient ReconRest-1/ReconRest pair (MAD 402) and 0.904 for the top unrelated pair. These are distinct records.
- Rights: opened the pinned LICENSE.txt (ODbL v1.0) and the live project page (open access policy, ODbL for files). No credentials in any script. PatientID is absent from the index and the ingest stats (grep count 0).
- Novelty: `novelty.py --url/--terms/--type/--instrument/--archive` found no SPECT, scintigraphy or gamma-camera family locally, in the registry, in the ledger or downstream. The `--list-width 16` downstream list holds PET and CT families only.
- Residual caveats: the scope is small in absolute terms (about 50 MB, one site, one camera), but it exhausts the whole published population. The rest-only claim on the project page conflicts with the DICOM ImageID tags; the recipe documents this and keeps the label per sample.
