# R/V Sally Ride Seapath 330+ MRU ship roll int16 development

## Outcome

Accepted `r2r_sallyride_seapath330_mru_roll_centideg_i16`: ship roll of R/V Sally Ride (SIO/UNOLS) from its Kongsberg Seatex Seapath 330+ motion reference unit. The values are the native signed 16-bit 0.01-degree roll field of the Kongsberg EM binary attitude frames, at about 5 Hz, with one complete at-sea UTC-day logger file per sample.

This is the first vessel-motion (attitude) quantity in the corpus. The existing R2R families cover different devices and quantities: gyro heading, Doppler speed log, CTD fluorometer, winch tension, magnetometer and BGM-3 gravimeter. The closest semantic neighbours, CDIP Waverider heave (f32), insect body roll (f64) and spacecraft attitude (f64), are different platforms, quantities and widths. Strict v2 measured the series as STRONG: the nearest family is `local:chbmit_physionet:chbmit_f7_t7_1d_var` at fdist 0.161, the transformer gap is −38%, and there are no redundant, sibling, fill or interleave findings.

## Source and rights

- Source: Rolling Deck to Repository (R2R) fileset API `https://service.rvdata.us/api/fileset/?device_type=ins`, make/model "Kongsberg Seapath 330+ [MRU]", R2R format 100185 "Seapath 330+ MRU".
- 17 pinned BagIt `tar.gz` bags: SR1709, SR1710, SR1805, SR1811, SR1812, SR1906, SR1908, SR1911, SR1912, SR1913, SR1917, SR2009, SR2113, SR2114, SR2205, SR2302 and SR2303 (2017–2023). Each fileset URL answers with a 303 redirect to the public R2R Globus HTTPS endpoint.
- Download: 1,194,857,211 gz bytes (3,592,485,560 payload bytes, 444 member logs). Integrity is pinned by exact gz size, `gzip -t`, Payload-Oxum, and per-member size + md5 from each bag's `file-info.txt` (pinned in `members.tsv`).
- License: every bag's `bag-info.txt` declares `R2R-License: Creative Commons - Public Domain Mark 1.0`. download, build and verify all re-check it per bag, together with device model, format id, `ProcessType 0 (raw)` and Payload-Oxum. As a courtesy, R2R asks that the fileset DOIs be cited; they are listed in the manifest citation.

## Shape and conversion

- Each raw member `data/seapath-mru_YYYYMMDDhhmmss.raw` is lowercase hex text, 84 characters (42 bytes) per line, not aligned to frames.
- Hex is decoded per line. Non-hex or odd-length lines are discarded and split the byte stream.
- The walker locks on two consecutive 10-byte frames with sync2 = 0x90 and a status byte in 0x90–0xAF, then accepts frames while the sync bytes stay valid.
- Roll is taken from bytes 3–4 (int16 LE, 0.01 deg, positive port side up) and stored unchanged in frame order.
- Dropped and counted, never filled: frames with non-valid status 0x9A–0xAF, frames with |roll| > 9000, |pitch| > 9000 or heading > 35999, and unframed bytes. Heave is deliberately not range-checked, so heave-filter drift cannot delete valid roll. Reduced-accuracy 0x91 frames (~2%) are kept, per the Kongsberg spec.
- Day selection, pinned before download, uses decoded roll only:
  - the file starts at UTC midnight
  - it has at least 400,000 kept frames
  - lost material is at most 1%
  - population roll std is at least 0.50 deg (exact integer test)
- Only roll is emitted. Pitch is a sibling axis, heading duplicates the gyro family, and heave is a different quantity.

## Accepted output

- Members decoded: 444
- Kept: 347
- Excluded: 33 mid-day restart files, 29 partial days, 10 over 1% loss, 25 calm or in-port days
- Cruises contributing: 17 of 17 (4–31 days each)
- Primary samples: 347
- Primary values: 149,783,072
- Primary bytes: 299,566,144
- Sample size: minimum 406,030, median 431,999, maximum 432,003 values
- Roll std per day: 0.51–4.75 deg (median 1.16 deg)
- Global extremes: −18.57 / +27.82 deg
- Drops within kept days: 27,067 invalid-status frames, 2 out-of-range frames, 2,680 skipped bytes
- Aggregate SHA-256 of samples in index order: `f12764c42ea84de40b7c2cce31ef350e7155947f53e23c0e43f93fcc8de16df0`

## Judge checks

- `gate.py` passed with no warnings.
- I re-ran `verify.sh`: selftest OK; all 444 members re-derived by the independent struct parser with identical counts and SHA-256; 347 samples; exit 0. `build.sh` uses only local bags.
- I wrote a third minimal decoder (whole-file `bytes.fromhex` plus a stride-10 walk) and ran it on SR2303 2023-02-19 and 2023-02-25. It reproduced both samples exactly (431,999 and 431,998 values; status 0x90/0x91 only).
- Bytes, all 347 samples:
  - index min/max confirmed for every sample
  - distinct values 375–3,524; mode share ≤ 3.1%
  - median per-sample max |Δ| is 89 centideg per frame
  - only 4 jumps exceed 300 centideg, and each sits at a gap left by dropped 0x9A+ frames (documented skip-not-fill)
  - zero runs of 3 or more cover 0.01% of values
  - the extreme days are SR1917 heavy-weather transits with physically plausible roll rates
- Rights: I read `bag-info.txt` in the downloaded SR2303 bag; `iter_bag` enforces the same license for all 17 bags. No credentials appear in any script, and no personal data is emitted.
- Novelty: `novelty.py` type/instrument/archive returned 0/0/0. Term searches found no MRU or vessel-motion family. The label is `new_quantity`, not `new_modality`: attitude angles exist at 64 bits, and R2R is an established archive.
