# GEO GSE353703 EPIC v2 IDAT per-bead-type bead counts (uint8)

Native 8-bit per-bead-type bead counts from Illumina Infinium
MethylationEPIC v2.0 (GEO platform GPL33022) IDAT files. The source is GEO
series GSE353703, "The DNA methylation landscape of appendiceal neoplasms:
concordance and discordance with histologic classification" (FFPE tissue).

An Infinium BeadChip is a randomly assembled bead array. Each bead type
(probe address) is present in a variable number of physical copies, and the
decoding step finds out which bead sits where. IDAT field 107 (`NBeads`)
stores, for each of the N bead types, how many beads of that type were
decoded and measured on that array position. It is one uint8 per bead type.
The values are small counts: in the probed array GSM10181070, the mode is 12,
the median 12, 99% are at most 23, 8 bead types are 0 (absent or failed), and
a few control bead types reach about 240. That array's histogram is
bell-shaped over 1 to 30, with a sparse tail up to 244. The order is the
IDAT's native ascending IlluminaID order, which is the same in every file.

## Scope

- Platform split. GSE353703 mixes two platforms. 86 GSMs are on GPL33022
  (EPIC v2, N = 1,105,209 bead types) and 18 GSMs are on GPL21145 (EPIC v1,
  N = 1,051,943, a different bead manifest). The candidate card assumed all
  104 were EPIC v1. That is wrong: the per-platform series matrices
  `GSE353703-GPL33022_series_matrix.txt.gz` and `-GPL21145-` show the split.
  The recipe takes the complete GPL33022 subset, so every sample shares one
  bead manifest and one IlluminaID vector (sha256 `d21adc6e…`). The 18 EPIC v1
  arrays are excluded. They are not padding material for a second series:
  they would be a statistical sibling of the same quantity.
- Selection: the `Grn` IDAT of each of the 86 GPL33022 GSMs (GSM10181070 to
  GSM10181173), on 12 BeadChips (`BeadChip 8x5`). Names and sizes are pinned
  in `scripts/pinned_files.tsv`, which `scripts/make_pins.py` generates from
  `filelist.txt` and the GPL33022 series matrix.
- Red channel. The Red IDAT of an array carries the byte-identical NBeads
  vector, because bead decoding is per array, not per color. The author probe
  verified this on GSM10181070 (both vectors have sha256 `3f55fbbe…`, while the
  Mean arrays differ). `download.sh` also fetches that one Red IDAT (7.5 MB),
  and `download.sh`, `build.sh` and `verify.sh` re-check the identity. Red
  IDATs are otherwise not fetched, and none is emitted.
- Download: 648,750,833 bytes of Grn IDAT.gz, plus the 7,513,057-byte Red
  check file and about 26 KB of metadata. The 1.7 GB `GSE353703_RAW.tar` and
  the 169 MB GPL21145 manifest CSV are not fetched.
- Output: one primary series, `epic_v2_grn_bead_type_nbeads_u8`, with 86
  samples of 1,105,209 uint8 values: 95,047,974 bytes in total.

One sample is one BeadChip array position, which is the natural record.
Samples are neither concatenated nor split.

## Rights and safety

- The NCBI FTP README on the same host says: "NOTE: ALL DATA HERE IS PUBLIC,
  NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC
  COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC." (re-read on
  2026-12-21). `download.sh` re-fetches `README.ftp` on every run and fails
  if that sentence is gone.
- GEO data terms: NCBI places no restrictions on the use or distribution of
  GEO data. Submitters may claim patent, copyright or other IP rights in what
  they submit. Source: the GEO disclaimer,
  https://www.ncbi.nlm.nih.gov/geo/info/disclaimer.html. It was not re-read
  from this environment, so treat this summary as unverified here. No such
  claim is attached to GSE353703. The emitted values are machine-generated
  bead-decoding counts.
- This is the same licensing basis as the accepted
  `ncbi_geo_mm285_methylation_idat_mean_u16` and
  `ncbi_refseq_viral_genomes_u8` (`LicenseRef-NCBI-Public-Data`).
- Human material. The arrays were run on de-identified human FFPE tissue
  (*Homo sapiens*, checked per GSM), which the submitters released as public
  GEO data. NBeads counts how many copies of each probe bead landed on, and
  were decoded on, that piece of glass. It is a property of the array's
  random assembly and carries no genotype, methylation or personal
  information. Methylation intensities (Mean, SD) are not emitted. The index
  copies GEO's public `diagnosis` and `tumor grade` annotations only as
  metadata.

## IDAT v3 decoding (pure standard library)

The file starts with `IDAT`, then an int64 version (3), an int32 field count
(19), and a table of (uint16 code, int64 offset) entries.

