# R/V Sally Ride Seapath 330+ MRU ship roll (int16, 0.01 deg)

Ship roll of R/V Sally Ride (SIO / UNOLS) from its Kongsberg Seatex
Seapath 330+ motion reference unit. The values are the native signed 16-bit
roll field of the Kongsberg EM binary attitude output, in 0.01-degree units,
at about 5 Hz. Each sample is one complete at-sea UTC-day logger file.

## Source

- Rolling Deck to Repository (R2R), fileset API
  `https://service.rvdata.us/api/fileset/?device_type=ins`, make/model
  "Kongsberg Seapath 330+ [MRU]", format "Seapath 330+ MRU" (R2R format id
  100185). Sally Ride has 91 such filesets. 17 cruises with long sea legs
  are pinned to cover a range of sea states and regions:
  - NE Pacific: SR1710 (OOI Papa), SR1811 (Station Papa), SR1812 (EXPORTS),
    SR2205 (WA shelf), SR2302 (NE Pacific anisotropy)
  - California Current: SR1709, SR2009, SR2303
  - Eastern tropical Pacific: SR1805 (to Manzanillo), SR2113 and SR2114
    (San Diego to Costa Rica and back)
  - Western Pacific and Philippine Sea: SR1906 (to Guam), SR1913 (PISTON),
    SR1917 (Guam to Alameda)
  - Indian Ocean: SR1908 (Guam to Phuket), SR1911 (Bay of Bengal), SR1912
    (Chennai to Taiwan)
- `discover.sh` + `scripts/discover_parse.py` record how the selection was
  resolved. They use the API listing, a HEAD of each bag, and a 64 KiB range
  GET of each bag prefix to read `bag-info.txt` and `file-info.txt`. The
  output is `sources.tsv` (bag, exact gz size, Payload-Oxum, DOI) and
  `members.tsv` (444 members with size and md5).
- Download: 17 BagIt `tar.gz` files, 1,194,857,211 bytes in total
  (3,592,485,560 payload bytes).

## License

Every pinned bag's `bag-info.txt` says
`R2R-License: Creative Commons - Public Domain Mark 1.0`. This was checked
for all 17 bags during discovery and is re-checked by `download.sh` and
`build.sh`, which fail otherwise. R2R asks, as a courtesy, that the fileset
DOIs be cited (see `manifest.toml`).

## Format (verified)

The format is described in the Kongsberg EM Series datagram formats
document (850-160692, section "EM Attitude input format"). Each frame is
10 bytes:

| byte | field | notes |
|---|---|---|
| 1 | sync 1 / sensor status | 0x90 valid, full accuracy; 0x91-0x99 valid, reduced accuracy; 0x9A-0x9F non-valid (normal operation); 0xA0-0xAF sensor error |
| 2 | sync 2 | 0x90 |
| 3-4 | roll | int16 LE, 0.01 deg, **positive with port side up**, valid range +-179.99 |
| 5-6 | pitch | int16 LE, 0.01 deg, positive bow up |
| 7-8 | heave | int16 LE, 1 cm, positive up, valid range +-9.99 m |
| 9-10 | heading | 0.01 deg, 0..359.99 |

The R2R raw file holds these frames as lowercase hex text, 84 hex characters
(42 bytes, 4.2 frames) per line. Lines are not aligned to frame boundaries.
A full 5 Hz day is 8,742,845 bytes, which is 432,000 frames. Daily files
start and end mid-frame, and the logger restarts files mid-day at times.

Probe of SR2303 (2026-12-22):
- Real frame `9090ffff2e0001006e32` decodes to roll -0.01 deg,
  pitch 0.46 deg, heave 1 cm, heading 129.10 deg.
- In-port and departure days have a roll std of 0.05-0.17 deg.
- The first full sea day (2023-02-19) has a roll std of 1.10 deg, with
  values from -5.29 to +6.30 deg and 1,031 distinct values.
- Status 0x91 (reduced accuracy) shows up in about 2% of frames.

## Decoding and missing-value policy

`scripts/r2r_seapath.py` holds two independent parsers. `build` uses bulk
slicing and `verify` walks the frames one by one with `struct`. Both
implement this grammar:

1. Split the member on LF and ignore empty lines. A non-empty line must be
   an even number of hex digits. Otherwise it is discarded, and it splits
   the byte stream into separate segments.
