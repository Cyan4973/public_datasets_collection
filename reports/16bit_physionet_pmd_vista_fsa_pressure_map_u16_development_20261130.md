# PhysioNet PmatData Vista FSA pressure-mat uint16 development

## Outcome

Accepted `physionet_pmd_vista_fsa_pressure_map_u16`. It holds every Experiment I posture recording of PhysioNet *A Pressure Map Dataset for In-bed Posture Classification* (pmd) 1.0.0: raw interface-pressure frame sequences from a Vista Medical FSA SoftFlex 2048 force-sensing-array bed mat (64 × 32 sensors, 1 frame/s), recorded under 13 adults lying in 17 postures or states.

This is the corpus's first tactile / pressure-sensor-array family. Before it, no pressure-mat, tactile or force-sensing-array material existed locally, in the registry or downstream. The measured breadth verdict is OK: the nearest family, `unidata_nexrad_level2_khgx_beryl_zdr_u16`, is at distance 0.0801.

## Source and rights

- Source: PhysioNet pmd 1.0.0, DOI 10.13026/C2W09K (Pouyan et al., IEEE BHI 2017, DOI 10.1109/BHI.2017.7897206).
- Fetched from the anonymous PhysioNet open-data mirror `https://physionet-open.s3.amazonaws.com/pmd/1.0.0/`, which the project page advertises.
- `SHA256SUMS.txt`: 71,309 B, SHA-256 `ef1511cd7dfde50b2c2438022ab486c264ad93e93263a63852a3a9884d086262`. It is byte-identical to the physionet.org copy.
- 221 posture files, 103,920,840 B. Each is pinned by size and SHA-256 in `scripts/pmd_files.tsv`, and each pin is cross-checked against the release checksum list.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The project page is marked "Database Open Access" and states: "Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0".
- Privacy: `subject-info-i.csv` (demographics) and `experiment-info.docx` are not downloaded. Files are identified only by subject number and posture number.

## Shape and conversion

Each natural record is one complete subject × posture recording, `experiment-i/S<s>/<p>.txt`. The file is tab-delimited text with CRLF line endings and a trailing tab; each line is one 1 Hz frame of 2048 unsigned decimal integers.

The recipe writes each file as one little-endian uint16 sample of shape `frames × 64 × 32`, in stored (frame, token) order. No scaling, masking, clipping, resampling or frame removal is applied.

Experiment II is excluded because it differs in instrument (BodiTrak BT3510, 27 × 64 sensors), range ([0–500]) and generation process (files are frame averages, not raw frames).

Frame index 1 of every file is a garbled device readout. Most of its nonzero readings are exact multiples of 256, and it does not decode cleanly under any simple byte or nibble rearrangement. It is published as part of the raw record, so it is kept verbatim. Build and verify count these frames per file: 227 of 20,024 frames (1.13%). The rules make more than 10% per file, or more than 5% overall, fatal.

## Accepted output

- Source files validated: 221 of 221 (S1–S13 × postures 1–17)
- Primary samples: 221
- Frames: 20,024 (62 minimum, 78 median, 211 maximum per sample)
- Primary values: 41,009,152
- Primary bytes: 82,018,304
- Median sample: 159,744 values
- Value range: 0–4095; zero fraction 0.317 (0.21–0.43 per file); 3.52% of values above 255
- Distinct values per sample: 376–1,864
- Consecutive duplicate frames: 0
- Artefact (frame-1 type) frames: 227 (every file has frame index 1; 5 files have one or two more)
- Aggregate decoded SHA-256: `ebda2f008641624c5da6b05005a0ca433e61c603542c1688da3f059dd0d1c214`

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0, reproducing the counts and aggregate hash above. It runs an independent regex/struct decoder and byte-compares every sample.
- **Local-only build:** build.sh and verify.sh read only local `.data` paths; `pmd.py` makes no network calls. No credentials appear anywhere in the recipe.
- **Checksum list:** I re-fetched `physionet.org/files/pmd/1.0.0/SHA256SUMS.txt`. It is byte-identical to the pinned S3 copy, and the S1/1.txt pin matches it.
- **License:** I opened the project page myself and confirmed the Open Access status and the ODC-By 1.0 license.
- **Bytes:** I inspected samples with `struct` and scanned all 221.
  - Frame 0 is nearly empty: median sum 307.
  - Frame 1 is the garbled frame, about 25× a normal frame's sum.
  - Outside artefact frames, only 0.12% of values exceed 1000.
  - About 44% of sensors change between consecutive frames, and recordings drift by a median 6.3 counts per sensor. The sequences are not frozen duplicates.
  - No two samples share a hash.
  - The 64 × 32 reshape is coherent: vertical (+32) neighbours are closer than (+64) neighbours, and row-boundary jumps are near zero except where the body reaches the mat edge (S07_posture05, column 31).
- **Novelty:** `novelty.py` URL, term and breadth-key checks found no pressure-mat or tactile family in the local corpus, the registry or downstream. The only stray term hit was Gaia's "pmd" (proper motion).
- **Fill warnings:** none were reported. Zeros are the native unloaded-sensor reading.
