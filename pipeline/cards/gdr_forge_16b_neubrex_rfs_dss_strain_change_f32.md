# Utah FORGE Well 16B(78)-32 Neubrex SR7000 Rayleigh-Frequency-Shift Distributed Strain Sensing (RFS-DSS): Full-Wellbore Fiber Strain-Change Profiles, August 2024 Circulation Test (GDR 1721), Native Float32 HDF5

- Candidate id: `gdr_forge_16b_neubrex_rfs_dss_strain_change_f32`
- Width: float32
- Quantity: Cumulative strain change (microstrain, relative to the first acquisition) along about 37,427 depth points of a single-mode fiber cemented behind casing in geothermal well 16B(78)-32. Measured by Rayleigh frequency-shift OFDR (Neubrex SR7000) during a multi-day dual-well circulation test.
- Source: https://gdr.openei.org/submissions/1721
- Resources: https://gdr.openei.org/files/1721/Utah%20Forge%2016B%2878%29-32%20-%20strain%20change%20-%20smf%202%20-%20evo%204%20-%20part%201.h5, https://gdr.openei.org/files/1721/Utah%20Forge%2016B%2878%29-32%20-%20strain%20change%20-%20smf%202%20-%20evo%204%20-%20part%202.h5
- License: CC BY 4.0
- License evidence: https://gdr.openei.org/submissions/1721
- License quote: GDR submission page license block: 'Creative Commons Attribution 4.0' (link https://creativecommons.org/licenses/by/4.0/).
- Natural record: One full-wellbore DSS acquisition scan: a single row of /data, 37,427 float32 depth samples (about 150 KB). Files are waterfalls of 3,164 (part 1) and 6,743 (part 2) such scans. Emit each selected scan as a sample, for example every 3rd scan of both files, so the output stays under the 1 GB cap.
- Estimated samples: 3,300
- Estimated primary values: 123,500,000
- Estimated download bytes: 521,537,379
- Estimated primary bytes: 494,000,000
- Decode path: HDF5 superblock v0, old-style symbol-table root group. Datasets: /data float32 LE [time, depth], chunked (50,585) with deflate level 1; /depth float32 [37427]; /stamps (26-byte strings); /stamps_unix float64. Decoded with a pure-stdlib walker: B-tree v1 type-1 chunk index, zlib.decompress per chunk, struct '<f'. The repo already has pure-Python HDF5 readers (e.g. cloudnet, argo, bosch recipes) that can be reused or extended. Reassemble rows from the chunk grid, then emit the selected rows.
- Novelty kind: new_modality
- Measurement type: distributed_strain_sensing
- Instrument line: Neubrex SR7000 Rayleigh frequency-shift OFDR (RFS-DSS) on cemented single-mode fiber
- Archive collection: doe_gdr_openei
- Novelty evidence: novelty.py --url gdr.openei.org/submissions/1721 --terms neubrex rayleigh 'distributed strain' forge: no matches. The only same-host item is staging gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64 (64-bit at-bit drilling mechanics, a different quantity and submission). The vocabulary has DAS only inside inertial_vibration (zenodo_spica_urban_das_f32: high-rate acoustic strain-rate). RFS-DSS is quasi-static cumulative strain from optical frequency-domain reflectometry, with minute-scale cadence and a frequency-shift-derived lattice. Its data nature and statistics differ, and there is no distributed_strain_sensing type.
- Homogeneity: One instrument (Neubrex SR7000 RFS), one fiber (smf 2), one processing evolution (evo 4), one well, one test campaign (Aug 2024 circulation, two parts). Same unit and conversion; values sit on a common frequency-shift lattice (multiples of about 4/61 µε seen in decoded chunks). Exclude the derived 'strain change rate' files, the Brillouin 'absolute strain' files and the DTS files, which are different quantities. Row 0 of each file is the all-zero reference scan; drop it or keep it as documented.
- Risks: (1) Values are quantized to a lattice (shift × coefficient). This is native vendor float32, not a local widening, but the judge may probe width honesty; the lattice is fine and the dynamic range is wide (decoded chunks span -6161..7580 µε in some depth zones and ±25 µε in others). (2) Part 2 compresses to 28% under deflate, so the material is fairly compressible; zlsim might find it close to a smooth raster family. Scans differ by depth-zone noise and frac-driven events, so this is a moderate risk. (3) Taking every Nth scan is a selection; the builder must document it. (4) Each 233-288 MB file must be fully downloaded before decoding (no partial HDF5).
- Probe evidence: One-byte range GETs returned HTTP 206: part 1 content-length 233,501,617 and part 2 288,035,762 (also live: absolute strain part 1 562,703,960, DTS mmf 1721 part 1 930,401). Remote HDF5 walk via range requests: part 1 /data shape [3164, 37427] float32 (class1 size4) with deflate filter, chunk dims (50,585,4 bytes); part 2 /data [6743, 37427]. Decoded chunks: part 1 chunk (0,0) has row 0 all zeros and row 5 at 1.377, 1.770, 1.639..., 349 unique values in 29,250. Part 2 chunks at 10/40/70/95% of the index: zero fraction 0-0.05%, unique counts 27,222 / 264 / 258 / 10,246 per 29,250, ranges -6161..7580, 0.33..26.4, -5.6..17.0, -2151..520.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_062913_212318.jsonl`).
