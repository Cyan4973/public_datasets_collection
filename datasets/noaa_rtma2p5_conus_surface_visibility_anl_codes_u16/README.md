# NOAA RTMA 2.5 km CONUS surface visibility analysis — GRIB2 simple-packing codes (uint16)

72 complete surface horizontal visibility analysis fields from the NOAA/NCEP
Real-Time Mesoscale Analysis (RTMA, GSI 2DVar on the 2.5 km NDFD CONUS grid,
2345 x 1597 points). The fields are for 12 UTC on the 1st and 15th of every month,
2024-01-01 .. 2026-12-15. Each sample is one GRIB2 message (`VIS:surface:anl` of
`rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp`), unpacked into the stored integer codes
X and written as little-endian uint16 in GRIB scan order.
Visibility = R + X = 1 + X metres, capped at 16,000 m (X = 15999).

| | |
|---|---|
| Source | `s3://noaa-rtma-pds` (NOAA NODD on AWS), anonymous HTTPS range GETs |
| License | NOAA NODD open data, attribution requested (`LicenseRef-NOAA-NODD-Open-Data`), quoted in `manifest.toml` |
| Series | `vis_surface_anl_codes_u16`: uint16, 3,744,965 values (7,489,930 bytes) per sample |
| Samples | 72 (539,274,960 bytes) |
| Download | 72 × 6,553,877-byte messages + 72 `.idx` ≈ 472 MB |

## Files

- `discover.sh`: a re-pinning helper that makes only small requests. For each
  requested date it runs an S3 `list-type=2` listing of the date prefix and fetches
  the `.idx`. It finds the VIS line by name and range-GETs the 400-byte header to
  check sections 0–6 against the pin. A failing date would be replaced by the
  nearest valid day (±3) and logged; none needed replacing on 2026-12-24.
  The output is `scripts/plan.tsv`: `date, requested, offset, length, msgno, sha256`.
  discover.sh writes the sha256 column as `-`. In the committed plan all 72
  per-message sha256 values are pinned: the 3 from authoring, plus the other 69
  from the first checked download's `messages.tsv`. download.sh, build and verify
  all reject a `-` sha256, so a fresh discover output must be re-pinned before
  download.sh is run.
- `download.sh`: for each plan row it re-fetches the `.idx`, re-locates VIS by
  name, and requires the pinned offset, length and message number. It then
  range-GETs exactly that message. curl cannot combine `-C -` with `-r`, so resume
  works by appending a range that starts at `offset + partial_size`. Transfers use
  `--speed-limit/--speed-time`, with no hard `--max-time`. Each message must have
  the right size, `GRIB…7777` framing, the pinned sha256 (all 72 are pinned in `scripts/plan.tsv`) and pass a
  full decode with layout assertions. Per-date stats, including the share at the
  15999 cap, go to `downloads/<id>/check/` and `messages.tsv`.
- `build.sh` → `scripts/rtma_vis_grib2.py build`: requires each message's sha256 to
  equal its pin in `plan.tsv`, decodes the messages, writes
  `samples/<id>/vis_surface_anl_codes_u16/<yyyymmdd>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/field_stats.tsv`.
- `verify.sh` → `scripts/verify_vis.py`: an independent section walker and
  streaming bit-accumulator unpacker. It requires every plan row to carry a pinned
  sha256 that matches the cached message, and the samples to be byte-equal
  to its own decode. It also checks the index rows, scope, value domain,
  degeneracy (constant fields, < 100 distinct codes, max < 256, a single code
  ≥ 80%), duplicates, and the manifest totals.

## Pinned layout (asserted in download, build and verify)

Every message must match all of the following:

- edition 2, discipline 0, centre 7, reference time `<date>12:00:00`
- grid template 3.30 (Lambert conformal): 2345 × 1597, La1 19.228976, Lo1 233.723448,
  LaD/Latin1/Latin2 25°, LoV 265°, Dx = Dy = 2539.703 m, scan mode 0x40
