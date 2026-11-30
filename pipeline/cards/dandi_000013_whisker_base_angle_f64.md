# DANDI:000013 Hires/Gutnisky/Svoboda 'Low-noise encoding of active touch by layer 4' (eLife 2015): High-Speed-Video Whisker Base Angle Tracking (acquisition/behavior/theta_at_base, degrees), Native Float64

- Candidate id: `dandi_000013_whisker_base_angle_f64`
- Width: float64
- Quantity: Whisker angle at the follicle base relative to the mediolateral axis (degrees), tracked from high-speed video of a head-fixed mouse doing active pole localization. Values span about -13 to 66 deg in probes; a kinematic time series sampled at the video frame times.
- Source: https://dandiarchive.org/dandiset/000013/0.220126.2143
- Resources: https://api.dandiarchive.org/api/dandisets/000013/versions/0.220126.2143/assets/?page_size=100, https://api.dandiarchive.org/api/assets/cbcf1d6d-7f64-4d1f-8692-75e09e177ca6/download/, https://lindi.neurosift.org/dandi/dandisets/000013/assets/cbcf1d6d-7f64-4d1f-8692-75e09e177ca6/nwb.lindi.json
- License: CC-BY-4.0
- License evidence: https://api.dandiarchive.org/api/dandisets/000013/versions/0.220126.2143/
- License quote: "license": ["spdx:CC-BY-4.0"] (DANDI published version 0.220126.2143, 'Data from "Low-noise encoding of active touch by layer 4 in the somatosensory cortex" Hires, Gutnisky et al. Elife 2015')
- Natural record: One session's whisker base-angle series (acquisition/behavior/theta_at_base/data): 1-D float64 of about 240,000-747,000 samples per session, observed 240000/610000/643643/665000/747166.
- Estimated samples: 52
- Estimated primary values: 31,000,000
- Estimated download bytes: 260,000,000
- Estimated primary bytes: 250,000,000
- Decode path: NWB 2.x HDF5; theta_at_base/data is contiguous and unfiltered (<f8, filters None, a single chunk in every probed asset). Pure stdlib: range-fetch the HDF5 metadata, resolve the contiguous layout address and size, then range-fetch only that byte range (about 5-6 MB per session), as the accepted dandi_000021 recipe does with its range_lib. Whole-file download is possible but heavy (11.4 GB). Little-endian float64 copied as is. NaN policy: a very small fraction (about 0.02%) are NaN tracking dropouts; document and either keep them as NaN or drop them with an auxiliary index. Verify must check the same policy.
- Novelty kind: new_quantity
- Measurement type: whisker_kinematics
- Instrument line: janelia_whisker_tracker_highspeed_video
- Archive collection: dandiarchive.org/dandiset/000013
- Novelty evidence: novelty.py --type whisker_kinematics finds 0 families. The vocabulary has eye_gaze_position, mocap_marker_positions and trajectory_positions, but no rodent vibrissa kinematics. novelty.py --url https://dandiarchive.org/dandiset/000013 --terms whisker theta_at_base Hires finds no recipe, registry, ledger or downstream match (only unrelated 'hires' substrings). The only manifest mentions of 'whisker' are in hamsci_grape1 and openneuro_ds004212 (unrelated text). No local recipe uses 000013.
- Homogeneity: One lab, one tracking pipeline (Janelia whisker tracker), one quantity and unit (degrees), one behavioral paradigm, 52 sessions from layer-4 whole-cell plus behavior experiments. Only theta_at_base is primary. Exclude theta_filt, set_point, amplitude and phase (Hilbert-derived), delta_kappa (mostly zeros, 96% float32-exact), the boolean touch and beam-break flags, and CurrentClampSeries (quantized ADC lattice, about 1,345 distinct values per 20k, step 6.49e-6).
- Risks: Smooth full-mantissa f64 kinematics may sit close to existing smooth f64 families; the eye-gaze f64 family was rated zlsim OK, which is encouraging. theta_at_base passed the width check: 0 of 19,996 float32-exact, 19,991 distinct, smallest gaps of 1.8e-15 (no lattice). Sample rate must be derived from the timestamps (not checked; the paper describes high-speed video). Trials may be concatenated with gaps in the timestamps; the natural record is still the session series. A full-file download would be thin behind heavy (3%), so the recipe should range-fetch.
- Probe evidence: DANDI API: 52 assets, 11,408,735,292 bytes, all *_behavior+icephys(+ogen).nwb. LINDI for 5 assets: theta_at_base <f8, filters None, one chunk, shapes 747166/610000/665000/240000/643643; attribute unit '(degree)', description 'the angle of the whisker base relative to medialateral axis of the animal'. A mid-array 20,000-value range read decoded cleanly (4 NaN). One-byte range GET on the asset download: HTTP 206.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_64bit/scout.20261130_125848_627517.jsonl`).
