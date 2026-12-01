# MetaboLights MTBLS13943: Agilent 5977B GC-EI-MS full-scan ion abundance codes (uint16)

Native 16-bit ion-abundance words from the full-scan mass spectra of 105
GC-MS injections of honey-bee hindgut extracts. Source: MetaboLights study
MTBLS13943, "A defined community of core gut microbiota members promotes
cognitive performance in honey bees". Licensed CC0 1.0.

## Source and license

- Study: https://www.ebi.ac.uk/metabolights/MTBLS13943
- Files: `https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS13943/FILES/RAW_FILES/<run>.D.zip`
  (110 Agilent `.D` folders zipped, 26-29 MB each, Last-Modified 2026-02-27).
- License: `i_Investigation.txt` contains `Comment[License]<TAB>CC0 1.0 Universal`.
  `download.sh` re-fetches the file and fails unless that exact line is present.

## Instrument and method, as the raw files report them

- `data.ms` header: file type `GC / MS Data File`, version `2`, MS model
  `5977B`, method `ScanSIM_Trp_MSTFA_2`, data name = run name. Run A-03 was
  acquired `06 Dec 23  05:14 pm`.
- `acqmeth.txt` (probed in A-03): `INSTRUMENT CONTROL PARAMETERS: 5977B`,
  acquisition mode SIM/Scan, PAL3 sampler, scan from m/z 50 to 550,
  threshold 10, A/D samples 4, solvent delay 2.4 min.
- The GC model is not stated in data.ms or acqmeth.txt. The study protocol
  says "Agilent 8890-5977B GC-MSD" and the investigation instrument field
  says "Agilent 5977B GC". The scout card's "7890" is not backed by any
  raw-file field read here. The family is described as "Agilent GC + 5977B
  MSD (EI)".
- Every included run has the method folder
  `AcqData\ScanSIM_Trp_MSTFA_2_split_280_inlet_VF-5MS.M` (checked by
  discover.sh in the central directory). Its data.ms header must say method
  `ScanSIM_Trp_MSTFA_2` and model `5977B`; any other value is fatal.
  Run I-23 has the folder as a directory entry but no `acq.ms` file. Its data.ms
  header passes the same check.

## Selection

- 105 of the 110 runs: groups A-I. The three blank injections `BL-01..03`
  are excluded because they are not biological samples.
- Two runs, `D-20` and `H-14`, are excluded because they are damaged at the
  source. Their data.ms is zero-filled from a 4 MiB-aligned offset to EOF:
  0x480000 in D-20, which cuts scan 2799 mid-scan, and 0x400000 in H-14. In
  both, the closing per-scan index is all zeros. The ZIP CRC32 matches, so
  the file was archived that way; it is not a transfer error. Their
  compressed/uncompressed ratios (0.531 and 0.471) are the only outliers; all
  other runs fall between 0.795 and 0.836. The parser rejects such files up
  front: the first index entry must point at the data start.
- Per run, only `<run>.D\data.ms` is fetched. That is the full-scan channel of
  the SIM/Scan method. Not fetched: `dataSim.ms` (the SIM channel, a
  different acquisition regime), the MassHunter `AcqData/*.bin` files, and
  the derived mzML files in `FILES/DERIVED_FILES/`.
- Fetch: one HTTP range GET per run covers the ZIP local header plus the
  DEFLATE data of data.ms, ending where the next member begins. That is about
  5.9 MB of each ~27 MB archive, 622,277,442 bytes in total. Offsets, sizes,
  CRC32 and archive size are pinned in `members.tsv`. `discover.sh`
  regenerates that file from 8 KiB suffix-range reads of each archive's
  central directory.

## data.ms decoding (`scripts/mtbls_gcms.py`)

All integers are big-endian.

- `data_start = 2*u16@0x10A - 2` (0x1688 here). The scan count N is `u32@0x116`.
- Each scan holds:
  - `u16 wc` (words, = 14 + 2*npairs)
  - `u32 retention_ms`
  - `u16 wc-8, u16 1, u16 0`
  - `u16 npairs`
  - `u16 base-peak mass, u16 base-peak abundance`
  - npairs x (`u16 mass code`, `u16 abundance code`)
  - `u16 5, u16 4, u16 TIC_hi, u32 TIC_lo`
