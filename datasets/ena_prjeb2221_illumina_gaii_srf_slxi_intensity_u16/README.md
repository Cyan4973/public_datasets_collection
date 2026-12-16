# ENA PRJEB2221 Illumina GA II SRF Cluster Intensities (SLXI, int16)

This recipe collects per-cluster, per-cycle, four-channel fluorescence
intensities from Illumina Genome Analyzer II sequencing runs. The data are
the original submitter SRF files of a Wellcome Sanger Institute
*Mycobacterium tuberculosis* resequencing project (ENA `PRJEB2221`, Sanger
run 5237, public since 2011-01-18).

> **Name caveat.** The id ends in `_u16` because the pipeline fixed it at the
> candidate stage. The emitted series is **signed int16**
> (`slxi_intensity_i16`). See "Why int16 and not the stored uint16 codes"
> below.

## Material

A GA II images its flowcell once per sequencing cycle in four dye channels
(A, C, G, T). For each cluster, the Bustard base caller (pipeline 1.8.1,
here) reports the background-subtracted raw cluster intensity in each
channel at each cycle. These are the numbers of Bustard's `s_<lane>_<tile>_int.txt`.
Sanger's `illumina2srf` (io_lib) stored them in the SRF/ZTR chunk
`SMP4 TYPE=SLXI`, one per read. Each read has 224 cycles: 108 forward, an
8-cycle index tag, then 108 reverse (ZTR `REGN`:
`forward:P;index:T;reverse:P`, boundaries 108 and 116). That gives
4 x 224 = 896 values per read.

Per read the values are stored in the SMP4 order io_lib uses: channel-major,
`A[0..223], C[0..223], G[0..223], T[0..223]`. They are not interleaved per
cycle. This recipe keeps that order: within a read, each channel is a
contiguous planar run. All four channels are the same quantity in the same
unit, measured by the same camera on the same cycles. The four-channel
planar block is the native SMP4 record. The channels are not separate
physical regimes, which is why they are not split into four sibling series.

The values look like real GA II signal. In each cycle the called base's
channel dominates (the argmax channel matches the Bustard call in 91.5-93.1%
of cycles per tile; it is not 100% because Bustard calls on matrix- and
phasing-corrected signal). Crosstalk is strong between A/C and G/T. The
signal decays along each read (phasing and fading), and background sits
near zero with small negative values.

## Natural record and selection

**One sample = one flowcell tile of one tag file.** That is every read of
that tile in SRF file order, concatenated read by read (n_reads x 896 int16
values). The tile is the GA II imaging unit: all of its clusters are imaged
together in every cycle, and Bustard writes one `_int.txt` per tile. A single
read (896 values) is below the median-sample floor and is not an independent
acquisition. In the SRF, a tile is the run of data block headers (DBHs, `H`
blocks) that share the read-id prefix `IL30_5237:<lane>:<tile>:`, plus their
`R` read blocks. Lane-2 tiles hold 17 DBHs (tile 1) or 16 DBHs.

PRJEB2221 has 17 GA II SRF files (53.7 GB): run 5237 lanes 2 and 3, split
by index tag (`5237_<lane>#<tag>.srf`, tag 0 = reads without a recognised
tag). Whole files are 0.45-5.4 GB, so only byte-range prefixes are fetched.
The bounded subset is:

- **lane 2 only, all 9 tag files** (`5237_2#0` ... `5237_2#8`, ERR025832-ERR025840);
- from each file, the **leading whole tiles whose cumulative end is
  <= 60,000,000 bytes** (at least one tile).

This gives 1-2 tiles (22-35 MB of SRF each) from each of the 8 tagged files
and 14 tiles (about 4 MB each) of the small tag-0 file (reads whose index
tag was not recognised): **28 tiles**, 441,228,217 prefix bytes. Exact
offsets are pinned in `tiles.tsv`. Half the samples come from tag 0, but by
bytes they are only about 13% of the data. Tag-0 tiles are physically the
same lane, cycles and imaging as the others, with fewer clusters per tile.
Each of their data block headers repeats a run-folder TEXT chunk of about
96 KB, so their SRF-to-output ratio is lower. Lane 3 is left out: six
of its eight tag files have leading tiles of 33-52 MB, and adding even one
tile per file would push the primary output past about 0.9 GB. That would
add bytes, not a new regime.

