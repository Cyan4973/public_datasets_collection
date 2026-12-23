# Yohkoh SXT daily full-sun soft X-ray quick-look images, uint8: development report

## Outcome

Accepted `darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8` after one documentation-only repair cycle.

This is the first Yohkoh SXT family and the first solar soft X-ray imager in the corpus at any width. Solar imagery already exists locally at 16 and 32 bits: TRACE 171 EUV frames, the AIA spike index, IRIS and Hinode EIS. The novelty kind is therefore `new_source`, not a new modality. Strict v2 measures STRONG: the nearest family is the local Oculus M3000d sonar polar frames, at fdist 0.4465 and d_bf 0.34.

The first judge pass found the bytes good. The documentation, however, wrongly called the codes a "fixed, mission-wide log mapping". The bytes show that the scale is anchored per frame at the brightest pixel. The repair corrected the manifest and README; no bytes changed.

## Source and rights

- **Source:** ISAS/JAXA DARTS, `https://data.darts.isas.jaxa.jp/pub/yohkoh/isas-origin/sxt_daily1/<YYYY>/<MM>/sfd<YYYYMMDD>.gif`. The listing of 2026-12-22 holds 3,638 files dated 1991-09-15..2001-12-14.
- **Selection:** files sorted by date, indices 0, 7, 14, …, giving 520 files and 87,466,677 bytes. Exact sizes are pinned in `sources.tsv`, and SHA256SUMS is written at download time.
- **License:** the ISAS/JAXA Data Policy. The DARTS record `darts:yohkoh-isas-origin` names it as its license and ISAS/JAXA as copyright holder. Section 6 says open data "can be used free of charge, either for commercial or non-commercial purposes. They may be copied, forwarded or modified". It asks for the credit "ISAS/JAXA" and a note of any modification, and says the rules "are compatible with Creative Commons BY 4.0".
- **Notices:** `sxt_daily1/notice.txt` returns 404. The 00readme ties its "check notice.txt" warning only to `sxt_daily1_carrington/` and `sxt_synoptic/`, and the recipe uses neither directory.
- **Precedent:** the same policy is the basis of the accepted `darts_akebono_pws_spw_n2_topside_ionogram_rx_i8`.

## Shape and conversion

- **Natural record:** one daily GIF87a file, 512x512 with a 256-entry global colour table.
- **Validation:** strict, and fatal on any failure. It checks:
  - the pinned size and the palette MD5 `b103f36a4a1615b2c7fc1d4514bc34e7`;
  - a single non-interlaced frame with no local colour table;
  - LZW minimum code size 8;
  - exactly 262,144 indices and no bytes after the trailer.
- **Conversion:** the LZW stream is decoded and the colour-table indices are written unchanged as uint8, row-major and top row first. The palette is a fixed, monotonic black→red→white ramp and is never applied.
- **What the codes mean:** they are the archive's quick-look log-scaled display levels. They are monotonic in intensity within a frame. The top of the scale is anchored per frame, so the codes are not comparable across frames and are not DN.
- **Keep rule:** rows 480-511 hold the labels and are excluded from the tests. Frames with 2x2 replication ≥ 0.90 (9.8"/px frames upsampled into the grid) are dropped. Frames where one code covers ≥ 80% are dropped. Exact duplicates are dropped.
- **Kept as archived:** the burned-in labels ("Yohkoh/SXT" and date/time, code 255, rows 485-505, 1,201-1,498 px per frame) and a column-0 edge artefact. Both are documented.

## Accepted output

- Pinned files: 520. Kept: 505. Dropped as half-resolution: 14 (rep2x2 = 1.000). Dropped as dominant value: 1 (1996-06-16, 80.9% code 0). Duplicates: 0.
- One primary series, `sxt_sfd_log_dn_u8`: 505 samples × 262,144 = 132,382,720 uint8 values and bytes. Median sample: 262,144 values.
- Kept per year: 13 in 1991, then 50, 51, 50, 48, 46, 48, 49, 51, 50 and 49 for 1992-2001.
- All 256 codes occur. Global code-0 share 0.2485; code-255 share 0.0052, mostly the labels.
- Code 0 per frame: 0.03%-78.7%, median 21.1%. Distinct codes per frame: 84-217.
- Kept rep2x2: at most 0.0098. Kept modal fraction: at most 0.787.
- Aggregate sample SHA-256, all sample bytes in index order: `9281ae818e9239efc916b65d82410d00ea6eb60928dbed5bfd6b585efde063fa`.
- Strict v2: STRONG. best_bf 1.92, top op `zl.tokenize_numeric_sorted`, gap -6.27%, mode share 0.43. No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **gate.py:** PASS with no warnings. I re-ran it after the driver did.
- **verify.sh:** I ran it myself and got VERIFY OK in 39 s. It uses an independent prefix/suffix LZW decoder, re-derives the keep rule for all 520 files, byte-compares every sample, and checks SHA256SUMS, index fields and manifest totals. build.sh reads only local downloads.
- **Bytes:** I inspected them with my own stdlib scripts under `/tmp/autocollect/<id>/`:
  - The palette is strictly non-decreasing in R, G and B with no duplicate entries.
  - The low-code comb (code 1 ≈ 0, codes 2-3 at about 1.1-1.3%, code 4 at 0.2%) is consistent with log quantization of integer DN.
  - Per-year mean code goes from 68-70 at solar maximum to 14.8 at the 1996 minimum, a natural solar-cycle spread.
  - Every per-frame anchoring figure the builder added reproduces exactly: 505/300, 448, 491, range 215-254.
  - There are no near-duplicates: the median MAD between consecutive kept frames is 25.2.
- **Montage:** 8 frames from 1991-2001 at 256 px show genuine soft-X-ray coronae, with composite-seam and bleed-streak artefacts native to the archive.
- **Rights:** I fetched the DARTS record, the ISAS data policy, the 00readme and the carrington notice, and probed sxt_daily1/notice.txt (404).
- **Novelty:** novelty.py --url crashes on a malformed URL elsewhere in the corpus, so I ran it through a /tmp safe-urlparse wrapper; the only same-path match is this staging recipe. Term, type, instrument and archive checks all return 0. The downstream 8-bit corpus has no solar imagery.
- **Cosmetic follow-ups (do not block):**
  - The manifest description has a doubled "They they".
  - The manifest and README say kept rep2x2 is "≤ 0.008"; the realized maximum is 0.0098.
  - The comments in `build.sh` and the `sxt_gif.py` docstring still say "SXT log-compressed codes".
