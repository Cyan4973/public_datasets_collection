# R2R R/V Endeavor Knudsen 320B/R 12 kHz singlebeam echosounder, water depth (uint16 cm)

This recipe collects the along-track water depth measured by R/V Endeavor's
(URI) Knudsen Chirp 320B/R singlebeam echosounder on its 12 kHz channel. The
NOAA Shipboard Computer System (SCS) logs it as `$PKEL99` sentences, and the
Rolling Deck to Repository (R2R) archives the logs as raw singlebeam filesets.
Each SCS log file `data/SingleBeam-Knudsen-PKEL99_YYYYMMDD-hhmmss.Raw`
(normally one UTC day) becomes one little-endian `uint16` sample of exact
integer centimetres, valid bottom detects only, in file (ping) order.

## Material

- Instrument: Knudsen Chirp 320B/R echosounder on R/V Endeavor, 12 kHz (LF)
  channel. R2R format 100171, "NOAA SCS NMEA0183-style Knudsen $PKEL format",
  process type raw, R2R device type `singlebeam`.
- Line format (CRLF), 12 comma fields:
  `MM/DD/YYYY,hh:mm:ss.sss,$PKEL99,<HF label>,<HF depth>,<HF flag>,<HF draft>,<LF label>,<LF depth>,<LF flag>,<LF draft>,<sound speed>`.
  Usually the HF slot is empty:
  `09/03/2024,19:54:38.120,$PKEL99,,,,,12.0kHz,8.77,0,5.00,1500`.
  Some days also run a 3.5 kHz (or 50 kHz) channel in the HF slot:
  `04/10/2019,16:42:19.029,$PKEL99,3.5kHz,40.30,0,5.00,12.0kHz,40.50,0,5.00,1500`.
  Other lines carry only the HF channel:
  `03/01/2020,11:44:53.289,$PKEL99,3.5kHz,4247.33,0,0.00,,,,,1500`.
- Primary series `water_depth_below_transducer_cm_u16`: the 12 kHz-slot depth
  x 100 as an exact integer (the text always has two decimals). Only the
  12 kHz slot is ever emitted. The HF channel is ignored, and HF-only lines
  are gaps for the 12 kHz channel. The ping rate depends on depth, from about
  10 Hz on the shelf to one ping every ~8 s in 4,000 m. A kept shelf/slope day
  holds roughly 10k-170k values.
- No other series. The detect flag is a proxy (it decides which rows are
  kept). Draft and sound speed are constant by construction. The HF channel
  is a different frequency and regime, and appears only on some days.

## Selection (discover.sh, 2026-12-22)

- The R2R API `/api/fileset/?device_type=singlebeam` listed 3,204 filesets.
  171 of them are R/V Endeavor "Knudsen 320B/R" raw filesets in format 100171.
  The single EN473 320B/R fileset in SounderSuite format 100034 and all
  Knudsen 3260 filesets are excluded by the model/format filter.
- Per fileset, `discover.sh` fetches a 64 KB head (`bag-info.txt`,
  `file-info.txt`, `manifest-md5.txt`, and the start of the first log) and the
  resolved Content-Length. `scripts/discover.py select` keeps a bag when all
  of the following hold:
  - the license is exactly PDM 1.0 or CC0 1.0 (fail closed on anything else);
  - the model, format, process type and device type match;
  - every payload member is a `SingleBeam-Knudsen-PKEL99_*.Raw` daily log;
  - `file-info.txt` equals `manifest-md5.txt`;
  - most `$PKEL99` lines in the head carry the 12 kHz slot
    `12.0kHz,<depth>,<flag>,5.00` with sound speed `1500`.
- Exclusions (`skipped.tsv`), 67 of the 171:
  - 34 are not online: R2R points 19 of them at NGDC directory listings, and
    15 answer "Failed to resolve host" (unbagged).
  - 4 are CC BY-NC-SA 3.0 US (EN473, EN478, EN492, EN505). These are also in
    an older format.
  - 16 pre-2013 bags (EN472-EN511) hold one whole-cruise `Knudsen-PKEL99`
    file in older layouts: dual `HF,..,LF,..*hh` with a checksum, 11 fields
    without sound speed, and 3.5 kHz.
  - 12 bags use another configuration throughout, which would put other
    depth scales into the family: sound speed 1525 (EN603, EN604), 1472
    (EN635-EN637), 1536 (EN641, EN642, the latter also with draft 6.00),
    1500 with draft 6.00 (EN643-EN645), 1488 (EN695) and 1455 (EN710).
  - EN694 is a 40 KB bag holding one 0.35 MB day. The 64 KB range request
    fails on a file smaller than the range, so the tool records it as
    `tag_files_incomplete`. A whole-file probe showed sound speed 1488, so the
    configuration rule would exclude it anyway.
