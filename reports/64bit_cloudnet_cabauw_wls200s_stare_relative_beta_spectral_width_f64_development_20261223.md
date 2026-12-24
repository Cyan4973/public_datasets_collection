# Cloudnet Cabauw WindCube WLS200S vertical-stare relative_beta and spectral width float64 development

## Outcome

Accepted `cloudnet_cabauw_wls200s_stare_relative_beta_spectral_width_f64`. It holds raw vertical-stare files of the single KNMI Vaisala WindCube WLS200S pulsed coherent Doppler lidar (serial 218) at Cabauw/CESAR, archived by ACTRIS Cloudnet.

This is the first WindCube instrument line in the corpus, and the first 64-bit atmospheric lidar backscatter family. The four existing `atmospheric_lidar_backscatter` families (CL51, CHM15k, LD40, miniMPL) are all 16- or 32-bit. It also adds the Doppler spectrum width, a quantity no existing family carries. The nearest Cloudnet relative, `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`, comes from a different vendor and format (HALO ASCII .hpl) and carries radial velocity and SNR+1. Novelty label: `new_content_same_modality`, since lidar backscatter already exists at other widths; the spectral width is a new quantity within it.

In the first cycle the recipe sampled every 5th day from 2025-03 and mixed ten relative_beta calibration epochs: K180 ranged from 1.46e-5 to 1.98e-3, and per-sample entropy split into two regimes that did not overlap. The repair restricted the selection to the single current epoch (2026-07-03 onwards). It also added a per-file calibration check, run in download, build and verify.

## Source and rights

- Source: Cloudnet raw-files API (`https://cloudnet.fmi.fi/api/raw-files/{uuid}`) and download endpoint (`https://cloudnet.fmi.fi/api/download/raw/{uuid}/WLS200s-218_<date>_<time>_fixed_<seq>_75m_200s.nc`)
- Instrument: uuid `dca88604-798e-4647-a44d-ec61ea412301`, PID `https://hdl.handle.net/21.12132/3.dca88604798e4647`, owner KNMI
- Files: 170, each 5,857,734 bytes (995,814,780 in total). uuid, size and MD5 are pinned in `sources.tsv` (sha256 `aff20038133aaea3e115c9e22e08f20bbcb044e29151648ad8c8e97678b32631`, pinned in `scripts/wls.py`)
- License: CC BY 4.0. docs.cloudnet.fmi.fi: "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." The statement is portal-wide, and the per-file API records carry no other terms. This is the same basis as the accepted Cloudnet raw-file recipes (HALO, LD40, CL51, miniMPL, FD12P, WIBS-5).

## Shape and conversion

- Natural record: one complete 10-minute vertical-stare file (`STARE_75m_1000ms_150m_including_200m_10min`, resolution file `75m_200s`), with one `Sweep_<n>-1` group of 600 one-second rays x 194 range gates (150 m, 200 m, then 225–14,550 m in 75 m steps).
- Selection: the first file of at least 5,000,000 bytes at or after 12:00 UTC, every day 2026-07-03..2026-12-20 (171 slots). 2026-12-18 is skipped: its 12:00 file has ray 300 NaN at all gates. Scan ids: 99 (5 files), 114 (145), 120 (20).
- `Sweep_*/relative_beta` and `Sweep_*/doppler_spectrum_width` are contiguous (layout v3 class 1), unfiltered, little-endian IEEE binary64. Their storage is copied byte for byte, in ray-major order.
- `cnr` is read only for the calibration-epoch check: the median of relative_beta / 10^(cnr/10) at gate 180 must lie in [6.60e-5, 6.86e-5], and at gate 100 in [5.58e-5, 5.80e-5]. It is never emitted. Radial wind, its confidence index and status, and all coordinates are not emitted either.
- Missing-value policy: NaN/inf is fatal. relative_beta must be >= 0 (no -0.0) and on the 1e-9 lattice. Exact +0.0 is the source's rounding of beta < 5e-10 and is kept: 14 samples contain any, at most 2 values per sample. The width must lie in (0, 10] on the 0.01 lattice.
- Width: 64-bit is the native source dtype. The decimal values are not float32-exact, so a float32 cast would change them.

