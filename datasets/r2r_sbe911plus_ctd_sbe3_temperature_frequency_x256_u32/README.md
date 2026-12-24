# R2R raw SBE 911plus CTD casts: primary SBE 3plus temperature frequency word (uint32)

The native 24-bit frequency count of the primary temperature sensor of
Sea-Bird SBE 911plus CTD systems. It is decoded from the raw 24 Hz `.hex`
cast files that U.S. research vessels deposit with the Rolling Deck to
Repository (R2R). Each sample holds one whole cast: the word `N` for every
scan, in scan order, as little-endian `uint32`. The sensor frequency is
`F = N / 256` Hz.

## Material

- **Instrument line:** an SBE 9plus underwater unit with an SBE 11plus V2
  deck unit. The deck unit measures up to five sensor frequencies per scan
  and writes each one as a 3-byte word (`F = b0*256 + b1 + b2/256`). The
  recipe keeps only the word that the cast's own `.XMLCON` assigns to the
  **primary temperature sensor**: the lowest `<Sensor index>` in 0-4 whose
  element is `<TemperatureSensor>`. The channel is never chosen by word
  position alone.
- **Excluded:** conductivity (SBE 4), the Digiquartz pressure word, the
  secondary T/C words, the 12-bit voltage channels and the appended
  NMEA/scan-time fields. Secondary T would be a sibling clone, and
  conductivity frequency x256 is already the representation used by
  `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32`.
- **Physics:** the SBE 3plus is a Wien-bridge oscillator whose frequency
  rises with temperature. Calibrated SBE 3plus units run at about 2.0-3.4 kHz
  at 0 deg C and about 5.5 kHz at 30 deg C. With the cast's XMLCON
  coefficients, `T = 1/(g + h L + i L^2 + j L^3) - 273.15`, where
  `L = ln(f0/F)`. That conversion is used only for the sanity window; the
  emitted value is the raw word.
- **Natural record:** one `.hex` cast file covering the deck/surface soak,
  the downcast and the upcast at 24 scans/s.

## Departure from the screener's suggested value window

The screener suggested a sanity range of about 1.9M-3.6M (7-14 kHz x 256),
based on one probe of bag AE1727. That bag carries an R/V Okeanos Explorer
sensor, serial 0876. The probe census of 2026-12-23 (first `.XMLCON` of 127
permissive bags) shows two distinct regimes:

| Regime | Primary sensors (of 120 parsed) | Frequency at 0 deg C | Typical words |
| --- | --- | --- | --- |
| SBE 3plus band | 98 | 2.0-3.4 kHz | ~0.75M-1.5M |
| High-frequency SBE 3 units, serials 0876/1369/1371/1457/1605 | 22 | 6.1-6.8 kHz | ~1.7M-3.0M |

The second regime is found on Explorer, Oceanus, Palmer and Thompson.

The two regimes differ by about 2x in both value level and Hz per deg C.
Mixing them would bundle two scales into one family. The recipe therefore
keeps the **majority SBE 3plus-band regime** and drops the minority regime
by a per-cast gate: the sensor's own XMLCON coefficients must place 0 deg C
between 2.0 and 4.5 kHz. Choosing the minority regime instead would leave
about 22 bags dominated by one vessel (Explorer).

The screener's intent, a per-cast sanity range, is kept but made physical:
- every cast is checked against `-3..45 deg C` using its own coefficients;
- every value is < 2^24 by construction;
- flat, stuck and short casts are rejected.

## Scope and selection (`discover.sh`, 2026-12-23)

1. The R2R fileset API (`device_type=ctd`) lists 4,025 filesets. 1,402 of
   them are bagged raw SBE 911plus filesets (format 100073) with a 40-800 MB
   payload that are **not** among the 31 filesets of
   `r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16`.
2. 1,401 redirect with HTTP 303. 423 of those go to the R2R Globus tarball;
   the rest go to NCEI accession pages and are skipped.
3. All 423 64 KB heads returned gzip. 145 declare PDM or CC0 and pass the
   model, format, raw-process and identity checks. 277 declare CC BY-NC-SA
   3.0 US and are excluded, and 1 had incomplete tag files.
4. 127 permissive bags in the 8-150 MB tarball window have their first
   `.XMLCON` and first `.hex` within the first 30 MB of tar stream. Those
   prefixes were streamed. 90 pass the screen:
   - unsuppressed frequency channels and no deck-unit averaging;
   - SBE 3plus band;
   - first cast at most 1% outside the physical window.
5. Bags with fewer than 5 non-test `.hex` files (from `file-info.txt`) are
   skipped. RR1303, for example, holds only deck tests and test casts.
6. From each vessel, sorted by departure date, the earliest and latest
   eligible bags are kept (both when only two exist). This spreads the
   selection over years.

The result is **31 bags, 16 vessels, 2011-2026**, totalling 1,302,212,482
tar.gz bytes:

