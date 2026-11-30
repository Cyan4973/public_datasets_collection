# ENA PRJEB2065 Roche/454 SFF flowgram uint16 development

## Outcome

Accepted `ena_prjeb2065_454_sff_flowgrams_u16`: native uint16 Roche/454
pyrosequencing flowgrams from original submitted SFF v1 region files of the
MPI-EVA Neandertal draft genome study (Green et al. 2010, ENA `PRJEB2065` /
`ERP000119`).

This is the first sequencing-flowgram family, locally or downstream, at any
width. It meets the retry condition of the blocked
`zenodo_454_sff_flowgrams_u16` attempt: the payload is a permissively usable
source of true Roche/454 SFF version-1 files. The nearest existing material is
different. `zenodo_nanopore_slow5_i16` holds continuous ionic current,
`zenodo_sanger_abif_i16` holds dye traces over scan time, and
`ena_fastq_quality_phred` / `bam_read_mapq_u8` hold Phred-scaled scores. Measured
breadth (zlsim) is OK, with the nearest family at 0.0978
(`empiar_10318_microed_diffraction_frames_u16`).

## Source and rights

- Source: ENA submitted files, `ftp.sra.ebi.ac.uk/vol1/run/ERR011/<run>/<plate+region>.sff`.
  They have been public since 2010-05-10.
- Pinning: 15 files with ENA `submitted_bytes` and `submitted_md5`, header read
  count, and index offset and length (`sources.tsv`). On every run,
  `download.sh` cross-checks the pins against the live ENA filereport.
- Downloaded SFF bytes: 1,247,965,011.
- License: INSDC policy, applied to ENA data by the ENA policy page. It grants
  "free and unrestricted access to all of the data records" and states that
  "no use restrictions or licensing requirements will be included in any
  sequence data records, and no restrictions or licensing fees will be placed
  on the redistribution or use of the database by any party." The accepted
  `ena_fastq_quality_phred` relies on the same basis.
- Safety: the material is ancient DNA from about 38,000-year-old Vindija
  Neandertal bones, open access rather than controlled access. Only numeric
  flow intensities are emitted. Read names, bases, quality scores, flow
  indices and clip points are not stored.
- Caveat: ENA does not commit to keeping original submitted files forever.
  The MD5 pins make any loss detectable.

## Shape and conversion

SFF `flowgram_format_code` 1 stores, for every read (one PicoTiterPlate
well), `number_of_flows` big-endian uint16 values in hundredths of a base:
about 100 means one incorporated base, 200 a 2-mer homopolymer, and about 0–30
no incorporation. Every pinned file has 400 flows (`TACG` × 100).

One sample is the complete flowgram matrix of one SFF region file:
`number_of_reads × 400` little-endian uint16 values, row-major, in file read
order. A region file is one instrument acquisition: all wells of one plate
region, imaged over the same 400 flow cycles. A single read is 400 values,
below the median floor. Using the whole acquisition matrix follows the
accepted FCS event × channel precedent (`zenodo_metaclean_fcs_u32`).

The only transformation is the byte swap from big-endian to little-endian.
Nothing is filtered, clipped or imputed. Flows after each read's last called
base are kept, because they are part of the stored 400-flow vector. They make
up about 55–62% of the values, all below 50, and carry a per-nucleotide
background.

Selection: ENA lists 1,190 SFF region files labelled `454 GS FLX Titanium`, on
153 distinct plates. The recipe takes the smallest region file of each plate,
then the 15 smallest such plates, because the 1 GB primary cap allows about
15 files. The 3 files from runs labelled `454 GS FLX` are excluded. Every file
is gated on its own header, not on ENA metadata.

## Accepted output

- Samples: 15, one per distinct PicoTiterPlate.
- Coverage: 7 libraries (L125, L240, L263, L282, L309, L311, L314) and both ENA
  samples (SAMEA845540, SAMEA845543).
- Reads: 1,087,472.
- Primary values: 434,988,800 uint16.
- Primary bytes: 869,977,600.
- Smallest sample: 19,718,000 values (FBO7W9N05, 49,295 reads).
- Median sample: 30,928,800 values (77,322 reads).
- Largest sample: 33,102,400 values (FHGJCDH08, 82,756 reads).
- Value range: 0 to 3,100. The maximum, 3,100, occurs at most twice per file
  and only in 7 files.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- The judge ran `verify.sh` again and it passed. The verifier re-decodes every
  file independently, requires byte equality with each sample, and checks
  sha256, min/max, shape and manifest totals.
- A separate struct-based SFF parser written by the judge (3 files) confirmed:
  - the header fields
  - that the reads end exactly at `index_offset`
  - that flowgrams equal the sample rows at sampled reads
  - 0 duplicate rows in 4 files
- Physics sanity checks:
  - the mean of the first 8 flows, about [105, 7, 9, 86, 8, 110, 150, 60],
    shows the key-flow pattern
  - 80–95% of called-read flows of at least 50 sit within 25 of a multiple of
    100
  - the histogram peaks at 100–102
  - a per-nucleotide noise floor is present
- The reads carry library key `TGAC` while the SFF header key field says
  `TCAG`. The recipe documents the header value. This does not affect the
  flowgram values.
- Per-file statistics are homogeneous across all 15 files:
  - order-0 entropy 4.8–5.6 bits
  - 79–84% of values below 50
  - most common value at 9–14% (no fill warning)
  - zeros at 0.02–0.7%
- Selection was checked against the ENA filereport: it is the smallest file of
  each of the 15 smallest plates among the 1,190 Titanium-labelled files.
- Novelty:
  - `novelty.py --url/--terms` matches only the candidate itself and the
    blocked `zenodo_454_sff_flowgrams_u16`
  - `--vocabulary` has no flowgram type
  - `--type/--instrument/--archive` returns 0 matches each
- Rights: the judge opened the ENA policy page and the INSDC policy page
  directly.
- No credentials in any script. `build.sh` makes no network calls.
