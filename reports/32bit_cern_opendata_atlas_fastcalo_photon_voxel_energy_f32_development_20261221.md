# ATLAS fast-calorimeter-simulation photon-shower voxel-energy float32 development

## Outcome

Accepted `cern_opendata_atlas_fastcalo_photon_voxel_energy_f32` from CERN Open Data record 93941 ("Photon showers in the ATLAS fast calorimeter simulation: A voxelized dataset with minimized information loss and improved ML models", ATLAS, 2025).

**Novelty: new source.** The material type already exists in the corpus: simulated calorimeter showers, in `zenodo_calochallenge_showers_f64`. That family is 64-bit, CaloChallenge Dataset 2 (a generic Si-W electron calorimeter), and comes from Zenodo. This recipe is new in four ways:
- the detector is the ATLAS LAr barrel plus presampler and first Tile layer;
- the particle is the photon;
- the producer and archive are ATLAS on the CERN Open Data Portal;
- the values are native float32.

It is the first calorimeter-shower family at 32 bits.

## Source and rights

- **Record:** <https://opendata.cern.ch/record/93941>, DOI `10.7483/OPENDATA.ATLAS.8CT0.8CWA`, typed Dataset/Simulated.
- **File used:** `regular_dataset_full_val.hdf5` only.
  - Size 9,098,336,249 bytes, record checksum `adler32:e51b16d7`, last-modified 2025-11-14.
  - Range-fetched from `https://opendata.cern.ch/eos/opendata/atlas/software-2025/voxelization_3761/`.
- **Not used:** the train split and both `default_*` (non-regular binning) files.
- **License: CC0 1.0**, from the CERN Open Data Portal terms of use: "All metadata and datasets in the CERN Open Data Portal are made available under the terms of the CC0 waiver."
  - The record has no record-level license field.
  - Its usage field asks publications to cite the record together with PUB-NOTE ATL-SOFT-PUB-2025-003. The manifest records this request.

## Shape and conversion

**File layout.** The file is HDF5 superblock v0 with v1 chunk B-trees.
- `energy_layer_{0,1,2,3,12}` are IEEE f32 LE arrays of shape [4,052,848, 336].
- They are stored as DEFLATE-9 chunks of 15,832 rows × 3 columns.

**Download.** A pure-standard-library planner walks the metadata from 4 KiB range fetches. It then fetches only the 562 chunks of row block 0:
- 560 energy-layer column strips;
- 2 `incident_energy` chunks.

That is 35,977,822 compressed bytes in 6 coalesced ranges (36,003,982 bytes). Pinned: root membership, datatypes, shapes, chunk shape, filter pipeline, chunk grid, compressed byte total and chunk-plan sha256.

**Build.** Chunks are inflated and transposed back to row order. Each shower is written as 5 × 336 = 1,680 little-endian float32 values in layer order 0, 1, 2, 3, 12. The float32 words are copied bit for bit.

**Layout within a layer.** The 336 voxels form a 24-radius × 14-alpha grid in source column order (judge-verified from the mean profile).

**Values.**
- Dimensionless voxel energies. The per-shower sum has median 0.972, independent of incident energy (256 MeV to 4.19 TeV).
- Upstream does not document the normalisation. The data fit calibrated voxel energy divided by the incident photon energy.
- `incident_energy` (f64 MeV) is used only as an index annotation.

## Accepted output

| | |
| --- | --- |
| Series | `atlas_photon_shower_voxel_energy_fraction_f32` (primary, native_numeric) |
| Samples | 15,832 (showers 0..15,831, row block 0 of 256) |
| Values | 26,597,760 (1,680 per sample) |
| Bytes | 106,391,040 (6,720 per sample) |
| Value range | 0 to 0.6822; smallest positive about 4e-13; no negatives; no non-finite values |
| Zero fraction | 0.676 overall; per layer L0 0.896, L1 0.492, L2 0.373, L3 0.739, L12 0.881 |
| Per-shower zero fraction | median 0.708, max 0.998 |
| Per-shower voxel sum | min 0.061, median 0.972, mean 0.945, max 1.809 |
| Duplicate payloads | 0 |
| Aggregate decoded SHA-256 | `52c65a80f4994c9814710ae1ef9296d261f4a4cbe6948e37abb44b0ecc5f2b51` |
| Strict v2 | STRONG: nearest `noaa_psl_cpc_conus_unified_daily_precip_f32`, fdist 0.784, best_bf 3.54 (`zl.sparse_num`), gap -2.38%; no redundant series, sibling clones or interleave warnings |