| Vessel | Cruises |
| --- | --- |
| Armstrong | AR45, AR100 |
| Atlantis | AT50-12, AT53-02 |
| Okeanos Explorer | AE1932, AE2605 (SBE 3plus serials 6114/6116) |
| Falkor | FK005C, FK190612 |
| Falkor (too) | FKt250922, FKt260303 |
| Healy | HLY1902, HLY2201 |
| Hugh R. Sharp | HRS2506, HRS2609 |
| Kilo Moana | KM2308, KM2604 |
| Melville | MV1102, MV1104 |
| Oceanus | OC1708A, OC1808C |
| Pelican | PE20-17 |
| Revelle | RR1317, RR2004 |
| Sikuliaq | SKQ201813S, SKQ202115S |
| Sally Ride | SR1907, SR2609 |
| Thompson | TN382, TN409 |
| Walton Smith | WS22072, WS25130 |

`file-info.txt` lists about 1,360 non-test `.hex` files, about 6.9 GB of hex.

**Realized build (2026-12-23):** 1,389 casts kept from 31 bags and 16
vessels, 82,143,950 values, 328,575,800 primary bytes. Casts run from 1,008
to 638,029 scans, median 35,502. The per-cast 0.5th-99.5th percentile words
fall within 539,720-1,580,852. Dropped casts, with the reason for each, are
listed in `filtered/.../cast_decisions.tsv`:

| Reason | Casts |
| --- | --- |
| flat span under 2,560 counts | 57 |
| file name contains "test" | 44 |
| fewer than 500 distinct words | 15 |
| fewer than 1,000 scans | 11 |
| duplicate of an earlier cast | 3 |
| frequency channels suppressed | 1 |
| header bytes/scan differs from XMLCON | 1 |
| stuck word | 1 |
| sensor outside the SBE 3plus band | 1 |

**Glitch scans:** 2,053 of the 82.1M scans (0.0025%) fall outside the
physical -3..45 deg C window. They sit in 134 casts, at most 0.39% of any
one cast, mostly in MV1104 (1,449) and RR1317 (431). Most are isolated zero
words (118 casts contain a zero word); the largest is 5,692,131. They are
the deck unit's own output and are kept unchanged. Each cast's count is in
the index field `out_of_window_scans`.

**Disjointness from the fluorometer recipe:** none of the 31 fileset ids,
and none of the 31 cruise ids, appears in
`datasets/r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16/sources.tsv`.
This was checked on 2026-12-23. `scripts/download_check.py` also hard-codes
that recipe's 31 fileset ids and fails if any is ever pinned here. So this
recipe never reads the same `.hex` files at another column.

`sources.tsv` pins these values for each bag:

- URL and Content-Length
- departure date
- `Payload-Oxum`
- md5 of `tagmanifest-md5.txt`, which pins `bag-info.txt`, `file-info.txt`
  and `manifest-md5.txt`, and so the md5 of every payload member
- license string

## License

The license is set per fileset in each bag's `bag-info.txt`. Only bags that
declare one of these are pinned:
- `R2R-License: Creative Commons - Public Domain Mark 1.0` (18 bags);
- a CC0 1.0 dedication (13 bags).

`download.sh` checks `bag-info.txt` from a 64 KB range GET before each
fetch. Non-gzip bodies (Globus staging or HTML error pages) are retried up
to 5 times with backoff, then fail. The license is checked again from the
full bag. Citation: the fileset DOI `10.7284/<fileset_id>`.

## Decode

SBE 911plus `.hex` scan layout (Seasoft manual):

1. 5 frequency words of 3 bytes each
2. 4 voltage words of 3 bytes each, unless `VoltageWordsSuppressed`
3. optional fields, each present only when its XMLCON flag is set:
   - surface PAR (3 bytes)
   - NMEA position (7 bytes)
   - NMEA depth (3 bytes)
   - NMEA time (4 bytes)
4. pressure temperature, status and modulo (3 bytes)
5. optional scan time (4 bytes)

For primary-T channel `k`, the word is the 3 bytes at offset `3k`, read
big-endian (`N = b0<<16 | b1<<8 | b2`). Each cast's expected bytes-per-scan
is computed from its XMLCON flags and must equal the `.hex` header's
`* Number of Bytes Per Scan`. Every data line must have exactly that length
and contain only hex digits.

Casts are dropped, with the reason recorded in
`filtered/<id>/cast_decisions.tsv`, when:

- the file stem contains `test`;
- there is no same-stem `.XMLCON`, or there are two differing ones;
- the configuration is not `SBE 911plus/917plus CTD`, the frequency
  channels are suppressed, or `ScansToAverage != 1`;
- no `TemperatureSensor` sits on a frequency channel, or its G-J
  coefficients are missing;
- the sensor is outside the SBE 3plus band (frequency at 0 deg C outside
  2.0-4.5 kHz);
- the bytes-per-scan values do not match;
- more than 1% of data lines are malformed;
- it has fewer than 1,000 scans;
- more than 1% of scans fall outside `-3..45 deg C` (this also catches an
  XMLCON that does not describe the sensor actually wired: OC1802A-OC1804A
  carry a 3plus XMLCON but high-frequency words);
