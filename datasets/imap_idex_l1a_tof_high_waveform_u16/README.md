# IMAP IDEX L1A science events: high-gain TOF dust-impact waveforms (uint16)

Raw 10-bit ADC waveforms of the high-gain time-of-flight (TOF) channel of the
Interstellar Dust Experiment (IDEX) on NASA's IMAP (Sun-Earth L1, launched
2025-09-24). IDEX is a dust-impact ionization time-of-flight mass
spectrometer. Each triggered event records 8189 samples at 260 MS/s (about
31.5 µs) on each TOF channel. The values come from the Level-1A product
`imap_idex_l1a_sci-10days` of the IMAP Science Data Center (SDC). Each sample
is the `TOF_High` trace of one science event.

| | |
|---|---|
| Series | `tof_high_u16` (primary, `native_numeric`, uint16 LE, 10-bit codes 0..1023) |
| Natural record | one triggered science event (one L1A record), 8189 values = 16,378 bytes |
| Files | all 18 released sci-10days files, 2026-02-09..2026-08-07 (pinned 2026-12-20) |
| Download | 48,178,964 bytes (18 files) plus two license pages |
| Realized samples | 997 events, 8,164,433 values, 16,328,866 bytes (build 2026-12-20) |

## Source and access

- Query: `https://api.imap-mission.com/query?instrument=idex&data_level=l1a`.
  On 2026-12-20 it listed 46 files: 18 `sci-10days`, 18 `msg-10days`, and
  10 `catlst-10days`. Only `sci-10days` carries waveforms. Each start date had
  exactly one version (`v002.0003`..`v002.0011`).
- Download: `https://api.imap-mission.com/download/<file_path>` returns a 302 to
  a presigned public S3 URL that expires after 24 h. HEAD returns 403, so
  everything uses GET; `download.sh` always requests the API path with
  `curl -L`, so resumed runs get a fresh URL. `sources.tsv` pins the size and
  the S3 single-part MD5 ETag of each file.
- Minor versions change over time (`MODS`: major version 2 of 2026-09-14 added
  the classification flags). The pinned versions stay downloadable. A size or
  MD5 mismatch makes `download.sh` fail loudly; it never silently takes a
  newer file. `discover.sh` + `scripts/discover.py` regenerate `sources.tsv`
  (released sci-10days `.cdf`, highest version per start date, all windows).
  The sizes and ETags come from one-byte range GETs.

## License

The license is CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>): "Unless the data file is
marked with a restrictive notice or license, data that is provided from a
NASA-led mission including observations, engineering, calibration, and
auxiliary data are licensed as Creative Commons Zero. There are no
restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice; `idex.py`
  pins its exact text.
- The SPASE record of an IMAP MAG product lists `CC0-1.0`. This is supporting
  evidence only: no IDEX SPASE record exists yet.
- This is the same evidence chain as the accepted
  `imap_codice_hi_direct_event_ssd_energy_u16`.
- `download.sh` fetches both pages and checks the key text.

## Decode

The files are CDF v3 with the little-endian IBMPC encoding, row-major, with
per-variable GZIP compression (CPR type 5, level 6). `scripts/cdf3.py` is the
CDF reader of `imap_codice_hi_direct_event_ssd_energy_u16`, copied unchanged.

| variable | type / dims | role |
|---|---|---|
| `TOF_High` | CDF_INT8 [8189], FILLVAL -2^63, UNITS dN | emitted (narrowed to uint16) |
| `science_event_flag`, `pulser_flag`, `noise_capture_flag` | CDF_UINT1 | event selection |
| `dust_hit_flag`, `tof_high_saturation_flag`, `epoch` | CDF_UINT1 / TT2000 | index metadata only |

- A record is kept iff `science_event_flag == 1`, `pulser_flag == 0` and
  `noise_capture_flag == 0`.
- Pulser records are onboard calibration pulses with ~38 distinct values.
  Noise captures are baseline-only traces with ~20 distinct values.
- Kept waveforms must be within 0..1023 with no FILLVAL. Any violation is
  fatal. The values are then written unchanged as `<H`.
- `VAR_NOTES`: "Sampled at 260 Megasamples per second, with a 10-bit
  resolution". The file's VALIDMAX is 4096, but the observed values never
  exceed 1023, and uint16 is the smallest standard width for the native
  10-bit code.
- Output: `samples/<id>/tof_high_u16/<start_date>_r<rrrr>.u16`, files in
  chronological order and records in file order.
- Drops (counted per file, identical in build and verify): kept records whose
  epoch falls outside the file's 10-day window, and constant waveforms. Neither
  occurred in the probe files. Epochs must be unique across all files.

### Realized per-file counts (all 18 files)

No record was dropped as out-of-window or constant, and every science record
was kept (no file has a record flagged both science and pulser).

