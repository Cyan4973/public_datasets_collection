# adsb.lol ADS-B barometric altitude per aircraft-day trace (int32)

This recipe collects aircraft barometric (pressure) altitude in feet, as recorded by readsb from
ADS-B / Mode-S reports. Each sample holds the airborne altitudes from one aircraft's full-day
trace, in time order. The data comes from the adsb.lol `globe_history_2026` database for UTC day
2026-12-21.

Altitudes sit on the Mode-S 25 ft lattice. Cruise segments form long plateaus at flight levels
(38000, 36000, 37000 ft …), joined by climb and descent ramps. The values range from about
−1,000 ft to 51,000 ft. Values above 32,767 are frequent (29% in the probe), and negative values
occur, so int32 is the narrowest native type.

## Source

- Repository: <https://github.com/adsblol/globe_history_2026>. GitHub licence field: `ODbL-1.0`.
- Release: `v2026.12.21-planes-readsb-prod-0` (prod pod, written by readsb 3.16.15 05df27d),
  published 2026-12-22T03:30:47Z. The day's tar comes in two parts:
  - `.tar.aa`: 2,000,000,000 B, ETag `"0x8DF5FDC37F993D4"`, GitHub digest `sha256:df61e2a8…35e8cf`
  - `.tar.ab`: 1,459,228,672 B, digest `sha256:aa35c49f…448658`
- Format: <https://github.com/wiedehopf/readsb/blob/dev/README-json.md#trace-jsons>. Each
  `traces/<xx>/trace_full_<icao>.json` is gzip JSON with a `timestamp` (the day start) and a
  `trace` array of rows
  `[dt, lat, lon, alt, gs, track, flags, vert_rate, aircraft|null, type, geom_alt, geom_rate, ias, roll]`.
  - Index 3 is "altitude in ft, or 'ground', or null".
  - `flags & 8` means "altitude is geometric and not barometric".
  - Index 9 is the position source type.

### Disjoint from the accepted vertical-rate recipe

The adsb.lol recipe already in the corpus is `adsblol_globe_history_adsb_vertical_rate_i16`. It
reads field 7 (vertical rate, ft/min, int16) from the **globe_history_2025** release
`v2025.12.30`. This recipe reads only **globe_history_2026** files (release `v2026.12.21`, a
different day, repository and asset), and a different field: field 3, the altitude level. So it
does not slice a column out of an already-ingested file.

The two recipes do share a publisher and a trace format. The quantities differ. Vertical rate is
a 64 ft/min-step rate, mostly zero, and fits int16. Altitude is a level signal on a 25 ft step
with plateaus, and needs 17+ bits.

## License and attribution

The release notes and the in-tar `README.txt` both say: *"This database is made available under
the Open Database License: http://opendatacommons.org/licenses/odbl/1.0/. Attached locally:
LICENSE-ODbL.txt"*. They also say: *"By feeding adsb.lol, you agree to the extent possible under
law, to waive all copyright and related or neighboring rights to your data, associating your
work with the CC0 license."*

`download.sh` extracts the README and both licence texts from the downloaded prefix into
`downloads/<id>/intar_*.txt` and checks these statements.

ODbL allows use, adaptation and redistribution under two conditions:

- **Attribution**: "Contains information from adsb.lol, which is made available under the
  ODbL", with a link to the repository.
- **Share-alike**: a publicly used adapted database, such as this extract, stays under the ODbL.

The corpus already accepts ODbL material (OpenStreetMap, and the vertical-rate recipe).

## What is downloaded (1,250,000,000 B)

`download.sh` fetches one leading byte range of part `.aa`, bytes `0-1249999999`. The 2026 tar
puts these members first, in order:

- `./`
- `README.txt`
- `LICENSE-cc0.txt`
- `LICENSE-ODbL.txt`
- `acas/` (not used)
- `./traces/`, at byte 294,912

Range probes at 0.5, 1.0, 1.5 and 1.99 GB found only `trace_full` members, so the rest of part
`.aa` is all traces. The 2025 layout was different: heatmaps came first there.

