# PubChem3D computed conformer atom x coordinate float64 development

## Outcome

Accepted `pubchem3d_omega_conformer_atom_x_f64` from the NCBI PubChem3D `Compound_3D/01_conf_per_cmpd` SDF release.

The release is NCBI-computed theoretical 3-D conformers: OpenEye OMEGA 2.1–2.3 conformer models under the MMFF94s force field, one diverse low-energy conformer per compound, written by OEChem as SDF V2000. The family has one primary float64 series: the Cartesian x coordinate in Å of every atom, explicit hydrogens included, of every compound, in CID then atom order. There is one sample per published 25,000-CID shard.

Molecular coordinates already exist in the corpus:
- `figshare_rmd17_trajectories_f64`: MD frames of 5 molecules;
- `wwpdb_mmcif_atom_coords_f32`: macromolecular coordinates at 32-bit;
- `alexandria_pbe_crystal_fractional_coordinates_f64`: crystal fractional coordinates.

This family is therefore a new source, not a new modality: about 400k chemically diverse computed small-molecule conformers on a 1e-4 Å text lattice.

Strict v2 verdict is OK: best_bf 3.29 (top op `zl.range_pack`) and gap_pct -1.7. The nearest family is `pubchem_ncgc_qhts_concentration_response_activity_f64:qhts_percent_activity_f64` at fdist 0.075, but d_bf 0.096 and c_top3 0.136 put it outside the clone thresholds. There are no redundant, sibling, fill or interleave warnings.

## Source and rights

- Source: `https://ftp.ncbi.nlm.nih.gov/pubchem/Compound_3D/01_conf_per_cmpd/SDF/`.
  - 7,144 `<first>_<last>.sdf.gz` shards of 25,000-CID ranges, dated 2026-12-19/20.
  - Selected: 24 shards at target positions `int((k+0.5)*7144/24)`, each moved to the nearest listed file of at least 15 MB (`scripts/discover.py`).
  - Total download: 719,441,690 bytes.
- Pins: NCBI publishes no checksums. `shards.tsv` pins the name, exact Content-Length, Last-Modified and SHA-256 of each shard, recorded at the first validated download. Download, build and verify enforce them. `download.sh` stops with a re-pin hint on upstream drift and never swaps files.
- License:
  - Evidence: the NCBI Fair Use Disclaimer in `Compound_3D/README` and `01_conf_per_cmpd/README`: "Therefore, NCBI itself places no restrictions on the use or distribution of the data contained therein."
  - Scope: the coordinates are produced by NCBI's own PubChem3D pipeline, not deposited by submitters.
  - SPDX: `LicenseRef-NCBI-No-Restrictions`, the same as the accepted `pubchem_cid_monoisotopic_mass_f64`.
- Citation: Bolton EE, Kim S, Bryant SH. PubChem3D: Conformer generation. J Cheminform 2011;3:4.

## Shape and conversion

- Each shard is gzip SDF. Each record has:
  - a title CID line and an OEChem `…3D` program line;
  - a V2000 counts line;
  - `n` atom lines (`%10.4f` x/y/z);
  - bonds, `M  END` and SD tags.
- Parsing: `atoms = int(counts[0:3])`, then `x = float(atom_line[0:10])` for each atom. Values are written as little-endian IEEE-754 float64 in record (CID) order, then atom order.
- Not emitted: y, z, CIDs, elements, bonds and SD tags. This keeps one homogeneous component. The conformers are principal-axis aligned, so y and z are different spread regimes.
- Missing-value policy, the same in build and verify:
  - 0-atom records are skipped and counted (none occurred);
  - V3000, malformed lines, title/property CID mismatch, out-of-range or non-increasing CIDs, a missing `M  END` and truncation are fatal.
- Rule 8: one compound is about 46 values, below the 1,000-value median floor. The sample is therefore the x column of one published shard file, never merged or re-split. This follows the accepted Alexandria per-JSON-shard and PubChem mass per-CID-block precedents.
- Width: decimal text decoded to float64. Only 0.15–0.18% of values are float32-exact.

## Accepted output

- Samples: 24. Compound records: 409,876, with 0 skipped.
- Primary values: 18,848,989. Primary bytes: 150,791,912.
- Values per sample: min 361,242, median 751,809, max 1,347,587.
- Records per shard: 8,662–24,997. Mean atoms per record: 26.3–54.2.
- Per-sample range is ±9.5 to ±19.0 Å, with SD 2.67–4.48 Å. Distinct values per sample: 101,671–192,755.
- Aggregate SHA-256 of the samples in index order: `aa6a334f6221f4495b4fd68393736ddc8952e564fa31e0b05ee1328845e8bb7c`.

## Judge checks

- **Gate**: `gate.py` PASS with no warnings.
- **Verify**: I ran `verify.sh` myself. It exited 0 with all 24 samples byte-identical to the independent whole-buffer `$$$$`-split and whitespace-token re-derivation. It also checked the index fields, stored-dtype min/max, lattice, degeneracy, duplicates, floors, the cap, SHA-256 pins and the manifest totals.
- **Local only**: `build.sh` and the parser import only stdlib and read only `.data/downloads`.
- **Pins**: all 24 `.validated` markers equal the `shards.tsv` SHA-256 pins at the pinned sizes, so a current `download.sh` run cache-hits every shard. The last download log predates pinning.
- **Own decode**: my separate gzip/line parser in `/tmp/autocollect/` matched the full samples of `03700001_03725000` and `130675001_130700000`, and the first 5,000 records of `175775001_175800000`.
- **Byte distributions** (struct / array('d')):
  - shape: means about 0, negative share 0.50, no off-lattice values;
  - repeats: the most frequent value occurs at most 80 times;
  - bit patterns: exponent fields 1009–1027 plus 0, consistent with binary64 Å magnitudes;
  - axes: RMS x/y/z of 4.20 / 2.21 / 1.32 Å confirms principal-axis alignment, and per-molecule |mean x| has a median of about 0.3 Å;
  - duplicates: 0–0.2% of records duplicate an earlier conformer;
  - export: OEChem timestamps show a single December 2026 export.
- **Rights**: I read the disclaimer myself, live (`Compound_3D/README`, top-level `pubchem/README`) and in the downloaded `01_conf_per_cmpd/README`.
- **Novelty**:
  - `--terms` finds Compound_3D only in this staging recipe and in an unrelated, not-accepted 2D-depiction draft from a different product.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `--url` crashed on another recipe's malformed URL (a tooling bug). A grep of the `datasets/` manifests shows no Compound_3D URL.
- **Open notes**:
  - Pins will go stale when NCBI regenerates the shards. The recipe then needs a re-pin; it stays buildable from a cached copy that matches the pins.
  - The ≥15 MB rule favours dense CID ranges. This is documented.