- The next scan starts at p + 2*wc. After N scans comes an index of
  N x (`u32 start word`, `u32 rt`, `u32 TIC`) that ends exactly at EOF.
- Mass code = m/z x 20, stored descending within a scan.
- Abundance code: `abundance = (v & 0x3FFF) * 8**(v >> 14)` (14-bit mantissa,
  2-bit base-8 exponent).
  - The stored TIC confirms this. In every non-empty A-03 scan, the decoded
    abundances sum to within 3e-4 of the TIC. With base 2, 4 or 16 instead,
    the median sum/TIC ratio is 0.94, 0.96 or 1.08, and the worst scans
    reach 0.14, 0.27 or 5.7.
  - The parser enforces |sum - TIC| <= 0.5% of TIC + npairs for every scan of
    every run. The npairs term (one count per peak) absorbs instrument rounding
    on tiny scans: A-23 scan 334 has one peak that decodes to 15 against a
    stored TIC of 14. Every other A-23 scan agrees within 0.042%, and every
    discrepancy is a small integer.
- Validation is strict and every failure is fatal:
  - word-count identity, the constant header and trailer words
  - retention time strictly increasing
  - m/z codes strictly descending, within m/z 50-600
  - TIC agreement
  - scan chain ends exactly at the index, the index ends exactly at EOF, and
    every index entry matches its scan
  - local header vs central directory, DEFLATE ending exactly at the
    compressed size, CRC32, size
- Self-test: `mtbls_gcms.py selftest` builds a synthetic data.ms (including
  empty scans) inside a real ZIP and round-trips it. It also checks that
  these corruptions are rejected: wrong scan count, truncated file, extra
  bytes, a flipped abundance exponent, a different method, a corrupted
  DEFLATE stream. `download.sh` runs it first.
- The decoder was probed on A-03: 4,019 scans, 18 of them empty, 1,713,024
  pairs, 21,043 distinct abundance codes (min 10, max 55,855). Exponent
  histogram {0: 1,699,899, 1: 12,052, 2: 1,028, 3: 45}. m/z 50.0-549.9.

## Output

| series | role | content |
|---|---|---|
| `abundance_codes_u16` | primary | all abundance words of the run in stored order (scans in time order, peaks in descending m/z), LE uint16 |
| `mass_codes_u16` | auxiliary | aligned m/z x 20 words, LE uint16 |
| `scan_pair_counts_u16` | auxiliary | npairs per scan (scan boundaries; 0 for empty scans) |
| `scan_retention_ms_u32` | auxiliary | scan retention time, ms |

- One sample per run: `samples/<id>/<series>/<run>.bin`. Each primary
  sample holds about 1.7 M values (about 3.4 MB).
- Mass codes are auxiliary. Within a scan they are a strictly descending
  walk on a 0.05-Th lattice clustered at nominal masses. They are kept
  only for alignment and are never interleaved with the abundances.
- `filtered/<id>/run_stats.json` records per-run header strings,
  acquisition date, scans, empty scans, pairs, exponent histogram, maximum
  decoded abundance, and m/z and retention-time ranges.

## Scripts

- `download.sh`: runs the self-test and the license gate, then makes one
  range GET per member. Each member must return HTTP 206 with the exact
  Content-Range and pass a full decode. Validated members are kept across
  re-runs.
- `build.sh`: checks the members against `members.sha256`, decodes them and
  writes the samples, `samples.jsonl` and `run_stats.json`.
- `verify.sh`: an independent decoder (`scripts/verify_samples.py`, which does not import
  the build parser). It locates scans through the trailing index instead of
  the length chain, then compares the SHA-256 of every file, every index field
  and the manifest totals. It rejects primary samples with fewer than 1,000
  values, fewer than 256 distinct codes, any single code above 20% share, or
  only one exponent class.

## Novelty and caveats

- The nearest local family is `metabolights_mtbls12824_maxis_centroid_mz_f64`.
  It is a different study, instrument class (Bruker LC-QTOF), quantity
  (float64 centroid m/z) and width. No GC-MS or ion-abundance family exists
  locally.
- The primary is a packed mantissa/exponent code, not a linear count. It
  is emitted bit-exact as the instrument stores it. About 99% of codes have
  exponent 0, i.e. they are linear abundances below 16,384.
- Scans within a run are consecutive EI spectra of a slowly changing
  chromatographic effluent, so neighbouring scans are correlated. That is
  intrinsic to the material.
