# ncei_digisonde_bc840_mmm_ionogram_amplitude_u8

Native 4-bit echo-amplitude codes from the compressed "MMM" ionograms of the Digisonde DPS-4D HF ionosonde
at Boulder, Colorado (URSI BC840), archived by NOAA NCEI. One sample is one complete 5-minute sounding:
360 frequencies (1.00-18.95 MHz, 50 kHz steps) x 128 virtual heights = 46,080 uint8 values in 0-15 (the high nibble of each MMM height byte).

## Source

- Archive: `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/BC840/2023/individual/<DOY>/ionogram/`
  (`https://www.ngdc.noaa.gov/ionosonde/data/...` 301-redirects here; all curl calls use `-L`).
- 2023 has 359 day directories. Each `ionogram/` holds up to 288 five-minute `.MMM` soundings.
- 2023 contains three sounding programs, which can be told apart by file size and by the preface upper-frequency digit (byte 39):
  - DOY 001-062: 40,960-byte files (10 blocks; sweep ends near 15 MHz, digit 5);
  - DOY 063-090: 49,152-byte files whose sweep ends at 17.95 MHz; the last 20 groups are zero-filled (digit 8);
  - DOY 091-365: 49,152-byte files sweeping 1.00-18.95 MHz (digit 9). **Only this program is collected.**
