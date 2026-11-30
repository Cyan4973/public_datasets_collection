# bkg_igs_galileo_broadcast_ephemeris_f64

Galileo satellite orbit and clock parameters as broadcast in the I/NAV
navigation message, from the 2024 daily merged Galileo RINEX 3.05 navigation
files `BRDC00WRD_R_2024DDD0000_01D_EN.rnx.gz`. BKG produces these files with
the BKG Ntrip Client (BNC 2.13.0) by merging navigation streams from the IGS
network, and serves them from the BKG IGS Global Data Center:
<https://igs.bkg.bund.de/root_ftp/IGS/BRDC/2024/>.

The recipe emits 17 primary float64 series, one per broadcast parameter. Each
sample is that parameter's column for one daily file: one value per distinct
I/NAV ephemeris record of the day, ordered by satellite (PRN), then Toc, then
IODnav.

## Source and license

- 363 daily files (2024 doy 001-366; BKG published no `WRD` EN file for doy
  083, 089 and 090), 153,445,219 bytes in total. `discover.sh` lists each day
  directory and HEADs the file to record its size, Last-Modified and ETag in
  `sources.tsv`. BKG publishes no checksums. sha256 is pinned for the 6
  authoring-probe files (doy 001, 082, 100, 150, 283, 366), and
  `download.sh` records every observed digest in `download_plan.tsv`.
- 238 files between doy 100 and 365 carry Last-Modified 2025-04-28, which
  means BKG regenerated them. The regenerated probes (100, 283) have the same
  BNC version, header and layout as the originals.
- License: the IGS Data and Product Disclaimer and Terms of Use (2020). This
  is the same grant accepted for `igs_final_satellite_clock_bias_f64`, which
  is also served from the BKG GDC: "The IGS products and station data are
  provided openly for the benefit of all scientific, educational, and
  commercial users ... made openly available for use without restriction,
  and continue to be offered free of cost or obligation." The terms require
  attribution to IGS, BKG and the contributing organizations. The navigation
  message itself is the public Galileo Open Service signal in space.

## Record layout and parsing

A Galileo record in RINEX 3.05 has 8 lines. Line 0 holds `Ewn yyyy mm dd hh mm
ss` (23 characters) and then af0, af1 and af2. Lines 1-7 each hold 4 fields of
19 characters, starting at column 4:

| line | fields |
|------|--------|
| 1 | IODnav, Crs, Delta n, M0 |
| 2 | Cuc, e, Cus, sqrt(A) |
| 3 | Toe, Cic, OMEGA0, Cis |
| 4 | i0, Crc, omega, OMEGA DOT |
| 5 | IDOT, data sources, GAL week, spare |
| 6 | SISA, SV health, BGD E5a/E1, BGD E5b/E1 |
| 7 | transmission time (the rest is blank, so the line is short) |

When a field is negative it runs into the previous one, for example
`1.600000000000e+01-1.370625000000e+02`. The parsers therefore cut at fixed
19-character columns and never split on whitespace.

## Selection and dedup

- Each daily file holds every ephemeris twice: once from I/NAV (data sources
  517 = bits 0, 2 and 9) and once from F/NAV (258 = bits 1 and 8). The F/NAV
  copy has its own af0/af1 (the E5a clock) and the same orbit. Only I/NAV is
  kept, defined as bit 9 set, bit 8 clear, and bit 0 or bit 2 set. This keeps
  one record per ephemeris, and I/NAV is the only message that carries both
  BGDs.
- In all 6 probe days the I/NAV records were already unique per (PRN, Toe,
  IODnav), because the BNC merge removes rebroadcasts. The recipe still drops
  exact repeats of (PRN, Toc, IODnav, all 17 emitted tokens). Conflicting
  variants of one key would be kept and counted in `ingest_stats.json`; the
  probes had none.
- A record with a blank emitted field is dropped from every series of that
  day, so the 17 samples of a day stay record-aligned. The probes had no such
  records.
