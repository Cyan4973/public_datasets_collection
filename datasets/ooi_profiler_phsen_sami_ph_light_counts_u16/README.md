# ooi_profiler_phsen_sami_ph_light_counts_u16

Raw photodiode light-intensity counts from the Sunburst Sensors SAMI-pH
spectrophotometric seawater pH sensor (OOI PHSEN-A). The counts come from a
12-bit ADC and are stored as native uint16. One sample is one eligible daily
raw port-agent file. It holds every checksum-valid type-0A pH record of that
day, in stream order, with shape `[records, 27, 4]`.

- 27 cycles: 4 blank cycles (seawater only), then 23 cycles during the
  meta-cresol purple indicator injection and mixing.
- 4 channels: 434 nm reference, 434 nm signal, 578 nm reference, 578 nm signal.

## Source

OOI Raw Data Archive, `https://rawdata.oceanobservatories.org/files/`. Six
PHSEN-A instruments on the Cabled Array:

| instrument | site / node | platform | pinned files |
|---|---|---|---|
| PHSENA101 | RS01SBPS/SF01A | Slope Base shallow profiler | 2,740 |
| PHSENA102 | RS01SBPS/PC01A | Slope Base 200 m platform | 4,203 |
| PHSENA106 | CE04OSPS/PC01B | Oregon Offshore 200 m platform | 2,732 |
| PHSENA108 | CE04OSPS/SF01B | Oregon Offshore shallow profiler | 2,508 |
| PHSENA301 | RS03AXPS/SF03A | Axial Base shallow profiler | 2,596 |
| PHSENA302 | RS03AXPS/PC03A | Axial Base 200 m platform | 3,591 |

That is 18,370 files (524,294,074 bytes), dated 2014-10-08 .. 2026-10-31.
PHSENH109 (another variant) and PCO2W (SAMI-CO2) are not included.

License: the OOI Data Use Policy 1102-00010, section 4.1, grants use "for
any legal and non-prohibited purpose whatsoever", including the right to
create derivative works and redistribute. Attribution is required (see
`manifest.toml`). These are the same terms as the three accepted OOI recipes.

## Record layout

The layout follows the OOI mi-instrument driver
(`mi/instrument/sunburst/sami2_ph/ooicore/driver.py`, `PHSEN_SAMPLE_REGEX`)
and Sunburst `calc_crc`:

```
'*' ID(2) LEN(2)=E7 TYPE(2)=0A TIME(8) START_THERM(4)
REF 16x4 hex | MEAS 92x4 hex | RESERVED(4) BATTERY(4) END_THERM(4) CHECKSUM(2)
```

`CHECKSUM = sum(bytes LEN..END_THERM) mod 256`. Only the REF and MEAS words
(108 per record) are kept.

## Containers

The archive uses three containers, and all of them are handled:

- Port-agent binary frames (most files): XOR checksum verified on every
  frame; type-1 payloads are concatenated, so records split across frames are
  reassembled. Text `<OOI-CMD>` echoes and `#### at` notes between frames are
  skipped.
- `<OOI-TS ... TS|XS>` text wrappers (2014-2017).
- Plain text (rare).

## Day eligibility (probed on 76 files: one per instrument-year)

The probe found three regimes besides normal operation. A whole day is
dropped in each case, never individual records, so no regimes are mixed:

- `above_12bit` (8/76): a failed or blocked channel reads about 0 and wraps
  to 65532-65535. These values are not 12-bit counts.
- `no_indicator_response` (14/76): the signal channels stay flat through all
  23 mixing cycles, which suggests the reagent ran out or the injection
  failed. The median indicator dip, `1 - min(mixing signal)/mean(blank
  signal)`, is bimodal: 0.55-0.97 on normal days and 0.00-0.05 on these days.
  The threshold is 0.30, required on both the 434 and 578 nm signal channels.
- `thin_day`: fewer than 12 records, or none (status-only files, restarts).
- `constant_channel` and `container_error` are guards that the probe never
  triggered. In the full build, `container_error` triggered on 39 files (see
  below) and `constant_channel` never triggered.

## Realized build (2026-11-30)

Of 18,370 pinned files, 13,022 are emitted (73,384,488 bytes, 36,692,244
values). Excluded: 3,748 `no_indicator_response`, 1,448 `above_12bit`,
113 `thin_day`, 39 `container_error`.

| instrument | samples |
|---|---|
| PHSENA101 | 1,653 |
| PHSENA102 | 3,787 |
| PHSENA106 | 1,504 |
| PHSENA108 | 1,718 |
| PHSENA301 | 1,806 |
| PHSENA302 | 2,554 |

- Records per sample: min 12, p10 24, median 24, p90 33, max 44. The median
  sample is 2,592 values (5,184 bytes).
- Values span 0..4027, with 3,979 distinct values and a mode share of 0.24%.
  Percentiles: 0.1% at 87, 1% at 201, 50% at 1994, 99% at 3643, 99.9% at 3698.
  - Values below 60 make up 0.04% (15,342), mostly on the 434 nm signal
    channel under strong indicator absorption. There are 3 zeros.
  - These are genuine in-range 12-bit readings and are kept unchanged.
- Entropy: order-0 is 11.44 bits; the same-channel cycle-to-cycle delta is
  6.72 bits.
- Compression on 300 random samples concatenated: zlib-9 0.73, xz-9 0.40.
- Full-population indicator dip (minimum over the two signal channels, for
  days that are not thin and not above 12 bits): 3,634 days at 0.00-0.05,
  about 60 days at 0.10-0.35, and the bulk at 0.50-0.90.
  The 0.30 threshold falls in that trough.
- `container_error` files (39, 0.2%) failed the container check on two
  downloads with byte-identical content (same SHA-256, pinned size and ETag),
  so the defect is in the archive. They are listed with the reason in
  `downloads/<id>/container_failures.tsv`:
  - 18 unframed files containing non-text bytes;
  - 13 with non-text bytes between port-agent frames;
  - 4 port-agent checksum mismatches;
  - 3 truncated headers;
  - 1 bad length.

  Most of them are restart or first-of-period files.

Instrument record clocks are reported in `ingest_stats.json` but not
enforced. Some deployments have a stuck clock while their light data look
normal.

## Scripts

- `discover.sh`: metadata only. Lists the year and month directories, runs
  `scripts/select_files.py`, HEADs each file, and writes `sources.tsv`.
- `download.sh`: fetches the missing files with a curl config (6 parallel
  transfers, retries, stall limit, no max-time). Each response's ETag must
  equal the pinned one. Pinned sizes and container integrity are checked,
  and every file is SHA-256 hashed into `download_plan.tsv`. Re-runs skip
  complete files.
- `build.sh`: runs `scripts/phsen.py selftest` (synthetic records in all
  three containers: split frames, corrupt and truncated records, fault and
  thin days), then `build`. Writes samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json` (per-file container, record counts,
  rejects, dips, clock offsets, exclusion reason).
- `verify.sh`: `scripts/verify_phsen.py` is a separate implementation (own
  deframer, text handling, record scanner and eligibility rules). It
  re-derives every sample byte for byte and checks the index fields, stray
  files, manifest totals, the global value range (<= 4095) and the mode share.

## Nearest local neighbours

- `ooi_ce04osps_optaa_acs_spectral_counts_u16`: OOI AC-S hyperspectral
  absorption/attenuation detector counts (84 wavelengths x 4 channels, 16-bit
  values in the thousands to tens of thousands). Same archive, different
  instrument and quantity.
- `ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8` and
  `ooi_rca_axial_botpt_nano_bottom_pressure_f64`: same archive, different
  widths and modalities.
