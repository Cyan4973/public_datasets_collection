# R/V Sally Ride CTD winch wire tension int16 development

## Outcome

Accepted `r2r_sallyride_ctd_winch_lci90i_wire_tension_i16`. It contains raw 20 Hz load-cell wire tension of the R/V Sally Ride forward hydro (CTD) winch, a Markey CAST-6-125, as reported by its LCI-90i wire-monitoring unit. The data comes from the Rolling Deck to Repository (R2R) raw winch filesets of six CalCOFI cruises.

This is the first ship winch / cable-tension family in the corpus and the first R2R source. Load-cell force families already exist at 16 bits (SnowMicroPen penetration force, FSR plantar force) and at 32 bits (NCAP barrier load cells). The novelty is therefore labelled a new source and a new quantity, not a new modality. The material is marine engineering telemetry:
- long idle stretches at the load-cell zero offset;
- CTD casts that ramp with payout to about 1,000-1,500 lb at 515 m;
- heave-induced oscillation and bottle-stop plateaus;
- deck-handling peaks of 4-5 klb.

## Source and rights

- Source: R2R fileset bags via `https://service.rvdata.us/data/cruise/<cruise>/fileset/<id>`, which answers 303 to the R2R Globus HTTPS endpoint. Access is anonymous.
- Filesets: SR1712/133122, SR1717/131950, SR2004/140107, SR2008/140194, SR2105/145722, SR2211/151205. DOIs are 10.7284/<fileset>.
- Device: the R2R API labels all six filesets `Markey CAST-6-125 [CTD]`, device_id 100863, interface_id 100942, format_id 100038 (`SIO winch HYDRO,TRAWL inpf data`).
- Downloaded: 6 tar.gz bags, 1,386,218,876 bytes (Payload-Oxum total 12,707,518,033 bytes of raw logs, streamed and never extracted).
- Integrity: exact gz size, `gzip -t`, Payload-Oxum, and the per-member size and md5 of all 105 logs pinned in `members.tsv` against each bag's `file-info.txt`.
- License: every bag's `bag-info.txt` states `R2R-License: Creative Commons - Public Domain Mark 1.0`. This line is re-checked by `download.sh`, `build.sh` and `verify.sh`. The fileset DOIs are cited as a courtesy.

## Shape and conversion

Each natural record is one daily SIO logger file, `data/hydro-winch-fwd_YYYYMMDDhhmmss.raw`. Its lines carry a host epoch, binary framing, and an LCI-90i `NNRD,ISO-time,tension(8),speed(8),payout(8),checksum` record, ending in CRLF.

Decoding:
- The recipe keeps the tension field: signed integer lbs, decimal text → int → int16 LE, in record order.
- No scaling, re-zeroing or clipping is applied.
- Speed, payout, timestamps and framing are not emitted.

Drops and filter:
- Records must match a strict fixed-width grammar and pass the LCI-90i decimal byte-sum checksum.
- Of 160,853,389 RD tokens, 1,532 were dropped as serial garbage bursts. Bad checksums: 0. Values outside int16: 0.
- A log is kept iff it has at least 1,000 valid records and max |payout| ≥ 100 m. This rule dropped 19 idle port or transit logs, whose max payout was 3.8-51 m.

Exclusions:
- the aft hydro wire and trawl winch filesets;
- the 2023+ `.txt` era, which uses different framing and whose bags contain the previous cruise's file.

## Accepted output

- Members decoded: 105. Kept: 86. Dropped as no-cast: 19. Dropped as too short: 0.
- Samples per cruise: SR1712 14, SR1717 15, SR2004 14, SR2008 13, SR2105 14, SR2211 16.
- Primary values: 142,949,590
- Primary bytes: 285,899,180
- Minimum sample: 459,152 values (a split logger file)
- Median sample: 1,719,363 values (one full day at about 20 Hz)
- Maximum sample: 1,719,477 values
- Value range: -250 to 7,447 lb. Per-sample distinct values: 2,774 to 4,073.
- Aggregate SHA-256 over the per-sample SHA-256 values in index order: `a42698c5ee2b8e14a88bd351e6dfd6fcb3fe5be40bc7bc4ee094ecfecac050f8`
- Strict v2: OK. Nearest family is `tr_ood:cassini_vims_core_i16` (fdist 0.267, d_bf 0.257, c_top3 0.281). best_bf is 4.60, top op `zl.delta_int`, gap_pct -7.51.

## Judge checks

- **Gate:** I ran `gate.py` myself. It passes with no warnings.
- **verify.sh:** I ran it myself (exit 0, 3m07s). All 86 samples were re-derived byte-identically by the independent line parser. Index fields, min/max, duplicates (86 distinct SHA-256), degeneracy thresholds, per-cruise coverage and manifest totals all agree.
- **Local-only build:** `build.sh` reads only the local bags (tarfile `r|gz`), with no network I/O.
- **Bytes, inspected with stdlib `array('h')` on 6 samples across 5 cruises:**
  - Idle stretches show ±3-5 lb noise around a cruise-specific offset: about -190 lb (2017), -80 to -110 lb (2020-21) and -240 lb (2022). These are calibration states of the same device.
  - Casts show smooth ramps, heave oscillation and plateaus at depth.
  - Entropy is 7.0-8.3 bits, delta entropy 2.9-3.7 bits, and zlib ratio 2.8-4.6x.
  - The most common value covers 6.8% of a sample at most.
  - Across all 86 samples, 4.4-53.5% of values are above 400 lb (cast load), median 15.5%.
  - No overlap between consecutive day files.
- **Single channel:** I streamed SR1712 and SR2211 myself. Only LCI-90i node address `01` appears, so there are no interleaved wire monitors. The non-RD lines and malformed RD lines are RR/RA command echoes and binary garbage bursts, so dropping them is correct.
- **Homogeneity:** I confirmed through the R2R API that all six filesets share device_id 100863, interface_id 100942 and format_id 100038.
- **Rights:** I read the `R2R-License` line in the bag-info of the local SR1712 and SR2211 bags myself; iter_bag checks it for all six bags. Four recipes are already accepted under PDM. The scripts contain no credentials, and no personal data is emitted.
- **Novelty:** `novelty.py --terms ...` and `--type/--instrument/--archive` return no R2R or winch family locally, in the registry or downstream. The `--url` mode errors in the tool, so I grepped `datasets/*/manifest.toml` and the registry by hand.
- **Minor note:** the manifest's "idle roughly -190..+100 lbs" is approximate. Observed idle levels span about -250 to +170 lb depending on the cruise and the wire state. This does not block acceptance.
