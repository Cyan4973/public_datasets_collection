# GIAB HG002 PacBio RS II (P6-C4): per-base DeletionQV and MergeQV, uint8

The RS II primary-analysis basecaller writes several per-base error-mode
quality values for each base it calls in a zero-mode waveguide (ZMW),
alongside the overall QualityValue. This recipe collects two of them, as
two separate homogeneous series built from the same polymerase reads:

- `deletion_qv_u8`: `/PulseData/BaseCalls/DeletionQV`, the Phred probability
  that a base was deleted just before this call;
- `merge_qv_u8`: `/PulseData/BaseCalls/MergeQV`, the Phred probability that
  this call merges two pulses into one.

Both are native uint8 raw Phred numbers (`UnitsOrEncoding = 'Phred QV'`,
`QVDecoding = 'Standard Phred encoding: QV = -10 * log10(p)'`, no ASCII
offset). One sample is one ZMW polymerase read.

## Scope

- Genome in a Bottle HG002 (NA24385, Ashkenazim son), NIST 20 kb BluePippin
  SMRTbell libraries sequenced at Mt. Sinai. NCBI SRA experiment SRX1033794
  ("HG002-P6"), sample SRS817069.
- 14 SMRT cells, January to February 2015, from the three instruments
  (42156, 42163R, 42177R). For each cell, the `p0.1.bax.h5` part (holes
  0 to 54,493). Cells were picked as every 16th of the 212 HG002 movies from
  2015 in the GIAB `sequence.index`. One pick, SRR2036855, was a failed cell
  with a single productive ZMW, so SRR2036700 replaced it.
- Homogeneity: every cell's `metadata.xml` and in-file `/ScanData/RunInfo`
  show DNA/Polymerase Binding Kit P6 (100356300) and sequencing kit
  100356200 (C4), primary config `2-3-0_P6-C4.xml`, and basecaller build
  2.3.0.0.140640. download.sh and verify.sh enforce all of these. P5-C3
  cells (June 2014) and HG003/HG004 are excluded.
- Per cell, the first 500 ZMWs in hole order with `HoleStatus == 0`
  (SEQUENCING), `ZMWMetrics/Productivity == 1` and `NumEvent >= 1000`.
- Realized (from the pins): 7,000 samples per series, 107,133,419 values per
  series (214,266,838 primary bytes in total). Per cell, 6.0 M to 8.7 M values.
  In probes, single reads ran from about 1,000 to 84,000 base calls (median
  about 14,750).

## Why two series and not DeletionQV alone

The candidate was proposed as DeletionQV. Probing one cell (1,000 ZMWs,
18.1 M calls) showed:

| field | mode share | Strict v2 nearest | outcome |
|---|---|---|---|
| DeletionQV | 0.83-0.85 at QV 17 | fdist 0.325, not a clone | kept, fill warning expected |
| MergeQV | 0.14 at QV 100 | fdist 0.225, not a clone | kept |
| SubstitutionQV | 0.77-0.81 at QV 27 | fdist 0.333 | not emitted (second fill-dominated stream) |
| InsertionQV | 0.12 | **clone** of `tr_ood:gpt_oss_120b_down_proj_fp4_e2m1_codes_u8` (fdist 0.129, d_bf 0.6%) | not emitted |

In DeletionQV, QV 17 coincides exactly with DeletionTag 'N'. In about 345,000 probed calls,
all 287,209 calls at QV 17 had tag 'N', and no other value did. It is
the value the P6-C4 basecaller stores when it proposes no specific deleted
base. It is a real stored QV, used as-is by PacBio consensus models, so it is
kept. It does trip the >= 80% fill warning, though. MergeQV comes from the
same reads, is distributed broadly (QV 0 to 66 plus the ceiling 100), and was
not flagged as a sibling clone of DeletionQV. The card allows MergeQV as a
separate series. QV kinds are never mixed within a series.

## Why byte ranges

Each part is 2.6 to 5.9 GB (56.2 GB for the 14 parts) and stores about 15
interleaved per-base streams. `download.sh` never fetches whole files:

1. `metadata.xml` per cell (about 4 KB): its size and sha256 must match the
   pins, and it must show the HG002 / P6-C4 / basecaller checks.
2. HEAD: Content-Length and S3 ETag must equal `sources.tsv`.
3. Iterative range loop: `scripts/bax_plan.py need` walks the HDF5 file
   (superblock v0, v1 object headers with continuations, symbol-table
   groups, v1 attribute messages with variable-length strings in global
   heaps, v1 chunk B-trees) from the local cache `ranges/<offset>_<len>.bin`.
   It writes a curl config of missing ranges, coalescing only contiguous
   chunks, up to 8 MiB. curl fetches them in parallel with retries and
   stall-based speed limits, and `commit` keeps only exact-size ranges.
