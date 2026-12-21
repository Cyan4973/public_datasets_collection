# GEO GSE353703 EPIC v2 IDAT bead-count (NBeads) uint8: development report

## Outcome

Accepted `ncbi_geo_gse353703_epic_methylation_idat_nbeads_u8`. The recipe has one primary series, `epic_v2_grn_bead_type_nbeads_u8`. It holds the native uint8 NBeads vector (Illumina IDAT field 107: the number of beads of each bead type that were decoded on one BeadChip array position) from the Green IDAT of every Infinium MethylationEPIC v2.0 array in GEO series GSE353703.

The nearest family is the accepted `ncbi_geo_mm285_methylation_idat_mean_u16`, which differs on several counts:

| | MM285 recipe | This recipe |
| --- | --- | --- |
| Field | 104, Mean scanner intensity | 107, bead replication count |
| Width | uint16 | uint8 |
| GEO series | GSE290585 | GSE353703 |
| Platform | MM285, mouse | EPIC v2, human |

Strict v2 rates the series OK. Its nearest family is `hprc_revio_fiberseq_hifi_pulse_width_u8` at fdist 0.339. The best brute-force ratio is 1.955, with `zl.tokenize_numeric` as the top operation, and the transformer gap is −0.0%.

## Source and rights

- **Source.** NCBI GEO series GSE353703, "The DNA methylation landscape of appendiceal neoplasms: concordance and discordance with histologic classification" (Charité Berlin). Public since 2026-12-02.
- **Platforms.** The series mixes GPL33022 (EPIC v2, 86 GSMs) and GPL21145 (EPIC v1, 18 GSMs). Only GPL33022 is used.
- **Files.** One per-sample Grn `.idat.gz` per GSM from the GEO samples FTP: 86 files, 648,750,833 bytes. One Red IDAT (7,513,057 bytes) is fetched only to check that both channels carry the same NBeads. Each file's name, size and sha256 are pinned in `scripts/pinned_files.tsv`. GSM10181070 was pinned by the author probe; the other 85 hashes were pinned on first download.
- **License: NCBI public data (`LicenseRef-NCBI-Public-Data`).**
  - README.ftp on the serving host says: "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES." `download.sh` re-checks this sentence on every run.
  - The series matrix carries no restriction or IP statement.
  - The GEO disclaimer (no NCBI restrictions; submitters may claim IP) is disclosed. It could not be re-fetched from this environment (reCAPTCHA wall), which is the same situation as the MM285 acceptance.
- **Safety.** The source tissue is de-identified human FFPE. NBeads describes the physical bead assembly and decoding of the array, not the donor. Mean, SD and SNP-probe intensities are not emitted.

## Shape and conversion

- **Natural record.** One BeadChip array position, i.e. one Grn IDAT. A sample is that array's complete NBeads vector, 1,105,209 bytes, in the file's native ascending IlluminaID order. The order is identical in all files; the IlluminaID vector sha256 `d21adc6e…` is enforced on every file.
- **Decode.** gunzip, parse the IDAT v3 field table, take the N bytes at field 107's offset, and write them unchanged. Structural checks:
  - off(200) − off(107) = N, so NBeads is exactly 1 byte per bead type;
  - MidBlock IDs equal field 102;
  - barcode and position equal the file name;
  - chip type is `BeadChip 8x5`.
- **Channel.** On GSM10181070, the Red IDAT's NBeads is byte-identical to the Grn file's, while their Mean arrays differ. Bead decoding is per array, not per color, so Grn is the single representative.
- **Missing values.** Zeros are genuine absent or failed bead types (their Mean and SD are also 0) and are kept. A degenerate-array policy is fatal in both build and verify:
  - fewer than 25 distinct values;
  - more than 2% zeros;
  - median outside 5..40;
  - p99 below 15;
  - one value holding more than 50%;
  - a duplicate vector.

## Accepted output

- Samples: 86, one per array, on 12 BeadChips.
- Values per sample: 1,105,209.
- Primary values and bytes: 95,047,974.
- Pooled distribution:
  - range 0..255, 217 distinct values;
  - mode 12 (9.95%);
  - 99.9% of values ≤ 30;
  - 1,852 zeros, 648 values ≥ 100, 72 values of 255 (probable uint8 clipping on a few control bead types, copied as stored).
- Per array: median 12–13, 7–203 zeros, 82–98 distinct values.
- Download: 656,263,890 bytes of IDAT.gz plus about 26 KB of metadata. The 1.7 GB RAW.tar is not used.

## Judge checks

- **Gate and verify.** `gate.py` passed with no warnings. I re-ran `verify.sh` myself: `verify_ok=1 samples=86 total_bytes=95047974 range=0..255 sample_medians=12..13 red_check=identical`.
- **Local build.** `build.sh` invokes only the local decoder on `.data/downloads`. No network calls and no credentials appear in any script.
- **Own decode.** My own stdlib `struct` parser on 4 IDATs (samples 0, 17, 43, 85) found field spans of exactly 4N/2N/2N/1N/4N+4 bytes. Field 107 was byte-identical to each emitted `.bin`.
  - The histograms are Poisson-like bells.
  - Zero-count bead types have Mean = SD = 0.
  - Values ≥ 200 recur at the same four IlluminaIDs in every array, so they are control bead types.
- **Distinctness.** All 86 sample hashes differ. Pairwise correlation (clipped at 40) is 0.16–0.21, and the share of equal positions is 0.076, about the chance rate for counts like these. xz on two arrays joined vs separately saves −0.68%, so the samples are not near-duplicates. Order-0 entropy is about 4.06 bits per value.
- **Red/Grn identity.** I re-checked it independently: NBeads is equal, Mean differs.
- **Rights.** I read README.ftp and the series matrix locally. The GEO disclaimer page was blocked by reCAPTCHA (curl and WebFetch).
- **Novelty.** `novelty.py --terms` matched only the MM285 Mean u16 recipe and its downstream OOD mirrors, plus downstream ENCODE methylation percentages (a different quantity). `--type microarray_bead_count` and `--instrument` return 0 hits. `--url` crashes in this environment, so I grepped the registry, ledger and manifests by hand: no GSE353703 or NBeads entry.
- **Breadth keys.** The card's `illumina_iscan_infinium_methylationepic_v1` was wrong: every emitted array is EPIC v2. The manifest and this report use `illumina_iscan_infinium_methylationepic_v2`.
- **Minor issue.** `check_illumina_ids` (the strictly-increasing check) runs only in the self-test. This is moot, because the full ID vector is hash-pinned in every file.
