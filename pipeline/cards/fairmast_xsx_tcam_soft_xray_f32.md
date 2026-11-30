# FAIR-MAST (UKAEA MAST Tokamak) Tangential Soft X-Ray Photodiode Camera (xsx/tcam, 18 chords x 300k samples per shot), Native Float32 Volts

- Candidate id: `fairmast_xsx_tcam_soft_xray_f32`
- Width: float32
- Quantity: Calibrated soft X-ray photodiode signal in volts for each of the 18 tangential-camera lines of sight through the MAST spherical-tokamak plasma, sampled at high rate over a full discharge (Zarr array xsx/tcam, shape [18, 300000], <f4).
- Source: https://ukaea.github.io/fair-mast/
- Resources: https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/xsx/tcam/.zarray, https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/xsx/tcam/<c>.<t>, https://s3.echo.stfc.ac.uk/mast/level1/shots/29000.zarr/.zmetadata, https://s3.echo.stfc.ac.uk/mast?list-type=2&prefix=level1/shots/&delimiter=/
- License: CC-BY-SA-4.0
- License evidence: https://ukaea.github.io/fair-mast/
- License quote: …licensed under a Creative Commons Attribution-ShareAlike 4.0 International License. (fetched today. The accepted fairmast_rgb_bremsstrahlung_camera_u16 recipe cites the full sentence: 'Except where otherwise noted, the data hosted in the archive … is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License.')
- Natural record: One complete xsx/tcam array for one MAST discharge (shot): 18 channels x 300,000 time samples, C-order (channel, time), 5.4M float32 values, 21.6 MB.
- Estimated samples: 40
- Estimated primary values: 216,000,000
- Estimated download bytes: 700,000,000
- Estimated primary bytes: 864,000,000
- Decode path: curl the .zarray plus 24 Blosc1 chunks per shot (chunks [3,75000], LZ4, byte-shuffle, typesize 4). Decode with the pure-stdlib Blosc/LZ4 decoder already in datasets/fairmast_rgb_bremsstrahlung_camera_u16/scripts/blosc_lz4.py (reuse or import, do not re-invent), unshuffle, reassemble 6x4 chunks into an [18,300000] little-endian float32 array. I decoded a real chunk (29000 xsx/tcam/0.1) with that module: 225,000 floats, range -0.084..0.157 V, continuous (6172 distinct, finest gaps ~1e-9).
- Novelty kind: new_modality
- Measurement type: plasma_soft_xray_emission
- Instrument line: mast_xsx_soft_xray_photodiode_camera
- Archive collection: s3.echo.stfc.ac.uk/mast
- Novelty evidence: No plasma soft X-ray or tokamak magnetic/radiation diagnostic exists at any width in novelty.py --vocabulary. The only FAIR-MAST family is fairmast_rgb_bremsstrahlung_camera_u16, a visible fast-camera movie at 16 bits, which is a different diagnostic and width. novelty.py --url on the shots path matches only that rgb recipe. No term hits for xsx/tcam/soft x-ray in the registry or ledger, and none in the downstream corpus. The closest 32-bit relative is noaa_goes16_xrs_1s_flux_f32, which is solar X-ray irradiance from a satellite, not line-integrated plasma emission at about 500 kHz.
- Homogeneity: One diagnostic (XSX tangential camera, 18 chords, same photodiode array and digitiser), one unit (V) and one array shape. Restrict to one campaign range where .zarray shape is [18,300000] and the chunking is identical, e.g. shots 26000-30400 (tcam present at 26000, 26500, 27000, 27500, 28000, 29000, 29200, 29500, 29800, 30100, 30400; absent at 24000, 25500, 28500). Do not mix in hcam_l/hcam_u (other cameras) or xma/xmo magnetics. Spread shot selection evenly, as the rgb recipe does.
- Risks: (1) Pre- and post-plasma portions of each 300k trace are low-amplitude noise near zero. That is genuine, but the builder should report the fraction and should not trim. (2) The level-1 archive is labelled quality 'Not Checked', so a few shots may hold dead channels or all-NaN fill (fill_value NaN). Verify must reject all-NaN or constant channels, and download.sh should pin per-object size/MD5 (S3 ETag), as the rgb recipe does. (3) CC BY-SA share-alike, already accepted for the rgb recipe. (4) Same archive as an accepted 16-bit family, but a different diagnostic, quantity and width. (5) Blosc-LZ4 barely compresses these chunks (about 730 KB vs 900 KB raw), so the material is high-entropy. zlsim could still match a noisy-sensor f32 family, though the plasma-pulse envelope makes that unlikely.
- Probe evidence: S3 listing of level1/shots/29000.zarr/ shows the xsx group. .zmetadata gives xsx/tcam dtype <f4, shape [18,300000], chunks [3,75000], blosc lz4 shuffle=1, units 'V', description 'Soft X-ray camera: tangential camera…'. The tcam prefix lists 24 chunk objects of 509-842 KB each. HTTP 200 on xsx/tcam/.zarray for 10 shots from 22000 to 30400, 404 for 24000, 25500 and 28500. Fetched and decoded one 811 KB chunk. The license sentence is live on ukaea.github.io/fair-mast.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_002715_176519.jsonl`).