- the 0.5th-99.5th percentile span is under 2,560 counts (10 Hz, about
  0.15 deg C), meaning flat or deck-only;
- it has fewer than 500 distinct words;
- one word covers 10% or more of scans, or one word repeats for 240 or
  more consecutive scans (10 s), meaning a stuck or unplugged channel;
- it is byte-identical to an earlier kept cast.

In real casts the longest identical run is at most about 21 scans and the
top share at most about 5% (probe census).

Glitch scans (at most 1% of a cast) are kept unchanged and counted as
`out_of_window_scans` in the index. Nothing is clipped.

## Scripts

- `download.sh`: runs the license gate (with retry on non-gzip bodies),
  then a resumable curl (`-C -`, `--speed-limit 1024 --speed-time 120`, no
  `--max-time`). It then checks the exact size and the gzip magic, and runs
  full gzip+tar+BagIt md5 validation (`scripts/download_check.py`).
- `build.sh`: runs `scripts/t_build.py`. It streams the tarballs in two
  passes (XMLCONs, then `.hex`) and parses with ElementTree and
  `bytes.fromhex`. The physical window is obtained by bisection of the SBE 3
  equation (`scripts/sbe911_config.py`).
- `verify.sh`: runs `scripts/t_verify.py`, an independent re-derivation. It
  uses a regex XMLCON reader, hex-substring decoding, a direct per-word
  temperature evaluation and a band test by sign at 2.0/4.5 kHz. It checks:
  - exact bytes and the kept-cast set and order
  - the index and the manifest totals
  - the floors
  - the range (< 2^24)
  - degeneracy and duplicates
- `discover.sh` and `scripts/discover.py`: document how `sources.tsv` was
  resolved. They are not on the build path.

Self-tests (2026-12-23, under `/tmp/autocollect/`) all passed:

- **Synthetic BagIt bag** with 11 casts, built from real SBE 3plus
  coefficients. It covered:
  - primary T on channel 3 with index 0 a ConductivitySensor;
  - suppressed voltage words;
  - NMEA position and scan time appended;
  - a malformed line;
  - a `decktest` cast, a flat cast, a stuck 300-scan run, 1.5% glitches
    (dropped) and 0.5% glitches (kept);
  - a high-frequency-band sensor, an averaged configuration, a short cast
    and a duplicate.

  All decisions were as designed, the kept words matched ground truth
  byte-exact, verify passed, and a one-bit tamper made verify fail.
- **Two real bags** (PE20-17, TN409; 34 `.hex`) passed BagIt validation.
  Build kept 33 casts (1 `Dectest` dropped; 1,022,584 words, 0.64M-1.43M,
  including 1 retained glitch scan) and verify passed. Delta entropy was
  4.5-7.5 bits/scan and zlib ratio 2.6-4.0x.

## Novelty and caveats

- **Nearest accepted families:**
  - `r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16`: same archive and file
    type, but different bags and cruises, a different channel (12-bit
    voltage A/D) and a different width.
  - `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32`: 1 Hz SBE 16plus on
    a cabled profiler. Its `ctdpf_conductivity_freq_x256_u32` has the same
    F x 256 encoding, and `ctdpf_temperature_adc_counts_u32` is a thermistor
    A/D, not a frequency.

  This recipe is labelled **new content in a known modality**
  (`ctd_raw_sensor_counts`), not a new modality.
- **zlsim (Strict v2, run on the realized build, 2026-12-23):** the verdict
  is OK, with no redundant series. The thresholds are fdist 0.15, d_bf 0.05
  and c_top3 0.10. The selection was not tuned to get this result.

  | Nearest family | fdist | d_bf | c_top3 |
  | --- | --- | --- | --- |
  | OOI `ctdpf_temperature_adc_counts_u32` | 0.188 | 0.187 | 0.224 |
  | OOI `ctdpf_pressure_adc_counts_u32` | 0.287 | 0.032 | 0.271 |
  | OOI `ctdpf_conductivity_freq_x256_u32` | 0.344 | 0.150 | 0.168 |

  The OOI temperature ADC family is statistically the closest, but it is
  not compression-equivalent: its best ratio is 4.44, against this recipe's
  own 5.36. The OOI pressure family compresses about as well (d_bf 0.03),
  but its features are far apart.
- **Width honesty:** the values use 24 of 32 bits. The upper byte is always
  zero, as in the accepted OOI 24-bit-in-u32 family. uint32 is the smallest
  standard width that holds the native 24-bit word.
- **Coverage gap:** discovery screened only each bag's first `.XMLCON` and
  first cast. Build checks every cast's own `.XMLCON`, so mixed-sensor bags
  lose only the off-band casts.
- `manifest.toml` `sample_count` (1,389) and `total_size_bytes`
  (328,575,800) match the realized build, and verify.sh checks them.
