# Akebono PWS/SPW mode-n2 topside-sounder ionogram int8 development

## Outcome

Accepted `darts_akebono_pws_spw_n2_topside_ionogram_rx_i8` after one repair cycle.

The family holds native 8-bit echo-intensity rasters from the active radio sounder (stimulated-plasma-wave sub-system, SPW) of the Plasma Waves and Sounder experiment on the Japanese Akebono (EXOS-D) satellite. One sample is one 16-s mode-n2 sounding: zVariable `RX` (CDF_INT1), 256 frequency steps × 128 echo delays.

It is a new source within a known modality. The corpus already has two 8-bit topside/magnetospheric sounder families, ISIS-2 (`spdf_isis2_topside_ionogram_amplitude_u8`) and IMAGE RPI (`spdf_image_rpi_k0_plasmagram_echo_amplitude_u8`). Akebono has its own byte regime: a coarse 5-dB lattice whose mass sits on 11 codes (25..75), with a saturation level at 75, instead of 100+ amplitude levels.

## Source and rights

- Source: ISAS/JAXA DARTS, `https://data.darts.isas.jaxa.jp/pub/akebono/pws/SPW/<YYYY>/<YYYYMMDD>/ak_h1_pws_spw_<YYYYMMDD>_<hhmmss>_n2_v01.cdf` (CDF 3, Generation_date 20170225)
- Dataset page: https://darts.isas.jaxa.jp/datasets/darts:akebono-pws-spw-data (Copyright Holder ISAS/JAXA; creator A. Kumamoto, Tohoku University)
- Pinned files: 3,179 in `sources.tsv`, 73,055 bytes each, 232,241,845 bytes total; per-file SHA-256 values in `downloads/<id>/SHA256SUMS`
- License: ISAS/JAXA Data Policy, section 6. Open data may be used free of charge for commercial or non-commercial purposes and may be copied, forwarded or modified. Users must credit "ISAS/JAXA" and state any modification. The policy says it is compatible with CC BY 4.0. The dataset page links this policy as its license.
- The CDF `Rules_of_use` attribute asks users to contact the PWS data manager before presentations or publications and to send reprints. This is a courtesy and authorship request, recorded in the README. The same ISTP-style request appears in 30 accepted recipes.

## Shape and conversion

- Natural record: one n2 sounding file.
- Each sample holds the RX records 0..255 (frequency steps, stored order 890 kHz → 20.47 kHz) × 128 echo-delay samples (0-15.6 ms, 18 km range resolution), copied byte for byte as int8 `[256][128]`, frequency-major.
- Selection:
  - n2 files only (n3 and h3 excluded as different regimes)
  - up to 8 evenly spaced soundings per day
  - Gain −20 dB only, because RX is not gain-corrected: 704 soundings at 0 dB and 2 at −30 dB were excluded at discovery
- Keep rule, applied identically by build and by an independent verify:
  - every value must lie on {0, 5, ..., 80}, otherwise the build fails
  - `mostly_null`: more than 25% null-code-0 cells
  - `dominant_value`: one code covers 80% or more of the cells (all 20 such drops were saturated at 75)
  - `constant`
  - `corrupt_frame`: more than 1000 adjacent-delay pairs (j, j+1), j = 1..126, with both cells non-null and |Δ| ≥ 25 dB
- Null code 0 stays in place inside kept soundings.

## Accepted output

- Pinned files validated: 3,179, none skipped
- Drops:
  - mostly_null: 55
  - dominant_value: 20
  - corrupt_frame: 4 (19901025_162311 6,368; 19901102_150243 6,471; 19901102_150523 6,402; 20150110_105230 11,823)
- Primary samples: 3,100, from 399 days (1989-08-18 .. 1999-05-28)
- Per-year samples: 1989 265, 1990 599, 1991 466, 1992 192, 1993 45, 1994 150, 1995 502, 1996 56, 1997 159, 1998 469, 1999 197
- Values and bytes: 101,580,800 int8 values (32,768 per sample)
- Global code shares:
  - 0: 0.32%
  - 25: 8.95%
  - 30: 26.58%
  - 35: 16.99%
  - 40: 11.90%
  - 45: 8.58%
  - 50: 6.72%
  - 55: 5.34%
  - 60: 4.07%
  - 65: 3.12%
  - 70: 2.33%
  - 75: 5.08%
  - codes 5..20: 242 isolated cells in 18 soundings
- Per-sounding ceiling (75) fraction: median 2.6%, p95 22.9%, max 77.6%
- Maximum kept big_jump_pairs: 129
- Aggregate decoded SHA-256 (samples concatenated in index order): `0635271ca63724abd467c64d01f9bd9cb23d949df7d644582e2d10062b78cf39`
- Strict v2 (driver):
  - verdict OK, best_bf 6.98, top op `zl.delta_int`, gap_pct −0.54
  - nearest family `local:worldbank_len_dmsp_ols_night_vis_u8` at fdist 0.176
  - no sounder family among the ten nearest
  - no redundant, sibling, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** `verify.sh` gives verify OK. Its decisions and distribution match the numbers above.
- **build.sh** reads only local files after a synthetic CDF self-test. No network code appears in build or verify.
- **Byte copy:** in 6 random samples, every 128-byte row appears in order in the raw CDF, with gaps only at the same 5 VVR boundaries in every file. This confirms an unchanged copy, without using the recipe's reader.
- **Bytes:**
  - every kept sounding has max 75
  - distinct codes per sounding: median 11, range 6..16
  - per-year distributions sit on the same lattice
  - ASCII renders show plasma-resonance rows, echo traces that fade with delay, and the transmit pulse in column 0
- **Near-duplicates:** same-day neighbours share a median of 30% identical cells (max 0.757). All sha256 values are unique.
- **Repair:** the corrupt-frame rule is written independently in `akebono_n2.py` and `verify_akebono.py`, and the self-test covers the 1000 / 1001 threshold. It drops exactly the 4 frames named in the repair, and the kept output's maximum of 129 leaves a wide gap below the threshold.
- **Rights:** I opened the ISAS data policy and the DARTS dataset page myself. I read the CDF global attributes (Rules_of_use, Acknowledgement) and the RX variable attributes (UNITS dB, VALIDMIN 0, VALIDMAX 80) from a source file.
- **Novelty:**
  - `novelty.py --terms akebono exos-d kumamoto pws_spw` finds only this candidate.
  - `--url` crashes inside the tool (Invalid IPv6 URL, a known bug), so I grepped by hand: no accepted manifest or registry row references darts.isas.jaxa.jp.
  - `--type topside_sounder_ionogram` returns ISIS-2 and IMAGE RPI only; there is no instrument or archive match.
- **Minor, not blocking:**
  - The README Novelty section still quotes the pre-repair Strict v2 numbers (fdist 0.1785, best_bf 6.75). The re-measured values are 0.176 and 6.98, and the verdict is unchanged.
  - The 1000-pair corrupt-frame threshold comes from the observed gap, not from an instrument specification.
