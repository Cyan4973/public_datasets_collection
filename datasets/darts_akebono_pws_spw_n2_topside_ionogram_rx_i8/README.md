# Akebono (EXOS-D) PWS/SPW topside-sounder ionograms, mode n2, int8 echo intensity RX

Native 8-bit echo-intensity rasters from the active radio sounder (stimulated
plasma wave sub-system, SPW) of the Plasma Waves and Sounder experiment (PWS)
on the Japanese Akebono (EXOS-D) satellite, from the ISAS/JAXA DARTS archive.
One sample = one 16-s mode-n2 sounding: zVariable `RX`, 256 frequency steps
(890 kHz -> 20.47 kHz, stored order) x 128 echo-delay samples (0-15.6 ms,
18 km range resolution), 32,768 int8 values, frequency-major.

- Dataset page: https://darts.isas.jaxa.jp/datasets/darts:akebono-pws-spw-data
- Archive: https://data.darts.isas.jaxa.jp/pub/akebono/pws/SPW/
- Format readme: https://www.stp.isas.jaxa.jp/akebono/readme/readme.pws.txt
- Instrument paper: Oya et al. (1990), J. Geomag. Geoelectr. 42, 411-442,
  doi:10.5636/jgg.42.411

## Attribution and license

Origin of the data: **ISAS/JAXA**.

> Akebono/PWS data were provided through DARTS at the Institute of Space and
> Astronautical Science, JAXA in Japan.

The dataset page lists ISAS/JAXA as Copyright Holder and the ISAS data policy
(https://www.isas.jaxa.jp/en/researchers/data-policy/) as license. Section 6
of that policy: open data "can be used free of charge, either for commercial
or non-commercial purposes. They may be copied, forwarded or modified."
Users should indicate the origin as "ISAS/JAXA" and, "when the data are
modified, ... indicate the fact that the data were modified, and describe
what kind of modification was made". The rules follow the Government of Japan
Standard Terms of Use 2.0 and "are compatible with Creative Commons BY 4.0".

**Modification made by this recipe:** the `RX` variable is extracted
unchanged (same int8 bytes) from each CDF file and written as a raw int8
array. Soundings are subset to mode n2, receiver gain -20 dB, at most 8 per
day, minus soundings dropped by the keep rule below (including corrupted
telemetry frames). No values are rescaled.

Caveat for review: every CDF carries a global attribute `Rules_of_use` from
the Tohoku University PWS team. It asks users to contact the PWS data manager
(A. Kumamoto) before oral or poster presentations and before submitting
publications, and to send reprints. It is a scientific-courtesy and
authorship request, not a prohibition on use. The policy's general caveat
reads: "third parties who are involved in the data production may impose
other restrictions". No restriction beyond this request was found. The CDF
`Acknowledgement` attribute reads "Akebono PWS data were provided by Akebono
PWS team. This file was processed at Tohoku Univeristy in Japan."

## What RX is (CDF attributes, read from the files)

| attribute | value |
|---|---|
| FIELDNAM / CATDESC | `Echo Intensity` |
| UNITS | `dB` |
| VALIDMIN / VALIDMAX | 0 / 80 |
| FILLVAL | -1e15 (cannot be represented in CDF_INT1, never occurs) |
| DEPEND_0 / DEPEND_1 | `Frequency` (Hz, REAL4, 890000 -> 20468.75) / `Delay` (s, REAL4 [128], 0 .. 0.015616) |
| DISPLAY_TYPE | spectrogram |

Values sit on a 5-dB lattice of 0, 5, ..., 80. In the kept output 75 is the
highest level that occurs (saturation), and codes 25..75 carry 99.7% of
cells. Codes 5..20 occur only as isolated cells (see Output). Code 0 marks frequency rows or cells with no
observation data. readme.pws.txt says "If there is no observation data,
record of each data set is given with null code". In the probe files, zero
cells came as whole 128-sample rows plus a few partial runs.

## Homogeneity decisions

- **Mode n2 only.** The archive also holds n3 (9 km range resolution, 47
  files) and h3 (512 steps, 300 kHz-11.4 MHz, 31,535 files). Both are
  different regimes and are excluded. n2 exists on 487 of the 784 day
  directories (105,004 files, every one 73,055 bytes).
- **Gain state -20 dB only.** `Gain` (INT1, UNITS dB, VALIDMIN -50) was
  constant within every probed file. It changes between periods: 0 dB in
  early 1989 and from late 1999 into 2015, -20 dB from late 1989 to mid-1999,
  and twice -30 dB. RX is *not* gain-corrected. Gain -20 dB soundings peak
  around 30-35 dB, while 0 dB soundings peak around 50-70 dB with more
  saturation, on the same lattice. The two gain states are therefore two
  scales, and only the dominant one (-20 dB) is collected. Gain is never
  emitted.
- Frequency must be exactly the n2 sweep (890000 -> 20468.75 Hz, strictly
  decreasing); otherwise the build fails.

## Selection (pinned in `sources.tsv`, reproducible with `discover.sh`)

For each day directory, the n2 files are sorted by name (time order), and
K = min(n, 8) of them are taken at indices floor((2i+1)n / 2K). Each
candidate's Gain is read from a 664-byte HTTP range (Gain VXR + VVR at offset
30851; the layout is identical in all n2 files and is checked byte by byte).
Only candidates whose 256 Gain values are all -20 dB are pinned: 3,179 of
3,885, from 400 days (1989-08-18 .. 1999-05-28, plus one -20 dB sounding on
2015-01-10). The remaining candidates were 704 at 0 dB and 2 at -30 dB.
Per-year pinned files: 1989 275, 1990 613, 1991 488, 1992 200, 1993 48,
1994 152, 1995 512, 1996 56, 1997 165, 1998 472, 1999 197, 2015 1.

