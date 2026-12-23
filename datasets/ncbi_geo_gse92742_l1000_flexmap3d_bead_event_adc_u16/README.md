# GEO GSE92742 LINCS L1000 Level-1 bead events: CL1 and RP1ATT (uint16)

Raw per-bead events from the LINCS L1000 assay (Broad Institute Connectivity
Map, Phase I), as recorded by Luminex FLEXMAP 3D xMAP bead-array readers. Each
L1000 well is one LXB file, an FCS 3.0 list-mode file holding about 54k-65k
bead events with 11 parameters each. For every well the recipe emits two
event-aligned samples, in acquisition order:

- `cl1_classification_adc_u16`: CL1, the classification-dye fluorescence used
  to assign each bead to one of 500 xMAP regions. Its distribution is a lattice
  of log-spaced dye clusters over 0..32767.
- `rp1att_reporter_adc_u16`: RP1ATT, the attenuated (low-gain) reporter
  fluorescence. It carries the phycoerythrin hybridisation signal, typically
  0..~8,000 with a heavy tail.

FCS declares both as 32-bit integers with `$PnR = 32768`, so they are native
15-bit ADC readings. Each value is asserted to be < 32768, then narrowed
losslessly to little-endian uint16.

## Source and rights

- Series: https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE92742
- Tarball: `GSE92742_Broad_LINCS_Level1_LXB_n1403502.tar.gz` (1,305,567,214,133
  bytes, Last-Modified 2016-12-28; 1,403,502 LXB files in one gzip member).
- License: NCBI public data. README.ftp on the same host says "ALL DATA HERE
  IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG
  SCIENTIFIC COMMUNITIES". `download.sh` checks that sentence on every run.
  The GEO disclaimer says "NCBI itself places no restrictions on the use or
  distribution of the data contained therein". This is the same basis as the
  accepted `ncbi_geo_*` recipes.
- Only the GEO copy is used. The Broad CLUE portal (clue.io) serves the same
  files under its own terms, which limit downloads from clue.io to academic
  use. The recipe never contacts clue.io.
- Cite GEO GSE92742 and Subramanian et al., Cell 171:1437-1452 (2017),
  PubMed 29195078.

## Bounded scope

The tarball is 1.3 TB, so `download.sh` fetches only bytes 0..671,088,639
(640 MiB) and never issues an unranged request. The range is fetched in
64 MiB windows. Each response must be HTTP 206 with a `Content-Range`
starting at the current `.part` size, and only then is it appended. A
`--max-filesize` guard aborts if a server ignores the range. Resume is
explicit, because curl's `-C -` does not combine with `-r`. Transfers are
bounded by stall detection (`--speed-limit 1024 --speed-time 120`), never by
`--max-time`.

The prefix decompresses to 1,700,157,114 bytes holding 719 complete LXB
members (realized 2026-12-23; prefix sha256
`2905c4ac52a43e5f64e6328706d84ec13b6103e581fc23a57fe199080bdd8782`).
That is the **archive-order prefix**: it starts at
`ASG001_MCF7_24H_X1_B7_DUO52HI53LO_F13.lxb` and covers 10 plate replicates
(ASG001 MCF7 24H and 6H, ASG001 PC3 24H and 6H in several replicates, and
CPC001 HA1E 24H X1 to X3). That is 3 cell lines, read on 5 FLEXMAP 3D
instruments. Plate diversity is limited to that prefix.
The realized plate and scanner (`$CYTSN`) lists are written to
`filtered/<id>/ingest_stats.json`. The last, partial tar member is dropped.
The gzip stream is truncated by construction, so integrity is checked through:

- a pinned sha256 of the first 4 MiB,
  `728a2cd0f5fb33790fe4d6227858f9067f90d644b0eeee014c60a4ef933e6cd3`;
- a clean zlib stream across the whole prefix;
- tar header checksums;
- full FCS structural checks.

The submitter's SHA-512 covers only the whole tarball. `download.sh` logs the
full-prefix sha256 so it can be pinned after the first run.

`GSE92742_Broad_LINCS_inst_info.txt.gz` (SHA-512 checked against
`GSE92742_SHA512SUMS.txt.gz`) provides plate, well, perturbagen and cell id
for each index row. It is used for annotation only, never for selection.

## Decode and checks

LXB layout, probe-verified on the first three members:

- FCS3.0 with `$DATATYPE=I`, `$MODE=L`, `$BYTEORD=1,2,3,4`, `$CYT=NextGen`
  and `$PAR=11`.
- Parameters RID, DDG, DBL, DD, RP1, RP1ATT, CL1, CL2, CL3, Aux1, TIME.
- Every `$PnB=32`; `$P6R=$P7R=32768`; `$P5R` (RP1) is 2^30.
- DATA at `$BEGINDATA` with length `$TOT x 44`.

Members that differ are skipped and logged; more than 2% skipped is fatal.
TEXT parsing honours doubled-delimiter escapes and matches keywords
case-insensitively. When the HEADER DATA offsets are 0, the TEXT
`$BEGINDATA`/`$ENDDATA` values are used instead.

Probe statistics (wells F13, G13, I13):

| Column | Range | Distinct values | Notes |
|---|---|---|---|
| CL1 | 0..32,601 | 6.6k-6.8k | |
| RP1ATT | 0..7,963 | 443-486 | |
| RP1 | max 181,955 | | overflows 16 bits, excluded |

**Excluded columns:**

- RID: a region label, not a magnitude.
- DDG and DBL: flags.
- DD: the doublet discriminator, near-uniform (zlib 1.08x).
- RP1: exceeds 16 bits.
- CL2 and CL3: statistically similar siblings of CL1; one representative
  classification channel is kept.
- Aux1 and TIME: auxiliary channels.

**Degenerate-well policy.** It is applied to both series together, and
`verify.sh` applies it identically. A well is excluded when:

- `$TOT` < 10,000 (near-empty well);
- any one value is ≥ 80% of a column;
- CL1 has fewer than 256 distinct values, or RP1ATT fewer than 32;
- a column is constant.

More than 25% excluded is fatal.

## Output

- `samples/<id>/cl1_classification_adc_u16/<plate>_<well>.bin`
- `samples/<id>/rp1att_reporter_adc_u16/<plate>_<well>.bin`
- `index/<id>/samples.jsonl`: one row per sample in archive order. Each row
  carries the source member, plate, well, `inst_id`, perturbagen type and
  name, cell id, `$TOT`, `$CYTSN`, sha256 and value statistics.
- `filtered/<id>/ingest_stats.json`: member counts, skipped and excluded
  members with reasons, the partial trailing member, and plates and scanners.

Realized: 719 wells per series (0 members skipped, 0 wells excluded),
38,355,984 events per series (median 55,152 per well), 76,711,968 bytes per
series, 153,423,936 bytes in total. CL1 max 32,638, RP1ATT max 30,906.

## Scripts

- `download.sh` runs these steps:
  1. decoder self-test;
  2. README.ftp license sentence;
  3. SHA512SUMS and inst_info (SHA-512);
  4. segmented ranged fetch of the 640 MiB prefix;
  5. `l1000_lxb.py check-prefix`.
- `build.sh` decodes locally with `scripts/l1000_lxb.py build`: zlib streaming
  plus a hand-written tar walker.
- `verify.sh` runs `scripts/verify_lxb.py`, which shares no code with the
  build. It uses the stdlib `tarfile` `r|gz` stream reader, a separate TEXT
  tokenizer and `array` strided slices. It requires byte identity, then
  recomputes statistics and the policy, archive order, and index and manifest
  totals.
