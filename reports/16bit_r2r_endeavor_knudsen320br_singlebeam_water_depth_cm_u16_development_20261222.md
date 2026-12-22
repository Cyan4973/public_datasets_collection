# R2R R/V Endeavor Knudsen 320B/R singlebeam water depth uint16 development

## Outcome

Accepted `r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16`. It holds the along-track water depth below the transducer from R/V Endeavor's Knudsen Chirp 320B/R echosounder, 12 kHz channel. The NOAA Shipboard Computer System logs each reading as a `$PKEL99` sentence. The recipe stores them as exact integer centimetres in little-endian uint16.

This is the first echosounder water-depth time series in the corpus, locally or downstream. The R2R archive already supplies seven accepted recipes (Endeavor gyro heading and speed log, Sally Ride winch tension and roll, SBE911 fluorometer A/D, SeaSPY magnetometer, Sikuliaq gravimeter). All of them use other devices, so this is a new quantity, not a new source or modality. The nearest bathymetry family is the EM300 swath D-datagram soundings (`ncei_tn188_em300_d_datagram_depth_soundings_u16`), one across-track snapshot per ping. The downstream `ek60_ping_channel_power_i16` is water-column backscatter power.

## Source and rights

- Source: the R2R fileset API `https://service.rvdata.us/api/fileset/?device_type=singlebeam`, which listed 3,204 filesets on 2026-12-22.
  - 171 of them are R/V Endeavor "Knudsen 320B/R" raw filesets in format 100171.
- Excluded, 67 bags (`skipped.tsv`):
  - 34 are not online;
  - 4 are CC BY-NC-SA (EN473, EN478, EN492, EN505);
  - 16 are pre-2013 whole-cruise legacy layouts;
  - 12 use another configuration (sound speed 1455/1472/1488/1525/1536, or draft 6.00);
  - EN694 is too small for the head probe and uses sound speed 1488 anyway.
- Pinned: 104 BagIt bags, EN566 (2015-09) to EN735 (2025-08), 362,958,793 tar.gz bytes, 853 payload members. Each service URL 303-redirects to the R2R Globus HTTPS endpoint.
- Integrity: the exact Content-Length of each bag, plus the size and md5 of every member (from `file-info.txt`) and the tag-manifest md5s.
- License, per bag in `bag-info.txt`:
  - 95 bags: `R2R-License: Creative Commons - Public Domain Mark 1.0`;
  - 9 bags: `Creative Commons - Public Domain Dedication CC0 1.0 Universal` (EN697A/B/C, EN723, EN725, EN727, EN730, EN734, EN735).
- download.sh checks the license before and after each fetch, and build.sh and verify.sh check it again. They fail closed on any other string.
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`).

## Shape and conversion

- Natural record: one SCS log file, `data/SingleBeam-Knudsen-PKEL99_YYYYMMDD-hhmmss.Raw`, normally one UTC day. The ping rate depends on depth, from about 10 Hz on the shelf to one ping every few seconds on the slope.
- Line filter: 12 comma fields with `$PKEL99`. The HF slot is either empty or another `<n.n>kHz` channel, which is never emitted. The 12 kHz slot must read `12.0kHz`, draft `5.00`, sound speed `1500`, flag `0`, and the depth must be `digits.dd` other than 0.00.
- Skipped and counted, not filled:
  - 2,518,549 flag-1 no-detect rows;
  - 1,104,577 HF-only lines.
- Value: `int(whole)*100 + int(dd)`, integer arithmetic only. Rows stay in file order, with no resampling, clipping or de-duplication.
- Whole-file drops:
  - any config-mismatch line;
  - more than 1% rejected lines;
  - any kept value above 65,535 cm (the uint16 overflow rule);
  - fewer than 1,000 values;
  - a constant file;
  - one value holding at least 80% of the file;
  - a timestamp overlap with a larger kept member of the same date (none occurred).

## Accepted output

- Source members parsed: 853 (61,226,231 non-empty lines)
- Members dropped: 534
  - 430 over uint16: 404 genuine deep transits with more than 200 values above 655.35 m, 7 with 31-200 such values, and 19 shallow days lost to 30 or fewer spurious deep detects;
  - 70 config mismatch;
  - 32 with fewer than 1,000 values;
  - 2 by rejected fraction.
- Primary samples: 319 (87 cruises, at most 12 per cruise, 2015-2025)
- Primary values: 39,170,911
- Primary bytes: 78,341,822
- Sample size: minimum 2,142 values, median 101,830, maximum 418,744
- Stored range: 500..64,478 cm. The median of per-sample medians is 41.6 m; 1.45% of values are above 300 m and 0.27% below 6 m.
- Strict v2: OK. best_bf is 2.339 (`zl.delta_int`), gap_pct is -0.21 and global mode share is 0.018. The nearest family is local `spdf_image_fuv_wic_k0_auroral_raw_pixels_i16` (fdist 0.204, d_bf 0.203, c_top3 0.270). There are no redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py` passed with no warnings.
- I ran `verify.sh` myself: exit 0. All 853 members were re-derived by the independent regex-free parser, byte-identical, and the manifest totals matched. build.sh and verify.sh read only local bags; there are no network calls and no credentials.
- Bytes, inspected with stdlib `struct` over all 319 samples:
  - Each sample has a median of 5,240 distinct codes, and there are no duplicate prefixes.
  - The largest per-sample mode share is 0.50 (EN659 2020-11-13). There the logger itself alternates a stuck 8.08 m false detect with the real 39-65 m bottom, all flag 0 in the source.
  - Near-constant port days (p5-p95 range under 3 m) are 12 samples, or 2.4% of values.
  - Same-timestamp rows (0.53%) carry distinct depths, so they are logger batch-stamping, not copied records.
- Conversion: my own split-based parser on EN566 2015-09-02 (20,529 values) and EN659 2020-11-13 (20,794 values) reproduced the stored arrays exactly.
- Rights: I read `bag-info.txt` in the local EN566 bag (PDM 1.0) and the EN734 and EN697A bags (CC0 1.0). All show Knudsen 320B/R, format 100171, device type singlebeam, raw.
- Novelty:
  - `novelty.py --terms` (knudsen, singlebeam, echosounder, PKEL, rvdata) found no echosounder depth family. The hits were the GEBCO TID grid, EK80 complex samples, downstream EK60 power and other-device R2R recipes.
  - `--type/--instrument/--archive` returned 0/0/0.
  - The downstream 16-bit listing has no along-track depth series.
  - `--url` crashes on an unrelated corpus URL, the same known tool bug as in the speed-log review.
- Scope: the overflow rule limits the family to shelf, slope, port and transit-start days. The README and manifest both state this, and the realized numbers match the README.
