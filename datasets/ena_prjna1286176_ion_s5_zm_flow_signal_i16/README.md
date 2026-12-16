# ENA PRJNA1286176 Ion Torrent S5 per-flow signals (BAM `ZM:B:s`, int16)

This recipe collects Ion Torrent semiconductor-sequencing flow signals from
the original submitter BAM files of an olive-tree microbiome amplicon study
(NCBI BioProject `PRJNA1286176`, served by ENA). The instrument is an Ion
GeneStudio S5 Plus with Ion 530 chips, and the files were base-called by
Torrent Suite BaseCaller 5.16.

## Material

An Ion Torrent chip has millions of wells, each with one clonal bead.
Nucleotides flow over the chip in a fixed order, and an ion-sensitive sensor
under each well measures the pH step from each incorporation. The BaseCaller
normalizes and phase-corrects each well's signal, then stores the measured
per-flow signal of every read in the BAM aux tag `ZM`. The tag is a typed
`int16` array (`B:s`) in units of 1/256 base:

- about 0 means no incorporation (signed noise, about 12–14% of values are negative)
- about 230–256 means one base
- about 450–512 means a 2-mer, and so on, up to about 3,000

Every probed value is even, so the LSB is 0.

The flow order is a single pinned 850-flow string
(`TACGTACGTCTGAGCATCGATCGATGTACAGC...`, sha256 `1eb3ad99...`), the same in
every read group of every file. Each read's `ZM` covers the flows up to that
read's last processed flow, so arrays are ragged: in the probed reads they
held 88–850 values, with a median of about 513–533.

One sample is the complete set of `ZM` arrays of one submitted BAM. The
reads are concatenated in file order, and each read's flows stay in flow
order. A BAM is one barcoded sample (IonCode) of one chip run, the
instrument software's own output unit. It is the same boundary as a Roche/454
SFF region file (`ena_prjeb2065_454_sff_flowgrams_u16`). One read (about 500
values) is below the median-sample floor and is not an independent
acquisition, so the file is the record. Files are not split or merged. The
auxiliary series `ion_zm_read_flow_count_u16` stores each read's `ZM` length,
so the primary stream can be split back into reads exactly.

Only `ZM` is primary. These are excluded:

- `ZP` (phasing parameters), `ZA`/`ZF`/`ZG`/`ZB` (scalars), `ZC` (an int32 tuple)
- read names, bases, qualities and the header

## Selection and homogeneity

ENA lists 59 submitted BAMs for PRJNA1286176, about 27 GB in total, from
42 MB to 903 MB each. Primary output is about 1.06× the BAM size: on a 2 MB
probe, `ZM` held 2.03 MB per 1.91 MB of compressed records. So we take
whole files, the 10 smallest (42.5–89.5 MB):

- download: 710,447,362 bytes
- reads (ENA `read_count`): 767,953
- primary output (realized): 750,820,920 bytes = 375,410,460 int16 values in
  10 samples (22.4M–47.1M values each); auxiliary per-read lengths 1,535,906 bytes
- realized per-file read counts equal ENA `read_count` (767,953 in total)
- realized value range −368..3580; every value is even; the negative fraction
  is 12.1–16.6% per file; 1,632 distinct values overall. ITS files have a longer
  upper tail (max 2720–3580 against 2108–2508 for 16S) and somewhat more mass
  between the 0-mer and 1-mer peaks

Taking 11 files would bring the primary output to about 0.9 GB, too close to
the 1 GB cap.

| amplicon | files | chip (PU) |
|---|---|---|
| bacterial 16S | 7 (C7/C10/C16/C8/C9/C14 RIZ, C1 ENDO) | `s5/530/Q36P63/12/DAJB00575` |
| fungal ITS | 3 (C8 RIZ, C3 ENDO, C4 RIZ) | `s5/530/Q36P63/12/DAJB00568` |

16S and ITS amplicons are kept together, and we state this openly. They use
the same instrument, the same chip type, the same BaseCaller build
(`5.16-6/2ccc1088`), the identical 850-flow order and the same quantity and scale.
Only the amplified locus differs, which affects which homopolymer runs occur
and the read length (ITS reads are a bit longer). The two chips also give
two independent runs instead of one. A 16S-only subset would be 7 files
(about 480 MB).

