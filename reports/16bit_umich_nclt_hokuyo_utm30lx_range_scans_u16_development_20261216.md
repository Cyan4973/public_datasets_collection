# UMich NCLT Hokuyo UTM-30LX planar range scans uint16 development

## Outcome

Accepted `umich_nclt_hokuyo_utm30lx_range_scans_u16`: per-beam range codes from the Hokuyo UTM-30LX planar laser scanner on the NCLT Segway. Codes are kept in the publisher's native uint16 encoding: range in metres = code × 0.005 − 100, and code 20000 means no return.

This family is distinct from the accepted `umich_nclt_velodyne_hdl32e_xyz_u16`:
- It uses a different sensor and different source objects (`hokuyo_data/` tarballs, not the Velodyne session tarball).
- It records a different quantity: range along each beam of a 270° planar scan, rather than per-hit x/y/z coordinates.

The only other Hokuyo family, `cartographer_backpack2d_hokuyo_ranges_f32`, is float32 from a different platform.

## Source and rights

- Source: 27 objects `https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/hokuyo_data/<session>_hokuyo.tar.gz`, linked from the NCLT download table.
- Each object's size, S3 ETag and Last-Modified (2022-09-27) are pinned in `sessions.tsv`. Full objects total 3,342,371,145 bytes.
- Only gzip prefixes are fetched: 1,468,846,080 bytes in total, trimmed to the smallest 4 KiB multiple that covers each window. Each prefix's size and SHA-256 are recorded in a per-session receipt.
- License: Open Database License 1.0 for the database and Database Contents License 1.0 for its contents. The NCLT page states: "The NCLT Dataset is made available under the Open Database License ... Any rights in individual contents of the database are licensed under the Database Contents License."
- ODbL is share-alike: derived samples must credit Carlevaris-Bianco, Ushani and Eustice (IJRR 2016) and stay open under ODbL if publicly redistributed.

## Shape and conversion

The format follows the publisher's `read_hokuyo_30m.py`:
- `hokuyo_30m.bin` is the first tar member of each session tarball.
- It is a sequence of 2,170-byte records, each a `<Q` utime followed by 1,081 `<H` range codes.
- Beams run from −135° to +135° in 0.25° steps; the sensor scans at 40 Hz.

Window rule:
- `total_scans = member_bytes // 2170`
- `start = total_scans // 2 − 8000`
- The window is the 16,000 consecutive complete scans from `start`, about 400 s.
- Windows are mid-session because the first 1–2 minutes of each session, with the robot mostly standing still, are 49–84% no-return.

Conversion:
- Codes are copied bit-for-bit, scan-major and beam-minor.
- utime goes to a separate auxiliary uint64 series.
- `hokuyo_4m.bin`, from the separate URG-04LX sensor, is never read.
- Code 20000 is kept as the publisher's in-band no-return sentinel.

## Accepted output

- Sessions: 27 of 27, one sample each.
- Primary `hokuyo_utm30lx_range_code_u16`:
  - 27 samples of 16,000 × 1,081 values.
  - 466,992,000 values in total; 17,296,000 values per sample.
  - 933,984,000 bytes in total; 34,592,000 bytes per sample.
- Auxiliary `hokuyo_scan_utime_u64`: 432,000 values, 3,456,000 bytes.
- Codes span 20000..32000 (0–60 m) in every window.
- No-return fraction per session: 0.266–0.624, median 0.507.
- Byte-identical consecutive scans: 0 in every window.
- Dropped-scan gaps: 46–102 per window, 1,886 in total. The largest timestamp step is 76,076 µs (2012-03-25); the nominal step is 25,025 µs.
- Strict v2 (driver):
  - Verdict STRONG; best_bf 6.0055; top operation `zl.delta_int`; gap_pct +16.77.
  - Nearest family: `nyc_311_descriptor_u16`, fdist 0.639.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I ran `verify.sh` myself and it exited 0. Its second decoder (gzip, `TarInfo.frombuf` and `array`) byte-matched all 27 samples, the index fields, the receipts and the manifest totals.
- **Independent decode:** I decoded the 2013-01-10 prefix with my own zlib code. The tar member name and size matched, the window starts at scan 12,410 of 40,821, and the bytes match the stored sample exactly.
- **Logs and credentials:** `download.latest.log` shows the current `download.sh` validated 27/27 sessions. Its ERROR lines are self-test negative cases. No credentials appear in any script.
- **Value distributions:**
  - Each session has 7,000–9,700 distinct codes.
  - Real returns run from 0.09 m to 24 m (1st–99th percentile), with a median of 3–5 m.
  - About 150–170 beams at the two ends of the 270° field always see the Segway body at 0.08–0.2 m.
  - Only 0.6% of scans have no return beyond 0.5 m.
  - Codes 20001 and 20004 (about 0.03% of values) are probably Hokuyo error codes in the publisher's encoding. They are native and kept.
- **Motion and redundancy:**
  - Ranges change by 1–15 m over 10 s in most 1,000-scan stretches, so the robot is moving. 2012-02-18 has one stationary stretch of about 2.5 minutes.
  - Scan-to-scan repetition is 0.35–0.65, mostly no-return beams that stay no-return. Among beams that do return, only 4–10% repeat the previous code exactly.
- **Doc inaccuracy (not blocking):** the manifest `deterministic_notes` and the README describe the index field `zero_beam_diff_fraction` (0.535–0.766) as a "per-beam unchanged-from-previous-scan fraction". It is actually the share of adjacent beams within one scan that carry the same code. The true scan-to-scan repeat share is 0.35–0.65, so the text overstates redundancy. It changes no acceptance check.
- **Rights:** I fetched the NCLT license section and the publisher's `read_hokuyo_30m.py` myself. They confirm the ODbL/DbCL grant over the whole dataset and the `x*0.005 − 100` encoding.
- **Novelty:** `novelty.py --url` crashes on a malformed URL in some other recipe (`ValueError: Invalid IPv6 URL` while parsing corpus URLs, `normalize_url`, line 133). I ran it through a wrapper in /tmp that skips bad URLs, without changing the repository. It matched only the same host, via the NCLT Velodyne recipe. Downstream has no 16-bit Hokuyo family.
