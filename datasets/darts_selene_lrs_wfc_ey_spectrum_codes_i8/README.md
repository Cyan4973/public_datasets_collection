# SELENE (Kaguya) LRS WFC Ey spectra, Mode 0x1E / Gain 0x18, int8 intensity codes

Native 8-bit per-frequency electric-field intensity codes from the Waveform
Capture (WFC) receiver of the Lunar Radar Sounder (LRS) on the Japanese lunar
orbiter SELENE (Kaguya), as archived by ISAS/JAXA DARTS in the PDS3 volume
SLN-L-LRS-4-WFC-SPECTRUM-V1.0. One sample = the kept Ey spectra of one
two-hour CDF file: zVariable `Ey`, one 351-bin spectrum per 8 s, written
record-major as `[rows][351]` int8, bytes unchanged.

- Dataset page: https://darts.isas.jaxa.jp/datasets/darts:sln-l-lrs-4-wfc-spectrum-v1.0
- Archive: https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0/
- Instrument papers (cited in the CDF `TEXT` attribute): Kasahara et al.
  (2008), EPS 60, 341-351 (WFC); Ono et al. (2008), EPS 60, 321-332 (LRS).

## Attribution and license

Origin of the data: **ISAS/JAXA**. The DARTS dataset page lists ISAS/JAXA as
copyright holder and https://www.isas.jaxa.jp/en/researchers/data-policy/ as
license. The policy says:

> In principle, open data can be used free of charge, either for commercial
> or non-commercial purposes. They may be copied, forwarded or modified.
> However, for some open data kept at ISAS, third parties who are involved in
> the data production may impose other restrictions [...]
> When using data, please indicate origin of the data as "ISAS/JAXA". [...]
> These rules follow Government of Japan Standard Terms of Use (Version 2.0)
> [...], and are compatible with Creative Commons BY 4.0.

CDF global attribute `Acknowledgement` (every file):

> KAGUYA LRS/WFC data were provided by KAGUYA LRS/WFC team. This file was
> processed at Kanazawa Univeristy in Japan.

CDF global attribute `Rules_of_use` (first paragraph; the second paragraph
gives postal/e-mail contacts of the LRS PI and WFC data manager and is not
reproduced here):

> In order to confirm the reliability of the data, you are requested to
> contact the LRS/WFC data manager, Dr. Yoshiya Kasahara at Kanazawa
> University before using the WFC-H data in oral/poster presentations. In the
> publishment, You should contact to the LRS PI, Prof. Ono at Tohoku
> University and the LRS/WFC data manager, Dr. Kasahara at Kanazawa
> University before the submission for the confirmation of the principle of
> authorship/acknowledgement. You are also requested to send reprints to the
> LRS PI and the LRS/WFC Data manager.

This is a scientific-courtesy and authorship request, not a prohibition on
use. It is the same kind of request as the one in the accepted Akebono PWS
recipe (`darts_akebono_pws_spw_n2_topside_ionogram_rx_i8`). No other
restriction was found.

**Modification made by this recipe:** the `Ey` variable's int8 bytes are
copied unchanged. Records are subset by receiver state (Mode 30, Gain 24),
PostGap flag and valid range, and files that keep fewer than 50 records are
skipped. No value is rescaled or replaced.

## What Ey is (CDF attributes, read from the files)

| attribute | value |
|---|---|
| CATDESC | `Electric Field average intensity (Y-channel)` |
| UNITS | `dB` |
| FILLVAL | -100 |
| VALIDMIN / VALIDMAX | -80 / 80 |
| DEPEND_0 / DEPEND_1 | `Epoch` (CDF_EPOCH, 8-s cadence) / `Frequency` (kHz, REAL4 [351], NRV) |
| type / dims | CDF_INT1, [351], sparse records |

The archive does not document the reference level or calibration of these
dB values. The LRS format PDF covers only the sounder products. The values
are therefore called **intensity codes** here, not calibrated spectral
densities. The Frequency grid is identical in every probed file (sha256 of
the record pinned) and is quasi-logarithmic: 127 bins from 0 to 9.77 kHz at
76.9 Hz, then about 0.61 kHz steps to 78 kHz, 2.44 and 4.88 kHz steps to
156 kHz, and 9.77 kHz steps to 1005.855 kHz. That is the low band (FFT of
waveform up to ~10 kHz) followed by the high band.

Receiver state variables (CDF_UINT1, one per record), from their VAR_NOTE
attributes:

- `Mode`: "1-2bit: Channel (0x01:X 0x02:Y 0x03:X-Y) 3-4bit: Frequency Band
  (0x01:~10kHz 0x02:~1MHz 0x03:~10kHz ~1MHz) 5-6bit: Observation Mode
  (0x00:WAVE 0x01:FFT 0x02:PHASE)". Mode 30 = 0x1E = Y channel, both bands,
  FFT. Mode 15 = 0x0F = X-Y channels, both bands, WAVE.
- `Gain`: "3-4bit (0x00:40dB 0x01:20dB 0x02:20dB 0x03:0dB)". The full byte
  takes values 24, 48, 56 and 58 in the probes. Only 24 is kept.
