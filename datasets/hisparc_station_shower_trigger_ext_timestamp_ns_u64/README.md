# HiSPARC four-detector station shower-trigger timestamps (ext_timestamp, ns, uint64)

GPS-disciplined trigger times of cosmic-ray air-shower events recorded by the
HiSPARC scintillator network (Nikhef, Amsterdam). One sample is the complete
event-time stream of one station for one UTC day, stored as a native
little-endian `uint64` nanosecond count (`ext_timestamp`), in file (time) order.

- Source: HiSPARC public database, <https://data.hisparc.nl/> (public anonymous
  API and Event Summary Data download endpoint)
- License: CC BY-SA 4.0. Every downloaded file carries the header line
  `# HiSPARC data is licensed under Creative Commons Attribution-ShareAlike 4.0.`,
  and `download.sh` rejects any payload without it.
- Primary series: `ext_timestamp_ns_u64` (uint64, little-endian)
- Scope: 11 stations × March 2020, 340 pinned station-days (17,394,676 events);
  realized 337 samples, 17,265,865 values, 138,126,920 bytes of uint64 after the
  build-time regime rules below excluded 3 station-days with multi-hour outages.
  Per-file raw-TSV bytes and sha256 are pinned in `sources.tsv`.
  a few station-days.

## Selection (one regime)

`discover.sh` (run once, 2026-12-20) fetched station info, DAQ config and the
daily `num_events` for the Amsterdam Science Park cluster stations for every
day of March 2020. `scripts/discover.py` keeps a station-day only if all of
these hold:

- the station has 4 scintillators;
- master and slave boards run HiSPARC III firmware `FPGA: 30`;
- the trigger is 3 low OR 2 high signals (`trig_low_signals=3`,
  `trig_high_signals=2`, `trig_and_or=true`), with no external trigger;
- all channel thresholds are 81/150 and coinctime is 1.5 µs;
- `num_events` is ≥ 20,000 and ≥ 0.80 × the station's March median.

Result: stations 502, 503, 504, 505, 508, 509, 510, 511, 512, 513 and 514.
Excluded:

- station 501, which has two detectors;
- station 507, which runs HiSPARC II `FPGA: 15` electronics at about 21k
  events/day, a different rate regime;
- station 511 on 2020-03-13, an outage with 8,265 events;
- stations outside the cluster (9, 14001 and others), which use different
  electronics or firmware.

`build.sh` then excludes a station-day whole, and records the reason in
`filtered/<id>/build_stats.json`, if:

- more than 1% of its events carry the `-1` marker (absent detector) in the
  pulseheight of detector 3 or 4. A two-detector station shows it on ~100% of
  events; in this selection it occurs only sporadically, at most 34 of 58,924
  events of a day (station 508), so the rule never fires. Such events and
  single-event `-999` analysis failures (11 events in total) are kept and counted
  per sample in the index (`events_ph34_minus1`, `events_ph_minus999`);
- `ext_timestamp` is not strictly increasing (never fires);
- coverage is broken: the first event comes more than 1800 s after midnight,
  the last event more than 1800 s before the next midnight, or any gap exceeds
  1800 s (a multi-hour DAQ outage). This excludes 502/2020-03-11 (18,789 s
  gap), 509/2020-03-11 (14,350 s) and 511/2020-03-12 (14,872 s gap, 3,278 s
  tail). 18 kept station-days contain one or two short DAQ restarts of
  130–593 s (see `max_gap_ns` in the index); they stay part of the day.

`verify.sh` re-derives the same exclusion set independently.

## Conversion

The TSV column `timestamp` holds integer UNIX seconds and `nanoseconds` holds
an integer in 0..999,999,999. They are combined with integers only, never
floats:

```
ext_timestamp = int(timestamp) * 1_000_000_000 + int(nanoseconds)
```

HiSPARC stores `ext_timestamp` natively as uint64; the TSV only splits it in
two. The query interval `[D 00:00:00, D+1 00:00:00)` has an exclusive end
bound (checked with a probe), so no event appears on two adjacent days. The
server output is deterministic: the same query twice gives the same sha256.

The other columns are not emitted: pulse heights, integrals, number_of_mips,
arrival times, trigger_time, zenith and azimuth.

## Download

The server generates each TSV on demand, about 7–8 MB per station-day, in
about 3 s. `download.sh` fetches the files one by one, 2 s apart, with curl
retries and a stall bound, and validates each payload with
`scripts/validate_download.py`:

- the license line;
- the exact 29-line header;
- the `Data taken from D 00:00:00 to D+1 00:00:00` line;
- the `# Finished downloading.` trailer, which guards against truncation;
- 23 fields per row;
- integer times inside the day;
- row count == the pinned `num_events`;
- pinned size and sha256, once present.

Each file is stored compressed with `gzip -n` as `<station>/<date>.tsv.gz`, for
about 0.66 GB on disk (about 2.1 GB transferred). The per-file raw-TSV sha256
values go to `download_inventory.json` and are then pinned in `sources.tsv`.

## Modification notice (CC BY-SA 4.0)

These samples are an adaptation of HiSPARC Event Summary Data. Two integer
columns were combined into one uint64 per event, all other columns were
dropped, and station-days were selected as described above (2026-12-20). If
you redistribute them, keep the attribution "HiSPARC / Nikhef,
https://data.hisparc.nl/" and use CC BY-SA 4.0 or a compatible license.

## Files

- `discover.sh`, `scripts/discover.py`: resolution of `sources.tsv`
- `sources.tsv`: station, date, pinned `num_events`, raw-TSV bytes, sha256
- `download.sh`, `scripts/validate_download.py`
- `build.sh`, `scripts/build_timestamps.py`
- `verify.sh`, `scripts/verify_timestamps.py`: an independent implementation