- Records are kept whatever their SV-health value. Unhealthy satellites still
  broadcast genuine orbit parameters. This includes the eccentric-orbit
  satellites E14/E18 (e ≈ 0.16, sqrt(A) ≈ 5291).

## Emitted and dropped fields

Emitted as `galileo_inav_<param>_<unit>_f64`: af0, af1, Delta n, M0, Cuc, e,
Cus, sqrt(A), Cic, OMEGA0, Cis, i0, omega, OMEGA DOT, IDOT, BGD E5a/E1, BGD
E5b/E1.

Not emitted:
- af2: about 96% of its values are exactly 0.
- Crs and Crc: these are integers scaled by 2^-5 m. Their decimal rendering is
  exactly representable in float32 (100% round-trip in the probes), so
  storing them as f64 would be a widening.
- Toe, IODnav, data sources, GAL week, SISA, SV health, transmission time and
  the spares: epoch fields and bookkeeping (proxy) fields.

## Width honesty

Every emitted token has 12 decimal places, i.e. 13 significant digits. Some
contributors pad the last digit with 0, and the mix of padded and unpadded
records is similar in every file. float() gives the closest binary64, and
`verify.sh` checks that `'%.12e' % value` reproduces the token exactly. In the
probes, almost no value of the emitted fields round-trips through float32
(at most about 2% for Cic/Cis). The ICD quantities are scaled integers; what
is stored is the RINEX decimal rendering that the archive publishes.

## Probe numbers (6 days)

| doy | records | I/NAV kept | satellites |
|-----|---------|-----------|------------|
| 001 | 5,275 | 2,638 | 25 |
| 082 | 397 (partial day, 00:50-13:40) | 200 | 25 |
| 100 | 4,886 | 2,443 | 24 |
| 150 | 5,282 | 2,641 | 25 |
| 283 | 4,556 | 2,278 | 27 |
| 366 | 5,443 | 2,722 | 29 |

Days 082 and 088 are short partial files (about 37-39 KB). They are kept as
natural records.

## Realized scope (full build)

- 363 files, 1,921,737 Galileo records; 961,157 I/NAV records kept and
  960,580 non-I/NAV (F/NAV, data sources 258) dropped. No exact repeats, no
  blank-field drops and no Toc outside the file day across the whole year.
  Every day's data-sources values were exactly {258, 517}.
- 17 series x 363 samples = 6,171 samples, 16,339,669 float64 values,
  130,717,352 bytes (7,689,256 bytes per series).
- Values per sample: median 2,678, min 200 (doy 082), max 3,071 (doy 355).
  Satellites per day: 24-29.
- Distinct-value fraction per sample (median): M0, OMEGA0, omega, e, i0, af0
  about 0.99-1.0; sqrt(A) 0.95; Cuc, Cus, Delta n about 0.77; IDOT, OMEGA DOT
  about 0.61-0.66; af1, Cic, Cis about 0.16-0.17; BGD E5a/E1 and E5b/E1
  about 0.03 (the BGDs change rarely). Exact zeros make up at most 1.8% of
  any series.

## Scripts

- `discover.sh`: regenerates `sources.tsv` using metadata requests only.
- `download.sh`: resumable curl with stall-based limits. It validates size,
  gzip CRC, the RINEX 3 Galileo NAV header line and pinned sha256, then runs
  a full parse (`galnav.py check-downloads`).
- `build.sh`: runs `galnav.py selftest` (synthetic file with run-together
  negatives, F/NAV twins, repeats, blank fields and malformed tokens) and then
  `galnav.py build`. It writes
  `samples/<id>/<series>/2024_DDD.bin`, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `verify_galnav.py` is an independent flattened-payload parser.
  It re-derives every sample and byte-compares it, and checks token
  reproduction, finiteness, non-constancy, the index fields, one sample per
  (series, day), the manifest totals and the median floor.