Offsets were resolved from each file's own SRF index (`Ihsh` v1.01 at the
file tail). That index gives the DBH positions. Every tile boundary was then
confirmed by reading the DBH prefix strings on both sides
(`discover.sh`, `scripts/discover_tiles.py`). A prefix is therefore the
27-byte SRF container header plus whole tiles, and ends exactly at the first
DBH of the first tile that is not kept. No tile is cut.

## Why int16 and not the stored uint16 codes

SLXI stores `uint16 code = intensity + OFFS`. OFFS is an additive offset
that `illumina2srf` writes into each data block header's SMP4 metadata. It
is **not** constant within a file or even within a tile. In
`5237_2#6.srf` tile 1, consecutive DBHs carry OFFS 778, 863 and 2749. The
stored codes of one tile therefore jump by arbitrary encoder-chosen amounts
every ~1000 reads (minimum stored code 402 in one DBH, 2574 in another),
while the intensities themselves are continuous: the median is 158-197 and
the 1st percentile -9 to -12 in all three DBHs. Emitting raw codes would mix
container offsets into the measurement. The recipe therefore emits
`code - OFFS`. This is exactly what io_lib's own `srf_dump_all -c int`
prints, and it reproduces the Bustard `_int.txt` text (see validation). The
offsets of each DBH are recorded in the index
(`offs_per_data_block_header`). Intensities must fit int16, and the build
fails otherwise (realized range: -2749 to 9668).

The per-DBH OFFS sets are identical across the 9 tag files for the same
tile number (tile 1: 17 values 193..2749; tile 2: 16 values 540..2090), so
OFFS was chosen per lane-level block before demultiplexing, apparently as
minus the block minimum (several tiles' minimum equals -OFFS of one of their
DBHs, i.e. stored code 0). These rare deep negatives (below about -300) are
genuine Bustard outputs, not clipping artefacts introduced here.

## Decoding (pure stdlib, ported from io_lib, BSD)

`scripts/ztrdec.py` ports the decoding side of io_lib (`srf.c`, `ztr.c`,
`deflate_interlaced.c`, `compression.c`; Genome Research Ltd / MRC BSD
licences):

- SRF v1.3 blocks. The DBH's ZTR header ends with a *partial* SMP4 chunk
  (type, metadata, first bytes of the length), which every `R` block
  completes.
- `HUFF` chunks. Deflate-style dynamic code-length headers, single tree
  (btype 2) or interleaved multi-tree (btype 3), stored under code sets
  128+.
- `STHUFF` (format 77). Static-Huffman symbols that start at the bit where
  the code set ended, cycle through the interleaved trees, and end at
  symbol 256.
- `TSHIFT` (format 80). Per cycle the called base's channel is stored first.
  It is undone using the read's own `BASE` chunk (also STHUFF-coded),
  giving channel-major RAW big-endian uint16.

These are the only formats in the data: every SLXI chunk is
`STHUFF -> TSHIFT -> RAW` and every BASE chunk is `STHUFF -> RAW`. Any other
format byte is a fatal error, so nothing is guessed. Each read also carries a
`CNF1` chunk, which is ignored. These files have no `SLXN` (noise) or
processed SMP4 siblings, but build would ignore them if present.

### Validation performed while authoring

1. **io_lib reference, real data.** io_lib 1.15.0 was built from source in
   scratch space (not used by the recipe). Its `srf_dump_all -c int -t solexa`
   output equals this decoder's `code - OFFS` for all 2,932 reads of the
   first 4 MiB of `5237_2#6.srf` (3 DBHs, OFFS 778/863/2749): 0 mismatching
   reads.
