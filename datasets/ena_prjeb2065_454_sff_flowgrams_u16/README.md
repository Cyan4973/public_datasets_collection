# ENA PRJEB2065 Roche/454 SFF Flowgrams (uint16)

This recipe collects Roche/454 pyrosequencing flowgrams from original
submitter SFF files of the MPI-EVA Neandertal draft genome study (Green et al.
2010, ENA `PRJEB2065` / `ERP000119`).

## Material

In 454 pyrosequencing, nucleotides flow over a PicoTiterPlate in the fixed
order `TACG`. Each well (read) emits light in proportion to the number of
bases incorporated per flow. The instrument's signal processing normalizes
each well's light to a flowgram. SFF `flowgram_format_code` 1 stores this as
one big-endian `uint16` per flow in hundredths of a base: about 100 means one
base, 200 a 2-mer homopolymer, and values from about 0 to 30 mean no
incorporation. Every file here has 400 flows per read (`TACG` x 100).

One sample is the complete flowgram matrix of one SFF region file, laid out
as `[read, flow]` = `number_of_reads x 400` little-endian `uint16` in file
read order. A region file is the instrument's own output unit: all wells of
one PicoTiterPlate region of one sequencing run, imaged over the same 400
flow cycles. A single read (400 values) is below the median-sample floor and
is not an independent acquisition, so the region file is the natural
boundary. Files are not split or concatenated.

Flows past the end of short ancient-DNA reads are kept. They are part of the
stored 400-flow vector and carry real low-level instrument signal.

## Selection

ENA lists 1,193 `.sff` region files in 266 runs for PRJEB2065. ENA metadata
labels them `454 GS FLX Titanium`, except two runs labelled `454 GS FLX`,
which are excluded. Every header we probed shows SFF v1, 400 flows, format 1,
flow order `TACG`, key `TCAG`, a 440-byte common header, and the index block
at the file tail. ENA metadata is not trusted: `download.sh` and `build.sh`
gate every file on its own header.

We take the smallest region file of each distinct PicoTiterPlate (the
7-character SFF name prefix; several ENA runs share a plate), then keep the
15 smallest plates (56.8 to 94.3 MB per file). That gives:

- download: 1,247,965,011 bytes
- primary output: 434,988,800 uint16 values = 869,977,600 bytes (exact,
  because read counts are pinned from the headers)
- 1,087,472 reads in total, 49,295 to 82,756 per file

Flowgrams are about 70% of SFF bytes, so the 1 GB primary cap limits the
recipe to about 15 region files. Taking the 20 smallest plates would already
produce about 1.17 GB. The pinned files cover 7 libraries (L125, L240, L263,
L282, L309, L311, L314) and both ENA samples (SAMEA845540, SAMEA845543).
`sources.tsv` lists each file with its run, library, sample, ENA
`submitted_bytes`/`submitted_md5`, read count, and index offset and length.

## Scripts

- `download.sh` fetches the ENA filereport and checks that every pinned file
  is still listed with the same run, size, MD5 and instrument label. It then
  downloads each `.sff` with resumable curl (`-C -`, stall-based abort).
  `ftp.sra.ebi.ac.uk` sometimes answers https requests with a 403 HTML page,
  so attempts alternate between https and http. A partial file that does not
  start with `.sff` is discarded. The final file must match the ENA size and
  MD5 and pass the strict header gate.
- `build.sh` (`scripts/sff_flowgram.py`) first runs a synthetic-SFF self-test:
  byte-exact decode with and without an index block, and rejection of a bad
  magic or flow count. It then decodes each file and validates:
  - read-header lengths and zero padding
  - right clip points within the read length
  - `flow_index_per_base` reach of at most 400
  - read names that start with the region-file stem
  - reads that end exactly at the index block

  It writes `samples/<id>/sff_flowgram_u16/<stem>.bin`,
  `index/<id>/samples.jsonl` (with shape, run, library, min/max and sha256)
  and `filtered/<id>/build_stats.json`.
- `verify.sh` (`scripts/verify_flowgrams.py`) re-decodes every file with a
  separate streaming reader that shares no code with the builder and requires
  byte equality with each sample. It also checks the index and manifest
  totals, min/max, and sha256. It rejects degenerate distributions (fewer
  than 200 distinct values in a sample, or one value above 25% of values) and
  matrices without homopolymer quantization (incorporation flows must mostly
  sit within 25 of a multiple of 100).

## License

INSDC policy (https://www.insdc.org/policy), Policy 2: "Specifically, no use
restrictions or licensing requirements will be included in any sequence data
records, and no restrictions or licensing fees will be placed on the
redistribution or use of the database by any party." Cite Green et al. 2010,
Science 328:710-722, and ENA PRJEB2065.

## Novelty

This is a new modality locally: no local or downstream family holds
sequencing flowgrams. The registry entry `zenodo_454_sff_flowgrams_u16` was
blocked because no licensed true SFF payload was found. This source meets its
retry condition: the files are header-verified SFF v1 under the INSDC
no-restriction policy. The nearest local families are
`zenodo_sanger_abif_i16` (capillary dye traces over scan time),
`zenodo_nanopore_slow5_i16` (raw nanopore current), and
`ena_fastq_quality_phred` (8-bit Phred scores). Each has different physics
and statistics from 400-flow quantized pyrosequencing intensities.
