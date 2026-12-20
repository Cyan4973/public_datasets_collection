# OOI Coastal Endurance SUNA V2 (NUTNR-B) raw UV light-frame spectra, uint16

Raw spectrometer counts of the Sea-Bird/Satlantic SUNA V2 in-situ UV nitrate
analyzer (OOI NUTNR-B) on the near-surface instrument frames (~7 m) of the
six OOI Coastal Endurance surface moorings: CE01ISSM and CE06ISSM (inshore),
CE02SHSM and CE07SHSM (shelf), CE04OSSM and CE09OSSM (offshore), 2017-2026.

Every SUNA light frame (`SATSLF`) carries the 256 pixel counts of its UV
spectrometer (~190-370 nm) after the deuterium lamp beam crosses the seawater
path. A sample is one instrument-day log: all valid light frames of that day,
`[frames, 256]` uint16 little-endian, frames in time order.

## Source

- Archive: <https://rawdata.oceanobservatories.org/files/> (anonymous HTTPS)
- Files: `/files/<SITE>/D000NN/[cg_data/]dclNN/nutnr/<YYYYMMDD>.nutnr.log`,
  the telemetered data-concentrator (DCL) logs, one per UTC day.
- License: OOI Data Use Policy 1102-00010 (section 4.1: use, derivative
  works, publish, distribute, copy), with the NSF/OOI acknowledgement required
  by the User Terms 1102-00020. These are the same terms as the accepted OOI
  recipes (`ooi_ce04osps_optaa_acs_spectral_counts_u16`,
  `ooi_profiler_phsen_sami_ph_light_counts_u16`, ...).
- Acknowledgement: Ocean Observatories Initiative (OOI), funded by the U.S.
  National Science Foundation.

## Breadth check (build phase, 2026-12-20)

`zlsim.py gate` (Strict v2) on the full 599-sample output gave verdict OK, with
no redundant series and no sibling clones. The nearest family is
`tr_ood:venere_nir_hsi_detector_u16` (fdist 0.324; best compression factor
1.33 vs 2.00 here). Next are `tr_train:sdd_feat` (0.347) and
`tr_ood:siemens_full_dose_projection_view_u16` (0.371). The best operator is
`zl.delta_int`, with a factor of 2.00 against a production geomean of 1.86
(gap −6.87%). The OOI OPTAA and PHSEN count families are not among the five
nearest.

## Selection (`discover.sh`, `scripts/select_files.py`; resolved 2026-12-20)

The crawl found 20,223 nutnr daily logs (12.2 GB) in 123 deployment directories.
I range-probed one log per deployment. The early deployments hold ISUS frames:
`SATNLC`/`SATNDC` 8-field concentration frames, then 277-field `SATNLF` full
frames. These belong to a different instrument and are excluded. From these
deployments on, the logs hold SUNA V2 `SATSLF` 286-field frames:
CE01ISSM D00008, CE02SHSM D00007, CE04OSSM D00006, CE06ISSM D00008,
CE07SHSM D00007, CE09OSSM D00007. This leaves 15,038 eligible logs (listed
size >= 20K, dates 2017-01-01 .. 2026-12-15). The recipe keeps every 25th log
of each deployment directory (position i % 25 == 12): **601 logs, 446,371,181
bytes, 85 deployments, ~100 per site**, 13 rotating SUNA serial numbers
(1056-1061, 1115, 1127-1129, 1164, 1167, 1183). Each log is pinned by size
and ETag in `sources.tsv`.

## Frame decode

A DCL line is `YYYY/MM/DD HH:MM:SS.mmm SATSLF<SN>,<286 fields>`. The 0-based
fields after the comma split are:

| index | content |
|---|---|
| 0 | `SATSLF` + serial |
| 1-2 | date YYYYDDD, decimal hours |
| 3-7 | nitrate uM, nitrate mg/L, A254, A350, bromide |
| 8-10 | spectral average, dark value, integration-time factor (observed 1) |
| **11-266** | **256 spectrometer channel counts (emitted)** |
| 267-284 | temperatures, humidity, voltages, currents, fit diagnostics, blanks |
| 285 | checksum = (-sum of frame bytes from `S` through the last comma) mod 256 |

The checksum rule was confirmed on every probed frame (1,534 frames from four
logs). A frame is accepted only when it has the DCL prefix, exactly 286
fields, a valid checksum, and 256 plain decimal channel values <= 65535.
Channel floors sit at the dark level (~590-850 counts) and peaks reach ~61k.
Near-cutoff channels are not clipped. Dark frames (`SATSDF`), ISUS frames,
truncated or merged lines (for example logger-tagged echoes
`[nutnr:DLOGP7]:SATSLF...`), and all scalars are dropped. A log with fewer
than 12 accepted frames, or with fewer than 256 distinct values (lamp failure,
dark level only), is not emitted. Per-log yields and rejection reasons
are written to the build log and `filtered/<id>/ingest_stats.json`.

Frames per log depend on the site schedule: about 60-110 at the inshore
moorings and 300-768 at the shelf and offshore moorings. Realized build: 599 of
the 601 pinned logs emitted, 260,302 light frames, frames per log 18..768
(median 576, p10 72, p90 672), stored values 524..63,993, **133,274,624 bytes**
of primary output (0.30 of the downloaded bytes). Two logs are excluded as
`dark_level_only` (lamp failure: every light frame sits at the dark level,
< 256 distinct values): CE06ISSM D00008 2018-08-12 and CE06ISSM D00021
2025-09-13. About 18 other logs contain some dark-level light frames (lamp
dropouts, heavy fouling, e.g. CE07SHSM D00016 2023-09-18 peaks at 2,028
counts); those are real instrument output and are kept unchanged. The only
rejections were 58 non-DCL-prefixed lines, logger-tagged `[nutnr:DLOGP*]` echo lines, all truncated
(< 286 fields).

## Scripts

- `discover.sh`: metadata-only crawl, selection and HEAD pinning. Writes `sources.tsv`.
- `download.sh`: curl, 6 parallel transfers, stall-based timeouts, ETag
  capture, size and semantic checks, SHA-256 into `download_plan.tsv`.
- `build.sh`: runs `scripts/nutnr.py selftest`, then `build`.
- `verify.sh`: `scripts/verify_nutnr.py` re-derives every sample with an
  independent whole-file regex parser and compares the bytes. It also checks
  the index fields, eligibility, manifest totals, degeneracy (identical frames,
  too few distinct values) and the floors.