2. **Bustard ground truth.** For io_lib's own test archives
   (`tests/data/both.srf`, `raw.srf`), the decoded SLXI of tile 133 equals
   the original Bustard run-folder file `s_4_0133_int.txt` row for row.
3. **Independent synthetic encoder** (`scripts/selftest_ztr.py`, run by
   build.sh). It is written from the format descriptions, not from the
   decoder: heap Huffman with a 15-bit limit, RFC 1951 canonical codes,
   random use of code-length symbols 16/17/18, 1-4 interleaved trees, 15-bit
   codes, TSHIFT, and DBH/read fragment splits at random points. Decoding
   must be exact, and corrupted streams must be detected.
4. **Second decoder in verify.** `scripts/indep_decoder.py` is a bit-serial
   SRF/ZTR implementation that shares no code with the builder. `verify.sh`
   re-decodes every prefix with it and requires byte identity with every
   sample.

## Scripts

- `download.sh` fetches the ENA filereport and checks that every pinned run
  is still a GA II PAIRED SRF run with the same file, size and MD5. It then
  fetches `ftp://ftp.sra.ebi.ac.uk/...` byte range `[0, prefix_end)` for each
  of the 9 files. FTP is used because https range requests returned empty
  replies or proxy 503s during probing. Interrupted transfers resume by
  appending the missing tail range, with stall-based aborts. Each prefix is
  validated by `scripts/check_prefix.py`: exact length; `SSRF` v1.3,
  container `Z`, Bustard 1.8.1; an unbroken chain of complete H/R blocks
  ending exactly at `prefix_end`; tiles equal to the pinned
  `tile:start:end` list; the first read of every DBH decodes to 4 x 224
  values; sha256 equal to the pin in `prefix_sha256.tsv` (pinned from the
  first driver download, 2026-12-16). It writes a
  realized-checksum ledger to `downloads/<id>/prefix_sha256.tsv`.
- `build.sh` runs the synthetic self-test, re-validates the prefixes, then
  decodes every tile in parallel (`scripts/build_samples.py`,
  `scripts/srf_tiles.py`). Each tile goes to
  `samples/<id>/slxi_intensity_i16/<run>_L2_T<tile>.bin` (little-endian
  int16), and `index/<id>/samples.jsonl` carries provenance (run, file, SRF
  byte range, DBHs, reads, OFFS per DBH, ZTR chains, argmax agreement,
  min/max, sha256).
- `verify.sh` (`scripts/verify_samples.py`) checks index/file integrity,
  sha256, value_count = reads x 896, and min/max from the stored bytes. It
  checks that the sample set equals the pinned tiles. It re-decodes every
  prefix independently and requires byte equality. It checks plausibility:
  not constant, >= 1000 distinct values, median background within
  [-200, 400], signal decay between early and late forward cycles, and every
  argmax channel used. It also checks the manifest totals.

## Realized output (build 2026-12-16)

| item | value |
|---|---|
| samples (tiles) | 28 (14 from ERR025832 tag 0, 14 from the 8 tagged files) |
| reads | 298,570 |
| values | 267,518,720 int16 |
| primary bytes | 535,037,440 |
| median sample | 7,857,920 values (15.7 MB) |
| smallest / largest | 1,576,960 values (ERR025832 tile 14) / 22,131,200 values (ERR025833 tile 1) |
| value range | -2749 .. 9668 |
| downloaded SRF prefixes | 441,228,217 bytes (sha256 pinned) |

The tag-0 tiles hold 1,760-2,509 reads; the tagged-file tiles hold
15,031-24,700 reads.

## Missing values

None are expected and none are tolerated. Every read must have exactly one
SLXI chunk with 896 values and a 224-base BASE chunk, constant OFFS within a
DBH, and intensities within int16. All reads in these files have SRF flags 0,
so no read is filtered. Any anomaly aborts the build. Nothing is padded or
skipped.

## License

INSDC data are exchanged and made available without use restrictions (INSDC
policy, https://www.insdc.org/policy/). io_lib, whose format logic is
ported, is BSD-licensed. Cite ENA study PRJEB2221 (Wellcome Sanger
Institute).
