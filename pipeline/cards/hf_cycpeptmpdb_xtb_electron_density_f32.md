# CycPeptMPDB Cyclic-Peptide Gas-Phase GFN2-xTB Electron-Density Volumes (0.3 Bohr Real-Space Grids, e/Bohr^3, 5,137 Conformers), Native Float32 NPZ

- Candidate id: `hf_cycpeptmpdb_xtb_electron_density_f32`
- Width: float32
- Quantity: Quantum-chemical (GFN2-xTB 6.7.1, gas-phase single point) valence electron density rho(r) sampled on a regular 0.3 Bohr Cartesian grid around each cyclic-peptide conformer, in e/Bohr^3. Values decay exponentially away from the nuclei, spanning about 45 decades (1e-45 to ~1.2) plus exact zeros.
- Source: https://huggingface.co/datasets/yjs666/CycPeptMPDB-4D-Electron-Density
- Resources: https://huggingface.co/datasets/yjs666/CycPeptMPDB-4D-Electron-Density/resolve/5be9883603f2fad7264db71fecca7418ec8e465d/metadata.csv, https://huggingface.co/datasets/yjs666/CycPeptMPDB-4D-Electron-Density/resolve/5be9883603f2fad7264db71fecca7418ec8e465d/electron_density/cyclic_peptide_1045_water__gas.npz
- License: CC BY 4.0
- License evidence: https://huggingface.co/datasets/yjs666/CycPeptMPDB-4D-Electron-Density
- License quote: license: cc-by-4.0 ... pretty_name: Cyclic Peptide Gas Electron Density (5137 Water-MD Conformations) ... electron_density为正式float32 NPZ (electron_density holds the official float32 NPZ); density为e/Bohr³
- Natural record: One conformer's density.npy volume (C-order, z fastest), e.g. shape (110,128,129) = 1,816,320 float32; NPZ sizes 4.1-11.5 MB compressed (median 7.5 MB)
- Estimated samples: 80
- Estimated primary values: 162,000,000
- Estimated download bytes: 610,000,000
- Estimated primary bytes: 648,000,000
- Decode path: download.sh fetches metadata.csv (it has npz_sha256 per file) and then the selected electron_density/*.npz with curl, verifying sha256. Build: zipfile (deflate, stdlib zlib) -> density.npy; parse the NPY v1 header with ast.literal_eval (descr '<f4', fortran_order False, 3-D shape) and copy the little-endian float32 payload unchanged. Optionally cross-check grid_shape.npy (<i4) against the shape and the electron integral sum(rho)*|det(grid_vectors)| against metadata electron_integral.
- Novelty kind: new_quantity
- Measurement type: electron_density_grid
- Instrument line: GFN2-xTB 6.7.1 semi-empirical tight-binding quantum chemistry (gas-phase single point)
- Archive collection: huggingface_cycpeptmpdb_electron_density
- Novelty evidence: novelty.py --url ... --terms 'electron density' xtb 'cyclic peptide': no matches in recipes, registry, ledger, downstream or downstream_registry; --type electron_density_grid: 0 members. Related history: dtu_deepdft_qm9_vasp_chgcar_density_f64 was rejected at 64-bit (distance 0.05, right at the threshold, vs gracefo magnetometer) and materialsproject_chgcar_total_density_f64 was screened out on rights. Those were VASP PAW CHGCAR text densities (rho*V, f64, no deep tails). This is a different method (tight-binding xTB with wavefunction-reconstructed analytic density), native f32, at a different width library, with exponent bytes spanning ~45 decades down to subnormal-adjacent magnitudes.
- Homogeneity: Single generator and settings throughout: GFN2-xTB 6.7.1, acc=0.1, 300 K electronic temperature, gas-phase single point on one water-MD conformer per unique peptide, 0.3 Bohr grid, 6 Bohr padding (rarely enlarged to at most 12 Bohr on QC failure), neutral closed-shell. Keep only metadata rows with density_dtype=float32, grid_spacing_Bohr=0.3, padding_Bohr=6.0 and charge=0/unpaired=0. Take the first 80 rows in metadata order (or every k-th) rather than size-picking.
- Risks: (1) Single-uploader HF dataset (created 2026-10). The license is the card's cc-by-4.0 tag; pin the revision sha. (2) The prior 64-bit CHGCAR rejection shows smooth density volumes can land near existing families. The multi-decade exponential tails here should separate them, but this is untested. (3) About 5% exact zeros (95,854 of 1.8M in the probe) from underflow at the box edges; this is not a fill-dominated sample, but report it. (4) Volumes vary in shape per molecule; builders should not tile them. (5) The card is mostly in Chinese; the facts above were read from the metadata.csv columns and the NPZ headers.
- Probe evidence: HF API: 15,417 files (5,137 npz, 5,137 json QC, 5,137 xyz, metadata.csv), 39.9 GB; npz sizes min 4,108,193, median 7,541,586, max 11,529,827 B; sha 5be98836... metadata.csv header and rows read: method GFN2-xTB, xtb_version 6.7.1, density_dtype float32, grid_spacing_Bohr 0.3, padding_Bohr 6.0, electron_integral 283.999 vs expected 284 valence electrons, npz_sha256 present. Fetched one npz (6,725,464 B, HTTP 200): members density.npy (deflate, 7,265,408 B, <f4 (110,128,129)), origin <f8, grid_shape <i4, grid_vectors <f8, atomic_numbers <i4, atomic_positions <f8. Decoded density: min 0.0, max 1.232, 454k distinct per 500k, 95,854 zeros; log10 decade histogram spans -45 to 0 and is roughly flat-to-rising.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_075505_227481.jsonl`).
