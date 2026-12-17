# igs_bkg_rinex3_gps_l1_doppler_i32

GPS L1 C/A carrier Doppler shift (RINEX observation code **D1C**) recorded by
the geodetic receivers of the IGS global tracking network. It is decoded from
the daily 30-s Hatanaka-compressed RINEX 3 observation files on the BKG IGS
Global Data Center, and stored as **little-endian int32 in exact millihertz**,
one sample per station-day.

## Source

- Archive: <https://igs.bkg.bund.de/root_ftp/IGS/obs/2025/DDD/>, receiver-derived
  daily mixed observation files `XXXXMMCCC_R_2025DDD0000_01D_30S_MO.crx.gz`.
  The format is Compact RINEX 3.0 (Hatanaka) of RINEX 3.01–4.02, gzip-compressed.
- Days: 2025 doy **060, 150, 240, 330**, i.e. one day per quarter.
- Pinned list: `sources.tsv`, resolved by `discover.sh` from the day listings,
  HTTP HEAD and one 16 KiB range GET per file. It holds 1,257 receiver-derived
  files, of which **656 are kept** (151/171/171/163 per day, 186 distinct
  stations, 3,228,542,500 bytes):
  - 506 skipped: the GPS `SYS / # / OBS TYPES` record has no D1C. Those
    receivers write only D1W, D1X or no Doppler; other codes are never
    substituted because they are different signals.
  - 95 skipped: coarse lattice. The first epochs show D1C quantised on a
    1/256 Hz grid (3.906 mHz, rounded to mHz). This is the case for Trimble
    Alloy/NetR9, Leica GRX1200, Stonex SC2200 and Panda PD51A; one NetR9 (WUHN)
    even uses 1/64 Hz with non-physical ±15 kHz values.
  - Stream-derived `_S_` files (RTCM conversions) are not listed at all, as a
    different generation process.
- sha256 is pinned for the 8 kept files fetched in full during authoring. BKG
  publishes no checksums; each run writes observed digests to
  `downloads/<id>/download_plan.tsv`.

## License

IGS Data and Product Disclaimer and Terms of Use (5 August 2020),
<https://igs.org/wp-content/uploads/2020/09/IGS-Data-and-Product-Disclaimer-and-Terms-of-Use-200805.pdf>:
"The IGS products and **station data** are provided openly for the benefit of
all scientific, educational, and commercial users … made openly available for
use without restriction". Attribution to the IGS and its contributing
organizations is required. The same terms are already accepted for
`bkg_igs_galileo_broadcast_ephemeris_f64` and
`igs_final_satellite_clock_bias_f64`, both served from this BKG GDC.

## Output

- Series `gps_l1ca_doppler_d1c_mhz_i32` (primary, the only series):
  `samples/igs_bkg_rinex3_gps_l1_doppler_i32/gps_l1ca_doppler_d1c_mhz_i32/2025DDD_<STATION9>.bin`
- Each sample is one station-day of GPS D1C values. Satellites are in PRN order
  (G01..G32), each satellite's tracked epochs in time order. Untracked or blank
  epochs are skipped, so there are no fill values or sentinels.
- Value = RINEX F14.3 Hz × 1000. This is exactly the integer that CRINEX
  carries, written unchanged. It typically ranges over ±4.2e6 mHz (about 23
  bits signed), plus the receiver oscillator offset.
- `filtered/<id>/segments.jsonl` holds the per-sample satellite segment table
  (PRN, offset, count).
- `filtered/<id>/station_days.tsv` lists the decision and statistics for every
  candidate station-day.
- `filtered/<id>/lattice_by_receiver.tsv` gives, per receiver type, the
  fraction of values on the 1/256 Hz grid and the last-digit histogram.

## Decoding

`scripts/crxd1c.py` is a pure-stdlib streaming Hatanaka decoder:
gzip → CRINEX lines → int32, and nothing decompressed is written to disk. It
follows RNXCMP 4.2.0 `crx2rnx.c`:

- `&` escape lines are skipped.
- A `>` line re-initialises the epoch text and every arc.
- Event epochs (flags 2–6) and their N records are skipped.
- Other epoch lines are text diffs (`&` writes a blank) and are right-trimmed
  after repair.
