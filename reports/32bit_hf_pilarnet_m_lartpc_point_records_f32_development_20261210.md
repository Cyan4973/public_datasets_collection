# PILArNet-M LArTPC spacepoint fields float32 development

## Outcome

Accepted `hf_pilarnet_m_lartpc_point_records_f32` from the DeepLearnPhysics
(SLAC) PILArNet-M Hugging Face dataset at pinned revision
`f32f36bd1c17d707d0a24f0c63ec16419475c20f`.

The family holds per-spacepoint scalar fields of simulated liquid-argon time
projection chamber (LArTPC) events. There is one sample per event, in four
series:
- deposited energy dE;
- absolute time;
- number of ionization electrons;
- step length dx.

It is the first LArTPC spacepoint material in the local or downstream corpus.
The only earlier LArTPC candidate,
`dataverse_icarus_lartpc_plane0_deconvolved_f16`, was dense 16-bit wire-signal
frames, and it was rejected on byte breadth.

The recipe went through two repair cycles:
1. The first split the original interleaved 8-field record, which mixed five
   units, into one series per field, and dropped the voxel-value column
   because it duplicates dE.
2. The second dropped the voxel-index column. It held integer lattice indices
   0-767 stored as float32, a widened code of 16 bits or fewer.

zlsim measures dE, time and dx as redundant with existing families
(`downstream:lep_pt._0`, `zenodo_leconte_chirp_segy_f32`). The electron-count
series is novel (nearest `downstream:cms__collection14._0.Muon_ip3d` at
0.0759), so the recipe verdict is OK.

## Source and rights

- Source: `val/generic_v2_66800_v2.h5`, 9,343,531,083 bytes, 66,800 events,
  HF x-linked-etag `6e14c568…`.
- Fetched ranges:
  - bytes 0-341,408,298, SHA-256 `a62fec3b71af053ed29a4fd8ffea85e337dd1624760bc803e4bf9cd73ea44452`;
  - bytes 9,309,950,283-9,309,962,570 (the `point` object header), SHA-256
    `e8b7bdd27b58364025cec3cfbddae519e7af5d2b3a5186db18977899ba0ac7a6`;
  - dataset card `README.md`, SHA-256
    `ddb763d4909b370b20c94591c0dd96ceb2d3daca75899013c8450045c6ce8ae9`.
- License: Apache-2.0. The card front matter reads `license: apache-2.0`. The
  HF API at the pinned revision reports `cardData.license = apache-2.0`, not
  gated and not private.
- Citation: Young, Jwa, Terao, arXiv:2502.02558; Adams et al.,
  arXiv:2006.01993.
- This is Monte Carlo simulation data, with no personal data.

## Shape and conversion

Each natural record is one simulated event: the HDF5 `point` vlen<float32>
entry, reshaped to (N, 8). A pure-stdlib reader walks the file in this order:
1. superblock v3 and the v2 root object header, with lookup3 checksums verified;
2. the v1 dataset header;
3. the chunk B-tree, where entry 0 points to the chunk-0 reference block;
4. the 2,088 16-byte vlen references;
5. the GCOL global-heap objects that hold each event's values.

Each event's heap object is split into columns 4-7, and the 4-byte words are
copied unchanged: no byte swap, rescaling or type change.

Columns that are not emitted:
- Columns 0-2 (x, y, z voxel index): integer-valued 0-767 stored as float32,
  a widened code (the goose precedent). Build and verify still check them as
  integers in 0..767 on every record.
- Column 3 (voxel value): bit-identical to dE for 8,482,787 of 9,424,869
  points (90.0%), as the card itself states.

Points stay in their stored cluster order, including the low-energy-deposit
cluster.

The electron counts are whole numbers stored as float32 upstream. They are
kept at 32 bits because the maximum is 188,991, 0.31% of values exceed
65,535, and 1,983 of the 2,088 events contain at least one such value. No
16-bit type holds them losslessly.

The card documents dx in mm. The realized dE/dx peaks at 1.8-1.9 MeV per dx
unit, which is the liquid-argon minimum-ionizing value per cm. The manifest
and README record this unit caveat.

## Accepted output

- Events: 2,088 (event indices 0-2087, the complete chunk 0 of the `point`
  dataset), with 135 to 14,857 points each (median 3,722).
- Series:

  | series | samples | values | bytes |
  | --- | --- | --- | --- |
  | `deposited_energy_de_mev_f32` | 2,088 | 9,424,869 | 37,699,476 |
  | `absolute_time_ns_f32` | 2,088 | 9,424,869 | 37,699,476 |
  | `ionization_electrons_f32` | 2,088 | 9,424,869 | 37,699,476 |
  | `step_length_dx_mm_f32` | 2,088 | 9,424,869 | 37,699,476 |

- Primary samples: 8,352.
- Primary values: 37,699,476.
- Primary bytes: 150,797,904.
- Sample size: minimum 135 values, median 3,722, maximum 14,857.
- Realized ranges:
  - dE: 2.5e-13 to 39.64 MeV;
  - time: 8.8e-8 to 9.22e6 ns;
  - electrons: 0 to 188,991;
  - dx: 0 to 322.88.
- Download: 341,430,448 bytes.

## Judge checks

- `gate.py` passes. I answered the warning that every electron value is a
  whole number: these are physical counts that need more than 16 bits and are
  float32 upstream.
- I ran `verify.sh` myself: OK in 16.2 s. It uses a separate parser and does
  not import `h5vlen.py`. `build.sh` reads only the local range files.
- I re-extracted 26 events x 4 series with my own minimal parser (B-tree at
  39,709,115, refs at 341,374,891, GCOL walk). All 104 samples were
  byte-identical to the recipe's.
- Distributions over every 4th event (2.34 M values per series):
  - no series has a dominant value: the largest single-value share is 0.09%,
    zeros are at most 0.001%, and no values are negative or non-finite;
  - dE, time and dx use all four byte lanes;
  - electrons has byte 0 zero in 99.84% of values, the expected pattern for
    whole numbers stored as float32.
- Electrons per MeV ranges from 4.3k to 30.3k and falls with dE/dx
  (recombination), so the series is not a rescaled dE.
- Rights: a live HF API probe at the pinned revision returned license
  apache-2.0, gated false, private false. The card front matter, re-checked
  by its SHA-256, agrees.
- The local range files match the pinned SHA-256s.
- `novelty.py`:
  - `--url/--terms`: no match in local recipes, the registry or downstream,
    apart from this staging recipe and the rejected ICARUS f16 frames;
  - `--type/--instrument`: 0 matches;
  - `--vocabulary`: the closest families are `zenodo_calochallenge_showers_f64`
    and the downstream CMS/ATLAS columns.
  - Labelled `new_source`, not `new_modality`.
- zlsim: three of the four series are redundant, and their bytes come along
  with the novel electrons series. The breadth criteria allow this mix.