2. At the start of a segment, or after a desync, the walker locks only
   where two consecutive complete frames have sync 2 = 0x90 and a sync
   1/status byte in 0x90..0xAF. While locked, it accepts the next frame if
   its two sync bytes are valid. Otherwise it searches again. Bytes passed
   over are counted as skipped.
3. Accepted frames are dropped, without imputation, if:
   - the status is 0x9A..0xAF (non-valid or sensor error), or
   - |roll| > 9000 (more than 90 deg, physically impossible; slip garbage),
     |pitch| > 9000, or heading > 35999.

   The roll threshold sits far above any genuine ship roll (more than
   +-30 deg), so it cannot clip real data. Heave is deliberately not
   range-checked. It is not emitted, and in SR1812 2018-08-29 a 64 s
   reduced-accuracy (0x91) episode drove heave past -10 m (down to about
   -12.7 m, outside the format's +-9.99 m range) while roll stayed smooth
   and plausible (-2.7 to +0.4 deg). A heave check would have dropped 319
   genuine roll values and cut a gap in the series. In the first build,
   that episode accounted for 319 of the 365 out-of-range drops in kept
   members.
4. Kept roll values are written in frame order as little-endian int16.

Per-member counts go to `filtered/<id>/member_stats.jsonl`, and the
emitted members also carry them in the index: decoded frames, dropped
invalid-status frames, dropped out-of-range frames, skipped bytes and bad
hex lines.

## Day-selection rule (pinned before download)

A member becomes a sample only if all of these hold:

- its name is `data/seapath-mru_YYYYMMDD000000.raw`, meaning the logger
  file starts at UTC midnight. Mid-day restart files are excluded.
- it has at least 400,000 kept frames (at least 92.6% of a 5 Hz day).
  This excludes partial first and last cruise days.
- its lost material is at most 1% of kept frames. Lost material is
  dropped frames + skipped bytes/10 + discarded hex chars/20.
- the population standard deviation of its kept roll is at least 0.50 deg.
  This is computed as an exact integer test: n*sum(x^2) - sum(x)^2 >=
  2500*n^2.

In port, or on very calm days, roll stays within about +-0.4 deg. That
material is effectively 8-bit and would make the 16-bit family hollow, so
those days are excluded by the last rule. The rule sees only decoded roll
values, never sea-state metadata.

## Why only roll

- **Pitch** comes from the same sensor and frame, with the same lattice and
  a similar but smaller oscillatory regime. Emitting it would add a
  sibling series of the same kind, so one representative axis is kept.
- **Heading** (0.01 deg) duplicates the existing R2R gyro heading family
  (`r2r_endeavor_sperry_mk37_gyrocompass_heading_decideg_u16`). It is a
  slowly varying course signal, not motion.
- **Heave** (1 cm) is a different unit and quantity that would need its own
  family. It overlaps with wave-buoy heave
  (`cdip_waverider_m3_z_displacement_f32`).

## Output

- `samples/<id>/sallyride_seapath330_mru_roll_centideg_i16/<cruise>__seapath-mru_<YYYYMMDD>000000.i16le.bin`
- `index/<id>/samples.jsonl`: the standard fields plus cruise, fileset,
  source member and md5, drop counts, roll std, min/max and sha256.
- Realized build (2026-12-22): 347 samples from all 17 cruises (4 to 31
  each), 149,783,072 values, 299,566,144 bytes. The median sample has
  431,999 values (about 864 KB). Roll std ranges from 0.51 to 4.75 deg
  (median 1.16 deg) and extremes from -18.57 to +27.82 deg.
- Of the 444 members: 347 kept, 33 mid-day restart files, 29 partial days,
  10 over the 1% loss limit, and 25 calm or in-port days. Within kept
  samples, 27,067 frames were dropped for non-valid status, 2 for out-of-range
  fields, and 2,680 bytes were skipped.

## Scripts

- `download.sh`: curl with resume and a stall timeout. Checks exact gz
  size and `gzip -t`, then runs `r2r_seapath.py check` (bag-info license,
  device, format 100185, Payload-Oxum, file-info vs `members.tsv`, and
  member size + md5).
- `build.sh`: runs the selftest, then `build` (streams `r|gz` and extracts
  nothing to disk).
- `verify.sh`: runs the selftest, then `verify`. The independent parser
  must match the build counts exactly. It compares SHA-256, the index rows,
  degeneracy thresholds (distinct >= 200, std >= 50, range > 256, i.e. wider than an 8-bit span) and the
  manifest totals.