- Program context: DPS System Manual Section 4 (`documentation/Digisonde/DPS4_Operations_Manual/Section4.pdf`
  on the NCEI site) describes Programs A/B as Doppler ionograms written to "MMM formatted output" files with 128 heights.
  The manual's byte-level format chapter (Section 6) is not posted by NCEI. The other posted documents
  (D256/ARTIST tape formats) are scanned images, and the 11 MB DPS-4D manual yielded no extractable MMM text.
  The block/group layout below is therefore the one **validated on every file**, not taken from a specification.
  Section 4 does document the two fields packed in each height byte (see below): Table 4-2 ("Color Code Definitions
  for Vertical Incidence Displays") lists a "4-BIT BINARY X DOPPLER LINE # / 4-BIT BINARY O DOPPLER LINE #" status
  code (codes 0-15, even = X, odd = O polarisation, 8/9 = zero Doppler, 0 = oblique), and the amplitude is shown in
  "16 discrete levels" ("Typically the signal amplitude is mapped to available 16 Optifont levels at 3 or 6 dB
  steps"; elsewhere "16 steps of 1.5 dB or 3 dB each").

## Rights

NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.ionosonde:G10145` ("Ionosonde Stations") lists `MMM` among the
ionosonde file types it distributes ("SAO, EDP GIF, PNG, MMM, 16C, RSF, SDF, GRM, DFT and SKY"). It states
"Use Constraints: None" and "Access Constraints: None". `download.sh` re-fetches the record and checks those phrases
on every run. This is the same rights basis as the accepted `ncei_digisonde_au930_16c_channel_amplitude_u8`.

## File layout (pinned program, checked on every file)

- 49,152 bytes = 12 blocks of 4,096 bytes.
- Each block starts with a 60-byte preface holding one decimal digit (or hex nibble) per byte:
  - byte 0 is 9 in block 0 and 8 in later blocks; byte 1 is 0x3C (60);
  - bytes 3-13 hold `YYDDDHHMMSS`, the block time (from `HH:00:05` to about `HH:04:12`, never decreasing);
  - bytes 38-39 hold `1 9` (upper frequency 19 MHz);
  - about 40 other digits are constant for the program and pinned in `scripts/mmm.py`.
- 30 frequency groups of 134 bytes then follow from offset 60:
  - a 6-byte header `01 <F1> <F2> s1 s2 00`, where F1 F2 is the BCD frequency in 10 kHz (`01 00` = 1.00 MHz,
    `18 95` = 18.95 MHz). Across the 360 groups it rises by exactly 0.05 MHz.
    s1/s2 vary per group (status/gain-like). They are not emitted.
  - 128 height bytes.
- Each block ends with a 16-byte tail `0E 00 ... 00`, which is not emitted.
- Height byte: the **high nibble (bits 7-4) is the 4-bit amplitude code** (0-15, instrument-defined logarithmic
  amplitude levels; the step size used at BC840 is not stated in the archive, so no dB scale is claimed). The
  **low nibble (bits 3-0) is the 4-bit echo status code** of Table 4-2 (O/X polarisation in bit 0, Doppler line in
  the code). It is categorical and is **not emitted** in any form. Observed low-nibble shares on 105 soundings:
  8: 17.6%, 9: 22.4% (zero Doppler X/O), 0: 11.6%, 1: 15.4%, and 2-7 and 10-15 at 2-4% each.
- **Correction of the superseded draft.** An earlier version emitted byte >> 3 (a "5-bit amplitude") and described
  a native "paired" odd/even histogram. That was wrong. Bit 3 belongs to the status nibble, not to the amplitude:
  - bit 3 is set in 57.5% of bytes, at every amplitude level (54-68% per 4-bit level, rising with amplitude).
    The "odd member more frequent at every pair" histogram was exactly this bias;
  - the low-3-bit distribution is nearly identical whether bit 3 is 0 or 1, so bit 3 behaves as its own field;
  - the 5-bit code is not ordinal. Along height, 5-bit code 13 is followed by 12 with p = 0.27, by 14 with
    p = 0.11 and by 15 with p = 0.16 (judge measurement p = 0.27/0.10/0.16, reproduced on 105 soundings).
    A real amplitude LSB would make 13 -> 14 about as likely as 13 -> 12, and 13 -> 15 rarer than 13 -> 14;
  - with the bits above k held equal in height-adjacent cells, bit 3 is the least correlated bit
    (phi 0.15 overall, 0.20 in cells with amplitude >= 9), so it carries no smooth amplitude signal.
    Note: the judge reported a different conditioning (cells >= noise floor + 2) with phi 0.62-0.65 for bit 3 and
    0.05-0.08 for bit 4. Our median-floor version of that test gave the reverse (bit 3 about 0.2, bit 4 about 0.65),
    so we rely on the transition, bias and Table 4-2 evidence, not on those phi values.

## Selection (`discover.sh`, metadata only)

- Slots: every listed 2023 day x every even UT hour, file `BC840_2023DDDHH0005.MMM` (the first sounding of the
  hour). A slot is `selected` when the listing shows 48K, a 64-byte range GET returns `Content-Range .../49152`,
  and the block-0 preface passes `mmm.py preface-check`: date matches the file name, program digits pinned.
- Result over 4,308 slots (359 days x 12):
  - 3,125 selected, on 267 days from DOY 091 to DOY 365;
  - 703 `listing_size_40K` (15 MHz program) and 1 `listing_size_16K`;
  - 314 `upper_freq_18MHz_program` (DOY 063-090);
  - 124 `missing` (not listed);
  - 19 preface year digit 0 instead of 2 (DOY 304-306, apparently a clock glitch);
  - 22 preface with hex nibble 0xF in the year digit (DOY 321-323).
  The skipped slots are rejected because the preface date does not match the file name. They are listed with their reason in `sources.tsv`.
- Days missing entirely from the 2023 listing: 019, 155, 156, 169, 170, 171.
- Every selected file is from the single 1.00-18.95 MHz program. The selection covers night (noise-floor-dominated) and
  day (E/F-echo-rich) ionograms across nine months and all seasons from April onward.

## Output

- `samples/<id>/bc840_mmm_amplitude_u8/BC840_2023DDDHHMMSS.u8`: one raw uint8 array of shape (360, 128)
  per sounding, frequency-major with height fastest, value = height byte >> 4 (0-15).
- `index/<id>/samples.jsonl`: one row per sample, with the standard fields plus `source_file`, `source_sha256`, `min` and `max`.
- `filtered/<id>/ingest_stats.json`: amplitude histogram, skipped files, and soundings with mode share > 0.40 (flag only).
- Realized (rebuild 2026-12-20, 4-bit amplitude): 3,125 samples x 46,080 = 144,000,000 bytes. All 3,125
  selected files passed `validate-all` (0 rejected), and their SHA-256 values are pinned in `sources.tsv`.
- Full-build histogram of the 4-bit amplitude codes 0-15: 0, 0, 1, 905, 66113, 2882341, 19961117, 34432185,
  39498103, 32753676, 11025345, 2998710, 298724, 73109, 8912, 759. The realized range is 2-15; codes 5-11 hold 99.7%.
- Per sounding: at least 6 distinct codes (median 10); the modal (noise-floor) code is 6-10 (7: 1,240 soundings,
  9: 1,128, 8: 570, 6: 174, 10: 13).
- Mode share: median 0.393, 90th percentile 0.439, maximum 0.538 (BC840_2023223020005). 1,342 soundings exceed the
  0.40 information flag, and 7 exceed 0.5. They are night-time, noise-floor-dominated soundings and are kept as real
  data. The reject limit is 0.6.

## Scripts

- `discover.sh` + `scripts/discover_select.py`: resolve `sources.tsv` (listings + 64-byte range probes; cache outside the repo).
- `download.sh`: licence check; batched resumable curl passes (`-C -`, `--speed-limit/--speed-time`, no
  `--max-time` on data); `mmm.py validate-all` writes `sha256.tsv` and `rejected.tsv`.
- `build.sh`: `mmm.py selftest` (synthetic 12-block file decoded byte-exact, 7 corruptions rejected), then build.
- `verify.sh` + `scripts/verify_samples.py`: separate parser (hex-string BCD, `bytes.translate`) that re-derives
  every sample byte for byte. It also checks index fields, min/max, SHA-256, the selected/rejected bookkeeping,
  per-sample degeneracy (>= 5 distinct codes, mode share <= 0.6, amplitude-0 <= 5%), >= 12 distinct codes
  overall, duplicates and manifest totals.

## Novelty and breadth

- Nearest local families:
  - `ncei_digisonde_au930_16c_channel_amplitude_u8`: same archive and instrument family, but another station,
    another product (`.16C` raw 16-channel 8-bit log amplitudes with phase) and another representation
    (here 4-bit post-MMM maximum amplitude levels);
  - `ncei_idd_ionosonde_hourly_critical_frequency_u8`: hand-scaled characteristics;
  - `spdf_isis2_topside_ionogram_amplitude_u8`: a satellite topside sounder.
- No recipe uses the MMM product or BC840.
- Strict v2 gate on the full 4-bit build (`tools/autocollect/strict_v2.py gate`, 2026-12-20): verdict **STRONG**,
  no redundant series, no fill or interleave warnings.
  - best_bf 7.02 (top op `zl.delta_int`), production geomean 5.95, production gap -16.2%.
  - Nearest: `tr_ood:nfp_2020_return_number_u8` (fdist 0.130, d_bf 0.19, c_top3 0.31; not a clone because d_bf and
    c_top3 are far above 0.05/0.10), then its local twin `usgs_3dep_..._return_number_u8` (fdist 0.152) and the
    gpt-oss e8m0 block scales (fdist 0.16-0.17). No ionosonde family (au930 16C, IDD, ISIS-2) is among the nearest.
- Superseded: the author-phase probe (12 soundings, verdict OK; nearest `hf_simulamet_jammertest25_gsv_cn0_u8`
  fdist 0.258, best_bf 3.29, production gap -2.5%) measured the **old 5-bit (byte >> 3) series** and does not
  apply to the current output.
- Novelty kind: new content in a known modality (ionogram amplitudes), with a different product and quantization.
