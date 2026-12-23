# GIAB HG008 Ultima UG100: per-base flow homopolymer error-model streams (QS, t0, tp)

Ultima Genomics UG100 is a flow-based, mostly-natural (non-terminating)
sequencing-by-synthesis platform. Its basecaller doesn't emit a classic per-base
error probability. It models homopolymer-length errors in flow space and writes
three aligned per-base streams into each read:

| series | source | meaning | type |
|---|---|---|---|
| `ug100_hmer_qual_qs_u8` | CRAM `QS` data series (BAM QUAL) | Phred probability that this base's homopolymer has the wrong length; 11-level lattice {0,1,3,6,9,12,15,17,19,25,35}, laid out symmetrically across each homopolymer | uint8 |
| `ug100_zero_hmer_qual_t0_u8` | tag `t0:Z` (phred+33 string) | quality of the "zero-length homopolymer" hypothesis at that flow; constant across each homopolymer | uint8 |
| `ug100_hmer_offset_tp_i8` | tag `tp:B:c` | signed hmer-length offset (alternative hypothesis) that QS refers to; mostly 0/±1, tails ≈ −10..+7 | int8 |

Source: NIST GIAB `data_somatic/HG008/Liss_lab/Ultima_UG100-WGS_20240530`,
the two **GRCh38-GIABv3** CRAMs only (normal duodenal tissue 234x, tumour cell
line 306x). The run is the same for both: 038266_1 (single wafer, V27 chemistry, flow order
TGCA, `PM:V136`), APL 5.1.0.19, UA 5.2.0 with `--tp-output reference`, and the
samtools 1.18 CRAM 3.0 writer. The GRCh37 and CHM13 CRAMs hold the same reads
and are never fetched. No ppmSeq data is used.

## Sampling and natural record

Each CRAM is about 250 GB, so the recipe takes **whole CRAM 3.0 data containers**.
A container is the file's own on-disk unit: 10,000 coordinate-sorted records
with one compression header and one slice. Per CRAM, the eligible `.crai` rows
are those on chr1–22 and chrX in single-slice containers. Thirty are picked evenly by row
index, `floor((2k+1)n/60)` (`scripts/select_containers.py`), and pinned in
`scripts/containers.tsv` with byte offset, exact length, ref/start/span,
n_records, n_bases and container-header CRC32. In total that is 60 containers and
65,829,794 bytes. One container gives one sample per series: the concatenation, in stored record
order, of the values of its **primary** records (`flag & 0x900 == 0`). Reads
are about 300 bases, under the 1,000-value median floor, so the container is
the natural unit. This follows the same reasoning as the accepted BAM-prefix and
locus-window recipes, and it is the unit in which CRAM itself stores these data
series.

Supplementary records are skipped because they repeat a primary read's QS, t0
and tp in full (soft clipping). There are 4,722 of 10,000 in the telomeric
first chr1 container and 127 in a mid-chr9 container.

## Decoding

The decoder is pure-stdlib Python in `scripts/cram30.py`:
- It reads the container header (ITF8/LTF8, CRC32) and the blocks (CRC32 each).
- Supported block methods are raw, gzip and rANS 4x8 order 0/1. Any CRAM 3.1 codec, bzip2, lzma or unknown encoding **fails loudly**.
- It reads the compression header: preservation map with the TD tag dictionary, data-series encodings and tag encodings. Content ids are read there, not hard-coded.
- It walks every record: BF, CF, RL, AP, RG, RN, mate fields, TL, tags, read features, MQ, QS.
- No reference is needed: bases are decoded only as far as the stream positions require.
- Every external stream must be consumed exactly, and every block must decode to its declared raw size.

`scripts/ultima_streams.py` applies the record policy:
- **tp**: the subtype must be `c`, and the int32 count must equal the read length.
- **t0**: the value must be read-length characters plus a NUL. Values must lie in phred+33 0..60, and 33 is subtracted.
- **QS**: the length must equal the read length.
- A primary record with an all-0xFF QUAL is dropped from all three series and counted. Any other inconsistency is fatal.

`verify.sh` re-derives every sample with a second, record-free extractor
(`extract_blocks`): the BF flag stream, the QS block split by the tp counts,
and the t0 block split on its BYTE_ARRAY_STOP byte. It checks that the QS block length equals
the sum of read lengths, which proves no read feature draws from QS. It then
compares bytes, index fields, domains and manifest totals.

`build.sh` first runs `scripts/selftest.py`, with an independent rANS 4x8 encoder and a
synthetic CRAM container exercising EXTERNAL, HUFFMAN (canonical, core bits), BETA,
BYTE_ARRAY_LEN and BYTE_ARRAY_STOP encodings, X/S/I/D/i features,
unmapped and supplementary records, CRC damage and 3.1 rejection.

## Authoring probes (2026-12-22)

- Normal container 1 (chr1:10000, telomeric) and tumour T16 (chr9) were decoded with
  both extractors, which agreed byte for byte. rANS order 0 and 1 both occur on real
  blocks. Decoding takes about 2–3 s per container, so 60 containers take a few minutes.
- T16 primary values (2,938,969 per series):
  - QS has 11 levels, H0 0.86 bit, 85.8% Q35, zlib-9 9.3x.
  - t0 has 11 levels, H0 0.36 bit, **95.6% value 35**, mean run 39, zlib-9 30.6x.
  - tp has 18 values (−10..+7), H0 1.30 bit, 66% zero, 23% +1, 9% −1, zlib-9 7.1x.
- The scout's numbers (tp +1 66%) came from the atypical telomeric
  container. Mid-genome containers are dominated by tp = 0.

## Caveats for review

- **Fill warnings expected** on QS (about 86% Q35) and especially t0 (about 96% 35).
  t0 is a genuine, distinct basecaller output, but it carries little entropy. The judge may
  prefer to drop it, and QS may be flagged as redundant with existing
  sequencing-quality families. tp is the most novel series.
- t0 is converted from phred+33 ASCII to integers (standard SAM quality
  decoding); QS and tp are copied unchanged.
- Arrays are in SEQ orientation as stored (reverse-strand reads reversed, as in BAM).
- Licence: NIST Data Use Policy (17 USC 105 plus a worldwide derivative and
  redistribution grant), grepped from `README_Ultima.md` by `download.sh`.
  Ultima generated and mapped the reads, and NIST distributes them. This is the same basis as the
  accepted `giab_hg002_*` recipes.
- Nearest local families: the 454 SFF flowgrams (`ena_prjeb2065_454_sff_flowgrams_u16`)
  and the Ion S5 per-flow signals (`ena_prjna1286176_ion_s5_zm_flow_signal_i16`).
  Both are raw flow intensities at other widths, not 8-bit error-model outputs.

## Files

- `download.sh` runs four steps:
  1. Fetches the README and checksum.md5 and checks the licence.
  2. Per CRAM: pinned md5s listed, HEAD size and Last-Modified unchanged, `.crai` md5, header container.
  3. Runs the selection check, then fetches the 60 container ranges (resumable).
  4. Validates the header contract, the `.crai` rows, every container-header and block CRC32 and the methods, then writes `container_inventory.tsv` with SHA-256.
- `build.sh`: self-test, selection check, decode, samples, index, `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent block-level re-derivation and checks.
- `scripts/crams.tsv`, `scripts/containers.tsv`: pins. Container SHA-256 values were pinned from the first download (2026-12-22); download.sh, build.sh and verify.sh enforce them.
