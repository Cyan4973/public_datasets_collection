# PhysioNet Myocardial Perfusion Scintigraphy Database: GE Discovery NM 530c CZT Pinhole SPECT 99mTc-MIBI Rest Volumes (70x70x50), Native Int16 DICOM

- Candidate id: `physionet_mps_czt_spect_volume_i16`
- Width: int16
- Quantity: Reconstructed cardiac SPECT radiotracer-uptake volumes (99mTc-sestamibi, rest) from a solid-state CZT multi-pinhole gamma camera. Signed int16 pixels, rescaled by the archive normaliser to 0..32767.
- Source: https://physionet.org/content/myocardial-perfusion-spect/1.0.0/
- Resources: https://physionet.org/files/myocardial-perfusion-spect/1.0.0/DICOM/, https://physionet.org/files/myocardial-perfusion-spect/1.0.0/SHA256SUMS.txt, https://physionet.org/files/myocardial-perfusion-spect/1.0.0/data_description.txt
- License: ODbL-1.0
- License evidence: https://physionet.org/files/myocardial-perfusion-spect/1.0.0/LICENSE.txt
- License quote: LICENSE.txt: '## ODC Open Database License (ODbL) ### Preamble The Open Database License (ODbL) is a license agreement intended to...'; access policy: open.
- Natural record: One exam DICOM (implicit-VR little-endian multi-frame): 50 slices x 70 x 70 = 245,000 int16 values.
- Estimated samples: 103
- Estimated primary values: 25,235,000
- Estimated download bytes: 50,750,000
- Estimated primary bytes: 50,470,000
- Decode path: Pure stdlib: check 'DICM' at offset 128, then locate the (7FE0,0010) tag. These files are implicit VR, so the u32 length follows the tag (490,000 B). Unpack as '<h'. Validate Rows/Columns/NumberOfFrames = 70/70/50 from the header tags.
- Novelty kind: new_modality
- Measurement type: spect_volume
- Instrument line: GE Discovery NM 530c CZT multi-pinhole cardiac SPECT
- Archive collection: PhysioNet Myocardial Perfusion Scintigraphy Image Database 1.0.0 (UFG, Brazil)
- Novelty evidence: There is no SPECT or gamma-camera family. pet_volume holds only whole-body PET (TCIA Lung-PET-CT-Dx u16). This is single-photon CZT pinhole cardiac SPECT with a small FOV and a different reconstruction and normalisation. novelty.py --url myocardial-perfusion-spect and --terms spect/scintigraphy: same host only, no term matches.
- Homogeneity: One scanner (Discovery NM 530c), one collimator (MPH_27_45), one tracer and protocol (rest 99mTc-MIBI). data_description.txt states the metadata are identical across all 103 DICOMs.
- Risks: About 52% zeros per volume (outside the reconstruction support), measured on 2 files, so the zero-domination flag is likely. Values are archive-normalised to max 32767 (VNA-NORMATIZADOR), so a derived scaling of the native reconstruction. Small (103 volumes, ~50 MB). The zlsim distance to whole-body PET is unknown. ODbL is share-alike for the database. Lowest-confidence candidate.
- Probe evidence: 103 DICOMs in SHA256SUMS, each about 492.6 KB. Downloaded 2 files: pixel data 490,000 B = 245,000 int16, min 0, max 32767, 52.3%/52.2% zeros, 44.6% of values >255, 16,951 distinct values.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_002826_537541.jsonl`).