`KS` (key sequence) differs between files by design: it is the library key
`TCAG` + the per-sample IonCode barcode + `GAT`. The build therefore requires
a single KS per file that matches `^TCAG[ACGT]{8,16}GAT$`, not an identical
KS across files. C8_RIZ_16S and C8_RIZ_ITS come from the same biosample
(SAMN49797540) but were amplified and sequenced on different chips.

## Scripts

- `download.sh` fetches the ENA filereport and checks that each pinned file
  is still listed with the same run, `submitted_bytes`, `submitted_md5`,
  `read_count` and `instrument_model` (`Ion GeneStudio S5 Plus`). It then
  downloads each whole BAM with resumable curl (`-C -`, stall-based abort,
  no `--max-time`). Attempts alternate between `ftp://` and `http://`,
  because https through the proxy returned 503. A partial file that does not
  start with a gzip FEXTRA header is discarded. A final file must match the
  size and MD5, its first BGZF block must inflate to `BAM\1`, and it must end
  with the 28-byte BGZF EOF block.
- `build.sh` runs `scripts/ion_zm.py`, which starts with a synthetic
  self-test:
  - 300 reads whose `ZM` sits at random positions among tags of every type
    (`A c C s S i I f Z H B` with all B subtypes, including a `Z` string that
    contains `ZM:B:s`)
  - three BGZF block sizes, so records span blocks
  - 12 rejection cases: missing, duplicate or wrong-subtype `ZM`, unknown
    type, undeclared RG, bad KS or FO, missing EOF, corrupt deflate, B-array
    overrun and underrun

  It then streams each BAM and checks:
  - block CRC32 and ISIZE, and the EOF block
  - `n_ref = 0`
  - every `@PG` is BaseCaller `5.16-6/2ccc1088`
  - the pinned FO, one KS and one `s5/530` PU per file, PL `IONTORRENT`
  - every record is unaligned, carries exactly one `ZM:B:s` and a declared
    RG, and its aux fields end exactly at the record end
  - the read count equals ENA `read_count`

  It writes `samples/<id>/ion_zm_flow_signal_i16/<run>_<name>.bin`, the
  auxiliary lengths, `index/<id>/samples.jsonl` (with min/max, sha256, chip
  and amplicon) and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_zm.py`, which shares no code with the
  builder. It inflates with the stdlib `gzip` module and walks records with
  its own tag table, then requires byte equality with each sample and with
  the auxiliary lengths. It also checks the index and manifest totals,
  sha256 and min/max. Over the full histogram of each sample it rejects:
  - fewer than 300 distinct values, or one value above 25%
  - more than 0.1% odd values
  - a negative fraction outside 2–40%
  - a missing 0/1/2-mer peak structure:
    - `[-32,32]` and `[192,288]` must each exceed 2× the trough `[96,160]`
    - `[416,512]` must exceed the trough `[320,384]`

## License

INSDC policy (https://www.insdc.org/policy): "INSDC Members exchange data and
make exchanged data freely accessible without restrictive licensing as part
of the scientific record". Also: "no use restrictions or licensing
requirements will be included in any sequence data records, and no
restrictions or licensing fees will be placed on the redistribution or use of
the database by any party." The accepted 454 SFF recipe uses the same basis.
The runs have been public since 2025-08-02. The material is soil and plant
microbiome DNA, with no human subjects.

## Novelty

This is a new source and a new instrument physics in an existing modality
(sequencing flowgrams). The only related family, locally and downstream
(`sff_flowgram_u16`), is Roche/454 pyrosequencing: light intensity stored as
unsigned x100 codes with a fixed 400-flow TACG cycle, values ≥ 0. Ion
Torrent is semiconductor pH sensing, stored as signed int16 x256 on an
even-only lattice. It has negative 0-mer noise, a compressed 2-mer peak near
450–480, a non-cyclic 850-flow order and ragged read lengths. `novelty.py`
finds no Ion Torrent material in recipes, the registry, the ledger or the
downstream corpus.
