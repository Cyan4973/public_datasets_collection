# IGS RINEX 3 GPS L1 C/A Doppler (D1C) int32: development report

## Outcome

Accepted `igs_bkg_rinex3_gps_l1_doppler_i32`. It holds GPS L1 C/A carrier Doppler shift, RINEX observation code D1C, as recorded by geodetic receivers of the IGS global tracking network. The values are decoded from the daily 30-s Hatanaka-compressed RINEX 3 observation files on the BKG IGS Global Data Center. They are stored as little-endian int32 in exact millihertz, one sample per station-day.

This is the first GNSS Doppler family at any width in the local or downstream corpus. The nearest relatives are:
- `noaa_cors_rinex_observations_f64`: NOAA CORS RINEX 2 pseudorange, carrier phase and signal strength, with no Doppler;
- `jpl_gnssro_cosmic1_l1b_excess_phase_f64`.

The IGS `obs/` path is new. The earlier BKG recipes use `BRDC/` (Galileo ephemeris) and `products/` (clock bias).

## Source and rights

- Source: `https://igs.bkg.bund.de/root_ftp/IGS/obs/2025/DDD/XXXXMMCCC_R_2025DDD0000_01D_30S_MO.crx.gz`, i.e. CRINEX 3.0 of RINEX 3.01–4.02, gzip-compressed, receiver-derived `_R_` files only.
- Days: 2025 doy 060, 150, 240 and 330, one per quarter.
- Pinned list (`sources.tsv`, built by `discover.sh` from listings, HEAD and 16 KiB range probes): 1,257 listed files. 656 are kept (3,228,542,500 bytes), 506 have no GPS D1C, and 95 are coarse-lattice receivers.
- Checksums: sizes, Last-Modified and ETag are pinned for every file, and sha256 for 8 files. BKG publishes no checksums; observed digests are logged in `download_plan.tsv`.
- License: IGS Data and Product Disclaimer and Terms of Use (5 Aug 2020), PDF sha256 `7b4e253c24073af930c38ac65b30ae5208850c4a5681a0e2c6bbf388e72f8226`. The same PDF is already accepted for two BKG GDC recipes. Its text: "The IGS products and station data are provided openly … made openly available for use without restriction". Attribution to the IGS and its contributing organizations is required.
- Per-file license lines: in the file headers, only BRUX (`LICENSE OF USE CC-BY-4.0`) and a few `Data license: CC BY` comments declare a license.

## Shape and conversion

- Natural record: one station-day observation file.
- Sample layout: the GPS D1C values of that day, satellite-major (PRN ascending), with each satellite's tracked epochs in time order. Untracked or blank epochs are skipped, with no fill or sentinel. Only flag-0/1 epochs on the file's day and on the 30-s grid are emitted.
- Decoder: `scripts/crxd1c.py`, a pure-stdlib streaming Hatanaka decoder following RNXCMP 4.2.0 `crx2rnx.c`. It processes gzip → CRINEX lines → integers and stores nothing decompressed.
- Column selection: D1C is located from each file's own GPS `SYS / # / OBS TYPES` list. D1W, D1X and other bands and constellations are never used.
- Value: the restored CRINEX integer, which is the RINEX F14.3 Hz value × 1000, i.e. exact mHz. It is written unchanged as `<i`.
- Range and width: about ±4.2e6 mHz plus receiver oscillator offset, which is 23 signed bits. The upper bytes of int32 are used and nothing smaller fits.
- Station-day rules, applied to the full decoded day:
  - at least 1000 values;
  - at most 60% of values on the 1/256 Hz grid;
  - at most 30% of values that are multiples of 10 mHz;
  - |D1C| ≤ 10 kHz.

## Accepted output

- Samples: 653 (doy 060: 151, 150: 171, 240: 170, 330: 161), from 186 stations.
- Primary values: 20,090,222.
- Primary bytes: 80,360,888.
- Values per sample: min 10,455, median 31,110, max 36,914.
- Global range: −6,083,315 to +6,072,757 mHz.
- Excluded station-days: 3.
  - YELL00CAN doy 240 and SCH200CAN doy 330: receiver glitches of ±21–43 kHz.
  - WTZR00DEU doy 330: only 136 values.
- Receiver families (23 types): Septentrio 409 samples, Leica GR 122, Javad 111, TPS 10, NovAtel 1. All sit at chance level on the 1/256 Hz grid (26.1–26.7%) with flat last-digit histograms.
- Aggregate decoded SHA-256 (samples concatenated in index order): `ad35babb453ab189e342962f7ae4f401a927b122ad5fc0a2358411cc3824219c`.
- Strict v2: STRONG, nearest `local:ga_ausaem20_tempest_em_hprg_windows_f32` (fdist 0.4608, d_bf 0.58, c_top3 0.61); best_bf 2.61 via `zl.delta_int`; gap_pct 4.75. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself: EXIT=0 and "verify ok". The independent crx2rnx-literal decoder re-derived all 653 samples byte-identically, and the selection decisions, index fields, segment tables and manifest totals were all re-checked.
- **build.sh:** reads only local `.data/downloads` files.
- **Download log:** all 656 files and 3,228,542,500 bytes present; check-downloads ok.
- **Bytes:** I checked 8 random samples with `struct`. Index min/max/count matched. There are no zeros and distinct values are about 99.7% of n. Within an arc, the first differences are 7–15 Hz per epoch and the median second differences are 0.1–0.9 Hz. The top byte is always a sign extension.
- **Independent physics check:** for ABMF (PolaRx5), BAUT (Javad) and AJAC (Leica GR50), D1C ≈ −dL1C/dt with median residuals of 350, 120 and 170 mHz. This confirms the Hatanaka integration and the D1C column choice independently of both builder decoders.
- **Oddities, all native receiver output:**
  - 19 samples beyond ±5 kHz come from receivers with a constant +0.7 to +2.1 kHz oscillator offset, which is visible in the phase too.
  - URUM doy 240 shows a mid-day offset change.
  - 288 isolated spikes in total (GOP6, KIRI, MIKL), out of 20M values.
  - In kept station-days, no epochs were off-grid, off-day or out of order.
- **Co-located receivers:** WTZR/WTZZ, KOUR/KOUG/CYNE and FAA1/THTG share geometry but differ in noise, offset and tracked epochs. They are not duplicates.
- **Rights:** I fetched the IGS terms PDF: sha256 matches and the text covers station data. I scanned all 656 RINEX headers: only CC-BY declarations.
- **Novelty:** checked by manifest grep for the host and path, plus `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary`. No GNSS Doppler family exists anywhere. The `novelty.py --url` mode crashes on an unrelated bracketed URL elsewhere in the corpus, which is a tooling issue, not a property of this candidate.
