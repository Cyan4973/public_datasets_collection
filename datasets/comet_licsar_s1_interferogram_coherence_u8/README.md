# comet_licsar_s1_interferogram_coherence_u8

COMET LiCSAR Sentinel-1 geocoded **interferometric coherence**
(`<date1>_<date2>.geo.cc.tif`, native uint8, coherence 0-1 scaled to 0-255),
one complete raster per LiCSAR frame, one short-baseline interferogram per frame.

## Material

- Product: the LiCSAR (COMET, GAMMA-based) `geo.cc.tif`, which holds the coherence
  magnitude of a Sentinel-1 IW TOPS pair on the frame's 0.001 deg WGS-84 grid.
  Code 0 marks pixels outside the tilted frame swath inside the lat/lon bounding
  box (about a third of each raster). The valid codes are dominated by low
  coherence (vegetation, water), with a tail of high coherence (urban, arid, rock).
- One regime: one processor, one product, one 0-255 scaling, one grid spacing,
  and one encoding (uint8, Deflate + Predictor 2 strips). Temporal baselines are
  limited to 6 or 12 days (37 x 12-day and 12 x 6-day pairs). The 6-day pairs are
  S1A+S1B (2021) or S1A+S1C (2025-2026) acquisitions.
- Spread: 49 frames on 49 different relative-orbit tracks (23 ascending,
  26 descending), spread over the globe. Each frame
  contributes its newest qualifying short pair, so dates range from 2021 to
  2026-12 (30 pairs from 2026).
- Excluded: `mag_cc`, `bovldiff`/`sbovldiff`, `diff_pha`, `unw`, PNG previews,
  epoch products, and older float-coded coherence files (rejected by layout).
- Relation to `comet_licsar_s1_unwrapped_phase_f32`: same host and product
  line, but a different file and a different physical quantity (coherence
  magnitude vs. unwrapped phase in radians) at a different width. No frame used
  by that recipe is used here (001A_05031, 043A_05221, 050D_05246 and
  094D_05100 are excluded explicitly).
- Relation to `earthbigdata_s1_global_coherence_vv_coh12_u8`: that recipe holds
  seasonal *median* 12-day coherence mosaics on 1-degree tiles from a different
  producer (Earth Big Data / JPL). This one holds single-pair, speckle-limited
  LiCSAR coherence on the native frame footprint, including the off-swath zero corners.

Exact files, sizes, Last-Modified values and the probe's zero-fraction
estimates are pinned in `sources.tsv`: 49 files, 202,573,443 bytes. JASMIN
publishes no checksums, so the SHA-256 of each file was recorded at the first
download (2026-12-24, all 49 sizes and Last-Modified values unchanged) and is
now pinned in `sources.tsv`; download, build and verify reject any mismatch. Expected output: 49 samples, 494,956,987 uint8 values (= bytes).

