# USGS 2000-005-FA SIS-1000 chirp sub-bottom envelope int16 development

## Outcome

Accepted `usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16`.

The material comes from USGS Open-File Report 2002-45 (cruise ORGN00005, Madison-Swanson and Steamboat Lumps MPAs, NE Gulf of Mexico, 15 Feb – 2 Mar 2000):
- Datasonics/Benthos SIS-1000 chirp sub-bottom profiler traces (2–7 kHz swept FM with matched filter).
- Logged by Triton ISIS and converted by USGS QMIPSTOSEGY to SEG-Y format 3 (int16, 263 µs).
- One complete survey-line SEG-Y file per sample. The samples are envelope-detected amplitudes, emitted in their native int16 form.

This is the first sub-bottom reflection family at 16 bits. The only comparable family is `zenodo_leconte_chirp_segy_f32` (32-bit, Zenodo, a different instrument), so the novelty is new content in a known modality. Strict v2 rated it **STRONG**: the nearest family is `bia_sbiad2418_falcon_flim_lifetime_u16` at fdist 0.415, best ratio 2.47 (`zl.sparse_num`), Transformer gap −1.32%.

## Source and rights

- **Data:** <https://cmgds.marine.usgs.gov/data/2000_005_FA/>, an open Apache directory of 152 `.segy` files (6,107,578,450 bytes).
  - 20 files are pinned in `sources.tsv` by name, size, ns, trace count, ETag, Last-Modified and SHA-256.
  - Download total: 730,471,258 bytes, plus 11,192 bytes of metadata.
- **Documentation:** OFR 2002-45, <https://doi.org/10.3133/ofr0245>. The FGDC `metadata.txt` is pinned with SHA-256 `9194465600d5dec0cef0fa973d84f24e93e4cded5ac0a11456e3dc33725d5daf`.
- **License:** U.S. Government public domain (a USGS work).
  - The OFR metadata says "Publisher: U.S. Geological Survey … Use_Constraints: none". Its only access constraint is that USGS be referenced as originator.
  - The 2016 data release for the same field activity (doi:10.5066/F7JD4TVC) says "Public domain data from the U.S. Government are freely redistributable with proper metadata and source attribution."
- **Safety:** no personal data. Trace headers (navigation, times, fish depth) are not emitted.

## Shape and conversion

**Selection.** `scripts/select_lines.py` sorts the 152 files by (line, part) and splits them into 20 contiguous strata. In each stratum it keeps the file of at least 10 MB whose size is closest to 20 MB. The result covers lines 4–128, survey days 048–061, ns 1297–1565 and 3,686–17,195 traces per file.

**Validation.** Each file must pass all of these checks:
- EBCDIC text: 'Triton', 'MODEL ISIS', 'ACOUSTIC SOURCE: SIS-1000', 'RECORDING FORMAT 3', 'SAMPLE CODE: Short Integers'.
- Binary header: sample interval 263, format 3, no extended headers.
- Every trace header: ns and dt match the binary header.
- Exact consumption: `(size − 3600) % (240 + 2·ns) == 0`.
- Pinned trace count and SHA-256.

**Conversion.** The ns big-endian int16 words of each trace are written little-endian, traces in file order, giving a sample of shape `[traces, ns]`. There is no scaling, clipping or u16 reinterpretation.

**Native artifacts kept verbatim:**
- Structured zero padding, 29.2% of values. QMIPSTOSEGY pads for towfish depth, and each trace has a 1,024-sample active window.
- Negative words, 0.080% of values. Most are isolated marks recurring every 125 samples; a few are envelope peaks above 32,767 that wrapped.

## Accepted output

| | |
|---|---|
| Series | `sis1000_chirp_envelope_i16` (primary, `native_numeric`, int16 LE) |
| Samples | 20 |
| Primary values | 337,223,309 |
| Primary bytes | 674,446,618 |
| Smallest sample | 5,496,535 values (l110f1, 4,015 × 1,369) |
| Median sample | 19,499,503 values (gate) |
| Largest sample | 25,225,096 values (l31f1, 16,444 × 1,534) |
| Global min / max | −32,764 / 32,767 |
| Distinct values per sample | 15,793 – 33,056 |
| Zero fraction | 21.0 – 34.6% per sample, 29.21% overall |
| Negative fraction | 0 – 0.24% per sample, 0.0796% overall |

Build and the independent byte-for-byte verification both succeeded against the pinned local files.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** re-run by the judge, exit 0 in 18.7 s. It does a per-trace byte comparison, matches the source and sample SHA-256 against the index, recomputes the statistics, and checks the manifest totals.
- **Selection:** `select_lines.py` re-run offline on `inventory.tsv` reproduces `sources.tsv` columns 1–9.
- **Bytes:** stdlib inspection of 7 samples.
  - Every trace has 1,024 non-zero samples. The seafloor return is at about 10k–20k counts, followed by a decaying tail and an end-of-window burst.
  - Per-trace peak p10–p90 ranges from 11.7k–16.4k to 16.1k–30.2k depending on the line.
  - 80–185 distinct high bytes per sample. No duplicate traces.
- **Negatives:** classified by neighbourhood.
  - In l38f1, isolated marks have within-trace gaps of 125 (31,154 times), 249, 250 and 374 samples.
  - Wrap-like words sit next to peaks above 15,000, e.g. −32063 between 14533 and 24873.
  - Both are native source bytes, so the int16 declaration is correct.
- **Homogeneity:**
  - EBCDIC headers of five files, including the two re-posted in 2011, differ only in line, day, ns and record length.
  - Trace-header initial gain is 9 in every sampled trace of all 20 files (first trace of l4f2 = 0).
  - 263 µs throughout.
- **Rights:**
  - I read the pinned OFR `metadata.txt` (`Use_Constraints: none`).
  - I probed the 2016 release's `2000-005-FA_hypackmeta.txt`: public domain, freely redistributable.
  - No credentials in any script.
- **Novelty:**
  - `novelty.py --url` crashes on an IPv6-netloc ValueError, a tool bug.
  - A manual grep of datasets/, staging/, attempts/ and pipeline/ for the host, field-activity id, OFR id and DOI finds no other recipe using this source.
  - `--terms` / `--type` / `--instrument` / `--archive` show only the 32-bit LeConte chirp family in this modality, plus downstream `leconte_chirp_trace_f32` (32-bit).
- **Non-blocking documentation errors:**
  - README line 90 and manifest `deterministic_notes` say 3,686–16,444 traces per file; the realized maximum is 17,195 (l38f1).
  - The README says ISIS splits files after 16,384 traces, but 25 of the 152 inventory files exceed that.
  - The README "Similarity check" section is wedged inside the "Scripts" bullet list.
