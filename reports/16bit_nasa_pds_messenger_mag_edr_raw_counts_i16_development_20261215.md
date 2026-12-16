# MESSENGER MAG raw EDR 20 sps fluxgate counts int16 development

## Outcome

Accepted `nasa_pds_messenger_mag_edr_raw_counts_i16`. It holds the raw MESSENGER magnetometer
samples from Mercury orbit at full rate (20 samples/s), as native signed
16-bit telemetry counts, one daily science table per sample, with separate series for the
sensor Z and X axes.

This family differs from the accepted magnetometer material:

| Recipe | Material | Representation |
|---|---|---|
| `stereo_a_impact_mag_rtn_bfield_f32` | interplanetary field | calibrated nT, f32 |
| `gfz_gracefo_fgm_acal_bnec_f64` | Earth orbit | calibrated nT, f64 |
| `earthscope_4p_mt_magnetic_field_counts_i32` | ground fluxgate, 1 sps | counts, i32 |
| `openneuro_ds003483_vectorview_meg_mag_i16` | SQUID MEG, femtotesla | i16 |
| this recipe | planetary fluxgate, uncalibrated sensor frame, 20 sps | counts, int16 |

It is the first raw-count planetary spacecraft magnetometer and the first spacecraft
fluxgate at 16 bits. That makes it new content in a known modality, not a new modality.

## Source and rights

- Source: NASA PDS Planetary Plasma Interactions Node, collection
  `MESS-E/V/H/SW-MAG-2-EDR-RAWDATA-V1.0`, served as
  `DATA/SCIENCE_DATA/<YYYY>/<DDD_DDD_MON>/MAGSCIyydddhhmm_V<n>.TAB`.
- Each product is pinned in `candidates.tsv` with ROWS from the label, the exact size
  (ROWS x 43) and the MD5 from the volume `CHECKSUMS.TXT`.
- Rights: NASA SMD scientific information policy. Mission data are made publicly
  available and released as soon as possible. The volume AAREADME says "The data may be used
  for research and publication". No use restriction appears in the labels, VOLDESC or ERRATA.
- This is the same basis as the accepted `nasa_pds_messenger_grs_hpge_gamma_spectra_u16`,
  `nasa_pds_messenger_ns_event_pulse_heights_u16`, `nasa_pds_messenger_mascs_virs_vis_spectra_i16`
  and `nasa_pds_lro_crater_pha_events_u16`.
- Access is anonymous HTTPS with no credentials. The data contain no personal information.

## Shape and conversion

**Source tables.** Each table is a PDS3 FIXED_LENGTH ASCII file with 43-byte CRLF records and these columns:
- `TIME_TAG` (F14.2 MET s)
- `ACTUAL_RANGE` (0 = 1530 nT, 1 = 51300 nT)
- `SAMPLE_X`, `SAMPLE_Y`, `SAMPLE_Z`

The label defines the samples as signed integer counts, printed as DN - 65536 when DN > 32768. That is the
native 16-bit two's-complement telemetry word, so `int()` followed by `<h` is lossless. No scaling, calibration
or offset removal is applied. At range 0 one count is 1530/2^15 ≈ 0.0467 nT.

**Day selection** (`discover.sh`, `scripts/select_days.py`, pinned in `candidates.tsv`):
- A day is eligible if it is a single product in the full-day size class, has `TARGET_NAME=MERCURY`, starts on or after
  2011-04-04 and has an MD5 in CHECKSUMS.TXT. There are 1,235 eligible days.
- 24 slots are spread evenly over those days. Each slot has 7 ranked candidates.
- `download.sh` keeps the first candidate whose whole table passes these gates:
  - every row has range 0;
  - TIME_TAG strictly increases;
  - the median step is 0.05 s, and at least 99.5 % of steps are exactly 0.05 s.
- Three rank-0 days were refused whole, each with exactly 1,200 range-1 rows (60 s): MAGSCI120880000, MAGSCI122560000
  and MAGSCI141970000. Their slots use rank 1. No row is ever dropped.

**Series.**
- One sample per kept day per axis, every row in row order.
- `sample_z_i16` holds `SAMPLE_Z`, which is dominated by Mercury's dipole and has large positive excursions near periapsis.
- `sample_x_i16` holds `SAMPLE_X`, which swings through both signs.
- `SAMPLE_Y` is left out as the sibling of X. `TIME_TAG` is used only for the cadence gate.

**Telemetry gaps.** Each day has about 100 single-sample gaps of 0.1 s, every ~880 s. They are logged and not filled.

## Accepted output

- Kept days: 24, from 2011-04-04 to 2015-04-29, covering Mercury orbit years 1 to 5. Rank 0 is used in 21 slots and rank 1 in 3.
- Kept source bytes: 1,783,201,314 of ASCII tables, plus labels and volume documents. 1,783,468,154 bytes are on disk.
- Primary series: 2, each with 24 samples.
- Primary samples: 48
- Primary values: 82,939,596, of which 41,469,798 per series.
- Primary bytes: 165,879,192, of which 82,939,596 per series.
- Sample size: minimum 1,727,779 values (2013-02-23), median 1,727,902.5, maximum 1,728,014 (2014-07-17).
- Value ranges: Z -7,300..12,363 and X -6,624..11,391 counts.
- Full-rate step fraction per day: 0.999941 to 0.999947.
- Strict v2: OK.

  | Series | best_bf | Nearest family | fdist | gap_pct |
  |---|---|---|---|---|
  | Z | 3.21 | tr_train:isd_dewp | 0.2985 | -0.54 |
  | X | 3.19 | local physionet_tpehg_ehg_i16 | 0.2128 | -1.11 |

  No redundant series, sibling clones, fill warnings or interleave warnings were reported.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/nasa_pds_messenger_mag_edr_raw_counts_i16` passed with no warnings.
- **verify.sh.** I re-ran `bash staging/.../verify.sh` and it exited 0 in 51 s. It re-decodes all 24 tables independently with fixed label
  column offsets and compares the samples byte for byte. It also checks the candidates.tsv pins against selected.tsv, the
  rank ordering against rejected.tsv, the index fields, sha256, degeneracy and the manifest totals.
- **build.sh.** It reads only local `selected.tsv` and `.TAB` files. No script contains credentials.
- **Bytes.** I inspected all 48 samples with a stdlib `struct` script in `/tmp/autocollect/<id>/`:
  - 3.6k to 18.7k distinct values per sample;
  - H0 9.8 to 11.6 bits and delta entropy 4.5 to 7.1 bits;
  - zero deltas 4 to 20 %, median |delta| 2 to 14 counts;
  - mode share at most 0.43 %;
  - all sha256 values unique.

  The units are plausible: Z mean ≈ 28 nT and peak ≈ 580 nT near periapsis.
- **Gaps.** In one table I checked the TIME_TAG gaps directly. They are periodic, recurring every ~17.6k rows, and the values are continuous across them.
- **Label.** I read the label: the column offsets, the DN sign convention and the commandable rate all match the code. I also read the
  AAREADME and ERRATA, and fetched the NASA SMD policy page.
- **Novelty.** I ran `novelty.py` with `--url`, `--terms`, `--vocabulary` and the type/instrument/archive keys. The only matches are the PPI host and
  other magnetometers at other widths or of other instruments. The MESSENGER matches are the unrelated GRS, NS and MASCS recipes.
- **Volume.** 24 days meets the soft "about 20" level, and the source population requires a cap. Each extra day costs 74 MB of ASCII
  for 6.9 MB kept. The driver cap of 5 GB was not the limiting factor.