The prefix takes the traces in tar order, which follows filesystem directory order over the
`<xx>` buckets. The bucket is the last two hex digits of the ICAO address, so the prefix is an
effectively random subset of aircraft. Its size was chosen to give about 100–120 MB of output,
which the probe projects from ~23 kept int32 values per kB of traces. The full part would give
about 190 MB.

How the download works:

- Resumption appends explicit sub-ranges (`curl -fL -r <have>-1249999999`).
- A stalled transfer is aborted by `--speed-limit 1024 --speed-time 120`. There is no
  `--max-time`.
- Every reply must be `206` with the requested start offset. Otherwise the partial file is
  rolled back.
- GitHub publishes a digest only for the whole part, so it cannot be checked on a prefix. The
  prefix SHA-256 is pinned in `download.sh` (`ADSBLOL_PREFIX_SHA256`) and the manifest:
  `65bd39bd59a3c599acf19f6e24756912da6e7132674ee4bedeefea056ee64120` (first full fetch,
  2026-12-22).

`download.sh` also rejects the payload unless all of these hold:

- the part size is exactly 2,000,000,000 B (an ETag change only triggers a warning)
- the leading member names are as listed above
- the `./traces/` header is at byte 294,912
- every tar header checksum up to the cut is valid
- every member after `./traces/` is a trace file
- there are at least 10,000 complete `trace_full` members
- the README states the ODbL, the CC0 waiver, the day and the tag

## Selection and conversion

For every complete `trace_full` member, in tar order:

1. **Source type.** Only rows with `r[9] == "adsb_icao"` are considered. MLAT, TIS-B, ADS-R,
   `adsb_icao_nt` and other sources are excluded.
2. **Missing values.** `r[3] == "ground"` or `null` is skipped and counted. In the 3 MB probe,
   10,465 adsb_icao rows were `ground`, and they are the bulk of the skipped rows.
3. **Whole-trace rejection.** The whole trace is **dropped** if any of these holds:
   - the file timestamp is not `1797811200` (2026-12-21T00:00Z)
   - `r[0]` decreases anywhere
   - any kept row has `flags & 8`, meaning a geometric altitude
   - any kept altitude is not a multiple of 25 ft, or lies outside int32
   - any adsb_icao altitude is something other than an integer, `ground` or `null`

   A value is never cut from the middle of a series for these reasons.
4. **Minimum length.** The trace is kept only if it has at least 1,000 values. Short traces are
   skipped.
5. **Constant traces.** A trace whose kept values are all equal is dropped (reason `constant`).
   On the full prefix this removed exactly one trace: 35,280 points at a single altitude, most
   likely a parked or test transponder.

Every rejected trace is listed by ordinal, with its reason and its count of adsb_icao integer
altitudes, in `filtered/<id>/skipped_traces.jsonl`. The counts are summarised in
`filtered/<id>/ingest_stats.json`.

The values are packed as `<i` into
`samples/<id>/adsb_baro_altitude_ft_i32/trace_<ordinal>.bin`, where `ordinal` is the 0-based
index of the `trace_full` member in tar order. Time order is preserved: no sorting, no
deduplication. **No identifier is emitted**: no ICAO address, registration, type, callsign,
position or time.

**The 100 ft Gillham lattice.** readsb fills `alt_baro` from ADS-B airborne-position messages
and from Mode-S altitude replies. Some transponders report Gillham-coded 100 ft altitudes
(Q-bit = 0). Those values are still on the 25 ft lattice, so they are kept. The index flags each
sample with `all_multiples_of_100ft`, and the build reports the share of such traces
(`kept_100ft_only_traces`). In the probe this was 2 of 21 kept traces, and 44% of all values were
multiples of 100.

## Probe expectations (3 MB prefix)

The 3 MB prefix held 55 complete traces, all written by readsb 3.16.15:

- 21 traces were kept and 34 were short. None was rejected for geometric altitude, off-lattice
  values, time order or wrong day.
- The kept traces held 62,537 values, with a median of 3,026 per trace.
- There were 1,705 distinct values, ranging from −250 to 45,025.
- The most common value was 38000, at 3.5% of values.
- The zlib ratio was about 4.3.

