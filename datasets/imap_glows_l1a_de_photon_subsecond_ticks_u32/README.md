# IMAP GLOWS L1A direct events: per-photon sub-second clock ticks (uint32)

Integer arrival times, within the current GLOWS clock second, of individual
Lyman-alpha (121.6 nm) photons counted by GLOWS (GLObal solar Wind
Structure). GLOWS is the spinning (4 rpm), non-imaging, single-pixel helioglow
photometer on NASA's IMAP (Sun-Earth L1, launched 2025-09-24); it counts
photons with a channeltron and time-tags each one with a 2 MHz sub-second
clock. The values come from the Level-1A direct-event product
`imap_glows_l1a_de` of the IMAP Science Data Center (SDC). Each sample holds
all valid events of one spacecraft pointing (one "repointing" file).

| | |
|---|---|
| Series | `photon_subsecond_ticks_u32` (primary, `native_numeric`, uint32 LE, values 0..1,999,999) |
| Natural record | one L1A direct-event CDF per pointing |
| Pinned pointings | 22 (every 9th of the 199 released pointings 127..326, 2026-01-19..2026-07-26) |
| Events per pointing (probes) | ~6.2 M for a ~2,600-record pointing (~24.9 MB); 3.2 M for a short one; 39.1 M for the full-day pointing 140 (156.6 MB) |
| Download | 626,450,890 bytes (22 files, 10.3-127.1 MB) plus the query listing and two license pages |
| Realized primary output | 21 samples, 157,840,323 values, 631,361,292 bytes (pointing 303 dropped by the pointing policy) |

## Source and access

- Query: `https://api.imap-mission.com/query?instrument=glows&data_level=l1a&descriptor=de`.
  On 2026-12-21 it listed 504 released files, all major version 1 (minor
  versions `v001.0002`..`v001.0010`). They cover 199 pointings: repointing
  127..326, with 210 absent. Start dates run 2026-01-15..2026-07-31, and each
  pointing has a single start date.
- Download: `https://api.imap-mission.com/download/<file_path>` answers with a
  302 to a presigned public S3 URL that expires after 24 h. `download.sh`
  always requests the API path with `curl -L`, so resumed runs get a fresh URL.
  The presigned target refuses HEAD (403), so the liveness check is a one-byte
  range GET. The S3 object carries a single-part MD5 ETag (checked against
  `md5sum` of a probe file); `sources.tsv` pins that ETag together with the
  size.
- `discover.sh` + `scripts/discover.py` regenerate `sources.tsv`:
  - keep released `.cdf` files of major version 1;
  - take the highest minor version per repointing, so a pointing is never
    mixed across versions;
  - sort by repointing and keep every 9th, starting at index 4;
  - capture sizes and ETags with paced one-byte range GETs.

  `download.sh` does not run discovery. It checks the SHA-256 of `sources.tsv`
  (`257207f7...`). It does re-fetch the query listing (paced retries, valid
  JSON required) and requires every pinned file to still be listed with
  `released: true` and the pinned version. Newer minor versions are reported
  but not used.

## License

CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>): "Unless the data file is
marked with a restrictive notice or license, data that is provided from a
NASA-led mission including observations, engineering, calibration, and
auxiliary data are licensed as Creative Commons Zero. There are no
restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The SPASE record of an IMAP MAG product lists `CC0-1.0`. This is supporting
  evidence only: no SPASE record for GLOWS exists yet.
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice.
- `Acknowledgement` asks for a DOI-based citation and credit to the IMAP PI
  (D. J. McComas, Princeton, contract 80GSFC19C0027), and points to the "IMAP
  Rules-of-the-Road" in the IMAP CMAD. This is an attribution courtesy, recorded
  in the manifest citation, not a license restriction. `glows_de.py` pins both
  texts exactly, so a changed notice fails validation.
- The licensing basis is the same as for the accepted
  `imap_codice_hi_direct_event_ssd_energy_u16` and
  `imap_idex_l1a_tof_high_waveform_u16`.
- `download.sh` fetches the license page and the SPASE page and checks the key
  text.

## Decode

The files are CDF v3 with the little-endian IBMPC encoding, row-major, and
per-variable GZIP compression (CPR type 5, one CVVR per record).
`scripts/cdf3.py` is the accepted CDF reader of the CoDICE recipe, copied
unchanged. `glows_de.py` streams the `direct_events` CVVRs one block at a
time; the 127 MB pointing holds 2.4 GB of raw doubles, and the build peaks at
about 0.6 GB RSS.

Variables used:

| variable | type / dims | role |
|---|---|---|
| `direct_events` | CDF_DOUBLE [W, 4] per record (W = 3,354..6,441 in the probes) | component 1 emitted |
| `glows_sclk_last_pps` | CDF_DOUBLE | GLOWS second P at the PPS that opens the record |
| `hv_test_in_progress`, `pulse_test_in_progress`, `memory_error_detected`, `glows_time_on_pps_valid` | CDF_UINT1 | record policy |

The four components of `direct_events` are `seconds`, `subseconds`,
`impulse_length` and `multi_event`. One record holds the events of one PPS
interval:

- The first events have `seconds = P`, with sub-second ticks rising from the
  PPS tick (~124,600) to ≤ 1,999,999.
- When the GLOWS second rolls over, the events continue with `seconds = P + 1`
  and ticks rising from ~0 to just below the next PPS tick.
- Each record is padded to W rows with **all-zero rows** at the end. The
  declared `FILLVAL` 4294967295.0 never occurs in the probed files, and no
  event has `seconds = 0` (padding is unambiguous).

Output order is native. For each record (file order) and each event row
(stored order), the recipe emits `subseconds` as `<I` to
`samples/<id>/photon_subsecond_ticks_u32/<start_date>-repoint<NNNNN>.u32`.
Nothing is sorted or deduplicated.