| file | version | records | science | pulser | noise | kept | with 1023 | dust_hit |
|---|---|---|---|---|---|---|---|---|
| 20260209 | v002.0003 | 19 | 9 | 5 | 5 | 9 | 3 | 2 |
| 20260219 | v002.0003 | 20 | 10 | 5 | 5 | 10 | 6 | 4 |
| 20260301 | v002.0003 | 20 | 10 | 5 | 5 | 10 | 7 | 6 |
| 20260311 | v002.0003 | 27 | 7 | 10 | 10 | 7 | 4 | 4 |
| 20260321 | v002.0003 | 33 | 22 | 7 | 4 | 22 | 4 | 1 |
| 20260331 | v002.0003 | 306 | 294 | 8 | 4 | 294 | 54 | 9 |
| 20260410 | v002.0003 | 25 | 15 | 5 | 5 | 15 | 9 | 4 |
| 20260420 | v002.0003 | 33 | 13 | 10 | 10 | 13 | 4 | 3 |
| 20260430 | v002.0003 | 26 | 16 | 5 | 5 | 16 | 7 | 3 |
| 20260510 | v002.0003 | 28 | 18 | 5 | 5 | 18 | 9 | 6 |
| 20260520 | v002.0003 | 28 | 18 | 5 | 5 | 18 | 7 | 6 |
| 20260530 | v002.0007 | 60 | 40 | 10 | 10 | 40 | 9 | 2 |
| 20260609 | v002.0011 | 36 | 26 | 5 | 5 | 26 | 4 | 3 |
| 20260619 | v002.0008 | 22 | 12 | 5 | 5 | 12 | 3 | 1 |
| 20260629 | v002.0010 | 67 | 57 | 5 | 5 | 57 | 9 | 6 |
| 20260709 | v002.0004 | 35 | 15 | 10 | 10 | 15 | 5 | 5 |
| 20260719 | v002.0006 | 21 | 11 | 5 | 5 | 11 | 5 | 4 |
| 20260729 | v002.0008 | 416 | 404 | 7 | 5 | 404 | 68 | 6 |
| total | | 1,222 | 997 | 117 | 108 | 997 | 217 | 75 |

- Kept values span 0..1023. The median per-event minimum is 503 and the mode
  is near 511-512.
- Per-event distinct values: median 37 (range 19-934).
- Mode share per event is at most 0.277.
- Volume is skewed by file: 20260331 and 20260729 hold 698 of the 997 events
  (70%). The other 16 files hold 7-57 events each.

## Verification

`verify.sh` runs `scripts/verify_samples.py`. That script has its own CDF
walker, uses the `gzip` module, and shares no code with the build. It:

- re-derives every event and checks it byte for byte against its sample;
- checks the per-file record / kept / drop counts against `ingest_stats.json`;
- checks epoch uniqueness across files;
- checks every index field, with min/max/distinct/1023 count/mode share taken
  from the stored uint16;
- rejects degenerate samples (one value, or mode share above 50%) and a
  degenerate series (fewer than 200 distinct values across a 50-sample
  spread);
- checks the floors and the manifest totals.

`scripts/selftest.py` runs first in all three scripts. It builds synthetic
CDFs where `TOF_High` spans 4 GZIP CVVRs under a nested VXR and a VXRnext
chain, with every flag combination present. It checks byte-exact output on
both paths and 8 rejection cases.

## Novelty and nearest families

- New source and instrument: no IDEX data is in `datasets/` or the registry.
  The only IMAP recipe is CoDICE-Hi SSD energy codes, a different instrument
  and quantity.
- Same modality at another width: `nasa_pds_stardust_cida_dust_tof_spectra_u8`
  (Stardust CIDA dust-impact TOF traces, 8-bit) and the downstream `cida_*_u8`
  families. This recipe is a different instrument with a 10-bit ADC at
  260 MS/s, in the 16-bit bucket. It is a new source, not a new modality.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, 2026-12-20): verdict OK,
  no clone. best_bf 4.42 (top op `zl.range_pack`), gap -0.31%. The nearest
  neighbour by features is `arxiv_cs_lg_author_count_u16` (fdist 0.240, d_bf
  0.107, c_top3 0.109), then `openalex_source_last_publication_year_u16`
  (fdist 0.339) and `fedreg_page_length_u16` (0.376). Every neighbour is far
  above the 0.15 fdist threshold. `rodare_gelbe_cebr3_pmt_waveform_u16`, the
  feared digitizer neighbour, is not among the nearest. No fill, interleave or
  sibling warnings.

## Homogeneity

One channel (TOF high gain), one ADC (10-bit dN), one sampling rate, fixed
8189-sample records, one instrument, one event class.

- `TOF_Mid` and `TOF_Low` record the same impact at lower gain (sibling
  clones). `TOF_Low` has only ~31 distinct values. Neither is emitted.
- `Target_High`, `Target_Low` and `Ion_Grid` are 12-bit, 512-sample channels:
  a different regime, below the 1,000-value median floor. They are not
  emitted.

## Caveats

- Most science triggers are baseline noise with small pulses. Only 217 of 997
  (22%) kept events show saturation, and few carry the SDC `dust_hit_flag`. This is
  the natural population; no amplitude selection is applied.
- The data are young (`ground_software_version` reads `0.0.0`; L1A
  generation date 2026-09-24). The population grows as new 10-day files are
  released.
- The SDC query API gives no file sizes or checksums. They come from the S3
  object headers (Content-Range, ETag) captured at discovery.
