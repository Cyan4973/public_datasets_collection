# PRIDE PXD087434 timsTOF MS1 TOF-index uint32 development

## Outcome

I accepted `pride_pxd087434_timstof_ms1_tof_index_u32`. The family holds the absolute time-of-flight digitizer indices of every detected ion peak in 256 MS1 trapped-ion-mobility (TIMS) frames, taken from eight Bruker timsTOF Pro diaPASEF raw runs in PRIDE project PXD087434.

This is the first proteomics, PRIDE and ion-mobility family in the corpus. It is not a new modality: mass-spectrum peak positions already exist as calibrated floats, locally in `metabolights_mtbls12824_maxis_centroid_mz_f64` and downstream in `zenodo_marine_dom_mz_f32` and `apt_tof_us_f32`. This recipe instead keeps the raw integer digitizer index in the native TIMS scan-major layout. Strict v2 measures it as STRONG: nearest fdist 0.498, Transformer gap -27.67%.

## Source and rights

- Source: PRIDE Archive PXD087434, "Proteomics of isolated brain mitochondria from WT and Hpdl-deficient mice at P7". Published 2026-11-17; Mus musculus; instrument MS:1003123 "Bruker Daltonics timsTOF series".
- Files: all 8 RAW `.d.zip` runs, `XD01695DA_{Homo1..4,WT1..4}` (acquisitions 46433-46441), 1,099,458,615-1,287,200,615 bytes each, 9,761,403,557 bytes in total.
- Access: plain http from `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/11/PXD087434/`. The proxy refuses HTTPS to this host, and the README documents this.
- License: CC0. The PRIDE v3 project record says `"license": "Creative Commons Public Domain (CC0)"`, a project-level dedication covering the RAW files. `download.sh` re-checks the license, accession, instrument and all 8 zip sizes against `files.json`.
- Integrity: PRIDE publishes no checksums. `scripts/runs.tsv` pins each zip's size and the local-header offset, data offset, compressed and uncompressed sizes, and CRC32 of the `analysis.tdf` and `analysis.tdf_bin` members, read from each zip's central directory. The CRC32 is checked over the entire inflated member.

## Shape and conversion

- Natural record: one MS1 TIMS frame (`MsMsType = 0`), a ~100 ms ion-mobility ramp of 687 scans.
- Selection: 32 MS1 frames per run, picked at `floor((2k+1)·n/64)` over the run's 752-753 MS1 frames. Picks span 18 s to 1184 s of the 1200 s gradient.
- Download: the zips are streamed and never stored, because `analysis.tdf_bin` is DEFLATE inside the zip and has no random access. The recipe keeps `analysis.tdf` (SQLite) plus the verbatim blobs of the selected frames: 528,970,483 bytes kept.
- Decode (TimsCompressionType 2):
  1. zstd-decompress `blob[8:]`.
  2. Undo the 4-plane byte shuffle into little-endian u32 words.
  3. Scan i holds `w[i+1]/2` peaks; the last scan holds the remainder.
  4. Within a scan, the first TOF is `delta-1` and each later TOF is `prev+delta`.
- Output layout: values are written in native scan-major order as little-endian uint32. This is the same TOF index that the Bruker SDK and timsrust return.
- Excluded: intensities (small counts that would be hollow at u32), scan numbers (implicit in the layout), and diaPASEF MS2 frames (`MsMsType 9`, a different regime).
- Pinned `GlobalMetadata`: TimsCompressionType 2, DigitizerNumSamples 270360, InstrumentName ` timsTOF Pro`, software 2.0.18.0, method `fastDA_TimsControl_V2.m`, m/z 300-1500.
- Build checks: the build fails if a frame's peak count differs from `Frames.NumPeaks`, if any TOF is at or above 270360, or if TOFs are not strictly ascending within a scan.

## Accepted output

- Series: `ms1_frame_tof_index_u32` (primary, native_numeric, uint32 LE)
- Samples: 256 (8 runs × 32 frames)
- Values: 64,379,579
- Bytes: 257,518,316
- Sample size: 23,848 min, 309,771 median (upper-middle sample 310,515), 508,834 max
- Per-run values: 7.15 M-8.58 M
- Value range: 0..270359. One value is 0 and 80 are 270,359; 96-98% of values are at or above 2^16.
- Strict v2: best_bf 3.25 (top op `zl.delta_int`), gap_pct -27.67, nearest fdist 0.498. No redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- All material comes from one project, one instrument, one method and one batch, so diversity is within a single lab setup.
- Each frame is a sawtooth of about 620-652 ascending per-scan runs. This is the real layout of the instrument data, not an artefact of the recipe.
- Sample sizes vary about 20-fold with LC elution density.
- Getting 258 MB of output means transferring 9.76 GB, because there is no random access into the deflated tdf_bin.

## Judge checks

- I ran `gate.py`: PASS with no warnings.
- I ran `verify.sh` myself: ok, with independent re-decode, byte-compare, invariants, index fields, SHA-256 values and manifest totals.
- I decoded 6 random frames with my own timsrust-convention decoder. All 6 matched the sample bytes exactly, and every count equalled `Frames.NumPeaks`.
- Decoded intensity sum and max relate to `Frames.SummedIntensities` and `MaxIntensity` by a constant ≈1.4286 in every frame. This confirms the (delta, intensity) pairs are aligned.
- I checked the value distribution over 16 random frames:
  - The histogram is unimodal with a peak at 130-140k, and the last bin is sparse as expected.
  - Residues 2/6/10/14 mod 16 are about 15% enriched, a natural digitizer-lattice effect.
  - The calibration is consistent: the flight-time ratio over the full index span is 2.227, against √(1500/300) = 2.236.
  - There are no near-duplicates: value-set Jaccard between frames and runs is at most 0.5, and lengths differ.
- I checked the download log: all 8 runs ended with `run ok`, with matching CRC32 on both members. There were 18 curl resume events across 5 runs, including 9 consecutive rc=22 on Homo3, and all recovered. The builder summary mentioned only one drop.
- I read the license in the live PRIDE v3 API record and in the stored `project.json`: CC0.
- I found no credentials in any script, and `build.sh` reads only local files. `scripts/__pycache__` is gitignored (`.gitignore:5`).
- I ran `novelty.py` on the URLs, terms and breadth keys. The only matches are this staging recipe and its ledger row. I relabelled `novelty_kind` from the card's `new_modality` to `new_source`, because downstream m/z f32 and atom-probe TOF f32 families exist.
