# NOMAD FHI-aims PBE binary-compound band-energy float64 development

## Outcome

Accepted `nomad_fhiaims_binaries_pbe_band_energies_f64`. Each sample holds the all-electron Kohn-Sham band eigenvalues of one distinct binary compound from the Bieniek/Carbogno FHI-aims numerical-precision benchmark. The data come from the NOMAD Repository & Archive at one fixed numerical setting: FHI-aims 071914, PBE, really_tight grids, tier1 basis, atomic ZORA, and the densest SCF k-grid class (8).

This is the first NOMAD material and the first electronic band-structure quantity in the corpus, locally or downstream. Novelty is labelled `new_source`. Computed energy-level spectra (ExoMol term values) and other DFT outputs (phonondb forces) already exist, so it is not labelled a new modality.

## Source and rights

- API: `https://nomad-lab.eu/prod/v1/api/v1` (anonymous, public).
- Discovery: `entries/query` for program FHI-aims, author Bjoern Bieniek, xc GGA_X_PBE, with `band_structure_electronic` available. This returned 40,344 entries on 2026-11-30.
- Data: one projected `POST entries/{id}/archive/query` per pinned entry.
- License: CC BY 4.0.
  - Every entry's `metadata.license` and all 6 uploads report it (V0VeoQtWTs-wuoSuf7OfGw, hMs410WsTYqW4TD7bl9oww, bA32e7cGRcakHNURF4gyfw, C8Xsdo1GT5OI2UGFSzFX5g, MF3kN7zlT-q942wC1G33Jw, S_VZ2VwoQTelB-9Q7YqZug).
  - All 6 uploads are `published = True` with `embargo_length = 0`.
  - The NOMAD terms of use say that open uploaded content is made available under CC BY 4.0, and that it may be copied, shared and adapted with attribution to the submitters and the source.
- Citation: NOMAD, the uploaders, and Carbogno et al., npj Comput. Mater. 8, 69 (2022).

## Shape and conversion

A natural record is one NOMAD entry: one FHI-aims band-structure calculation for one compound. The primary series is `run[0].calculation[-1].band_structure_electronic[0].segment[*].energies`, flattened in segment, spin, k-point, band order.

- Each JSON number is the shortest round-trip repr of NOMAD's stored float64 joules. `float()` reproduces it exactly, and it is written with `struct.pack('<d')`.
- No conversion to eV is made, because that would be a local remap.
- Every sample has 1 spin channel and 20 k-points per segment.
  - Segments: 6 to 10 per sample (61 samples have 10, 13 have 8, 5 have 6, 1 has 9).
  - Bands: 20 to 292.

Selection (`scripts/select_entries.py`):
- Mainfile `binaries_unrelaxed/pbe/really_tight/tier1/atomic_zora/8/<ZZ_El>/output.out`.
- k-classes 2 and 4 are dropped: they are the same compound at coarser SCF grids.
- Byte-identical copies in up to 6 uploads are reduced to the smallest entry_id per mainfile.
- `08_O` and `15_P` are dropped: they duplicate the Cd4O4 and In4P4 calculations of `48_Cd` and `49_In`.

## Accepted output

- Pinned entries / samples: 80 (80 distinct formulas)
- Primary values: 2,097,260
- Primary bytes: 16,778,080
- Minimum sample: 3,840 values (B2N2)
- Median sample: 25,200 values
- Maximum sample: 54,400 values (F8Ra4)
- Download: 80 JSON files, 48,915,421 bytes
- Distinct values: 571,287 overall (27.2%); 16.3% to 63.4% per sample
- Dominant-value fraction: 0.45% to 15% per sample (degenerate dispersionless core levels)
- Value range: about -1.2495e5 eV (Th 1s, C4Th4) to +30.2 eV (O3Re), stored in joules
- Aggregate SHA-256 of samples, concatenated in index order: `55192a0c11eaba74fc1ffcba16e7c73dd6bea3715c081398cb55ddb970ffc88d`

Known documentation imprecision, bytes unaffected: the manifest's `semantic_meaning` mentions "the 10 high-symmetry path segments", but 6 to 10 are realized. The exact per-sample shapes are in the index (`segment_shapes`).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It runs an independent re-parse and checks byte equality, the pinned value_count and sample_sha256, index min/max, ascending order, segment coverage, and the manifest totals.
- **Bytes:** I decoded all 80 samples with `struct`.
  - Core depths track Z, and core states show atom-count degeneracy and are flat across k-points. Valence bands disperse, and segment endpoints are continuous.
  - There are no zeros, NaNs or duplicate samples. The largest exact-value overlap between two compounds is 0.36%.
  - 31 of 753 segments repeat an earlier segment of the same compound and 36 repeat one reversed. These are symmetry-equivalent stretches of the benchmark's own k-path, so the redundancy is in the source.
  - float64 is needed: core levels near -1e5 eV carry about 12 significant digits.
- **Population:** a live `entries/query` range probe on mainfile returned 1,175 entries for the setting (k-classes 8/4/2 = 392/392/391), 246 distinct mainfiles, and 82 element dirs in k-class 8. Removing 08_O and 15_P leaves 80, and all 80 pinned entry_ids and formulas match the smallest-entry_id rule.
- **Duplicate claim:** I fetched the projected archive of the 08_O entry (FCGsXnEWKZdoG7yq1VfR8viJZj-w). Its energies hash to `19238477…6d56`, identical to the pinned 48_Cd sample.
- **Rights:** I fetched `/uploads/{id}` for all 6 uploads (CC BY 4.0, published, no embargo) and the NOMAD terms page. All 80 local archives carry `CC BY 4.0`, and all are FHI-aims 071914 with one calculation. No credentials in any script.
- **Novelty:** `novelty.py --url nomad-lab.eu`, the term search, and `--type electronic_band_structure --instrument FHI-aims --archive NOMAD` all came back empty apart from this candidate. The measured zlsim verdict is OK: nearest is appliances_energy_uci:appl_t6 at 0.0861.