- `PostGap`: "The Quality flag of WFC data. 0: off 32: PDC-TI error 64: on".
  Records with 32 are dropped.

## Homogeneity decisions

- **Ey only.** Ex is the other dipole: a symmetric sibling, and much
  sparser (in 2008-03-15 00h, Ex holds only records 562-899). It is not
  emitted.
- **One receiver state: Mode 30 and Gain 24.** In probes, per-file Ey mean
  levels were roughly -5..-11 codes for (30, 24), but shifted by several up
  to ~30 codes in other states, e.g. (15, 48) about +15..+23. Mixing states
  would mix offset regimes. (30, 24) is the dominant state from
  2007-12 to 2008-09.
- **Valid range.** In about 5-15% of (30, 24) spectra the top 8 bins
  (343-350, ~937-1006 kHz) carry a period-4 pattern of out-of-range values
  (+88..+120 or -81..-123), outside VALIDMIN/VALIDMAX. Following the ISTP
  convention that values outside VALIDMIN..VALIDMAX are not valid data,
  such records are dropped whole, never edited. The kept output is
  therefore entirely within -80..80, and FILLVAL -100 cannot occur.
- **Mission window.** Ey with Mode 30 exists only in part of the archive.
  Probes of one file per sampled day found Mode 15 only, or empty files,
  in late Oct-Nov 2007 (e.g. 20071108, 20071129, 20071211), Mode 30/Gain 24
  from 20071221 to 20080906, an empty Ey from 2008-11, and Ex-only files in
  2009 (Ey MaxRec -1). The day selection is restricted to 20071201..20080910.
  Files inside the window that hold no (30, 24) records are skipped by the
  build rule (`no_rows` / `few_rows`) and listed in `selection.tsv`.

## Selection (discover.sh, run 2026-12-23)

1. Root listing: 410 day directories, 20071029..20090610.
2. Window 20071201..20080910: 267 day directories. K = 80 days at indices
   `floor((2i+1)n/(2K))`, which gives one day about every 3.3 days.
3. Every CDF listed in each chosen day's `data/` directory (12 per day,
   960 files) is pinned in `sources.tsv` with its exact HEAD size, 402,316,612
   bytes in total. HEAD sizes matched byte-for-byte the five probe downloads
   that fall on chosen days.

## Pipeline

- `download.sh`: curl, paced batches, size and magic check per file, then
  `selene_wfc.py validate` (strict decode of every file, validation.tsv,
  SHA256SUMS).
- `build.sh`: synthetic CDF 2.7 self-test of both readers, then
  `selene_wfc.py build`. It writes one `.i8` per kept file,
  `filtered/<id>/selection.tsv` (per-file counts of ey_records, missing_aux,
  other_state, postgap_error, out_of_valid_range, kept, and the decision),
  and `index/<id>/samples.jsonl` (rows, cols, source_file, first/last record,
  start/end time from Epoch, min/max, sha256).
- `verify.sh`: `verify_selene.py`, an independent reader. It scans each CDF
  linearly by internal record and only follows offsets that land on scanned
  record boundaries. It re-derives the keep rule and decision for every
  pinned file, byte-compares every sample, and checks selection.tsv, the
  index, SHA256SUMS, the valid range, degeneracy (global distinct >= 20,
  modal share <= 0.5, per-sample distinct >= 10, no duplicate contents), the
  floors and the manifest totals.

The CDF reader (`scripts/cdf2.py`) is pure stdlib. It handles CDF 2.6+ v2
files (4-byte offsets), nested and next-chained VXRs, sparse records, and
the record-by-number alignment of Ey, Mode, Gain, PostGap and Epoch. It
refuses compressed files and variables.

## Output

Realized build (2026-12-23), from 960 downloaded files (402,316,612 bytes):

- File decisions: 629 kept, 305 `no_rows` (no Ey record in Mode 30/Gain 24
  that passes the filter, including empty files), 26 `few_rows` (1..49 kept
  records).
- Ey records across all files: 738,857. Of these, 532,641 were dropped as
  `other_state`, 5,367 as `postgap_error` and 18,925 as
  `out_of_valid_range`, and 181,924 passed. 181,466 of the passing records
  are in the 629 emitted samples; the other 458 are in `few_rows` files.
- 629 samples, 63,694,566 bytes (= int8 values). Rows per sample: min 54,
  median 249, max 834, all with 351 columns. Values per sample: min 18,954,
  median 87,399, max 292,734.
- The samples come from 73 of the 80 chosen days and cover 2007-12 to
  2008-09. The September 2008 days give only 17 samples.
- Values: 148 distinct codes, range -80..70. Quantiles: 1% -28, 5% -22,
  50% -8, 95% 16, 99% 27. The most common code (-11) is 4.9% of all values.
- zlsim Strict v2 verdict OK. Nearest family: `ascad_atmega8515_raw_trace_i8`
  (fdist 0.196, d_bf 0.195). Next: `uva_lorawan` SNR i8 (fdist 0.300) and
  the EM302 water-column i8 (fdist 0.31). Best ratio 1.97 (`zl.delta_int`).