## Judge checks

**Mechanics.** `gate.py` PASS with no warnings.

**Reproducibility.** I ran `verify.sh` myself and it passed.
- It re-walks the metadata against the pinned plan and checks the range hashes.
- It re-derives every shower with an independent per-row byte-copy transposition.
- It compares bytes, index rows and stats.

`build.sh` reads only local files. Only `download.sh` uses curl. No credentials anywhere.

**Bytes: independent decode.** From my own scripts in `/tmp`:
- I inflated chunks for all 5 layers at columns 0, 3, 165 and 333 straight from the range files. Rows 0, 1, 777, 9325 and 15831 match the sample bytes in 100 of 100 cases.
- `incident_energy` matches all 15,832 index annotations.

**Bytes: width honesty.**
- Exponents run 86-123, with 118-255 distinct low mantissa bytes per sample.
- No sign bits, no NaN or Inf.

**Bytes: layout.** The mean voxel profile reshapes into a clean 24 × 14 radius × alpha grid. It is flat in alpha, with a coherent radial profile and no 3-column chunk artefacts.

**Bytes: physics.**
- Median zero share falls from 0.956 at 256-512 MeV to 0.250 at 2-4 TeV.
- Energy moves from L0/L1 into L2 (about 90% at TeV), with L3 and Tile leakage.
- Sum outliers are rare and physical: low-energy showers with large calibrated presampler deposits (sum above 1.1: 328 showers), and Tile-only showers (sum below 0.5: 63).
- All incident energies are distinct and roughly log-uniform.

**Fill warning (mode_share 0.9054): justified.**
- The figure is the largest zero share among 6 spaced files.
- Overall the samples are 67.6% zeros.
- Zeros are genuine empty voxels of a fixed grid, concentrated in low-energy showers.
- Dropping L0 or L12 would break the natural record and discard real signal.
- Precedent: `dandi_002050_ppc_oasis_deconvolved_activity_f64` was accepted at 92.53% zeros.

**Rights.** I opened the portal terms of use. The CC0 sentence covers all portal datasets, and the downloaded `record.json` confirms the Dataset type and has no license override.

**Novelty.** `novelty.py --url` crashes on an existing malformed URL, so I grepped the manifests, registry and ledger directly: no other use of record 93941 or `voxelization_3761`. `--terms`, `--type`, `--instrument`, `--archive` and `--vocabulary` show `sim_calorimeter_shower` only in the 64-bit CaloChallenge family.

**Homogeneity.** One generation process, one voxelization, one file and one normalisation. The fixed [5, 336] record is layer-major, not interleaved.

**Volume.** About 106 MB of natural records, matching the roughly 100 MB guidance, from only 36 MB transferred.

## Documentation nits (non-blocking)

- The manifest `semantic_meaning` ends "i.e. fractions of the shower's deposited energy". Fractions of deposited energy would sum to exactly 1, but the realized sums run 0.061-1.809, with 328 showers above 1.1. The accurate reading is "voxel energy normalised to the incident photon energy (inferred; upstream normalisation not documented)". The README's "dimensionless energy fractions that sum to about 1 per shower, empirical reading" is acceptable.
- The README's "Nearest families to check under Strict v2" is pre-measurement advice. The measured nearest family is `noaa_psl_cpc_conus_unified_daily_precip_f32` at fdist 0.784.
- The candidate card's "about 34% exact zeros" was a layer-2 probe estimate. The realized overall zero fraction is 0.676; README and manifest-side stats are correct.
- The record abstract says "1.5 M validation dataset", but the file holds 4,052,848 rows. The README documents this. Row block 0 has no repeated incident energies, so augmented copies are unlikely within the block.