4. When everything is present, every selected chunk must inflate to 16,384
   bytes. The selected value total, the last selected hole, and the
   per-series chunk count, bytes and chunk-list sha256 must equal the pins.
   The resulting `plan.json` is written.

Expected download: about 185 MB. That is 33,475,522 bytes of DeletionQV
chunks, 98,338,101 bytes of MergeQV chunks, and about 3.5 MB of metadata and
ZMW tables per cell.

## Conversion

Per-ZMW offsets are the cumulative `ZMW/NumEvent` over **all** holes. It is
checked that `sum(NumEvent)` equals the length of both QV datasets. Each
selected slice is copied unchanged to
`samples/<id>/<series>/<run>_hole<NNNNN>.bin`.

## Value notes (probe, SRR2036700, 1,000 ZMWs)

- DeletionQV: values 0 to 15 (graded, mostly 5 to 11) and 17 (83%).
- MergeQV: values 0 to 66 (peak 19 to 20) and 100 (14%). There are small
  excesses at 51, 54, 57, 60, 63 and 66, which come from basecaller
  quantization.
- Samples cover the whole polymerase read, including any low-quality start
  or end outside the HQ region.

## Novelty

There is no local recipe, registry entry or ledger entry for DeletionQV,
MergeQV or any per-base indel/merge error-mode QV. The nearest local
families are FASTQ Phred quality (`ena_fastq_quality_phred`, downstream
`fastq_phred_u8`) and the PacBio kinetics recipes:
`ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16` (same archive and file
format, but different runs, organism and chemistry, and a different
quantity: it excluded QV streams on purpose),
`zenodo_pacbio_sequel_subread_ipd_codecv1_u8` and
`hprc_revio_fiberseq_hifi_pulse_width_u8`. Strict v2 on the probe:
neither series is a clone (nearest fdist 0.325 and 0.225).

## Realized build (2026-12-20)

- Download: 169,859,593 bytes cached (driver run, 210 s).
- deletion_qv_u8: 7,000 samples, 107,133,419 values, 17 distinct values
  (0 to 15 and 17). Mode 17 holds 0.865 of all values; per cell the share
  runs from 0.833 to 0.909.
- merge_qv_u8: 7,000 samples, 107,133,419 values, 68 distinct values (0 to 66
  and 100). Mode 100 holds 0.136 of all values; per cell the share runs from
  0.120 to 0.163.
- Strict v2 (`zlsim.py gate`, full output): verdict OK, with no redundant
  series and no sibling clones. deletion_qv_u8 has its nearest neighbour at
  fdist 0.351 (geomorpho90m landform codes), compresses about 21x, and gets
  the fill warning (zlsim mode_share 0.95 on its scanned subset).
  merge_qv_u8 has its nearest neighbour at fdist 0.215 (phyloP100way wib
  codes, d_bf 0.21) and compresses about 1.70x.

## Rights

GIAB registry (NIST): "There are no restrictions on the use of this data."
NCBI policy: "NCBI itself places no restrictions on the use or distribution
of the data contained therein." HG002 is a Personal Genome Project donor
consented for public release. Per-base QVs carry no base calls or genotypes.

## Files

- `sources.tsv`: the 14 pinned cells (URLs, size, ETag, SRA md5, movie,
  metadata.xml size/sha256, hole count, QV length, selection and per-series
  chunk pins).
- `scripts/h5range.py`: HDF5 subset reader (with attributes) over the sparse
  range cache.
- `scripts/bax_plan.py`: run checks, ZMW selection, range planner, curl
  config writer.
- `scripts/check_sources.py`: HEAD and metadata.xml validation.
- `scripts/build_samples.py`: local-only slicing and index writer.
- `scripts/verify_samples.py`: independent HDF5 walker and equality checks.
  It shares no code with the build path.
- `scripts/selftest.py <scratch-dir>`: synthetic end-to-end test. A minimal
  HDF5 writer (multi-level chunk B-trees, a continuation block, vlen-string
  attributes in a global heap, interleaved deflate chunks) feeds the planner
  loop, build and verify. The test checks that a P5 binding kit and a
  different basecaller build are refused, and that tampered samples are caught.

Pins were resolved on 2026-12-20 from S3 ListObjectsV2, the per-cell
metadata.xml, NCBI efetch (SRA md5) and metadata-only planner runs. The
build and verify scripts were also exercised end to end on real cached
ranges of SRR2036700.
