# wwPDB Archive (CC0) Deposited Biomolecular NMR Chemical-Shift Lists (NMR-STAR _cs.str): Per-Atom Assigned Chemical Shifts in ppm (1H/13C/15N/31P Interleaved in Residue/Atom Order), One PDB Entry per Sample, Float32

- Candidate id: `wwpdb_nmr_cs_star_chemical_shift_ppm_f32`
- Width: float32
- Quantity: Assigned chemical shift _Atom_chem_shift.Val (ppm) per atom, in deposited list order. Values are 1-3-decimal text, about 0-12 ppm for 1H, 10-180 ppm for 13C and 100-135 ppm for 15N. Methyl and degenerate protons repeat exactly, e.g. 0.609 three times. The result is a multi-regime, motif-rich, decimal-quantized stream.
- Source: https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts/
- Resources: https://files.wwpdb.org/pub/pdb/holdings/current_file_holdings.json.gz, https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts/a1/4a1m_cs.str.gz, https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts/
- License: CC0 1.0 Universal
- License evidence: https://www.wwpdb.org/about/usage-policies
- License quote: Data files contained in the PDB archive are available under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication.
- Natural record: One PDB entry's deposited chemical-shift file (<id>_cs.str.gz). The primary series is the Val column of its _Atom_chem_shift loop(s) in file order.
- Estimated samples: 2,000
- Estimated primary values: 3,000,000
- Estimated download bytes: 62,000,000
- Estimated primary bytes: 12,000,000
- Decode path: Enumerate the 6,038 'nmr_chemical_shifts' paths from current_file_holdings.json.gz (16 MB, CC0) and curl each _cs.str.gz (about 10 KB average). Decompress with stdlib gzip. Parse NMR-STAR loops: collect the _Atom_chem_shift.* tag names, then split the following whitespace rows (no quoted fields occur in these loops) and take the 'Val' column index. Store each value as float32. Verify the round-trip to the source decimal token. Skip '.'/'?' placeholders and record their count. Keep entries with at least 1,000 shifts to meet the protocol median-sample floor. Pin the entry list and SHA-256 per file.
- Novelty kind: new_modality
- Measurement type: nmr_chemical_shift_assignment
- Instrument line: Solution/solid-state biomolecular NMR resonance assignments deposited to wwPDB (NMR-STAR 3.x _cs.str)
- Archive collection: files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts
- Novelty evidence: novelty.py --url .../nmr_chemical_shifts/ shows the same host only (wwpdb_mmcif_atom_coords_f32 and wwpdb_structure_factors_f32 use different files: mmCIF coordinates and SF reflections). The term 'chemical shift' has zero hits across recipes, registry, ledger, downstream families and downstream registry. --type nmr_chemical_shift_assignment returns 0. Existing NMR families (nmrxiv FIDs and 2rr i32) are raw time- or frequency-domain spectra, not assigned per-atom shift tables. BMRB's 1 GB Atom_chem_shift.csv was rejected as the source because BMRB states no explicit data licence; the PDB-archive copies carry wwPDB CC0.
- Homogeneity: One quantity (chemical shift, ppm, IUPAC-referenced) and one file format (wwPDB NMR-STAR 3.x _cs.str). Nuclei interleave inside each entry. That interleaving is the natural structure of one assigned-shift list, not a bundle of separate sensors, but the judge may ask for per-nucleus splitting. If so, split into 1H vs 13C/15N series by Atom_type rather than dropping material. Do not mix in Val_err, which is a separate quantity.
- Risks: (1) Volume is modest: about 3M values (about 12 MB) after the 1,000-shift median floor filter. The per-entry median across all 6,038 entries is below 1,000 (probed 179/862/1112), so the filter is needed and roughly a third of entries pass. That estimate is extrapolated from 24 HEAD sizes at about 70 shifts per gz-KB. (2) Depositor precision varies (1-3 decimals), giving a mixed decimal lattice within the same unit. That is natural, but it should be reported. (3) Some files may hold several assigned-shift lists (different conditions); emit them in file order per entry. (4) The judge may question f32 against i32 fixed-point. f32 is the natural real type: 3-decimal values up to 250 ppm need more than 16 bits, and the values are not f16-recoverable (e.g. 8.330, 117.073).
- Probe evidence: 2026-12-16. Holdings JSON lists 6,038 entries with nmr_chemical_shifts out of 264,433. HEAD on 24 random cs files (2.3-28.8 KB, sum 241 KB) gives about 10 KB average, so the full set is about 60 MB. Decoded 3 files: 862, 179 and 1,112 shifts, with 657/171/910 distinct values. Rows look like '1 1 . 3 ? LEU N N ? 117.073 0.400 ...' and '... VAL HG11 H ? 0.609 0.020 ...' (exact repeats for methyl protons). Directory listing and the wwPDB CC0 usage-policy text were fetched live.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_080445_290459.jsonl`).
