# GIAB HG002 UCSC ultra-long ONT PromethION per-read Phred uint8 development

## Outcome

Accepted `giab_hg002_ucsc_promethion_ont_read_phred_u8`.

- **What it is:** per-base basecaller quality scores of individual Oxford Nanopore reads of the Genome in a Bottle reference sample HG002 (NA24385 / GM24385).
- **Sequencing:** UCSC sequenced it in January 2019 on three PromethION FLO-PRO002 (R9.4.1) flowcells, from one SQK-LSK109 ultra-long library (190122DNA1).
- **Basecalling:** Guppy with the `dna_r9.4.1_450bps_flipflop` config.

### How it differs from what the corpus already holds

| Family | What it holds |
|---|---|
| This recipe | ONT flip-flop per-base qualities: Q1 to Q90, all 90 levels present, H0 about 5.9 bits, one sample per read of kilobases to hundreds of kilobases |
| `ena_fastq_quality_phred` (local) | Illumina per-cycle Phred, binned levels |
| `fastq_phred_u8` (downstream) | Illumina, at most 10 distinct values per part |
| `bam_read_mapq_u8` | Mapping quality |
| `giab_hg002_pacbio_rsii_bax_deletion_qv_u8` | PacBio RS II DeletionQV / MergeQV |
| `nfcore_demultiplex_miseq_bcl_basecall_bytes_u8` | Illumina BCL base-call bytes |
| HPRC ONT recipes | Modification probabilities and read lengths, not base qualities |

Novelty kind: new content in a known modality (seq_quality_score), from a new instrument line and basecaller.

## Source and rights

- **Source:** the NIST GIAB FTP folder (NCBI ftp-trace) `HG002_NA24385_son/UCSC_Ultralong_OxfordNanopore_Promethion/`. Three files are used: `GM24385_1.fastq.gz`, `GM24385_2.fastq.gz` and `GM24385_3.fastq.gz`, whose flowcells are listed in the table below.
- **Pinning:** each full object is pinned by Content-Length, Last-Modified and the SHA-256 of its first 16 MiB (`sources.tsv`).

| File | Content-Length (bytes) | Flowcell |
|---|---|---|
| `GM24385_1.fastq.gz` | 29,164,844,008 | PAD29338 |
| `GM24385_2.fastq.gz` | 78,742,127,490 | PAD28937 |
| `GM24385_3.fastq.gz` | 63,450,847,634 | PAD28926 |

- **Bytes fetched:** a fixed 96 MiB prefix (100,663,296 bytes) of each file, fetched by offset range requests. That is 301,989,888 bytes in total.
- **Prefix SHA-256s** (recorded at download, re-checked by build and verify):
  - `933a860e…2cfd`
  - `7b2d680e…5cea`
  - `5b2d56db…9432`
- **License:** CC0.
  - `README_ONT-UL_UCSC_HG002.md` states: "Licenses/restrictions placed on the data, or limitations of reuse: CC0, full NIST data use policy at the end of this document".
  - Its File List names the three FASTQs.
  - The appended NIST Data Use Policy cites 17 USC 105 and grants a worldwide right to derive and distribute.
  - `download.sh` re-checks both lines on every run.
- **Run metadata:** the metadata csv is pinned by SHA-256 (`b6f17642…9f91`).
- **Safety:** HG002 is a Personal Genome Project donor consented for public release. Only quality integers are emitted: no bases, read names, run IDs or timestamps.

## Shape and conversion

- **Natural record:** one basecalled ONT read, meaning one FASTQ record and its full quality string.
- **Decoding:** each prefix is inflated with `zlib.decompressobj(31)` as a truncated gzip stream, and the trailing incomplete record is dropped.
- **Structural checks:** every complete record must have:
  - an `@` header;
  - a `+` third line;
  - `len(seq) == len(qual)`;
  - a header `sampleid` naming its flowcell (upstream spells it `GM24185_n`, sic).

  Any violation aborts the build.
- **Value:** `ord(c) - 33`, written as one raw uint8 file per read.
- **Selection:** only reads of at least 1,000 bases are kept. This drops 54-71% of records, mostly short fail reads holding about 1-2.5% of bases. Pass and fail reads are both kept; there is no quality filter.
- **Distribution:** Q1 holds 11.4% of all values. The Q90 spike (3.2% overall) is the ceiling of this flip-flop quality calibration, not a sentinel.

## Accepted output

| Flowcell | Complete records | Kept reads | Values |
|---|---|---|---|
| GM24385_1 / PAD29338 | 12,555 | 5,775 | 88,642,629 |
| GM24385_2 / PAD28937 | 18,368 | 5,252 | 90,138,683 |
| GM24385_3 / PAD28926 | 15,481 | 5,501 | 94,903,748 |

- Primary samples: 16,528 (one series, `ont_read_phred_u8`)
- Primary values = bytes: 273,685,060
- Read length: minimum 1,000, median 5,927.5, p90 48,600, maximum 244,510
- Distinct values: 90 (Q1-Q90)
- Most common value: Q1 at 11.4%
- Reads dropped as constant or out of range: 0
- Duplicate samples: 0
- Aggregate SHA-256 of sample bytes in index order: `030962f92940df0872b8550c351c6ac7ce4c99b91b08c5b92a494b94cccd6dd4`
- Strict v2: OK. The nearest family is `nasa_heasarc_nicer_detector_u8` (fdist 0.2315, d_bf 5.3%, c_top3 5.4%, not a clone), and the production gap is -0.56%. No redundant-series, sibling, fill or interleave flags were raised.

## Caveats

- The basecaller version is inconsistent upstream: the metadata csv says guppy v2.3.5, while the README says 3.2.5 (3.2.4 in the BAM read groups). All three flowcells used the same flip-flop config either way.
- The prefix holds the early-written reads of each FASTQ, not a time-uniform sample of each run.
- Optional hardening for later: the three full-prefix SHA-256s could be copied into `sources.tsv`. Today the pin is size plus Last-Modified plus first-16-MiB SHA, and the full-prefix hash is recorded at download time.

## Judge checks

- **Gate:** `gate.py staging/<id>` → PASS, no warnings.
- **verify.sh:** I ran `bash staging/<id>/verify.sh` myself. Every sample was re-derived with an independent one-shot inflate and line split and matched byte for byte. Index rows, floors, distinct ≥ 40, top share < 80% and manifest totals all matched.
- **Local-only scripts:** a grep of `build.sh`, `verify.sh` and `scripts/*.py` found no network calls or credentials.
- **Bytes:** I read 12 random samples with stdlib Python.
  - Pass reads have mean Q about 26-40 and H0 about 6.0-6.2 bits.
  - Fail reads have mean Q about 4, H0 about 3 bits and max 34-42.
  - Lag-1 autocorrelation is 0.16-0.46.
  - Every read has min 1; 12,549 of 16,528 reach max 90.
  - In the raw FASTQ the quality characters run from `"` to `{` (no `!`), with one runid per prefix.
  - `read_length == value_count` for every row.
- **Rights:** I read the fetched README lines 24 and 137-180 myself: CC0 plus the NIST policy, covering the listed FASTQs.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` found only `bam_read_mapq_u8` and `ena_fastq_quality_phred` in the same measurement type, with no instrument-line or archive match.
  - The term search found no other UCSC_Ultralong or Guppy recipe.
  - I inspected all 24 downstream `fastq_phred_u8` parts (training_data and transformer/source_data/u8): at most 10 distinct binned Illumina levels.
  - `novelty.py --url` crashed on an unrelated malformed URL elsewhere in the corpus ("Invalid IPv6 URL"); I used the term and breadth-key checks instead.
