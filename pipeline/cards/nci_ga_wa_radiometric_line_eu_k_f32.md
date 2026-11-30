# Geoscience Australia Geophysics Reference Data Collection (NCI iv65), Western Australia Airborne Gamma-Ray Spectrometric Surveys (1996-2014, NASVD-era concentration products): Per-Point Line Data eU (ppm) and K (%), Native Float32

- Candidate id: `nci_ga_wa_radiometric_line_eu_k_f32`
- Width: float32
- Quantity: Airborne gamma-ray spectrometry ground concentrations along survey flight lines: equivalent uranium eU (ppm) and potassium K (%), unsmoothed, with negative values from Poisson-noise background subtraction. Two primary series. Thorium is an optional third series (pre-screen 0.063).
- Source: https://thredds.nci.org.au/thredds/catalog/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line/catalog.html
- Resources: https://thredds.nci.org.au/thredds/dodsC/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/WA/line/P1240/P1240-line-radiometric.nc.dods?uranium, https://thredds.nci.org.au/thredds/fileServer/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/GA/licence.txt
- License: CC-BY-4.0
- License evidence: https://thredds.nci.org.au/thredds/fileServer/iv65/Geoscience_Australia_Geophysics_Reference_Data_Collection/airborne_geophysics/GA/licence.txt
- License quote: This product is released under the Creative Commons Attribution 4.0 International License https://creativecommons.org/licenses/by/4.0. © Commonwealth of Australia (Geoscience Australia) 2020
- Natural record: One survey line-data file (one NetCDF per GADDS project/area): the full point-ordered Float32 uranium (and potassium) variable, with fill 9.96921e36 removed.
- Estimated samples: 45
- Estimated primary values: 118,600,000
- Estimated download bytes: 480,000,000
- Estimated primary bytes: 474,000,000
- Decode path: OPeNDAP binary projection: curl '<file>.nc.dods?uranium' (and ?potassium). Parse the ASCII DDS header up to '\nData:\n', then two big-endian uint32 counts, then N big-endian float32. struct.unpack('>Nf') then repack '<f'. This is bit-exact to the stored NetCDF variable; pure stdlib was verified in the probe. Pin per-file point counts from .dds and actual_range from .das.
- Novelty kind: new_modality
- Measurement type: airborne_gamma_ray_spectrometry
- Instrument line: Airborne NaI gamma-ray spectrometer (NASVD-processed K/U/Th concentrations)
- Archive collection: nci_thredds_iv65_ga_geophysics
- Novelty evidence: novelty.py --url on the NCI iv65 WA line catalog and --terms radiometric gamma-ray uranium: no URL or host match. Term hits are unrelated (kgs_las_gamma_ray_f32 is a borehole wireline GR curve in API units, a different instrument and quantity). No airborne spectrometry type in --vocabulary. same_measurement_type 0, same_archive_collection 0. zlsim feature pre-screen (feature axis only, vs 1,046 32-bit library families): P1151 (2007) uranium 0.1010 (sdd_feat), potassium 0.1037, thorium 0.0633 (susy_feat_011); WA P1240 (2011) uranium 0.1171 and potassium 0.1123 (nearest msd_feat_011).
- Homogeneity: The archive mixes two regimes in the same variable names, with no units attribute. Surveys from 1972 to about 1995 store window count rates (K up to hundreds; integer-like values such as 25.0, 27.0). Surveys from about 1996 onward store concentrations. Keep only concentration files: potassium actual_range max <= 12 and min < 0 (unclipped), year >= 1996, and plain Float32 'uranium'/'potassium' variables. That leaves 56 WA files, 45 with Float32 uranium, totalling 59,291,388 points (min 7,643, median 1,168,973, max 5,935,425 per file). Exclude AWAGS re-levelled duplicates, files with min = 0 (clipped processing, e.g. P1259/P1264), and the P1151-style smoothed/unsmoothed variants (or take only *_unsmoothed).
- Risks: The regime split must be enforced from the data (actual_range/year), since there is no units attribute. A few concentration files have high eU maxima (anomalies up to ~330 ppm), which is real geology. The same NCI archive is also used by the aeromagnetic candidate (different variable, instrument and file), so the screener may prefer one of them. The OPeNDAP server is a dynamic service, but the response is a bit-exact projection of the stored variable. Several GADDS files lack radiometric variables (P1149, P1177-*) and must be skipped.
- Probe evidence: The NCI THREDDS master catalog was browsed (iv65 → airborne_geophysics → GA/WA/... line). 268 GA and 90 WA surveys are listed. The DDS of P1151 and P1240 show Float32 uranium/potassium/thorium[point=N]. .dods slices were downloaded (≤720 KB each) and decoded to the stated values: P1240 uranium -1.26 to 38.13 ppm, potassium -1.37 to 5.62 %. 190 GA and 107 WA radiometric .das files were parsed to classify regimes (table in /tmp/autocollect probe). The licence.txt file is served from the same tree.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_115442_938264.jsonl`).