| track | frame | pass | pair | baseline d | raster (w x h) | NW corner lon, lat | probe zero frac |
|---|---|---|---|---|---|---|---|
| 1 | 001A_04784_201818 | A | 20240614_20240626 | 12 | 3910 x 3788 | -6.09, 44.12 | 0.44 |
| 4 | 004D_05314_131313 | D | 20261102_20261114 | 12 | 3352 x 2697 | 95.09, 38.19 | 0.35 |
| 8 | 008A_12731_060000 | A | 20261028_20261109 | 12 | 1325 x 1228 | 175.60, -36.69 | 0.35 |
| 11 | 011A_04472_131313 | A | 20250505_20250517 | 12 | 3730 x 2669 | 106.42, 46.61 | 0.32 |
| 15 | 015A_04723_101013 | A | 20251201_20251207 | 6 | 3694 x 2798 | 8.29, 44.18 | 0.47 |
| 18 | 018D_04386_131313 | D | 20261028_20261109 | 12 | 3832 x 2682 | 111.45, 47.46 | 0.34 |
| 22 | 022D_03989_131313 | D | 20260701_20260707 | 6 | 4247 x 2686 | 13.58, 51.43 | 0.36 |
| 25 | 025D_10464_131313 | D | 20261029_20261110 | 12 | 2800 x 2818 | -73.93, -13.24 | 0.38 |
| 29 | 029A_04583_131313 | A | 20240604_20240616 | 12 | 3795 x 2689 | 22.32, 45.51 | 0.35 |
| 32 | 032D_08513_080913 | D | 20261116_20261128 | 12 | 2728 x 2774 | 117.63, 6.11 | 0.51 |
| 36 | 036A_02653_131313 | A | 20261006_20261018 | 12 | 6122 x 2715 | -157.77, 64.82 | 0.37 |
| 39 | 039D_14339_121309 | D | 20260602_20260614 | 12 | 5050 x 3040 | -75.42, -52.03 | 0.57 |
| 43 | 043A_05623_131313 | A | 20240629_20240711 | 12 | 3216 x 2700 | 39.36, 35.13 | 0.35 |
| 46 | 046D_05292_131313 | D | 20261117_20261129 | 12 | 3338 x 2685 | 138.38, 38.39 | 0.38 |
| 50 | 050D_07693_131313 | D | 20241016_20241028 | 12 | 2732 x 2733 | 34.99, 14.42 | 0.35 |
| 53 | 053D_16652_131313 | D | 20260103_20260115 | 12 | 12903 x 2978 | -116.01, -75.07 | 0.48 |
| 57 | 057A_06004_131313 | A | 20261106_20261118 | 12 | 3078 x 2703 | 54.66, 31.32 | 0.35 |
| 60 | 060D_09589_101313 | D | 20261001_20261013 | 12 | 2797 x 2806 | 144.13, -4.42 | 0.43 |
| 64 | 064A_05011_131313 | A | 20261207_20261213 | 6 | 3508 x 2686 | -120.51, 41.23 | 0.35 |
| 71 | 071A_05441_131313 | A | 20250825_20250906 | 12 | 3353 x 2706 | 67.72, 36.96 | 0.37 |
| 74 | 074A_05055_131313 | A | 20250614_20250626 | 12 | 3478 x 2693 | -7.28, 40.81 | 0.35 |
| 78 | 078A_06850_131313 | A | 20220911_20220923 | 12 | 2896 x 2724 | -101.92, 22.87 | 0.35 |
| 81 | 081D_05173_131313 | D | 20260324_20260330 | 6 | 3482 x 2705 | -5.45, 39.60 | 0.36 |
| 85 | 085A_05378_202323 | A | 20250802_20250814 | 12 | 3745 x 4363 | 81.77, 38.46 | 0.41 |
| 88 | 088A_03925_131313 | A | 20260423_20260429 | 6 | 4265 x 2680 | 3.85, 52.10 | 0.37 |
| 92 | 092A_07741_131013 | A | 20260828_20260909 | 12 | 2751 x 2741 | -85.65, 13.88 | 0.55 |
| 95 | 095D_04389_131313 | D | 20240703_20240715 | 12 | 3876 x 2686 | 10.64, 47.42 | 0.35 |
| 99 | 099A_06014_131313 | A | 20251008_20251020 | 12 | 3042 x 2696 | 97.93, 31.21 | 0.34 |
| 102 | 102D_03311_000303 | D | 20260319_20260331 | 12 | 2972 x 838 | -159.37, 57.29 | 0.43 |
| 106 | 106A_07951_242624 | A | 20260618_20260624 | 6 | 3205 x 4860 | -71.09, 13.00 | 0.57 |
| 109 | 109D_04528_131313 | D | 20240423_20240505 | 12 | 3802 x 2691 | 24.74, 46.04 | 0.35 |
| 113 | 113A_05472_131313 | A | 20260612_20260624 | 12 | 3300 x 2702 | 110.99, 36.63 | 0.36 |
| 116 | 116A_05991_141313 | A | 20230429_20230511 | 12 | 3134 x 2869 | 38.13, 31.58 | 0.37 |
| 120 | 120A_10161_131313 | A | 20260725_20260731 | 6 | 2889 x 2831 | -76.45, -10.19 | 0.41 |
| 123 | 123D_05689_131313 | D | 20261105_20261111 | 6 | 3206 x 2704 | 36.78, 34.44 | 0.34 |
| 127 | 127D_10619_131313 | D | 20261117_20261129 | 12 | 2818 x 2826 | -72.24, -14.79 | 0.38 |
| 130 | 130A_05590_131313 | A | 20250618_20250630 | 12 | 3262 x 2699 | 51.62, 35.45 | 0.35 |
| 134 | 134D_07892_131210 | D | 20261211_20261217 | 6 | 2724 x 2743 | 120.99, 12.42 | 0.41 |
| 137 | 137D_05134_121305 | D | 20240519_20240531 | 12 | 3425 x 2638 | 52.26, 39.75 | 0.50 |
| 141 | 141A_05118_131311 | A | 20261118_20261130 | 12 | 3425 x 2691 | 138.96, 40.11 | 0.55 |
| 144 | 144D_05102_121313 | D | 20260602_20260608 | 6 | 3396 x 2633 | -120.43, 40.27 | 0.37 |
| 148 | 148D_04631_101009 | D | 20261206_20261218 | 12 | 3536 x 2129 | 141.86, 44.75 | 0.35 |
| 151 | 151D_05241_131313 | D | 20251030_20251111 | 12 | 3422 x 2701 | 66.44, 38.92 | 0.35 |
| 155 | 155D_02437_101011 | D | 20260416_20260422 | 6 | 6264 x 2393 | -25.00, 66.74 | 0.41 |
| 158 | 158D_05548_131313 | D | 20260728_20260809 | 12 | 3230 x 2700 | -106.93, 35.85 | 0.34 |
| 162 | 162D_09850_151410 | D | 20261113_20261125 | 12 | 2924 x 3310 | 145.50, -6.97 | 0.50 |
| 165 | 165D_05381_242222 | D | 20250621_20250703 | 12 | 3726 x 4409 | 80.38, 38.42 | 0.40 |
| 169 | 169A_09593_000011 | A | 20211004_20211016 | 12 | 1144 x 2016 | 154.32, -4.91 | 0.40 |
| 172 | 172D_07248_131213 | D | 20261202_20261208 | 6 | 2816 x 2730 | -95.82, 18.90 | 0.37 |

