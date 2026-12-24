# R2R R/V Sikuliaq DGS AT1-M raw dgravity int32 development

## Outcome

Accepted `r2r_sikuliaq_dgs_at1m_raw_gravity_counts_i32` after one repair cycle.

The recipe emits the native 1 Hz raw `dgravity` sensor counts of the Dynamic Gravity Systems AT1-M marine gravimeter on R/V Sikuliaq (S/N 33, installed 28 Nov 2023). It reads the R2R raw underway gravimeter filesets. There is one primary series and one daily raw log per sample.

The family is distinct from the accepted `r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16`:
- That recipe covers the older Bell BGM-3 S/N 222, which uses different R2R filesets (format 100051) and covers 2014-2023.
- Its values are 16-bit counter periods.

It is also distinct from `earthscope_sg_igets_superconducting_gravimeter_lgz_counts_i32`, which is a land superconducting gravimeter whose signal is dominated by tides. The AT1-M raw sensor output is dominated by ship heave at swell periods.

The first judge pass requested a repair. About 6% of the records (1,277,460) came from a non-operating sensor state: status codes 321/257/385/449, rvcc = 0, and dgravity frozen near -12,800 counts. The builder added a status-word rule, `(status & 0x0A) == 0x0A`. Files with more than 1% non-operating records are dropped whole; below that, the sporadic records are skipped.

## Source and rights

- Source: R2R fileset API (`https://service.rvdata.us/api/fileset/?device_type=gravimeter`).
  - It lists 37 Sikuliaq `DgS AT1M [raw]` filesets; 27 are bagged and downloadable.
  - Every second bag in cruise-id order is pinned: 14 bags from SKQ202402T to SKQ2603T.
  - Each service URL 303-redirects to the R2R Globus HTTPS endpoint.
- Download: 967,258,914 tar.gz bytes (exact Content-Length per bag). The 264 payload members are pinned with size and md5 from each bag's `file-info.txt` / `manifest-md5.txt`.
- License, per bag, from `bag-info.txt`:
  - 6 bags: "Creative Commons - Public Domain Mark 1.0" (2024 releases).
  - 8 bags: "Creative Commons - Public Domain Dedication CC0 1.0 Universal".
  - download.sh, build and verify each re-check it against `sources.tsv`.
- Citation: one DOI per fileset, `doi:10.7284/<fileset_id>`.

## Shape and conversion

- Natural record: one daily log member `data/grav_dgs_33_raw.YYYYMMDDThhmmZ`, about 86,400 1 Hz records; the first and last cruise days are partial.
- Line format: `grav_dgs_33_raw<TAB><ISO time><TAB>$AT1M_3.64_<counter>,dgravity,dlong,...,status,check,lat,lon,speed,course,datestamp`.
  - The emitted value is `dgravity`, comma token 1. Token 0 is the head plus the record counter; a guard aborts the build if the emitted series steps by +1.
- Record validation:
  - Exactly 19 tokens with typed shapes.
  - Instrument checksum: token 13 must equal the sum of tokens 1-11.
  - Status word: token 12 must have bits 1 and 3 set.
  - An unknown firmware version, serial number, model or parameter header aborts the build.
- Conversion: signed decimal integer -> little-endian int32, in file order. No resampling, filling or clipping.
- File drops (19 of 264):
  - 1 short log: SKQ202508S 2025-03-24T2346Z, 784 records.
  - 18 non-operating logs: SKQ2603T 2026-03-28..04-07 and 04-18..04-22 (16 logs), SKQ202510S 2025-05-05, and SKQ202519S 2025-10-24T2324Z.
  - In all, 1,277,273 non-operating records sit in dropped logs, and 187 sporadic ones were skipped in 2 kept logs.

## Accepted output

- Bags: 14; members validated: 264; members kept: 245
- Primary samples: 245
- Primary values: 19,971,942
- Primary bytes: 79,887,768
- Minimum sample: 4,515 values
- Median sample: 86,400 values
- Maximum sample: 86,400 values
- Value range: -4,558,089 .. 2,220,078. 67.9% of values (13,560,290) lie outside int16, and 31 in-port logs stay entirely inside int16.
- Malformed lines: 0. Checksum failures: 0. Backward time steps: 0.
- Status codes in kept records: 330 (11,593,413), 266 (8,378,368), 8522 (150), 458 (8), 394 (3).
- Aggregate decoded SHA-256 (index order): `3948fb000d6f911a8f15ccb22f23edf8209d60a696d8f22f4f28897f737aeb2c`
- Strict v2: OK.
  - Nearest neighbour: `tr_ood:bruker800_13c_zgzrse_fid_i32` (fdist 0.2998, d_bf 0.056, c_top3 0.054).
  - best_bf 1.823, top op `zl.range_pack`, gap_pct -2.11.
  - Redundant series, sibling clones, fill warnings and interleave warnings: all empty.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: rc=0, 264 member md5s re-checked, independent regex-free re-parse, byte-identical samples, index and manifest totals consistent.
- **Locality:** `build.sh` reads only the local bags. No network imports, subprocess calls or credentials appear in the scripts.
- **Bytes:**
  - I parsed the raw text of SKQ202417S 2024-11-19 with my own code: token 1 equals the stored int32 for 86,400/86,400 values.
  - The -4.56M minimum is a smooth large-motion excursion, not a glitch.
- **Degeneracy:**
  - Every sample has at least 1,112 distinct values and sd of at least 189.
  - The longest run of one repeated value is 6, and the most common value covers at most 1% of a sample.
  - The quietest 10-minute windows (sd about 13, SKQ202415S in port) show a ~10 s microseism oscillation and a semi-diurnal drift in the hourly means: genuine sensor output, not the frozen -12,800 state.
- **Homogeneity:**
  - Status-266 and status-330 days form one regime: underway median sd 180k vs 131k counts, lag-1 autocorrelation 0.76 vs 0.72.
  - Per-cruise DC offsets and in-port vs underway amplitudes are natural variation of one sensor stream.
- **Rights:** I read `bag-info.txt` from all 14 local bags. All declare PDM 1.0 or CC0 1.0 and match the pinned licenses; all are DgS AT1M, format 100558, raw.
- **Novelty:**
  - `novelty.py --terms` finds no AT1M, dgravity or grav_dgs material anywhere else, locally or downstream.
  - `--type/--instrument/--archive` lists only the BGM-3 u16 sibling (different instrument and files).
  - `--url` crashes with "Invalid IPv6 URL", a tooling bug.
  - Labelled `new_source`: gravimeter counts already exist at i32 (IGETS SG), so this is not a new modality.
- **Width:** int32 is the native container. Values use the third byte routinely, and the top byte is sign extension only (|v| < 2^23), which is normal for 24-bit-class sensor counts.
- **Open point (not blocking):** only half of the 27 eligible bags are used (about 80 MB, close to the downstream ~100 MB per-family subsample). The full population would be about 160 MB from about 1.8 GB of tar.gz.