- Result: 104 bags (EN566 2015-09 to EN735 2025-08), 853 log files,
  3,888,896,848 bytes of ASCII and 362,958,793 bytes of tar.gz. Licenses:
  95 PDM 1.0 and 9 CC0 1.0 (EN697A, EN697B, EN697C, EN723, EN725, EN727,
  EN730, EN734, EN735).
- `sources.tsv` pins cruise, fileset, service URL, resolved Globus URL,
  Content-Length, Payload-Oxum, cruise dates and license for each bag.
  `files.tsv` pins every member's size and md5 from the bag's own
  `file-info.txt`. EN639 2019-05-30 is a byte-identical copy of EN638's day
  (`duplicate_of`). 26 same-date members with different content exist:
  turnaround days split across two bags, and logger restarts within a day.
  The build's overlap rule handles both.

## Conversion and rules (scripts/sbes_build.py)

- Each bag is streamed (`tarfile` `r|gz`, nothing extracted). `bag-info.txt`
  and every member's size and md5 are re-checked.
- Line grammar: SCS date and time, `$PKEL99`, an HF slot that is either empty
  (`,,,,`) or `<n.n>kHz,<d>,<f>,<draft>`, then the 12 kHz slot and the sound
  speed. Lines that do not fit are `malformed`. Examples are truncated lines
  and a shifted 10-field variant seen at EN727 restarts.
- `config_mismatch` (drops the whole file, never mixes): sound speed other
  than `1500`, or a 12 kHz slot in use with a label other than `12.0kHz` or a
  draft other than `5.00`.
- Skipped and counted, not filled:
  - flag `1` (no bottom detect; the depth reads 0.00);
  - empty depth;
  - depth `0.00` with flag `0`;
  - HF-only lines (`lf_off`).
- Rejected: depth text that is not `digits.dd` (exactly two decimals, so
  one or three decimals are rejected), and flags other than 0/1.
- Value: `int(whole) * 100 + int(two_decimals)`, integer arithmetic only.
- Whole-file drops (never clipping, never deleting individual rows):
  - any config mismatch;
  - more than 1% rejected lines;
  - **any kept value above 65535 cm**. This is the uint16 overflow rule, per
    file. It removes deep-water days and days with spurious deep detects;
  - fewer than 1,000 kept values;
  - a constant file;
  - one value holding at least 80% of the kept values (berth days).
- Overlap: members sharing a file date are ranked by kept-value count.
  A member that shares any kept timestamp with an already-kept member is
  dropped, so no reading is emitted twice.
- Outputs:
  - samples: `samples/<id>/water_depth_below_transducer_cm_u16/<cruise>_<stamp>.u16`;
  - per-file counts and decisions: `filtered/<id>/file_decisions.tsv`
    (includes `max_kept_cm` and the count of dual-channel lines);
  - drops: `dropped_files.tsv`;
  - totals and per-reason drop counts: `build_stats.json`. This file reports
    how many days the overflow rule removed;
  - index min/max, computed from the stored uint16 bytes.

## Scripts

- `download.sh`: for each pinned bag it range-GETs 64 KB and checks the
  license, model, format, process, device type, cruise and fileset, the
  pinned member list, and the 12 kHz configuration of the head. The service
  sometimes answers HTTP 200 `ERROR: file not readable ...` instead of the
  303. Such heads are retried, and such text appended to a partial download
  is truncated away. The fetch uses resumable curl (`-C -`, stall-based
  `--speed-limit 1024 --speed-time 120`, no max-time), and the exact size is
  required. At the end every bag is streamed to check:
  - the tag-manifest md5s;
  - the exact member set with sizes and md5s;
  - that each bag has 12 kHz-configured logs. A member without such a line in
    its first 4 KB is only reported; the build decides.