Extrapolated to the 1.25 GB prefix, that gives roughly 9–10k samples and about 29M values
(~115 MB).

## Realized output

From `ingest_stats.json`, for the 1,250,000,000-byte prefix (the walk stopped at the truncated
trace member at byte 1,249,997,312):

- 29,472 complete tar members, of which 29,342 are `trace_full` members, all from readsb 3.16.15
  05df27d. The other 130 are directories, the README, the licences and `acas/`.
- **12,526 samples kept**, holding 31,845,410 int32 values (127,381,640 bytes). Per trace the
  median is 2,242 values, the minimum 1,000 and the maximum 18,518.
- Rejected traces (16,816, listed in `skipped_traces.jsonl`):
  - 16,623 `short` (fewer than 1,000 airborne adsb_icao values; 5.13M values in total)
  - 181 `geometric_altitude_flag`, of which 100 had at least 1,000 adsb_icao integer altitudes
  - 11 `off_25ft_lattice`, of which 7 had at least 1,000
  - 1 `constant`
  - none for time order, wrong day, non-integer altitude or int32 range
- In the kept traces: 36.1M adsb_icao rows, of which 4,251,363 were skipped as `ground` and
  2,941 as `null`. Rows from other sources in the same traces were excluded: 127,248 mlat,
  50,496 tisb_icao, 1,311 adsr_icao and 182 adsb_icao_nt.
- **100 ft lattice:** 615 of 12,526 kept traces (4.9%) hold only multiples of 100 ft
  (`all_multiples_of_100ft` in the index). Across all values, 41.2% are multiples of 100.
- 1,986 distinct values. The most common is 37,000 ft at 2.5% of values. 23.3% of values are
  above 32,767 ft, so int16 cannot hold the series.
- **Range: −525 to 126,200 ft.** 47 values in 23 traces (0.00015% of values) lie above the
  ADS-B 25 ft encoding ceiling of 50,175 ft, for example 55,000, 92,600 and 126,200. They are
  isolated 1–2 point spikes, probably Gillham/Mode-C decode errors that readsb recorded as-is.
  They are on the lattice and were left untouched, in keeping with the policy of never cutting
  values from inside a kept trace. No value is below −1,000 ft.
- Aggregate SHA-256 over the sample digests:
  `d2646629f84de7afdf4ae4249123714412534bf0966377f6ad7ff1b68dbf9457`.

## Validation

- **`build.sh`** walks the tar by hand. It checks header checksums and handles GNU long names
  and pax headers. It stops at the first member whose header or data runs past the end of the
  prefix. Every gzip CRC is checked, and any decode error is fatal.
- **`verify.sh`** re-reads the prefix with Python's `tarfile`, applies the selection policy
  again and compares every sample byte for byte. It also checks:
  - that the skipped list covers exactly the rejected ordinals
  - index fields, SHA-256, stored min/max, the 25 ft lattice and the 100 ft flag
  - the ≥1,000-value minimum and the manifest totals

  It fails on constant samples, on any value filling ≥80% of the series, on fewer than 100
  distinct values, and on fewer than 50 samples.
- **Parser self-test.** The parsers were tested on a synthetic GNU tar containing the
  geometric-flag, off-lattice, float, time-order, short and wrong-day cases, plus a GNU long-name
  member. The tar was cut at five points: clean end, mid-member, mid-header, header boundary and
  mid-long-name. Build and verify agreed in every case, and the output was byte-exact against a
  direct parse.

## Novelty

- **No aircraft-altitude family exists in the local corpus at any width.** The nearest family is
  `datasets/opensky_states`. It is one tiny cross-aircraft float32 snapshot from the OpenSky REST
  API, about 8.5k values per column, and its altitude is *geometric* altitude in metres. This
  recipe holds barometric altitude as native integer feet on the Mode-S lattice, in per-aircraft
  time series.
- The only other adsb.lol recipe is the vertical-rate int16 recipe described above. It uses
  different files and a different quantity.