- product template 4.0: parameter 0/19/0 (visibility), surface type 1, forecast time 0
- data template 5.0: R = 1.0, E = 0, D = 0, 14 bits, original type 0
- bitmap indicator 255
- section 7 exactly 5 + 6,553,689 bytes: 3,744,965 codes, 2 trailing pad bits that
  must be zero, every code ≤ 15999

A deviating message is fatal, and nothing is rescaled. This layout was identical on
every probed date: the 1st of each quarter from 2023-01 to 2026-10, plus all 72
pinned dates at the header level.

## Authoring probes (2026-12-24)

- I decoded 3 full messages: 20240115, 20240715 and 20251015. Each had 16,000
  distinct codes, min 0 and max 15999. The cap share (X = 15999, the most frequent
  code) was 0.340 / 0.271 / 0.369. The share below 1 km was 1.8% / 6.2% / 2.7%.
  The median absolute difference between horizontal or vertical neighbours is
  1–2 codes, against 1000–2000 for random pairs, which confirms the decode and the
  grid orientation. The build and the independent verifier gave byte-identical
  output on all 3.
- Early Strict v2 (`zlsim.py gate` on those 3 fields) gave verdict **OK**, not
  redundant. Best bruteforce ratio 3.55 (`zl.delta_int`), production gap −1.18%.
  The nearest family was `mpc_modis_mod17a2hgf_gpp_8day_i16` (fdist 0.324,
  d_bf 0.061, c_top3 0.36, not a clone). `noaa_hrrr_conus_sfc_cape_grib_codes_u16`
  and `noaa_nam_conusnest_refc_composite_reflectivity_codes_u16` are not among
  the 10 nearest families.

## Realized build (2026-12-24)

- Download: 72 messages, 471,879,144 bytes of GRIB plus the .idx sidecars, 405 s.
  No date was substituted, and VIS was message 11 on every date. The 3
  authoring-time sha256 pins matched. The repair pass pinned all 72 message
  sha256 values in `scripts/plan.tsv`. They are also recorded in
  `downloads/<id>/messages.tsv` and `filtered/<id>/field_stats.tsv`.
- Build: 72 samples, 539,274,960 bytes, 269,637,480 values. verify.sh re-derived
  all 72 independently and got byte equality. There are no duplicate samples.
- 15,994–16,000 distinct codes per field (67 of 72 use all 16,000; 20240615 has
  15,994, 20250115 and 20251001 have 15,998, 20250701 and 20251201 have 15,999).
  Every field has min 0 and max 15999.
- Cap share (X = 15999), min / median / max: 0.251 / 0.361 / 0.452. The 15999 cap
  is always the top code, and no field comes near the 80% warning.
- Share below 1 km, min / median / max: 0.5% / 3.1% / 7.1%.
- Strict v2 (`strict_v2.py gate`) on the full output gave verdict **OK**, with no
  sibling, fill or interleave warnings. Best bruteforce ratio 3.50
  (`zl.delta_int`), production gap −0.61%, mode_share 0.464 on its sample subset.
  The nearest family is `mpc_modis_mod17a2hgf_gpp_8day_i16` (fdist 0.379,
  d_bf 0.048, c_top3 0.35, not a clone), followed by the NCLT Hokuyo range codes
  (fdist 0.40).

## Caveats

- The NDFD grid has no bitmap, so ocean and parts of Canada and Mexico carry
  analysis values too.
- Over the Pacific, Atlantic and Gulf of Mexico/Mexico parts of the grid, non-cap
  codes sit almost entirely on a 200 m lattice (X = 200k − 1, e.g. 199, 799, 12199,
  13399, so visibility = 200k m). Over land the codes use the full 1 m lattice.
  These lattice codes are 3.9–15.4% of points per field (median 8.6%, cap
  excluded), measured on a 1-in-11 subsample of every field. The sub-regime is
  native to the NOAA field and is kept as stored.
- 25–45% of points (median 36%) sit at the 16 km cap. This is a physical value (unrestricted
  visibility) and is kept. Build and verify fail if any field has one code at ≥ 80%.
- RTMA is the real-time analysis. URMA, its delayed re-analysis, is deliberately
  not mixed in, and neither are the first-guess (`2dvarges`) and error
  (`2dvarerr`) files.