- `build.sh`: runs `scripts/sbes_build.py` (above).
- `verify.sh` (`scripts/sbes_verify.py`): re-reads the bags with an
  independent parser that splits bytes and uses no regex. The depth is read
  by concatenating whole and decimal digits. The same drop and overlap rules
  have their own code. It then checks:
  - that the sample bytes are identical to its own re-derivation;
  - the index fields (sha256, and min/max from the stored dtype);
  - the manifest `sample_count`/`total_size_bytes`;
  - the floors, rejecting constant, near-constant (<3 distinct) and duplicate
    samples.
- All scripts honour `DATA_DIR` (default `.data`) and log to
  `$DATA_DIR/logs/<id>/`.

## Author-phase probes and self-tests (2026-12-22)

- Synthetic bag self-test (14 members):
  - kept: the no-detect/empty/0.00 skips, `655.35` (65535, the uint16 limit),
    a dual-channel day (only 12 kHz values emitted, HF-only lines skipped),
    and a disjoint restart file;
  - rejected: a one-decimal depth;
  - dropped: config mismatches (sound speed 1525; an HF-only line at 1472;
    LF draft 6.00), `655.36` (overflow), an 83% single-value day, 999
    values, a same-date subset copy, more than 1% garbage, and more than 1%
    shifted 10-field lines.
  - Build and verify agree, and a flipped sample byte fails verify.
- Real data: 1.5 MB prefixes or whole small bags of 13 bags spread over
  2015-2025 gave 82 members (complete or partial days).
  - Build and verify parsers agree on all 82, both on the arrays and on the
    keep/drop decisions.
  - With the recipe rules: 34 kept, 40 dropped by the overflow rule (transits
    to 2,000-5,300 m), 5 config mismatch, 2 too short, 1 rejected fraction.
    Expect roughly 40% of the 853 files to survive (about 300-400 samples,
    tens of MB).
- An end-to-end run on the 3 whole small bags (EN566, EN624, EN692) went
  through `download_check bags`, then build, then verify: 12 samples and
  363,471 values. All checks passed.
- Early Strict v2 gate (`zlsim.py gate` on a scratch manifest pointing at the
  34 probe samples): verdict OK, not redundant. The nearest family is
  `spdf_image_fuv_wic_k0_auroral_raw_pixels_i16` at fdist 0.215. Own best
  ratio 1.96 (`zl.delta_int`), production gap -0.33%, mode share 0.013. The
  EM300 swath depth family `ncei_tn188_em300_d_datagram_depth_soundings_u16`
  is at fdist 0.256.
- `novelty.py`: there is no echosounder depth time series locally or
  downstream. `ek60_ping_channel_power_i16` (downstream) is water-column
  backscatter power, a different quantity. The other R2R recipes cover other
  devices: gyro heading, speed log, gravimeter, winch tension, fluorometer
  A/D, roll and magnetometer.

## Notes and risks

- The overflow rule shapes the scope. Deep-water and transit days are
  removed whole, so the family is shelf, slope, coastal and transit-start
  days (NE US shelf, Gulf of Maine, Mid-Atlantic Bight). A single spurious
  deep detect above 655.35 m would also remove an otherwise shallow day (the
  probe drops were all genuine slope/deep transits).
  `build_stats.json` (`drop_reasons.over_uint16`) reports the count.
- One vessel, one sensor model and channel, one logger format, and one
  configuration (sound speed 1500, draft 5.00). Bags and days in other
  configurations are excluded, not converted.
- Realized build (2026-12-22, build phase): 853 log files parsed (61.2 M
  lines), 319 kept from 87 cruises, 39,170,911 values, 78,341,822 bytes,
  median 101,830 values per sample, values 500-64,478 cm. 534 files dropped:
  430 by the overflow rule, 70 config mismatch, 32 with fewer than 1,000
  values, 2 by rejected fraction, 0 by overlap. Of the 430 overflow drops,
  404 have more than 200 values above 655.35 m (real deep transits), 7 have
  31-200, and 19 have 30 or fewer, so those are shallow days lost to a few
  spurious deep detects. This follows the whole-day rule, which never clips.
  Inside kept files, 0.53% of kept rows share a timestamp with the previous
  row, and no file is above 5%. There are 43 backward time steps in total,
  all kept in file order. Rejected lines inside kept files: 238
  malformed out of 39.8 M non-empty lines, and 0 config mismatches.
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`), Rolling Deck to
  Repository (R2R) Program.