- Each epoch has one receiver-clock line, which is ignored.
- Data lines hold ntype fields separated by single blanks, followed by the
  LLI/SSI diff. A short line means the trailing fields are blank.
- A `k&v` field starts an arc of order k ≤ 5. Each later field is the next
  difference: `order = min(prev+1, k)`, then `u[j-1] = u[j] + prev u[j-1]`.
- A blank field ends the arc. A satellite absent from the previous epoch must
  re-initialise; otherwise the station-day is rejected.

The D1C column is located from each file's own GPS obs-type list, because its
position varies by receiver: index 2 to 12 here (mostly 2 or 6).

Authoring validation (scratch, not part of the recipe):

- A reference `crx2rnx` was compiled from the RNXCMP 4.2.0 source (GSI).
- On 12 complete day-150 station-days covering 10 receiver families (Septentrio,
  Javad, Leica GR10/30/50/GRX1200, TPS, NovAtel, Trimble Alloy/NetR9, Panda),
  every D1C value was identical to `crx2rnx` output. HKWS included a flag-4
  event with 215 records; SCUB and NOT1 had gaps and blank fields.
- The built-in self-test (handcrafted CRINEX with hand-computed values, plus 40
  randomized encoder round trips) also decodes identically with `crx2rnx`.

## Station-day selection (build, full day)

A station-day is kept when all of the following hold:

- at least 1000 values;
- at most 60% of values on the 1/256 Hz grid (about 27% for a 0.001 Hz
  receiver, 100% for a 1/256 Hz one);
- at most 30% of values are multiples of 10 mHz (about 10% expected);
- |D1C| ≤ 10 kHz.

Excluded station-days are listed in `station_days.tsv` with the reason.

## Lattice and homogeneity

- One quantity: GPS L1 C/A Doppler.
- One unit and tick: 0.001 Hz, with every kept receiver using the full lattice.
- One product type: IGS daily 30-s RINEX 3.
- Receiver families still differ in loop noise, e.g. Septentrio vs Leica vs
  Javad, in the same way seismic families mix sensor makes. Receivers without
  clock steering add a constant-ish oscillator offset of up to about 2 kHz.
- Excluded by design:
  - other constellations and bands, which are frequency-scaled siblings
    (GLONASS is also FDMA);
  - GPS D1W/D2W/D2L/D5Q;
  - coarse-lattice receivers.

## Scripts

- `discover.sh`: re-resolves `sources.tsv`. It is metadata-only: listings,
  HEAD requests and 16 KiB range GETs.
- `download.sh`: downloads only the `keep` rows, resumably with `curl -C -`
  into `.part` files. It checks size, gzip CRC, the CRINEX 3.0 and RINEX OBS
  header lines and pinned sha256, then runs a full header parse with D1C at
  the recorded index.
- `build.sh`: runs the self-test, then decodes each station-day and writes the
  samples, `index/<id>/samples.jsonl` and the filtered reports.
- `verify.sh`: `scripts/verify_d1c.py` is an independent crx2rnx-literal
  decoder. It restores all GPS observables, re-derives and byte-compares every
  sample, re-checks every selection decision and checks index fields,
  manifest totals and non-degeneracy.

The download is 3,228,542,500 bytes (656 files).

## Realized output (build of 2026-12-16)

- **653 samples**, 20,090,222 int32 values, **80,360,888 bytes**, from 186
  stations. Per doy: 060: 151, 150: 171, 240: 170, 330: 161.
- Values per sample: min 10,455, median 31,110, max 36,914. Global range
  −6,083,315 … 6,072,757 mHz. 19 station-days exceed ±5 kHz, all on one side:
  their oscillator offset is up to about +1.5 kHz (Javad TRE_3, PolaRx5E at
  WARN).
- 3 station-days excluded:
  - YELL00CAN doy 240 and SCH200CAN doy 330: implausible range, from 2 and 4
    receiver glitch values of ±21–43 kHz;
  - WTZR00DEU doy 330: only 136 values.
- Lattice (`lattice_by_receiver.tsv`): every one of the 23 kept receiver types
  has a flat last-digit histogram (about 10% per digit) and 26–27% of values
  on the 1/256 Hz grid, the chance level for a 0.001 Hz lattice. No coarse
  receiver remains.
- verify.sh re-derived all 653 samples byte-identically with the second decoder.
