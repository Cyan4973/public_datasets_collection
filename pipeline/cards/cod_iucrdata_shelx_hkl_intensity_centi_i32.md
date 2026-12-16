# Crystallography Open Database (CC0): IUCrData Small-Molecule Single-Crystal Structures, Embedded Raw SHELX HKLF-4 Reflection Files: Unmerged Measured Reflection Intensities (Fo^2, F8.2) per Diffraction Experiment, Exact 0.01 Fixed-Point as Int32

- Candidate id: `cod_iucrdata_shelx_hkl_intensity_centi_i32`
- Width: int32
- Quantity: Integrated, scaled and absorption-corrected intensity Fo^2 of every unmerged measured Bragg reflection in one single-crystal X-ray diffraction experiment. It is the 4th field of each _shelx_hkl_file line (SHELX 3I4,2F8.2) and is printed with exactly 2 decimals, so it is stored losslessly as an integer number of 0.01 units. The distribution is Wilson-like and heavy-tailed: many weak and slightly negative reflections plus strong ones up to about 10^4. In the probed file, 4.9% of values exceed 655.35 (65535 centi) and 2.6% are negative, so i16 cannot hold the range.
- Source: https://www.crystallography.net/cod/
- Resources: https://www.crystallography.net/cod/result.php?format=lst&journal=IUCrData, https://www.crystallography.net/cod/1558379.cif, https://www.crystallography.net/cod/1557175.cif
- License: Public domain / CC0 (COD)
- License evidence: https://www.crystallography.net/cod/
- License quote: All data on this site have been placed in the public domain by the contributors.
- Natural record: One COD entry, which is one CIF: one crystal structure and one diffraction experiment. The sample is the intensity column of its embedded _shelx_hkl_file block, in file order, stopping at the 0 0 0 terminator. Skip entries with no embedded hkl block or with HKLF 5 twin files.
- Estimated samples: 1,150
- Estimated primary values: 20,000,000
- Estimated download bytes: 950,000,000
- Estimated primary bytes: 80,000,000
- Decode path: curl the IUCrData ID list (result.php?format=lst&journal=IUCrData; 1,588 IDs fetched 2026-12-16), then each https://www.crystallography.net/cod/<id>.cif with pacing, retries, resume and skip-existing. Parse in pure stdlib: find the '_shelx_hkl_file' line, skip the ';' line, slice the fixed columns h=l[0:4], k=l[4:8], l=l[8:12], I=l[12:20], sigma=l[20:28] until the closing ';' or 0 0 0, then int(round(float(I)*100)) and struct.pack('<i'). Validate that every I field has exactly 2 decimals.
- Novelty kind: new_source
- Measurement type: single_crystal_reflection_intensity
- Instrument line: small-molecule single-crystal X-ray diffractometers (Bruker APEX/D8, Rigaku XtaLAB, STOE IPDS) via SHELX HKLF-4 integrated reflection files
- Archive collection: cod_crystallography_open_database
- Novelty evidence: novelty.py --terms crystallography.net shelx reflection hkl: no URL match and no COD recipe. The nearest family is wwpdb_structure_factors_f32 (xtal_structure_factors): merged protein structure-factor amplitudes F as float32 from wwPDB. This candidate differs in source (COD/IUCr small-molecule), quantity (unmerged Fo^2 intensities with negatives, from SAINT/SADABS/CrysAlisPro scaling) and representation (exact 0.01 fixed-point int32). The earlier COD idea, cod_iucrdata_shelx_hkl_miller_indices_i8, was screened out only because Miller indices are coordinate helpers; this candidate takes the measured quantity that screening pointed to. --type single_crystal_reflection_intensity --archive cod_crystallography_open_database: 0 matches.
- Homogeneity: One file format (SHELX HKLF-4, F8.2 intensities), one quantity (scaled Fo^2), one journal stream (IUCrData), lab small-molecule diffractometers (Bruker D8/APEX, Rigaku XtaLAB, STOE). Per-dataset scale factors differ, but all values are on one 0.01 lattice with the same convention: the strongest reflections are scaled to fit F8.2. Sigma (column 5) is a correlated sibling; emit at most one separate series for it, or leave it out.
- Risks: (a) crystallography.net was intermittent: one CIF fetch and the Acta E list request timed out (curl 000/56) while others returned 200, so the recipe needs polite pacing and retries. (b) About 8% extraction ratio (CIF text including the embedded .res and metadata), but there is no leaner source. (c) Isolated overload-style values (one 9999.00 = 999900 in 1558379) can appear; keep them as native values or document. (d) A judge could argue f32 instead of i32, but the source is exact 2-decimal fixed-point text, so i32 centi-units are lossless and the native lattice. (e) Possible Strict v2 proximity to other heavy-tailed i32 counts; within-sample order follows data-reduction sort order, not a smooth series.
- Probe evidence: 2026-12-16: the IUCrData ID list returned HTTP 200 with 1,588 lines. 1558379.cif (803 KB, Bruker D8 Quest eco) parsed to 26,749 reflections. Intensity min -5.10, max 9999.00, next largest 5060.29; 4.9% |I*100| > 65535; 2.6% negative; all fields 2-decimal; zlib -9 ratio on int32 centi = 1.87. The prior scout card for the same source verified 5 CIFs with 1,177-75,783 reflections each and estimated about 1,150 IUCrData entries with embedded hkl.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_140226_708405.jsonl`).
