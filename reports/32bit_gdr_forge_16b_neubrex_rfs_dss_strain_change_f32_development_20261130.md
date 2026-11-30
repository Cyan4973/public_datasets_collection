# Utah FORGE 16B(78)-32 Neubrex RFS-DSS strain-change float32 development

## Outcome

Accepted `gdr_forge_16b_neubrex_rfs_dss_strain_change_f32`. It collects full-wellbore Rayleigh frequency-shift distributed strain sensing (RFS-DSS) scans from DOE GDR submission 1721. A Neubrex SR7000 interrogated a single-mode fiber cemented behind the casing of Utah FORGE well 16B(78)-32 during the August 2024 dual-well circulation test.

This family differs from the accepted fiber and strain material:
- `zenodo_spica_urban_das_f32` is high-rate distributed acoustic strain-*rate* time series.
- `earthscope_pb_borehole_strain_counts_i32` is single-gauge time series.
- `gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64` comes from the same well but a different submission and quantity.

Each sample here is a quasi-static cumulative strain-change *depth profile* on a frequency-shift lattice. Novelty kind: new quantity. Distributed fiber sensing as a modality already exists through DAS.

## Source and rights

- Source: GDR submission 1721, *Utah FORGE: Well 16B(78)-32 DTS, RFS DSS Strain, and Absolute Strain Circulation Test Fiber Optic Data - August 2024* (DOI 10.15121/2531108), Neubrex Energy Services (US), LLC.
- Files used:
  - `... strain change - smf 2 - evo 4 - part 1.h5`: 233,501,617 bytes, SHA-256 `a5be6ff4769acfd8e7563bd1f9cbeef2cdd72cf3d9f73183f6b3f63421e13adc`.
  - `... part 2.h5`: 288,035,762 bytes, SHA-256 `cbc1e6f5cdfbf975a70d8291d1cf07704b2af39af8a66d1510661afa4d161808`.
- License: CC BY 4.0. The submission page's License badge and schema.org JSON-LD both point to https://creativecommons.org/licenses/by/4.0/, and the site footer applies CC BY 4.0 unless otherwise noted. `download.sh` re-checks the JSON-LD license, the DOI and the file listing.
- Transmittal PDF: its vendor cover page carries the boilerplate "Copyright: N/A; Security Class: Classified; Proprietary". The recipe does not download or redistribute it. The data objects are published by GDR under the submission license.
- Excluded from the same submission: strain-change-rate, Brillouin absolute strain and DTS. These are different quantities.

## Shape and conversion

- Each natural record is one acquisition: one row of the HDF5 `/data` waterfall, `[scan, depth]` float32 LE, deflate level 1, chunks (50|53, 585).
- Each row holds 37,427 depth points from 0.0098 to 12,471.4 ft MD RKB, spaced 0.333 ft.
- A pure-stdlib reader inflates the v1-B-tree chunks and reassembles full rows across the 64 depth chunks, trimming the 572-point edge chunk and the partial last chunk row. Rows are written byte-for-byte.
- Selection is a fixed stride, rows `r > 0, r % 8 == 0` per file: 395 + 842 scans, about one every 390 s across both parts.
- Row 0 of each file is the all-zero reference and is checked and excluded. Part 2 is referenced to its own first scan.
- Kept unchanged as vendor values, and documented in the index:
  - a deep noise tail at a fixed depth (onset 9,730 ft in part 1, 9,664 ft in part 2), ~22% of each scan;
  - a late part-1 tracking-failure excursion;
  - near-zero early scans.

## Accepted output

- Primary samples: 1,237 (part 1: 395, part 2: 842; 0 dropped)
- Values per sample: 37,427 (149,708 bytes)
- Primary values: 46,297,199
- Primary bytes: 185,188,796
- Value range: −28,561.18 to 32,265.38 µε
- Zero fraction: mean 0.72%, max 71.1%. 5 samples exceed 50% zero; these are the earliest scans, where the change is below one 4/61 µε quantum.
- zlsim: OK, nearest `downstream:sao_xdpm_sharded` at 0.0876

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** passes on my own run. Its HDF5 walk is independent of `dss_h5.py` and re-derives all 1,237 rows byte-exact.
- **build.sh:** uses local files only. The selftest writes only to a temporary directory, and no script makes network calls apart from `download.sh` (curl, anonymous).
- **Byte inspection** (struct, about 15 samples across both files):
  - Head profiles are smooth and physically plausible.
  - Lattice: 62–92% of values sit exactly on the float32-rounded k·4/61 point, the rest are about 1 ulp off.
  - Steps across the 585-point chunk seams match interior steps, so chunks are assembled correctly.
  - All 1,237 sha256s are unique.
  - lzma on concatenated pairs: adjacent kept part-2 scans contribute 60–80% of their standalone size, so they are not near-duplicates.
- **Native width:** float32 (HDF5 class 1, size 4, LE); values reach about 32,000 µε.
- **Rights:** I opened the submission HTML (badge, JSON-LD, footer) and read the text of the 815 KB transmittal PDF fetched to `/tmp` (cover boilerplate, Table 2 scan counts 3,164 and 6,743 × 37,427, matching the build).
- **Novelty:**
  - `novelty.py --url` on the GDR resource URLs: no matches besides the candidate itself.
  - `--type/--instrument/--archive`: 0/0/0.
  - Vocabulary and downstream: only DAS strain-rate, GW strain and borehole gauge strain, none of them a fiber strain depth profile.
- **Homogeneity:** one instrument, fiber, processing version (evo 4), well and campaign, with the same unit, lattice and depth axis in both parts.
