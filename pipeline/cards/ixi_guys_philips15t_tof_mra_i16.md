# IXI Brain Development Dataset (Imperial College London, CC BY-SA 3.0): 3D Time-of-Flight MR Angiography Volumes of Healthy Adults from the Guy's Hospital Philips 1.5T Scanner (IXI-MRA.tar members IXI*-Guys-*-MRA.nii.gz, 512x512x100, 0.47x0.47x0.8 mm), Native Int16 NIfTI Codes (low-count background, bright sparse inflow-enhanced vessels), One Subject Volume per Sample

- Candidate id: `ixi_guys_philips15t_tof_mra_i16`
- Width: int16
- Quantity: TOF-MRA magnitude intensity: background-suppressed tissue (mostly codes 0-10, Rician floor) with bright inflow-enhanced arterial vessels (hundreds of codes), so most voxels have small values and a sparse fraction is bright
- Source: https://brain-development.org/ixi-dataset/
- Resources: http://biomedic.doc.ic.ac.uk/brain-development/downloads/IXI/IXI-MRA.tar, https://brain-development.org/ixi-dataset/
- License: CC BY-SA 3.0
- License evidence: https://brain-development.org/ixi-dataset/
- License quote: The images in NIFTI format can be downloaded from here: T1 images ... MRA images ( all images ) ... This data is made available under the Creative Commons CC BY-SA 3.0 license . If you use the IXI data please acknowledge the source of the IXI data, e.g. this website.
- Natural record: One complete MRA NIfTI volume of one subject (one tar member IXI<id>-Guys-<nnnn>-MRA.nii.gz), 512x512x100 int16 voxels in native NIfTI order
- Estimated samples: 14
- Estimated primary values: 367,001,600
- Estimated download bytes: 215,000,000
- Estimated primary bytes: 734,003,200
- Decode path: IXI-MRA.tar is an uncompressed POSIX tar (12,377,712,640 bytes, Accept-Ranges: bytes). The builder walks the 512-byte tar headers with small curl range GETs (name at offset 0, octal size at 124, next header at the 512-byte-rounded offset), picks Guys members evenly spaced by subject ID, and range-fetches each member's gzip bytes (about 15 MB). Python gzip -> 352-byte NIfTI-1 header (datatype 4 int16, dims 512/512/100, slope 1, intercept 0, vox_offset 352) -> emit the int16 little-endian voxel bytes unchanged. Pure stdlib (gzip, struct). Pin member names, offsets, sizes and sha256
- Novelty kind: new_modality
- Measurement type: mri_tof_angiography_volume
- Instrument line: Philips 1.5T (Guy's Hospital, IXI protocol) 3D time-of-flight MRA
- Archive collection: IXI Dataset (brain-development.org / biomedic.doc.ic.ac.uk, Imperial College London)
- Novelty evidence: No recipe, registry, ledger or downstream hit for 'ixi', 'angiogra', 'mra_' or 'time-of-flight' in an MRI sense (novelty.py --terms; registries grepped directly because novelty.py --url crashes). The vocabulary has mri_volume (T1w, BOLD, FreeSurfer outputs), ADC maps, phase fieldmaps, k-space and surface scalars, but no angiography of any kind. The TOF-MRA low-count background with sparse bright vessels is a distinct regime from those, with probe zlib 3.46, H0 4.64 bits and delta H0 3.80 bits
- Homogeneity: Single site and scanner only: Guy's Hospital Philips 1.5T (members with '-Guys-' in the name). Hammersmith (Philips 3T) and IOP (GE 1.5T) members are excluded because their scaling and geometry differ. The first member checked (IXI002-Guys-0828-MRA.nii.gz) is int16, dims (512,512,100), pixdim 0.469/0.469/0.8, slope 1/intercept 0. The builder must assert identical dims and dtype across selected members. One series: the MRA intensity. T1/T2/PD/DTI tars are not used
- Risks: (1) Strict v2 might pair it with low-count families (histogram/count u16/i16), although those are 1-D spectra and this is a 3-D image with slice coherence. (2) The Guys member count is estimated (IXI totals about 570 MRA subjects over 3 sites); finding members needs a header walk of about 570 tiny range requests, or else streaming the tar prefix. (3) CC BY-SA 3.0 is share-alike; the Hypersim CC BY-SA 3.0 recipe was accepted, so there is precedent. (4) The IXI site is an older academic host; a resumable download with curl -C - and stall-based limits is required
- Probe evidence: HEAD with -L on IXI-MRA.tar: HTTP 200, Content-Length 12,377,712,640, Accept-Ranges bytes. A 200 KB range GET returned the first tar header 'IXI002-Guys-0828-MRA.nii.gz', size 14,750,716. Gunzipping the partial member gave NIfTI datatype 4 (int16), dims (512,512,100), vox_offset 352, pixdim (0.469,0.469,0.8). 337,782 voxels decoded: min 0, max 350 (edge slices), 250 distinct values, value 0 = 27%, values 0-7 = about 65%, zlib-9 3.46, H0 4.64 bits. The license sentence was found in the brain-development.org/ixi-dataset page HTML, linking creativecommons.org/licenses/by-sa/3.0/legalcode

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_104316_832200.jsonl`).
