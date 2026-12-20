# OOI CE01ISSM ZPLSC-C (ASL AZFP) 125 kHz echo counts uint16 development

## Outcome

Accepted `ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16` after one repair cycle.

The data are raw per-ping log-amplifier detector counts from the 125 kHz channel of the upward-looking ASL Environmental Sciences AZFP bio-acoustic sonar (OOI class ZPLSC-C, `CE01ISSM-MFD37-07-ZPLSCC000`). The sonar sits on the seafloor multi-function node of the OOI Coastal Endurance Oregon Inshore Surface Mooring, at about 25 m depth.

The recipe adds water-column backscatter from a new instrument line. The only other 16-bit family in this modality is `zenodo_polarfront_ek60_power_i16`, which is calibrated Simrad EK60 power from a different instrument, scale and archive. Strict v2 measures this family as STRONG: its nearest neighbour is `tr_ood:normalgl_rgb_u16`, at fdist 0.454.

The repair cycle dropped deployment R00018 (serial 55079). Its 125 kHz channel sat near the noise floor for the whole deployment: p01 8,900-9,356 and midwater p10 8,985-11,271, against p01 ≥ 13,783 and midwater p10 ≥ 23,353 in every other deployment.

## Source and rights

- Source: OOI raw-data archive, `https://rawdata.oceanobservatories.org/files/CE01ISSM/<deployment>/instrmts/dcl37/ZPLSC_sn<serial>/DATA/<YYYYMM>/<YYMMDDHH>.01A`, over anonymous HTTPS.
- Pins: OOI publishes no checksums. Each of the 109 files is pinned by size (5,117,760 B), nginx ETag, Last-Modified and SHA-256 in `sources.tsv`. download, build and verify all enforce the pins.
- Deployment windows: transcribed from the OOI asset-management sheet `deployment/CE01ISSM_Deploy.csv` into `deployments.tsv`.
- License: OOI Data Use Policy 1102-00010.
  - §4.1 says that all OOI data are publicly available free of charge, and grants use "for any legal and non-prohibited purpose whatsoever … to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy".
  - §3 brings all data produced by OOI infrastructure under the policy.
  - User Terms 1102-00020 require NSF/OOI acknowledgement; the manifest carries the citation.
  - Six accepted OOI raw-data recipes use the same terms.

## Shape and conversion

- **Natural record:** one hourly AZFP instrument file, holding 240 ping records of 21,324 bytes each (4 bursts of 60 pings, 3 s apart, at :05/:20/:35/:50).
- **Record layout:** a 124-byte big-endian header (flag 0xFD02), then 4 channel blocks of 2,650 big-endian u16 raw counts in board order.
- **Kept data:** only board/channel index 1, which the header pins to 125 kHz. It is written little-endian with pings in file order, giving shape [240 pings, 2,650 range bins of 1.17 cm].
- **Not emitted:** headers and the 38, 200 and 455 kHz channels, which are symmetric siblings.
- **Setting key:** every record must match it, or the recipe fails. The key covers dig_rate 64 kHz, 2,650 bins, 1 sample per bin, 1000 µs pulse, raw data_type 0, avg_pings 0, ping_period 3 s, burst 900 s, boards 0-3 and frequencies 38/125/200/455 kHz. The serial and timestamp must also match the file.
- **Excluded deployments:**
  - R00003, R00004 and R00019: ping period 2 s.
  - R00008: 250 bins on 200 kHz.
  - R00021: 2,640 bins.
  - R00018: degraded 125 kHz channel.
- **Selection:**
  - 120 grid slots are spaced evenly over 2,251 (day, deployment) pairs, with a 2-day margin at each deployment edge. The margin drops on-deck and in-air logging.
  - The target hour rotates as (7k+2) mod 24.
  - The 11 R00018 slots are dropped, leaving 109 files.
- **Quality guard:** a file is excluded if its saturation exceeds 30%, its median is below 16,000 or it has fewer than 1,000 distinct values. The guard is applied identically by build and verify and excluded 0 files.

## Accepted output

- Samples: 109 (R00005 7, R00006 11, R00007 9, R00009 9, R00010 11, R00011 3, R00012 4, R00013 2, R00014 9, R00015 10, R00016 9, R00017 9, R00020 10, R00022 6)
- Serials: 55075, 55076, 55078, 55096, 55097, 55132
- Instrument-clock span: 2016-05-29 02h .. 2025-09-11 19h; 4-5 files per hour of day; 4-15 files per calendar month
- Primary values: 69,324,000 (636,000 per sample)
- Primary bytes: 138,648,000
- Download: 557,835,840 bytes (109 files; 25% of each file is kept)
- Value range: 8,498 .. 65,535; per-file medians 32,089-45,800; saturation 2.76%-11.07% (mean 6.43%); 37-53k distinct values per file
- Aggregate SHA-256 of the samples, concatenated in index order: `031d52a00e05beb0480be9b5513f5e1c5f9cbb23954603bac7e9a45136b0c0a0`
- Strict v2: STRONG. best_bf 1.772 (top op `zl.delta_int`), gap_pct -5.21, nearest fdist 0.454; no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave `gate PASS` with no warnings.
- **Verify:** I ran `bash verify.sh` myself and got `verify ok samples=109 excluded=0 total_size_bytes=138648000`. The verifier is independent: it reads header fields at fixed offsets, swaps bytes per slice and compares byte-for-byte with the samples, the index and the manifest.
- **Selection:** I re-ran `scripts/select_files.py` on the 156 cached month listings. It reproduces exactly the 109 (deployment, filename) rows of `sources.tsv`.
- **Local build:** build.sh and the two build/verify Python scripts contain no network calls and read only pinned local downloads.
- **Bytes:** I decoded every sample with stdlib.
  - Per-deployment p01, median, midwater p10 and saturation are coherent across all 14 deployments.
  - Saturation sits at transducer ring-down (first ~7 bins) and at the sea-surface echo (bins ~2,100-2,250, i.e. ~25 m).
  - Midwater profiles are smooth.
  - The low-bit DNL pattern is the same across serials, so the lattice is shared and the codes are not widened.
  - Among the 26,160 pings, none is noise-only or mostly saturated, and none repeats within its file.
- **Headers:** I read raw headers from one file per deployment. They confirm the timing (4×60 pings per hour). The gain bytes vary at random and are not used for calibration; the measured levels confirm a single scale.
- **Rights:** I fetched the policy PDF (155,027 B), extracted its text with stdlib and read §4.1 verbatim. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py --terms ZPLSC AZFP zooplankton CE01ISSM echosounder bio-acoustic` returned no matches beyond generic "echosounder" hits.
  - `--url` crashes on a bracketed URL in an existing recipe (known tool bug). Grepping the manifests instead found no other recipe using CE01ISSM, ZPLSC or AZFP.
  - `--type/--instrument/--archive`: 0 recipes share the instrument line; the only 16-bit recipe of the same type is the EK60 power family.
- **Cosmetic nits (non-blocking):**
  - The `discover.sh` header comment has a duplicated fragment ("N_TARGET=120  # grid slots; … -> 109 rows slots over …").
  - The 11 R00018 files (~56 MB) remain unreferenced in the downloads directory.
