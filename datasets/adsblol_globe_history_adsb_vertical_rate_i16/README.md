# adsb.lol ADS-B vertical rate per aircraft-day trace (int16)

Aircraft vertical rate in ft/min, as transmitted in ADS-B 1090ES airborne-velocity
messages (DF17 TC 19, 64 ft/min LSB) and recorded by readsb. Each sample holds the
time-ordered rates from one aircraft's full-day trace, taken from the adsb.lol
`globe_history` database for UTC day 2025-12-30.

## Source

- Repository: <https://github.com/adsblol/globe_history_2025>
- Release: `v2025.12.30-planes-readsb-prod-0` (prod pod, readsb 3.16.6 b985831),
  uploaded 2025-12-31. The day's tar is split into `.tar.aa` (2,000,000,000 B,
  GitHub sha256 `ba1821ad…628246`) and `.tar.ab` (1,196,860,416 B, sha256
  `29a68e0d…09f1b6fa`).
- Format: <https://github.com/wiedehopf/readsb/blob/dev/README-json.md#trace-jsons>.
  Each `traces/<xx>/trace_full_<icao>.json` is gzip JSON with a `timestamp` and a
  `trace` array of rows
  `[dt, lat, lon, alt, gs, track, flags, vert_rate, aircraft|null, type, geom_alt, geom_rate, ias, roll]`.
  Index 7 is "vertical rate in fpm or null". `flags & 4` marks it as geometric
  rather than barometric.

## License and attribution

The repository README and the in-tar `README.txt` both say: *"This database is made
available under the Open Database License: http://opendatacommons.org/licenses/odbl/1.0/."*
The release attaches `LICENSE-ODbL.txt`. The in-tar README also says: *"By feeding
adsb.lol, you agree to the extent possible under law, to waive all copyright and
related or neighboring rights to your data, associating your work with the CC0
license."* `LICENSE-cc0.txt` is attached too. `download.sh` extracts the README and
both licence texts to `downloads/<id>/intar_*.txt` and checks these statements.

ODbL permits use, adaptation and redistribution, under two conditions:
**attribution** (keep the notice "Contains information from adsb.lol, which is made
available under the ODbL", with a link to the repository) and **share-alike** (a
publicly used adapted database, including this vertical-rate extract, must be offered
under the ODbL). The corpus already holds ODbL material (OpenStreetMap).

## What is downloaded (~2.43 GB)

1. Part `.aa`, bytes `762891776-1999999999` (1,237,108,224 B). This range starts at
   the `./LICENSE-ODbL.txt` tar header and holds `README.txt`, `acas/` (unused),
   `LICENSE-cc0.txt`, then `./traces/` at absolute offset 763,256,320. The first
   ~763 MB of the part are heatmap replay files and are not fetched. The range is
   resumed by absolute offset (`curl -L -C <offset>`), and the signed CDN redirect is
   re-resolved on every attempt.
2. All of part `.ab`, checked against its published SHA-256.

The range runs to the end of `.aa` and `.ab` follows in full, so their concatenation
is the rest of the tar, through the end-of-archive blocks. No member is truncated,
and the recipe covers every aircraft trace of the day.

## Selection and conversion

For every `trace_full` member, in tar order:

- keep rows with `r[9] == "adsb_icao"` and `r[7] != null`. MLAT, TIS-B, ADS-R and
  `adsb_icao_nt` rows carry derived or off-lattice rates and are skipped.
- the file timestamp must be 2025-12-30T00:00Z, and `r[0]` must be non-decreasing.
- every kept `r[7]` must be an integer multiple of 64 that fits in int16. readsb
  also fills `r[7]` from Mode-S EHS Comm-B BDS 6,0 replies, which have a 32 ft/min
  LSB. In a 4 MB probe, 22 of 108 traces held such values (multiples of 32). Those
  traces are **dropped whole**, so each sample stays on one lattice and no value is
  cut from the middle of a time series. A trace that carried many BDS 6,0 values is
  very unlikely to have all of them land on multiples of 64, so this filter removes
  the mixed traces.
- keep the trace only if at least 1,000 values remain.

The values are packed as `<h` into
`samples/<id>/adsb_vertical_rate_fpm_i16/trace_<ordinal>.bin`, where `ordinal` is
the 0-based index of the trace member in tar order. **No identifier is emitted**:
no ICAO address, registration, type, callsign, position or time. Barometric and
GNSS rates are both kept, because they arrive in the same TC 19 vertical-rate field
on the same 64 ft/min lattice (only the source bit differs).

The probe showed a few physically implausible values (minimum −32,448 ft/min).
They are on the lattice, inside the field range and native to the source, so they
are kept unchanged.

## Probe expectations (4.5 MB stitched stream)

The 4.5 MB probe held 108 traces. 30 passed every filter: median 2,014 values, 70,416
values in total, 16.3% zeros, 161 distinct values, zlib ratio ≈3.3. Extrapolated to
the ~2.43 GB traces section, that gives roughly 15–20k samples and 40–50M values
(~80–100 MB).

## Realized output (build of 2026-12-16)

- 61,483 tar members, of which 61,220 are trace_full members (all written by readsb 3.16.6).
- 17,943 traces kept: 44,486,929 int16 values, 88,973,858 bytes. Each trace holds
  between 1,000 and 27,792 values, with a median of 2,165.
- Rejected traces:
  - 31,860 had fewer than 1,000 values.
  - 11,417 contained off-64 rates. 7,645 of these would otherwise have reached
    1,000 values, so the lattice filter removes about 30% of the long traces.
    That is a selection effect worth knowing: it keeps aircraft whose rates came
    only from ADS-B TC 19.
- Values:
  - 18.6% are zero, the most common value.
  - There are 850 distinct values, ranging from −32,640 to +32,640 (the ADS-B
    saturation codes).
  - 2,108 values (0.005%, in 237 traces) have |rate| ≥ 16,000 ft/min, and 243 of
    them sit at saturation. They are kept as native values.
- The range file's SHA-256 `8097536a…6ee6585` is pinned in `download.sh` and the
  manifest. Set `ADSBLOL_RANGE_SHA256=` (empty) to skip the check if the asset is
  ever re-uploaded.

## Validation

- `download.sh` checks the `.aa` size (ETag drift only produces a warning), the exact
  range length, the `.ab` size and SHA-256, the tar header checksums before
  `./traces/`, the position of the `./traces/` header, and the licence text in the
  in-tar README.
- `build.sh` walks the tar by hand (header checksums, GNU long names, pax). Every
  gzip CRC is checked, and any decode error is fatal. Rejection statistics are
  written to `filtered/<id>/ingest_stats.json`.
- `verify.sh` re-reads the stream with Python's `tarfile`, applies the selection
  policy again and compares every sample byte for byte. It also checks index fields,
  SHA-256, the lattice, the ≥1,000-value minimum and manifest totals. It rejects
  constant samples, any value filling ≥80% of the series, fewer than 100 distinct
  values, or fewer than 50 samples.

## Novelty

`datasets/opensky_states` is the nearest family: one float32 cross-aircraft snapshot
of position, altitude, speed and heading from the OpenSky REST API, with no vertical
rate. This recipe adds aircraft vertical rate as a new measurement type, stored as
native ADS-B lattice integers (int16) in per-aircraft time series rather than as
snapshot columns.
