# DANDI:000678 'Pupil and movement measurements during mouse auditory and visual discrimination' (CC BY 4.0): Head-Fixed Mouse Online Pupil Diameter (long-axis length of the fitted pupil, pixels) from Eye-Camera Video, One Complete Behavioral Session per Sample, Native Float64

- Candidate id: `dandi_000678_mouse_pupil_diameter_f64`
- Width: float64
- Quantity: Online pupillometry: the long-axis length in pixels of the pupil fitted on each eye-camera frame during behavior (acquisition/pupil_diameter, about 30 Hz). Values sit on a 6-decimal lattice with strong value repeats because the ellipse fit is made on discrete pixel contours (9,263 unique values in 20,000 frames). Optional second primary: acquisition/face_energy, the face-video motion energy (normalized, full-mantissa f64).
- Source: https://dandiarchive.org/dandiset/000678/0.261020.0029
- Resources: https://api.dandiarchive.org/api/dandisets/000678/versions/0.261020.0029/assets/?page_size=400, https://api.dandiarchive.org/api/assets/4a81e0b6-6a51-453a-925f-e6084910ae54/download/, https://api.dandiarchive.org/api/dandisets/000678/versions/0.261020.0029/
- License: CC BY 4.0
- License evidence: https://api.dandiarchive.org/api/dandisets/000678/versions/0.261020.0029/
- License quote: "license": ["spdx:CC-BY-4.0"] — 'Pupil diameter, face motion energy, and locomotion speed measures recorded during sensory discrimination behavior of head-fixed mice ... 391 behavioral sessions from 13 subjects.'
- Natural record: One behavioral session NWB file (sub-XXX_ses-<datetime>.nwb). Sample = the session's complete pupil_diameter TimeSeries: 60k to 214k frames, median well above 1,000.
- Estimated samples: 156
- Estimated primary values: 24,000,000
- Estimated download bytes: 3,200,000,000
- Estimated primary bytes: 190,000,000
- Decode path: NWB 2.x HDF5, written with h5py. acquisition/pupil_diameter/data is a 1-D <f8 dataset with CONTIGUOUS layout and no filters (confirmed from the LINDI ref index on 5 sessions from 5 subjects). A stdlib HDF5 walker (superblock, then root group, then object headers / link messages, then a data-layout message giving address and size) gets its byte offset, then struct.unpack('<Nd'). This is the same walker pattern as the earlier DANDI f64 recipes (dandi_002050, dandi_000013, dandi_001851). Files are fetched with curl -L from api.dandiarchive.org/api/assets/<id>/download/, which redirects to the dandiarchive S3 blob, so range reads also work.
- Novelty kind: new_modality
- Measurement type: pupil_diameter
- Instrument line: head-fixed mouse eye-tracking camera, online pupil ellipse fit
- Archive collection: dandiarchive/000678
- Novelty evidence: novelty.py --terms pupil pupillometry 000678 returns no matches in recipes, registry, ledger, downstream or downstream_registry. The vocabulary has no pupil or pupillometry type; the closest is eye_gaze_position (GazeBase gaze angles), a different quantity. novelty.py --url crashed on a malformed recipe URL ('Invalid IPv6 URL'), so the URL check was done by grepping datasets/, the registry and the ledger for '000678'; the only hits were unrelated strings.
- Homogeneity: One lab, one rig and pipeline, one quantity (online pupil long-axis, pixels, same camera geometry) across 13 head-fixed mice and 391 sessions of the same task. The post_hoc_pupil_diameter series is a sibling estimate of the same quantity and should be left out, not added as a second series. pupil_area is integer-valued (widened) and excluded. whisker_energy and running_speed are 6-decimal and could be separate quantities, but are not needed.
- Risks: (1) Strict v2: a slowly varying physiological trace could land near smooth f64 clusters. The 6-decimal lattice plus heavy exact repeats (top value x31 in 20k) is the distinguishing feature, but unproven. (2) Width honesty: values are 6-decimal decimals (0% f32-exact), so f64 is the honest carrier, though a judge might call it decimal-in-double. (3) Download volume: the full dandiset is 8.1 GB for about 480 MB of pupil data. Propose a per-subject-balanced subset (about 12 sessions per subject, about 3.2 GB), or HDF5-offset byte-range fetches of only the dataset (~1-2 MB per session). (4) Pixel scale differs slightly by camera placement across subjects; it stays the same unit and regime. (5) Pupil traces may hold blink or tracking-loss artifacts. Keep them as recorded; check for NaN in verify.
- Probe evidence: 2026-12-19: DANDI API listed 391 assets (8.108 GB, 13 subjects; 12 to 84 sessions each). The LINDI index of 5 sessions (BW041, BW045, BW051, BW059, BW064) shows pupil_diameter, post_hoc_pupil_diameter, pupil_area, face_energy and whisker_energy as uncompressed contiguous <f8, lengths 60,435 to 213,620. Range-read 20,000 mid-session values of each series from the S3 blob for sub-BW041 ses-20210830: pupil_diameter min 14.17, max 39.48, 0% f32-exact, 0% integer, 9,263 unique; post_hoc 2% f32-exact; pupil_area 100% integer; face_energy full-mantissa, 19,914 unique; running_speed 21.7% exact zeros.

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_64bit/scout.20261219_152113_516757.jsonl`).
