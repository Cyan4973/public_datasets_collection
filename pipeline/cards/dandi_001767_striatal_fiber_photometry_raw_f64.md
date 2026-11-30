# DANDI:001767 Chantranupong/Sabatini Striatal Multi-Fiber Photometry (ACh / DA / GCaMP sensors, freely moving 2-armed bandit): Raw Non-Z-Scored Photometry Signals (acquisition/raw_photometry_*), Native Float64

- Candidate id: `dandi_001767_striatal_fiber_photometry_raw_f64`
- Width: float64
- Quantity: Raw fiber-photometry fluorescence signal (a.u., non-z-scored, before dF/F) recorded through implanted optical fibers in mouse striatum at 18.52 Hz. Green channel = GRAB-ACh / dLight / GCaMP sensors; red channel = red dopamine sensor. Left and right hemispheres per session.
- Source: https://dandiarchive.org/dandiset/001767/0.260318.1448
- Resources: https://api.dandiarchive.org/api/dandisets/001767/versions/0.260318.1448/assets/?page_size=400, https://api.dandiarchive.org/api/assets/6b6503eb-8d52-42a2-bc80-6c1f57a578ad/download/, https://lindi.neurosift.org/dandi/dandisets/001767/assets/6b6503eb-8d52-42a2-bc80-6c1f57a578ad/nwb.lindi.json
- License: CC0-1.0
- License evidence: https://api.dandiarchive.org/api/dandisets/001767/versions/0.260318.1448/
- License quote: "license": ["spdx:CC0-1.0"] (DANDI published version 0.260318.1448 metadata, 'Photometry data underlying the analyses in Chantranupong PMID: 37557915', contributor Sabatini, Bernardo)
- Natural record: One photometry channel of one session: acquisition/raw_photometry_{greenL,greenR,redL,redR}/data, a 1-D float64 series of about 23,000-30,000 samples (about 21-27 min at rate 18.5185 Hz). Recommend two series, green and red, because the indicator families differ; each sample is one channel of one session.
- Estimated samples: 1,350
- Estimated primary values: 34,000,000
- Estimated download bytes: 300,000,000
- Estimated primary bytes: 272,000,000
- Decode path: NWB 2.x HDF5. In every asset probed, the raw_photometry datasets are contiguous and unfiltered, <f8, filters None, one chunk (e.g. offset 132960, size 188288 bytes for greenL in sub-S1142_ses-20210616). Pure-stdlib path: either (a) download the whole NWB files (2.21 GB, 379 files) and parse the HDF5 superblock, object headers and layout messages with a small struct-based reader (contiguous layout only, no filters needed), or (b) as the accepted dandi_000021 recipe does, range-fetch the HDF5 metadata, resolve the contiguous data-layout addresses, then range-fetch only the photometry byte ranges (about 270 MB). Values are little-endian IEEE float64 and are copied as is. Self-check: the LINDI index gives the same offsets and dtype for cross-validation.
- Novelty kind: new_modality
- Measurement type: fiber_photometry_fluorescence
- Instrument line: sabatini_lab_multifiber_camera_photometry
- Archive collection: dandiarchive.org/dandiset/001767
- Novelty evidence: novelty.py --type fiber_photometry_fluorescence finds 0 same-type families. The vocabulary has calcium_roi_traces (2p/zebrafish ROI, f32 only) and fnirs_optical_intensity, but no fiber photometry. novelty.py --url https://dandiarchive.org/dandiset/001767 --terms photometry Chantranupong dopamine finds no recipe, registry, ledger or downstream match (only unrelated HYG 'photometry' i16 rows downstream). The DANDI host is shared with 5 recipes; none uses 001767.
- Homogeneity: One lab, one rig and acquisition rate (18.5185 Hz), one unit (a.u. raw photometry), one task. Green and red channels carry different sensor families and intensity scales (green about 10-12 a.u., red about 2-5 a.u. in probes), so emit them as two primary series rather than one. Sessions have 3 or 4 channels; emit what exists. Do not include the derived dF/F, baseline_f0, detrended or behavior arrays.
- Risks: Smooth-ish full-mantissa f64 biological signals have been rated zlsim WEAK at 64 bits (iEEG, 2p dF/F), but this raw camera-based photometry is noisier at a low rate and fNIRS raw intensity passed OK. The value lattice was checked: 23,536 of 23,536 values distinct, 0 float32-exact, smallest gaps about 5e-10, no zero low-mantissa bits, so it is not widened ADC codes. Sensor identity varies per mouse within the green channel (attribute 'sensor=...'); the builder may want to record the sensor per sample. If whole files are downloaded, the extraction ratio is about 12% (2.2 GB to about 270 MB); range-fetching avoids that.
- Probe evidence: DANDI API: 379 assets, all *_behavior.nwb, 2,206,534,858 bytes, 112 subjects. LINDI for 4 assets (S1142, S1260, WT55, S1233): raw_photometry_* <f8 with shapes 23536, 25795, 24128, 30424, filters None. starting_time rate 18.51851851851852; data unit 'a.u.', description 'Raw photometry signal (non-z-scored), greenL, sensor=279B + 222, region=VLS'. Range-read of the full greenL and redR arrays: 0 float32-exact values, all distinct. One-byte range GET on the asset download: HTTP 206 via dandiarchive.s3.amazonaws.com.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_125848_627517.jsonl`).