## How the selection was resolved (2026-12-24 probes, `scripts/discover_probe.py`)

1. Track listings `LiCSAR_products.public/<track>/` (175 tracks).
2. Track positions `t_k = 1 + floor(3.5 k)` for k = 0..49. Pass A is wanted for
   even k and D for odd k. Frames of the wanted pass are sorted by ID and tried
   from the median outward, then frames of the opposite pass. The four frames
   of `comet_licsar_s1_unwrapped_phase_f32` are excluded.
3. Per frame: list `interferograms/` and keep pairs with a baseline of exactly
   6 or 12 days, newest first (by second date, then first date). HEAD each
   candidate `geo.cc.tif`; many recent pairs answer 403 or 404 and are skipped
   (at most 30 HEADs per frame). The first readable file is checked against
   the TIFF IFD (16 KB range GET): uint8, SampleFormat 1, 1 band, Deflate,
   Predictor 2, strips, pixel scale 0.001 deg. Then 16 x 24 strips are range-GET
   and decoded to estimate the value histogram. The pair is accepted when the
   largest single-value share is <= 0.6 and >= 50 codes appear. If the newest
   readable short pair fails layout or fill, the whole frame is skipped.
4. Positions that fail move on to the next frame. `selection_log.tsv` lists every
   frame and pair tried, with its outcome (for example `fill zf_est=0.998` for
   ocean-dominated frames and `badlayout:bps=(32,)...` for a float-coded 2024
   file in 151D_05042). Track 67 (position 19) has only two frames, neither
   qualifying, so the selection holds 49 frames.

