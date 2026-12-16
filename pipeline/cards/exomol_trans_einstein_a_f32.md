# ExoMol Molecular Line Lists (CC BY-SA 4.0): Per-Transition Einstein A Spontaneous-Emission Coefficients (s^-1) from .trans Files, One Single-File Dataset per Molecule, Float32

- Candidate id: `exomol_trans_einstein_a_f32`
- Width: float32
- Quantity: Einstein A coefficient (s^-1) of each rovibronic transition, in .trans file order. The source prints it as 5-significant-digit E notation (ES10.4/ES12.4, e.g. 3.7737e-19). Values span about 30+ decades (probed min 1.3e-30, max 46.4).
- Source: https://www.exomol.com/data/molecules/
- Resources: https://www.exomol.com/db/exomol.all, https://www.exomol.com/db/CO/12C-16O/Li2015/12C-16O__Li2015.def, https://www.exomol.com/db/BeH/9Be-1H/Darby-Lewis/9Be-1H__Darby-Lewis.trans.bz2, https://www.exomol.com/db/AlCl/27Al-35Cl/YNAT/27Al-35Cl__YNAT.trans.bz2, https://www.exomol.com/db/NaCl/23Na-35Cl/Barton/23Na-35Cl__Barton.trans.bz2, https://www.exomol.com/db/<Formula>/<iso_slug>/<dataset>/<iso_slug>__<dataset>.def.json
- License: CC BY-SA 4.0
- License evidence: https://www.exomol.com/data/licence/
- License quote: All data in ExoMol is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0) licence.
- Natural record: One complete .trans transition file of one ExoMol line-list dataset (one isotopologue line list). The primary series is its Einstein-A column in file order.
- Estimated samples: 46
- Estimated primary values: 43,950,877
- Estimated download bytes: 510,000,000
- Estimated primary bytes: 175,803,508
- Decode path: curl the .trans.bz2, then stdlib bz2 streaming decompress and split lines. Rows are 'upper_id lower_id A [wavenumber]'. Convert the A token with float() and store it as little-endian float32 with struct.pack('<f'). Verify that every token round-trips at 5 significant digits and that the row count equals the .def.json 'number_of_transitions'. Selection reuses the accepted exomol_state_energy_levels_f64 master-order rule (the 77 selected datasets, listed in its sources.tsv with .def.json URLs). Keep datasets with exactly 1 transition file and 10k-5M transitions: 46 datasets, 43,950,877 transitions, computed from the 77 live .def.json files. Raising the cap to 13M gives 50 datasets and 77.2M values, about 0.9 GB download. Exclude any dataset with a nonzero A below the float32 normal range (1.18e-38), or with a non-E-format or NaN token.
- Novelty kind: new_quantity
- Measurement type: spectral_line_transition_probability
- Instrument line: ExoMol ab initio/empirical rovibronic line-list calculations (DUO/TROVE/MARVEL-adjusted), Einstein A per transition
- Archive collection: exomol.com/db (ExoMol database master, .trans files)
- Novelty evidence: novelty.py --url https://www.exomol.com/db/ matches only the accepted 64-bit .states energy recipe (exomol_state_energy_levels_f64) and the ExoMolOP cross-section recipe. Neither reads .trans files: they are different files and a different quantity. No 'einstein' or transition-probability family exists locally or downstream at any width. --type spectral_line_transition_probability and --archive exomol return 0 same-type families. The same files' upper/lower state-ID columns are a possible auxiliary (u32 graph-edge endpoints, millions of states), not a separate candidate.
- Homogeneity: One quantity (Einstein A, s^-1) with one unit and one print format (5 significant digits in E notation) across all files. Datasets differ by molecule, which is natural content variation, not a regime mix. Exclude any dataset whose A column has fewer significant digits; for example Li2015 CO prints 1.1550E-06 with trailing zeros, so check the per-dataset digit lattice the way the states recipe did. Do not bundle the wavenumber column (f64-native) or the state IDs into the primary series.
- Risks: (1) Some line lists may contain A values below the f32 normal range or exact zeros. The builder must scan and exclude, not flush to zero. (2) Some older datasets may use 4-digit A (e.g. Li2015-style), which needs a per-dataset digit-lattice check. (3) Share-alike licence: samples must stay CC BY-SA 4.0 with per-dataset citations (DOIs are in .def.json). (4) The .trans.bz2 sizes are only estimated (11-12 B per transition from the CO and SiO HEADs). Pin the exact sizes at discover time. (5) Probably not f16-recoverable because 5 significant digits over 30 decades need the f32 exponent and more than 11 mantissa bits, but the judge should still run the guard.
- Probe evidence: 2026-12-16. CO Li2015 .def: 125,496 transitions, 1 file; .trans.bz2 HEAD returns 200 with Content-Length 1,403,037. SiO SiOUVenIR .trans.bz2 Content-Length 1,127,696,581 for 91.4M transitions (about 12.3 B/transition, so excluded by the cap). Fetched all 77 selected .def.json files and computed transition counts per dataset. Range-GET bz2 first blocks: BeH Darby-Lewis 59,670 rows, A 4.2e-24..2.78, row '205 130 3.7737e-19 0.023069'. AlCl YNAT A 1.28e-30..46.4. NaCl Barton A 2.67e-14..8.2. CO Li2015 exponent histogram spans +02..-10. No A below 1.2e-38 in the samples. Licence page text fetched live.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_080445_290459.jsonl`).