## Accepted output

| series | samples | values/sample | bytes | range | distinct/sample | mode share |
|---|---|---|---|---|---|---|
| `wls200s_stare_relative_beta_f64` | 170 | 116,400 (600x194) | 158,304,000 | 0 to 5.99057e-4 | 204–8,622 (median 2,655) | 0.012–0.035 |
| `wls200s_stare_doppler_spectrum_width_f64` | 170 | 116,400 (600x194) | 158,304,000 | 0.16 to 2.92 | 275–276 | 0.134–0.225 (always 0.16) |

- Total primary: 340 samples, 39,576,000 values, 316,608,000 bytes
- Realized K180: 6.7255e-5..6.7348e-5; K100: 5.6789e-5..5.6929e-5
- Aggregate SHA-256 (samples concatenated in index order):
  - relative_beta: `aa16d45abdd5edb387cdcb664649c2b3815566bd4d3db7d8a8a166f3e4566a99`
  - spectral width: `20bba805d675615ebec4b144980e84f57027a3e08df1f6d0bc037719ffb37d98`
- Strict v2: OK.
  - relative_beta: best_bf 8.19, gap −0.64%; nearest `uci_wine_quality:wine_chlorides` at fdist 0.303.
  - spectral width: best_bf 10.09, gap −0.02%; nearest `usgs_nwis_dissolved_oxygen_daily` at fdist 0.227.
  - No redundant series, no sibling clones, no fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` printed PASS with no warnings.
- **verify.sh:** I ran it myself; all 340 samples were re-derived and byte-compared by the second decode path (creation-order links, raw message walk, struct unpack, integer-quantum lattice test, statistics.median for K).
- **Local-only build:** build.sh, verify.sh and wls.py make no network calls. h5lite.py is byte-identical to the copy in the accepted Jülich recipe.
- **Bytes** (inspected with struct):
  - Words such as `0x3e8da9808ed30e7d` decode to 2.21e-07, so the samples are true IEEE f64.
  - Ray-major layout confirmed: log-beta autocorrelation at lag 194 (0.68–0.96) is at least as high as at lag 1.
  - Physically plausible profiles: noise floor about 4e-8, cloud and aerosol returns up to 9.5e-5.
  - The 2e-9 mode in 34 samples comes from the low-signal band at gates 10–23.
  - Width piles up at its two clip values and is nearly white between them.
- **Homogeneity across all 170 samples:**
  - One scan file name, 600 rays and one gate grid in every file.
  - Per-sample entropy is unimodal: relative_beta 6.5–8.75 bits (median 7.28); width 6.08–6.53.
  - Per-month and per-scan-id medians are flat (7.05–7.51 bits for beta).
  - All SHA-256 digests are unique within each series.
- **Scope:** sources.tsv covers every day 2026-07-03..2026-12-20 except 2026-12-18. Its sha256 matches the pin.
- **Rights:** I opened the license page at docs.cloudnet.fmi.fi myself. A grep for credential patterns found nothing.
- **Novelty:** `novelty.py --url` crashes on bracketed placeholder URLs in other manifests (a tool bug), so I ran it through a /tmp wrapper.
  - The Cloudnet host is shared with 8 accepted recipes, all from different instruments.
  - The terms wls200s, windcube, relative_beta and spectral_width have no hits locally or downstream.
  - The instrument line `vaisala_windcube_wls200s_doppler_lidar` has 0 members, and `doppler_lidar_spectral_width` has 0 members.
- **Residual notes (not blocking):**
  - Spectral width is low-cardinality (276 levels), but it is a genuine native quantity that Strict v2 measured as distinct.
  - The README's "early Strict v2 probe" paragraph cites nearest families from a 2-file probe, which differ from the full-build measurement.