## Decoding

`scripts/licsar_cc.py` is pure stdlib. It parses classic TIFF and BigTIFF and
requires a single band, BitsPerSample 8, SampleFormat 1, PlanarConfiguration 1,
strips (tiled files are rejected), Compression 8, Predictor 2, and a pixel scale of
0.001 deg. Per strip it inflates with zlib, then undoes the horizontal
differencing within each row of `width` bytes (running sum mod 256). RowsPerStrip
varies per file (1, 2, 3, 6, 7) and is handled generically. The build decoder uses
`itertools.accumulate` and masks afterwards. The verify decoder is independent:
one `zlib.decompress` per strip and a modular accumulate per element. `selftest`
round-trips synthetic TIFFs (classic and BigTIFF, RowsPerStrip 1/2/3/full/oversized,
partial last strip) through both decoders. It also checks a known delta sequence
and confirms that a corrupted strip, BitsPerSample=32 and fill-dominated rasters are
rejected. On two real probe files the two decoders agreed byte-for-byte.

## No-data and fill policy

Zero is the upstream off-swath/no-data code. It is kept as 0. The index records
`zero_count`, `zero_fraction`, `max_value_share` and `distinct_values` per raster.
download.sh, build and verify reject any raster where one value covers more than
70 % of the pixels (Strict v2 flags >= 80 %), with fewer than 100 distinct codes, or
that is constant. The probe zero fractions of the chosen files range from 0.32 to 0.57;
the realized full-raster zero fractions (= largest value share) are 0.31 to 0.53.

## Breadth measurements (Strict v2, build phase 2026-12-24)

`tools/autocollect/strict_v2.py gate` verdict: OK. No redundant series, no fill
warning (sampled mode_share 0.517) and no interleave warning. Candidate:
best_bf 1.875, gap -0.63 %.

| reference family | fdist | d_bf | c_top3 |
|---|---|---|---|
| local mpc_landsat_c2_l1_mss_dn_u8 (nearest) | 0.136 | 0.412 | 0.412 |
| tr_ood landsat5_mss_l1tp_dn_u8 | 0.181 | 0.503 | 0.503 |
| local usgs gloria_backscatter_dn_u8 | 0.366 | 0.009 | 0.022 |
| local earthbigdata summer_vv_coh12_u8 | 0.979 | 0.034 | 0.025 |
| tr_ood summer_vv_coh12_u8 | 0.969 | 0.047 | 0.065 |

GLORIA and the EarthBigData coh12 mosaics compress about as well as this
family under the depth-3 oracle, but their feature fingerprints are far apart.
Landsat MSS is the reverse: close features, very different compressibility.
None meets all four clone conditions.

## License

The data are derived works of Copernicus Sentinel data, under the EU Legal notice
on the use of Copernicus Sentinel Data and Service Information. That notice grants
free reproduction, distribution, communication to the public, and
adaptation/modification, with attribution. The CEDA catalogue record for "LiCSAR
interferometry products" also states the Open Government Licence v3.0. The rights
evidence is the same as for the accepted `comet_licsar_s1_unwrapped_phase_f32`.
Verbatim quotes are in `manifest.toml` `[license].notes`. Required acknowledgement:

> LiCSAR contains modified Copernicus Sentinel data 2021-2026 analysed by the
> Centre for the Observation and Modelling of Earthquakes, Volcanoes and Tectonics
> (COMET). LiCSAR uses JASMIN, the UK's collaborative data analysis environment
> (http://jasmin.ac.uk)

Cite Lazecky et al. 2020 (doi:10.3390/rs12152430) and the CEDA record
(https://catalogue.ceda.ac.uk/uuid/52cda2e0e6c04272ae15ac836c1e8493).

## Run

```bash
bash staging/comet_licsar_s1_interferogram_coherence_u8/download.sh   # ~203 MB
bash staging/comet_licsar_s1_interferogram_coherence_u8/build.sh
bash staging/comet_licsar_s1_interferogram_coherence_u8/verify.sh
```