| code | content | bytes (EPIC v2) |
| --- | --- | --- |
| 1000 | int32 N = 1,105,209 | 4 |
| 102 | N int32 IlluminaIDs (ascending) | 4N |
| 103 | N uint16 SD | 2N |
| 104 | N uint16 Mean | 2N |
| 107 | N uint8 NBeads (**the payload**) | N |
| 200 | int32 count + N int32 IDs (MidBlock) | 4 + 4N |
| 402 / 403 / 404 | barcode / chip type / position strings | .NET 7-bit length prefix |

The parser checks that NBeads is exactly 1 byte per entry:
`off(200) - off(107) = N`, where field 200 immediately follows field 107. It
also checks that the MidBlock count is N and that the MidBlock IDs equal
field 102.

## Validation

`download.sh` runs these checks. If any check fails, it logs the failure and
exits with an error.

- The parser self-test on synthetic IDATs: geometry and identity errors must
  be detected.
- The README.ftp public-data sentence.
- `filelist.txt`, which is tab-separated (the Time column contains a space):
  exactly 208 IDATs, and every pinned (name, size) pair present.
- The GPL33022 series matrix: GSE353703, the GPL33022 GSM set equal to the
  86 pins, *Homo sapiens*, and the exact Grn names.
- Per file:
  - pinned size, and the pinned sha256 where present;
  - gzip CRC, magic, version 3, N = 1,105,209;
  - the field geometry above;
  - barcode and position equal to the file name, chip type `BeadChip 8x5`;
  - the IlluminaID vector hash equal to the pinned EPIC v2 order.
- Red NBeads equal to Grn NBeads, and Red Mean different from Grn Mean, on
  GSM10181070.

Corrupt or hash-mismatched files are deleted, so a re-run refetches them.
Transfers use `curl -fL -C -` with stall-based limits, never `--max-time`.

`build.sh` repeats the structural checks. Its degenerate-array policy is
fatal, and arrays are never padded or skipped. The thresholds were fixed
before the bulk data was seen. An array is rejected if any of these holds:

- fewer than 25 distinct values;
- NBeads = 0 for more than 2% of bead types;
- a median outside 5 to 40;
- p99 below 15;
- one value holding more than 50% of bead types;
- an NBeads vector byte-identical to another array's.

Zero counts are kept: they are genuine counts.

`verify.sh` runs `scripts/verify_nbeads.py`, which shares no code with the
build. It:

- re-decodes every IDAT with its own field walk;
- requires each sample to be byte-identical to field 107;
- recomputes the statistics by sorting and re-applies the same thresholds;
- re-checks the Red/Grn identity;
- checks the index, an exact sample-directory inventory, and the manifest
  totals.

## Known risks

- Strict v2. NBeads in address order is close to an iid draw of small counts
  around 12, with some bead-type-specific bias that repeats across arrays. It
  could land near another iid small-integer u8 family. If the gate reports a
  clone, the recipe should be judged as it is, not padded with SD or Mean
  fields.
- Per-array distributions are expected to be similar. That is the nature of
  the quantity. Array-to-array differences come from bead-pool density and
  decoding success.
- Hash pins. GEO publishes no checksums. GSM10181070 Grn and Red were pinned
  in the author probe. The other 85 Grn sha256 values were filled in the build
  phase (2026-12-21) from the first autocollect download by running
  `make_pins.py <filelist> <matrix> scripts/pinned_files.tsv <idat_dir>`.
  This is trust-on-first-download: the pins prove later re-downloads match that
  copy, not that it matches the submitter's upload. Both author-probe hashes
  were reproduced exactly.
- uint8 ceiling. The value 255 occurs 72 times in the realized output, at most
  4 times per array, out of 95 M values. This most likely means the instrument
  clips NBeads at 255 for a few control bead types that have very many beads.
  The value is copied as stored, and NBeads ≥ 100 covers only 648 values in all.

## Realized output (build 2026-12-21)

- 86 samples, 1,105,209 uint8 values each, 95,047,974 bytes. Range 0..255,
  217 distinct values pooled.
- Per-array median 12 to 13, zeros 7 to 203 per array (≤ 0.02%), distinct
  values 82 to 98 per array.
- Pooled histogram (fraction of values): 5: 1.6%, 8: 5.8%, 10: 8.8%, 12: 9.95%
  (mode), 14: 8.7%, 16: 6.2%, 18: 3.6%, 20: 1.8%, 25: 0.2%. 99.9% are ≤ 30.
- Red/Grn identity on GSM10181070 held again (NBeads sha256 `3f55fbbe…`).
- Tamper test: flipping one bit in one emitted sample (on a copy under /tmp)
  made `verify.sh` fail with "sample bytes differ from IDAT field 107".

## Files

- `download.sh`, `build.sh`, `verify.sh`: script contract, with logs under
  `$DATA_DIR/logs/ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8/`.
- `scripts/epic_idat.py`: IDAT decoder, validators, build, and `selftest`.
- `scripts/verify_nbeads.py`: independent verifier.
- `scripts/make_pins.py`, `scripts/pinned_files.tsv`: the pinned selection.
