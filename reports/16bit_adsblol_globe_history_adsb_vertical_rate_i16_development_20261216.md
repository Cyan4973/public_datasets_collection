# adsb.lol ADS-B vertical rate int16 development

## Outcome

Accepted `adsblol_globe_history_adsb_vertical_rate_i16`, built from the adsb.lol
`globe_history_2025` daily release `v2025.12.30-planes-readsb-prod-0`.

This is the corpus's first aircraft vertical-rate material. The nearest local family,
`opensky_states`, is a float32 cross-aircraft snapshot of longitude, latitude,
geometric altitude, ground velocity and heading, with no vertical-rate series. It is
also ADS-B derived, so this recipe is a new quantity (vertical rate as per-aircraft
time series) rather than a new modality. Strict v2 rates it STRONG: nearest fdist
1.0008, production gap −10.82%.

## Source and rights

- Source: <https://github.com/adsblol/globe_history_2025>, release
  `v2025.12.30-planes-readsb-prod-0` (prod pod, readsb 3.16.6 b985831), UTC day
  2025-12-30. The tar is split into `.tar.aa` and `.tar.ab`.
- Part `.aa`, byte range 762,891,776–1,999,999,999 (1,237,108,224 B), starting at
  the `./LICENSE-ODbL.txt` tar header.
  - SHA-256 `8097536a13d344fefbf57ff8c3cc0acb32e55afdd931265f049fbc1965ee6585`,
    pinned from our own fetch, since GitHub only publishes a hash for the whole
    part (`ba1821ad…628246`).
  - Every tar header checksum and gzip CRC is also validated.
- Part `.ab`, complete (1,196,860,416 B). Its SHA-256
  `29a68e0dbe4aa6ff6ff5c6d781124248569a477670f607df01e1fc3f09f1b6fa` matches the
  digest on the GitHub release page.
- License: ODbL 1.0 for the database. Feeders waive their rights under CC0 1.0.
  - The repository README and the in-tar `README.txt` both state "This database is
    made available under the Open Database License", and attach
    `LICENSE-ODbL.txt` and `LICENSE-cc0.txt`.
  - ODbL attribution and share-alike are documented in the manifest and README.
  - Eight accepted recipes already carry ODbL.
- Privacy: no ICAO address, registration, callsign, position or timestamp is
  emitted. Samples are named by tar member ordinal.

## Shape and conversion

One natural record is one `traces/<xx>/trace_full_<icao>.json` member: the full-day
readsb trace of one aircraft. Each member is gunzipped with a CRC check and parsed
as JSON. Row field `r[7]` ("vertical rate in fpm", readsb README-json) is kept for
rows whose source type `r[9]` is `adsb_icao` and whose rate is not null. Those values
are packed unchanged as little-endian int16, in trace order.

A whole trace is rejected if any of these holds:

- its file timestamp is not 2025-12-30T00:00Z;
- `r[0]` decreases anywhere;
- any kept rate is not a multiple of 64 within int16 (Mode-S Comm-B BDS 6,0 rates
  have a 32 ft/min step);
- fewer than 1,000 values remain.

Values are never removed from inside a kept trace. Barometric and GNSS rates
(`flags & 4`) share the same field, unit and 64 ft/min step, and both are kept.

## Accepted output

- Tar stream parsed: 2,433,968,640 bytes, 61,483 members.
- Trace members: 61,220, all from readsb 3.16.6.
- Rejected traces:
  - 31,860 had fewer than 1,000 values.
  - 11,417 contained off-64 rates. 7,645 of these would otherwise have reached
    1,000 values.
- Primary samples: 17,943
- Primary values: 44,486,929
- Primary bytes: 88,973,858
- Minimum sample: 1,000 values
- Median sample: 2,165 values
- Maximum sample: 27,792 values
- Values:
  - 850 distinct, ranging from −32,640 to +32,640.
  - Zero is the most common value at 18.62%.
  - 2,108 values (in 237 traces) have |rate| ≥ 16,000 ft/min.
  - 243 sit at the saturation codes (27 at +32,640, 216 at −32,640), in 40
    samples. They are kept as native values.
- Aggregate SHA-256:
  `e0afbba671a98ea7407a4a76af994ff5a09d9daf3ccf42389d634ab172ced00a`

Known selection effect: the step filter drops about 30% of long traces, which
biases the set toward aircraft whose rates came only from ADS-B TC 19.

## Judge checks

- `python3 tools/autocollect/gate.py staging/adsblol_globe_history_adsb_vertical_rate_i16`:
  PASS, no warnings.
- Ran `verify.sh` myself: exit 0 after about 5.5 minutes, `failures: []`.
  - It re-derives all samples with the stdlib `tarfile` module, which is
    independent of the build's hand-written tar walker, and compares them byte for
    byte.
  - The totals match the manifest.
- `build.sh` and both Python scripts make no network calls; curl appears only in
  `download.sh`. No credentials anywhere.
- Bytes, inspected with `struct`:
  - Across all samples: 0 off-64 values. Per-sample zero fraction p50 0.159,
    p99 0.536; only 4 samples have ≥0.8 zeros. No duplicate SHA-256.
  - In 8 random samples, the series follow smooth climb profiles (+2,000 to
    +4,500 ft/min) and descent profiles (−700 to −2,500 ft/min).
  - The largest traces are dense loiter or long-flight traces, not constant
    emitters.
- Homogeneity scan of the first 4,000 trace members: 1,152 traces kept, of which
  822 are all barometric, 70 all GNSS and 260 mixed. The GNSS share of kept values
  is 11.0%. It is one documented field on one step, so this is acceptable.
- Rights:
  - Fetched the upstream README; it states ODbL.
  - Read the in-tar `README.txt`; it states ODbL plus the feeder CC0 waiver.
  - Confirmed the `.ab` digest on the GitHub expanded-assets release page.
- Novelty:
  - `novelty.py` found no URL matches and no downstream matches for
    adsb/readsb/vertical_rate.
  - Breadth keys: type, instrument and archive each match 0 existing families.
  - The `opensky_states` manifest has no vertical-rate series.
- Strict v2 (driver output):
  - STRONG: best_bf 4.6712, top op `zl.delta_int`, gap_pct −10.82.
  - Nearest family: `nist_ambench2022_ti64_photron_keyhole_xray_frames_u16`, at
    fdist 1.0008.
  - No redundant series, sibling clones, fill warnings or interleave warnings.
