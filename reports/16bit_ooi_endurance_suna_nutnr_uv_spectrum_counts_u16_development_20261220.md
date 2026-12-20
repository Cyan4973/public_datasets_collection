# OOI Coastal Endurance SUNA V2 (NUTNR-B) UV light-frame spectrum uint16 development

## Outcome

Accepted `ooi_endurance_suna_nutnr_uv_spectrum_counts_u16`. It holds the raw spectrometer counts of the Sea-Bird/Satlantic SUNA V2 in-situ UV nitrate analyzer (OOI NUTNR-B) on the near-surface instrument frames of the six OOI Coastal Endurance surface moorings: CE01ISSM, CE02SHSM, CE04OSSM, CE06ISSM, CE07SHSM and CE09OSSM.

This is the first SUNA/NUTNR family in the corpus. Each light frame is the 256-pixel UV spectrum (~190–370 nm) of a deuterium lamp after an open seawater path. The OOI families already in the corpus measure other instruments and spectral regimes:
- OPTAA AC-S absorption/attenuation counts
- PHSEN SAMI-pH photodiode counts
- SPKIR irradiance counts

Novelty is labelled `new_content_same_modality`, because 16-bit spectrometer-count families already exist.

## Source and rights

- Source: OOI Raw Data Archive, `https://rawdata.oceanobservatories.org/files/<SITE>/D000NN/[cg_data/]dclNN/nutnr/<YYYYMMDD>.nutnr.log`, over anonymous HTTPS.
- Selection: `discover.sh` crawled 20,223 nutnr logs (12.2 GB). 15,038 logs are SUNA-era and eligible (size at least 20K, dates 2017-01-01..2026-12-15). Every 25th log per deployment directory (position i % 25 == 12) gives 601 pinned logs, 446,371,181 bytes.
- Integrity: OOI publishes no checksums. Each file is pinned by size and ETag in `sources.tsv`, and self-hashed with SHA-256 into `download_plan.tsv` (all 601 `ok`).
- License: OOI Data Use Policy 1102-00010 v2-00, section 4.1. It grants the right "to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy" all OOI data. User Terms 1102-00020 add the NSF/OOI acknowledgement. The policy PDF is the same file (sha256 `52dc5db1…990d2`) as in the 8 accepted OOI recipes.

## Shape and conversion

- Natural record: one instrument-day DCL log. Sample shape is `[light frames, 256 channels]`, uint16 little-endian, frames in log order.
- Frame acceptance:
  - the 24-character DCL timestamp immediately before `SATSLF<SN>`;
  - exactly 286 comma fields;
  - checksum = (−Σ bytes from 'S' through the last comma) mod 256;
  - field 1 a 7-digit date and field 10 (integration factor) an integer;
  - channels (0-based fields 11..266) plain decimals ≤ 65535.
- Values are written unchanged: no dark subtraction, scaling or clipping.
- Dropped: scalars (nitrate, absorbances, spectral average, dark value, temperatures, voltages, fit diagnostics), timestamps and logger text.
- Rejected lines: 57 SATSLF lines, all truncated `[nutnr:DLOGP7]:` logger echoes. The README says 58.
- Eligibility: at least 12 accepted frames and at least 256 distinct values per log. Two lamp-failure logs are excluded as `dark_level_only`: CE06ISSM D00008 2018-08-12 and CE06ISSM D00021 2025-09-13.

## Accepted output

- Pinned logs: 601; emitted samples: 599 (2 excluded `dark_level_only`).
- Sites: CE01ISSM 97, CE02SHSM 105, CE04OSSM 100, CE06ISSM 92, CE07SHSM 101, CE09OSSM 104.
- Deployments: 85; SUNA serials: 13 (1056–1061, 1115, 1127–1129, 1164, 1167, 1183).
- File dates: 2017-10-24 .. 2026-12-05.
- Light frames: 260,302. Frames per sample: min 18, p10 72, median 576, p90 672, max 768.
- Primary values: 66,637,312. Primary bytes: 133,274,624.
- Sample size: 4,608 / 147,456 / 196,608 values (min / median / max).
- Stored range: 524 .. 63,993 counts.
- Aggregate decoded SHA-256 (index order): `d007445b3035027069b51585775e614a601449879c6eee75b47c55daeff8cb1c`.
- Strict v2: OK.
  - Nearest family: `tr_ood:venere_nir_hsi_detector_u16` (fdist 0.324, d_bf 0.41, c_top3 0.417).
  - Best operator: `zl.delta_int`, factor 2.00 against a production geomean of 1.86 (gap −6.87%).
  - No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: `verify_ok samples=599 bytes=133274624 values=66637312 median_values=147456 min=524 max=63993 sites=6 deployments=85`. It re-derives every sample byte for byte with an independent regex parser.
- `build.sh` / `verify.sh`: local files only. No network calls and no credentials in any script.
- Bytes, struct-decoded on 12 evenly spaced samples and a full scan of all 599:
  - dark floor ~700–900 counts and lamp-spectrum channel medians;
  - 0 duplicate frames and 0 duplicate samples;
  - lag-256 |Δ| (9–477) well below lag-1 |Δ| (430–650);
  - integration factor `1` in all 260,434 decoded frames, and firmware 2.5.1 in every banner.
- Channel alignment: on random raw frames, the mean of channels 11..266 is within ~0.3% of the instrument's spectral-average field. Channel 1 is about the dark value, and field 267 is a temperature.
- Low-signal tail: 0.98% of frames peak below 3,000 counts. They sit mostly in 8 logs (1.39 MB) with lamp dropout or biofouling, for example CE07SHSM D00016 2023-09-18 with a peak of 2,028. They are the same quantity and kept unchanged; acceptable.
- Rejected lines: all 57 are truncated logger echoes, and no line holds merged frames.
- License: I fetched the PDF myself (155,027 bytes, matching sha256) and read the section 4.1 grant from stdlib-extracted text.
- Novelty:
  - `novelty.py --terms nutnr suna SATSLF nitrate`: only the candidate and unrelated substrings; no registry or downstream hits.
  - `--type`, `--instrument`: 0 matches.
  - `--archive ooi_rawdata`: none of the listed families are NUTNR.
  - `--url` crashes in the tool's stored-URL normalizer (`Invalid IPv6 URL`). Grepping the manifests instead finds no recipe on nutnr paths.
