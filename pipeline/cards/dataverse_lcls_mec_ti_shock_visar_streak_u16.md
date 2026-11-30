# LCLS Matter-in-Extreme-Conditions Shock-Compressed Titanium Experiment: Line-VISAR Velocity-Interferometer Streak-Camera Records (two legs, 1344x1024), Native UInt16 TIFF (Harvard Dataverse EDIFTX, CC0)

- Candidate id: `dataverse_lcls_mec_ti_shock_visar_streak_u16`
- Width: uint16
- Quantity: Streak-camera intensity of line-VISAR interferometer fringes (space x time). Fringe shifts encode free-surface/interface velocity of laser-shocked Ti. Raw camera counts.
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/EDIFTX
- Resources: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/EDIFTX, https://dataverse.harvard.edu/api/access/datafile/13714559, https://dataverse.harvard.edu/api/access/datafile/13714583
- License: CC0 1.0
- License evidence: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/EDIFTX
- License quote: "license": {"name": "CC0 1.0", "uri": "http://creativecommons.org/publicdomain/zero/1.0"} (dataset latestVersion). Description: 'This dataset comprises the raw diagnostic measurements, including X-ray diffraction and Velocity Interferometry ... as well as the raw and reference VISAR records used to derive the velocity traces.'
- Natural record: One VISAR streak record: one leg (visar1 or visar2) of one LCLS run, one uncompressed 1344x1024 uint16 TIFF.
- Estimated samples: 68
- Estimated primary values: 93,585,408
- Estimated download bytes: 187,199,112
- Estimated primary bytes: 187,170,816
- Decode path: Dataverse native API lists the files (filename, id, filesize, md5). curl -L /api/access/datafile/<id> (303 to a presigned S3 GET; ranges honoured). Pure-stdlib TIFF IFD parse: little-endian, ImageWidth 1344, ImageLength 1024, BitsPerSample 16, Compression 1, single strip at offset 122, StripByteCounts 2752512. Read 1344*1024 LE u16 and emit as-is. Exclude the Epix10kaQuad*.tiff files: they are float32 (SampleFormat=3) and a different instrument.
- Novelty kind: new_modality
- Measurement type: streak_camera_interferogram
- Instrument line: lcls_mec_line_visar_streak_camera
- Archive collection: dataverse.harvard.edu
- Novelty evidence: novelty.py --url (EDIFTX landing) shares only the host with the staging metadata recipe harvard_dataverse_search; no material matches. Terms VISAR / 'streak camera' / 'shock-compressed' match nothing in recipes, registry, ledger or downstream. No streak-camera or velocity-interferometry measurement_type in --vocabulary; --type streak_camera_interferogram returns 0. This is a high-energy-density laser-shock diagnostic: dense fringe patterns that sweep in time, unlike any collected image family.
- Homogeneity: All 68 files are the same format and size (2752634 B, 1344x1024, u16): 34 runs (Run_432-467, minus 446-447) x 2 VISAR legs from the same MEC line-VISAR system. The two legs differ only in etalon velocity-per-fringe. Raw and reference (pre-shot) records are the same camera and regime. If the judge wants a stricter split, use visar1 only (34 samples, ~94 MB).
- Risks: Modest volume (~187 MB, 68 samples) from one experiment, though it is the entire natural population of this source. The sibling NIF tantalum dataset (doi:10.7910/DVN/EKLE0G) has VISAR TIFFs too, but they are float32 and a different facility, so they must NOT be merged. Camera dark offset (~1900-3000 counts) plus fringes: should compress like a dense image, so zlsim vs other u16 camera families (TUM VI, plate scans) is the main breadth risk.
- Probe evidence: The dataset API returned 140 files, all .tiff: visar1 34, visar2 34, Epix10kaQuad0-3 18 each. A range GET of datafile 13714559 (Run_432_evt_1_visar1.tiff) parsed tags 256=1344, 257=1024, 258=16, 259=1, 273=122, 279=2752512. Strip rows: min 1883, p1 2908, p50 10643, p99 26588, max 31312, 15841 distinct in 32707 values, no zeros. visar2 (datafile 13714583) has the same tags. Epix quad TIFF tags 258=32, 339=3 (float32), so excluded.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_221025_970321.jsonl`).
