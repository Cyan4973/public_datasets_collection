# NeuroMorpho.Org Peng 2021 fMOST full-neuron SWC node X float64 development

## Outcome

Accepted `neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64`.

Each sample is the X coordinate of every node of one complete, CCF-registered single-neuron reconstruction from Peng et al. 2021 (Nature 598:174; bioRxiv 10.1101/675280; SEU-ALLEN fMOST whole-brain imaging, Vaa3D semi-automatic tracing), as distributed by NeuroMorpho.Org in Source-Version SWC.

This is the first 64-bit neuron-tracing family. The only existing neuron-morphology family is `janelia_mouselight_neuron_trees_32bit`, which comes from another lab and imaging pipeline, uses µm coordinates and is stored as float32. Novelty kind: `new_source`. Strict v2 verdict: OK. The nearest family is `tr_ood:mdpl2_dm_particle_x_f64` at fdist 0.216 (d_bf 0.24, not a clone); best_bf is 4.02 with top operation `zl.delta_int`, and gap_pct is 10.06.

## Source and rights

- Inventory: NeuroMorpho.Org API `q=reference_doi:10.1101/675280` reports totalElements = 1708. Of these, 1,707 records are "Dendrites & Axon Complete". The one "Dendrites Complete" record (neuron_id 165238, `17302_00015-semi_r`) has no axon and is excluded.
- Files: `https://neuromorpho.org/dableFiles/peng/Source-Version/<neuron_name>.swc`, all 1,707 pinned in `sources.tsv` with size, weak ETag, Last-Modified (04 Oct 2021) and sha256.
- Download: 439,864,922 bytes.
- License: CC BY 4.0. In `https://neuromorpho.org/useterm.jsp`, under "Data used from NeuroMorpho.Org": "NeuroMorpho.Org is licensed under a Creative Commons Attribution 4.0 International License. When using any material found on or downloaded from NeuroMorpho.Org ... please include each and all three citations". The three citations (Peng et al. 2021, NeuroMorpho.Org RRID:SCR_002145, Tecuatl et al. 2024) are all in the manifest. The page states that programmatic access must use the API and direct `.swc` URLs, and recommends a named User-Agent; `download.sh` does both.

## Shape and conversion

- Natural record: one SWC file, i.e. one complete neuron (soma, dendrites and axon).
- Conversion: `float(token)` of the third SWC column, packed little-endian `<d` in file row order, one `.bin` per neuron. The source writes shortest round-trip binary64 text (e.g. `287.85200000000003`), so parsing recovers the source's own float64. The repr round-trip share is 1.0 in every accepted file.
- Unit and lattice: Allen CCF, 25-µm voxel units. Every accepted value is k × 0.0004, i.e. 0.01 µm.
- Excluded series: Y and Z are sibling axes of the same quantity; radius is a constant 1 in nearly all files; ids, types and parents are structural.
- Whole-file exclusions, never repaired:
  - `18455_5386_x25400_y12840-semi_f`: duplicate self-parented node ids 1535 and 2720.
  - `17782_3651_x35286_y18512-semi_r`: lattice share 0.627, with 3-decimal and integer tokens, i.e. different processing.
- Range guard: X in [0, 800]. The atlas box is 528 voxels along X; 17 on-lattice neurons continue to 567.74, consistent with axons projecting posterior past the box. Micrometre-scaled files (about 1,500 to 14,000) would still be rejected.

## Accepted output

- Sources validated: 1,707
- Excluded: 2 (1 tree defect, 1 off-lattice)
- Primary samples: 1,705
- Primary values: 8,919,168
- Primary bytes: 71,353,344
- Values per sample: min 144, p10 1,938, median 4,192, p90 10,080, max 25,239
- Value range: 58.078 to 567.74 CCF voxels
- X lattice share: 1.0

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh` re-run by the judge: verify ok, 1,705 samples, excluded list identical to build, `x_lattice_share` 1.0.
- `build.sh` reads only `.data/downloads/...`. The local SWC files number 1,707 and total 439,864,922 bytes; every `sources.tsv` row has a 64-hex sha256.
- Bytes, from `/tmp/autocollect/<id>/` using `struct`:
  - On 8 random samples: float32-exact share 0.0004 to 0.003, binary64 residue share 0.18 to 0.35, so float64 is native and not widened.
  - Median consecutive step is about 500 lattice units (about 5 µm); zero-step share is about 0.05%.
- Homogeneity across all 1,705 samples: the `semi_r` (1,313), `semi_f` (207) and `auto_r` (185) groups match on median node step, sub-lattice share, residue share and zlib ratio (1.75 to 2.10).
- Duplicates: no repeated base names and sha-unique samples. The most-overlapping cross-brain pairs share no 4-gram runs; their value overlap is dense axon coverage around X 400 to 411.
- Rights: useterm.jsp fetched directly and the CC BY 4.0 data statement and direct-`.swc` access clause confirmed. A small API probe confirmed totalElements 1708, archive Peng, Vaa3D, a CCF registration note, and upload 2021-10-04.
- Novelty:
  - `novelty.py --terms` (neuromorpho, SEU-ALLEN, fmost, braintell, vaa3d, 675280) found no prior hits.
  - `--type neuron_morphology` found only the 32-bit MouseLight family; same instrument line and same archive: 0.
  - `novelty.py --url` crashes with "Invalid IPv6 URL" on full URLs (a tool bug); the bare-host query returned no matches.
- Caveat on record: the values could be written as an int32 lattice index, but the source writes binary64 results with arithmetic residue, so float64 is kept, as for the accepted TCIA RTSTRUCT decimal-lattice families.