The single pinned 2015 file (20150110_105230) stays in `sources.tsv` and
`SHA256SUMS`, so the download contract is unchanged. The `corrupt_frame` rule
drops it at build time: it is an isolated end-of-life epoch full of scattered
bit-error spikes. The realized output therefore spans 399 days, 1989-08-18 ..
1999-05-28.

## Scripts

- `download.sh`: one-byte liveness GET, then paced curl batches (300
  files, 4 parallel, 2 s pause) into `downloads/<id>/<YYYYMMDD>/`. Every body
  must be exactly 73,055 bytes with magic `cdf30001 0000ffff`; HTML or error
  bodies are rejected and re-fetched, and re-runs resume. The script then
  strictly decodes every file and writes `SHA256SUMS` and `validation.tsv`.
  Files using CDF features the reader refuses (compressed CVVR or VDR, CCR,
  other version or encoding, sparse records) are skipped with a logged
  reason, never guessed. More than 2% such files is fatal. Any other
  structural error is fatal. Expected download: 232,241,845 bytes.
- `build.sh`: synthetic CDF v3 self-test, then `scripts/akebono_n2.py build`
  using local files only. Keep rule:
  - every value must be on {0, 5, ..., 80}, otherwise the build fails
  - drop if more than 25% of cells are null code 0 (`mostly_null`)
  - drop if one code covers 80% or more of the cells (`dominant_value`)
  - drop if the sounding is constant
  - drop corrupted telemetry frames (`corrupt_frame`). For each of the 256
    frequency rows, look at adjacent echo-delay pairs (j, j+1) for
    j = 1..126. The delay-0 column is skipped because the transmitter pulse
    naturally jumps about 45 dB there on every row. Count the pairs where
    both cells are non-null and |v[j] - v[j+1]| >= 25 dB (`big_jump_pairs`).
    The sounding is dropped if the total is above 1000.

    Real ionograms are smooth along delay: the highest kept count is 129
    (19980224_173839). The 4 dropped frames have 6,368-11,823 such pairs.
    Three 1990 files (19901025_162311, 19901102_150243, 19901102_150523)
    have an alternating ~20/25 code next to a random 0-75 code in delay
    columns 32..127 of every row. The 2015 file has scattered 70/75
    bit-error cells throughout.

  Null cells inside kept soundings stay in place, so the geometry is
  preserved. Decisions and per-sounding null, ceiling and big-jump counts go
  to `filtered/<id>/selection.tsv`.
- `verify.sh`: `scripts/verify_akebono.py` re-walks every file with its own
  CDF code (it does not import the build reader). It then:
  - re-derives the Gain filter and the keep rule, including its own
    `big_jump_pairs` count, which must match the index
  - byte-compares every sample against its own decode
  - checks index fields and sha256 values, and `SHA256SUMS`
  - checks duplicates, global distinct codes (at least 8), global modal
    share (at most 0.80), the floors and the manifest totals
  - prints the global code distribution and the per-sounding ceiling-75
    fraction

Parser notes: the n2 files are CDF 3.x, single file, uncompressed, IBM-PC
encoding (6), row-major. `Gain` is stored in a 512-record pre-allocated VVR
whose VXR entry runs to record 511 while MaxRec is 255. The readers accept
VXR coverage beyond MaxRec and keep records 0..255 only. `RX` is split over
six VVRs.

## Output

- `samples/<id>/akebono_spw_n2_rx_i8/<YYYYMMDD>_<hhmmss>.i8`: 32,768
  bytes each, int8, [256][128]
- `index/<id>/samples.jsonl`: one row per sample with the required fields,
  plus `source_file`, `gain_db`, `min`, `max`, `distinct`, `null_cells`,
  `ceiling75_cells`, `modal_fraction`, `big_jump_pairs` and `sha256`

Realized scope: 3,100 samples, 101,580,800 bytes, from 399 days
(1989-08-18 .. 1999-05-28). Of the 3,179 pinned files, 3,100 were kept,
55 dropped as `mostly_null`, 20 as `dominant_value` and 4 as
`corrupt_frame`. None was skipped for refused CDF features.

Global code distribution of the kept output: 0 0.32%, 25 8.95%, 30 26.58%,
35 16.99%, 40 11.90%, 45 8.58%, 50 6.72%, 55 5.34%, 60 4.07%, 65 3.12%,
70 2.33%, 75 5.08%. Codes 5..20 are isolated cells: 242 cells in
18 soundings, under 0.001%.

Per-sounding ceiling (75) fraction: median 2.6%, p95 22.9%, max 77.6%. No
kept sounding is over 80% fill. 54 kept soundings contain some null cells.

## Novelty

New source within a known modality. The corpus has two 8-bit sounder
families: `spdf_isis2_topside_ionogram_amplitude_u8` (ISIS-2, 1970s, 8-bit
amplitude) and `spdf_image_rpi_k0_plasmagram_echo_amplitude_u8` (IMAGE RPI,
3/4-dB codes up to 254). It also has a ground ionosonde family,
`ncei_digisonde_bc840_mmm_ionogram_amplitude_u8`. Akebono differs in its
byte regime: a 5-dB lattice whose mass sits on the 11 codes 25..75 (plus
null 0), with a ceiling peak at 75, instead of 100+ amplitude levels.

Strict v2 result measured by the driver: verdict OK. The nearest family is
`local:worldbank_len_dmsp_ols_night_vis_u8` at fdist 0.1785 (best_bf 6.75,
top op `zl.delta_int`). No topside or ground sounder family is closer. No
redundant, sibling, fill or interleave flags were raised.
