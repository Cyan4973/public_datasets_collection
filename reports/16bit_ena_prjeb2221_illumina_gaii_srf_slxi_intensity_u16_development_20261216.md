# ENA PRJEB2221 Illumina GA II SRF SLXI cluster-intensity int16 development

## Outcome

Accepted `ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16`. It is the first corpus family of Illumina sequencing-by-synthesis raw cluster intensities: per-cluster, per-cycle, four-channel (A/C/G/T) fluorescence intensities from Bustard 1.8.1. The data are decoded from the original submitted SRF files of a Genome Analyzer II run.

The nearest existing sequencing-signal families measure other physics:
- 454 pyrosequencing flowgrams;
- Ion Torrent flow signal;
- nanopore ionic current;
- Sanger capillary dye traces;
- PacBio polymerase kinetics.

A previous attempt, `zenodo_illumina_cif_i16`, was blocked because no source was found.

The dataset id ends in `_u16` because the pipeline fixed it at the candidate stage. The emitted series `slxi_intensity_i16` is signed int16; the README states the mismatch.

## Source and rights

- Source: ENA study PRJEB2221 (Wellcome Sanger Institute, *M. tuberculosis* resequencing). Sanger run 5237, lane 2, all 9 index-tag SRF files: `5237_2#0..8.srf`, ERR025832-ERR025840, public since 2011-01-18.
- Transport: anonymous `ftp://ftp.sra.ebi.ac.uk/vol1/run/ERR025/...` byte ranges `[0, prefix_end)`.
- Pinning:
  - `tiles.tsv` pins the full-file sizes and ENA MD5s, which are cross-checked against the live ENA filereport.
  - `prefix_sha256.tsv` pins the sha256 of each prefix.
- Downloaded: 441,228,217 bytes in 9 prefixes, each ending exactly at a tile boundary.
- License: INSDC open-data policy, "freely accessible without restrictive licensing" (insdc.org/policy). This is the same basis as the accepted ENA 454, Ion S5 and SRA PacBio recipes.
- The decoder logic is ported from io_lib, which is BSD-licensed.
- Bacterial material. No read names or personal data are emitted.

## Shape and conversion

**Natural record.** One sample is one flowcell tile of one tag file: every read of that tile in SRF order. The tile is the GA II imaging unit, and Bustard writes one `_int.txt` per tile. A single read has 896 values, below the median-sample floor. This matches the per-region-file precedent of the 454 SFF recipe.

**Read layout.** Each read is 4 channels x 224 cycles:
- the cycles are 108 forward, 8 index and 108 reverse (REGN `forward:P;index:T;reverse:P`);
- values are stored in the native SMP4 channel-major order, A[224], C[224], G[224], T[224].

**Decode steps.**
1. Walk the SRF v1.3 H/R blocks, completing each H block's partial ZTR 1.2 header with each read's fragment.
2. Restore the HUFF code sets.
3. Decode STHUFF (format 77).
4. Undo TSHIFT (format 80) using the read's own BASE calls, giving big-endian uint16 codes.
5. Subtract that block's SMP4 `OFFS`.
6. Write little-endian int16.

**Why subtract OFFS.** OFFS varies per data block header, with 17 values from 193 to 2749 in tile 1. It is identical across tag files for the same tile, so it is a lane-level encoder offset. Code minus OFFS is the Bustard `_int.txt` value, which is what io_lib `srf_dump_all -c int` prints. Emitting raw codes would mix container offsets into the measurement. The per-block OFFS list is kept in the index.

**Strictness.** The only chains present are SLXI = STHUFF+TSHIFT and BASE = STHUFF. Each read carries exactly the chunks SMP4=SLXI, BASE and CNF1. All SRF flags are 0. Any other format, chunk anomaly or out-of-range value aborts the build.

## Accepted output

| item | value |
|---|---|
| samples (tiles) | 28: 14 from tag-0 ERR025832, 14 from the 8 tagged files (1-2 tiles each) |
| reads | 298,570 (tag-0: 28,367; tagged: 270,203) |
| primary values | 267,518,720 int16 |
| primary bytes | 535,037,440 (tag-0: 50,833,664, i.e. 9.5%) |
| median sample | 7,857,920 values |
| smallest / largest sample | 1,576,960 values (ERR025832 T14) / 22,131,200 values (ERR025833 T1) |
| value range | -2749 .. 9668 |
| argmax channel = base call | 91.5-93.1% of cycles per tile |
| downloaded | 441,228,217 bytes |
| Strict v2 | OK; nearest `dataverse_bam_ultrasonic_concrete_shear_ascan_i16`, fdist 0.3039, d_bf 0.466, c_top3 0.478; gap_pct -1.36 |

The README's "about 13% by bytes" for tag-0 refers to the downloaded SRF prefixes (13.4%). By output bytes the share is 9.5%.

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **verify.sh** (re-run by the judge): verify OK, 28 samples, 267,518,720 values. It re-decodes all 9 prefixes with the independent bit-serial `indep_decoder.py` and requires byte equality for every sample. It also checks sha256, min/max recomputed from the stored bytes, the pinned tile set and the manifest totals.
- **build.sh** reads only local prefixes and runs a synthetic encoder/decoder self-test, which passed 12 rounds. Network access is only in `download.sh` and the documentation-only `discover.sh`, all via curl. No credentials appear anywhere.
- **Pins.** The driver's download ledger sha256 values equal the committed `prefix_sha256.tsv` pins, and build re-checked all 9 prefixes with pins enforced.
- **Bytes** (stdlib scripts under `/tmp/autocollect/`, all 28 samples):
  - every sample is n x 896 values;
  - none of the 298,570 reads is duplicated;
  - mode share is 0.33% and zeros about 0.1%;
  - percentiles: 1% about -10, median about 180, 99% about 1,050;
  - crosstalk is A→C and G→T. When A dominates, mean A,C,G,T = 1160/793/50/62; when G dominates, 58/86/823/522. This confirms the TSHIFT channel permutation;
  - max-channel intensity decays from about 980 to about 310 over the forward read, and the reverse read restarts near 690;
  - tagged files show fixed index-tag signatures at cycles 108-115;
  - the deep minima are isolated single-value spikes inside normal reads, at stored code 0;
  - tag-0 and tagged tile statistics match.
- **Rights.** The judge opened insdc.org/policy and confirmed the no-restriction wording. Three accepted ENA/SRA recipes use the same basis.
- **Novelty.**
  - `novelty.py --url`: no hits for PRJEB2221 or the ftp path.
  - `--terms`: only unrelated hits; the Illumina ones are BeadChip IDAT and the blocked CIF attempt.
  - `--type sequencing_cluster_intensity`: 0 matches. `--instrument`: 0 matches.
  - The vocabulary has no SBS imaging intensity at any width, so this is labelled `new_quantity`.
- **Homogeneity.** One quantity, one run, one lane, one base caller and encoder, one int16 lattice. The four dye channels are kept as the native planar record rather than split into sibling-clone series. The driver reported no interleave warning.
- **Volume.** 28 samples at half the 1 GB cap. The count is bounded by the 15-25 MB tagged tiles, not by floor-gaming. Only leading tiles are taken, but per-tile statistics are stable across tiles 1-14.