### Record and pointing policy (identical in build and verify)

- **Padding**: the maximal trailing run of rows that are all 0.0 (or all
  FILLVAL, or all NaN) is stripped.
- **Record dropped** whole, counted by reason, if:
  - it has no events (`empty`);
  - a test or error flag is set, or the PPS time is invalid
    (`test_or_invalid_flag`). Pointing 127 (2026-01-15) has
    `hv_test_in_progress = 1` on every record and about half the normal event
    rate, so it is a channeltron HV test, not science data. It is not among the
    pinned pointings, but the policy would drop it.
  - a padding-like, NaN or FILLVAL row appears among the events
    (`fill_inside_events`);
  - an event has `seconds` ∉ {P, P+1} (`seconds_outside_pps_window`). In every
    probed science pointing about 5 records carry bursts of garbage `seconds`
    values (e.g. 386170966 or 8628741 instead of 523117401), which look like
    corrupted packet decodes. They hold 0.2-0.3% of the events.
  - (seconds, subseconds) decreases inside the record (`unsorted_events`).
- **Fatal**: a kept event whose `subseconds` is not an integer in
  [0, 2,000,000).
- **Pointing dropped** (recorded in `filtered/<id>/ingest_stats.json`) unless
  ≥ 90% of its records are kept and ≥ 100,000 events remain.

Probe results on 5 downloaded files (outside the pinned set except 140):

| pointing | records | kept | events emitted | drops |
|---|---|---|---|---|
| 127 (2026-01-15) | 1,474 | 0 | – (pointing dropped) | 1,474 HV-test |
| 137 (2026-01-25) | 1,593 | 1,591 | 3,162,857 | 2 seconds-window |
| 140 (2026-01-28, pinned) | 11,540 | 11,540 | 39,140,899 | 0 |
| 150 (2026-02-07) | 2,372 | 2,366 | 6,080,969 | 6 seconds-window |
| 227 (2026-04-23) | 2,700 | 2,695 | 6,257,704 | 5 seconds-window |
| 326 (2026-07-31) | 2,561 | 2,556 | 6,232,205 | 5 seconds-window |

Realized build (2026-12-21, 22 pinned pointings): 21 samples. 20 pointings
lost 0-4 records each to `seconds_outside_pps_window`. Pointing 213
(2026-04-09) lost 157 of 1,701 records to `test_or_invalid_flag` and was kept
(90.6%). Pointing 303 (2026-07-08) lost 165 of 1,524 records to
`test_or_invalid_flag` plus 1 to `seconds_outside_pps_window`; 1,358/1,524 =
89.1% < 90%, so the pointing was dropped as a whole. Per-sample sizes range from
12.6 MB (pointing 131) and 15.1 MB (pointing 213) to 156.6 MB (pointing 140); the
other 18 hold 22.9-25.2 MB.

## Verification

`verify.sh` runs `scripts/verify_samples.py`. That script has its own CDF
walker, uses the `gzip` module and `struct.iter_unpack`, and shares no code
with the build. It:

- re-derives every pointing and checks it byte for byte against the sample;
- checks that its pointing-drop reasons match the build's;
- checks every index field, with min/max/zero/distinct/decrease counts taken
  from the stored uint32;
- rejects degenerate samples (fewer than 100,000 distinct values, one value
  above 1%, max below 1,900,000, or fewer than 100 resets);
- checks the floors, the 1 GB cap and the manifest totals.

`scripts/selftest.py` runs first in all three scripts. It builds synthetic
GLOWS-shaped CDFs (2,400 records, about 120k events) whose `direct_events`
spans 4 GZIP CVVRs under a nested VXR and a VXRnext chain. It checks
byte-exact output on both paths, each of the 7 record-drop cases, FILLVAL
padding, and 9 rejection cases.

## Novelty and nearest families

- This is a new instrument. No GLOWS recipe, registry row or ledger entry
  exists. The only IMAP recipes are CoDICE-Hi SSD energies and IDEX TOF
  waveforms, which are 16-bit and different quantities.
- `photon_event_times` families: `mast_hst_cos_fuv_rawtag_photon_time_f32`
  holds float seconds; the others hold u64/f64 absolute time tags. None holds
  integer sub-second ticks that reset every second.
- Early Strict v2 probe (`strict_v2.py gate` on samples of pointings 227 and
  326, built by the recipe's logic):
  - verdict STRONG, best_bf 2.85, production gap -9.1%, mode_share 0;
  - nearest families by fdist: nd:h1_nevent 0.54,
    `pride_pxd087434_timstof_ms1_tof_index_u32` 0.555 (d_bf 0.13),
    metmuseum object ids 0.60;
  - the screener's suspected neighbour, the monotone Prophesee event
    timestamps, is not in the top 5.

## Caveats

- Width: the values need 21 bits, so the top byte of each uint32 is always 0.
  uint32 is the smallest standard container for this field. The only
  alternative, absolute 2 MHz tick times, would need 64 bits and would be a
  local derivation.
- The rate varies between pointings: pointing 140 is a full-day continuous
  direct-event pointing (11,540 PPS records over 24 h, ~3,400 events/s, a
  quarter of the output), while most pointings carry ~2,600 PPS records in
  bursts over ~16 h (~2,400 events/s). It is the same instrument, clock, field
  and generation process, so it is not a different regime, but sample sizes
  differ by up to 12x.
- The records dropped for `seconds_outside_pps_window` are the recipe's own
  consistency rule (event seconds must match the record's PPS second). The SDC
  does not flag these records.
- The data are young (ground software `1.0.38.post7` in the probed files).
  Newer minor versions may appear; the recipe pins the versions listed on
  2026-12-21.
