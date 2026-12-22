# Geobasis NRW 3D-Messdaten full-waveform echo pulse width uint8 development

## Outcome

Accepted `geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8`. It holds the per-return echo pulse width ("Echoweite") from the North Rhine-Westphalia state airborne full-waveform laser scanning programme, emitted as native uint8.

This is a new quantity in the laser-range modality. The closest existing families are different quantities:

- `nyu_dublin2015_riegl_fwf_lidar_waveform_u8` holds raw waveform digitizer samples, not one derived width per echo.
- The local 8-bit LAZ recipes hold return number, classification, scan angle and mobile-lidar intensity.
- `hprc_revio_fiberseq_hifi_pulse_width_u8` is PacBio polymerase kinetics, an unrelated process.

The only other Geobasis NRW recipe is the LoD2 CityGML easting f64, which is a different product.

## Source and rights

- **Source:** OpenGeodata.NRW, <https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/3dm_l_las/>
  - anonymous HTTPS
  - an XML folder listing of 35,860 LAZ tiles, about 3.49 TB
- **Tile metadata:** `3dm_meta.zip` → `3dm_nw.csv`, which gives the acquisition date (Aktualitaet) for each tile.
- **Field meaning:** *Nutzerinformationen für die 3D-Messdaten aus dem Laserscanning für NRW* (Stand 02/2020).
  - sha256 `d08d1aa2…`
  - Page 4, "zusätzlicher Dateninhalt der ALS-Daten ab 2017": "User Data (belegt mit der Pulse width [Echoweite])"
  - Figure 2 there shows pulse width as the width of each echo in the received waveform.
  - The unit is not documented.
- **License:** Datenlizenz Deutschland – Zero 2.0.
  - The pinned PDF (Stand 3/2020, sha256 `313f49bd…`) covers all Geobasis NRW data and services: "Jede Nutzung ist ohne Einschränkungen oder Bedingungen zulässig."
  - No attribution is required.
- **Downloaded:** 24 tiles, 1,656,925,588 bytes, each sha256-pinned in `sources.tsv`.

## Shape and conversion

Each natural record is one complete official 1 km × 1 km 3D-Messdaten tile (`3dm_32_<E>_<N>_1_nw.laz`). The tile format is:

- LAS 1.2, PDRF 1, 28-byte records
- LASzip 3.4 compressor 2, POINT10 v2 + GPSTIME11 v2, 50,000-point chunks
- system id "Geobasis NRW", software LAStools

Tiles are decoded with the repository's pure-stdlib `tools/laz/laszip.py`. Two record bytes drive the conversion:

- Byte 17 (User Data) is copied unchanged, in file order.
- Byte 15 decides removal: records with the synthetic bit 0x20 set are dropped. These are NRW's interpolated fill classes 26, 9 and 21, which the Nutzerinformationen mark as synthetic and which are not echoes.

Nothing else is changed: no clipping, offset or rescale, and no other fields are emitted.

**Selection rule.** It never looks at User Data:

1. Aktualitaet must fall in 2022-01-01..2024-03-31.
2. The listed size must be in [50 MB, 100 MB).
3. Tiles are stratified by calendar year. Within each year they are sorted by name, and the 8 at ranks floor((2i+1)·m/16) are kept.

**Why this window.** The author's prefix probes (about 190 tiles) found two incompatible regimes outside it:

- 2020–2021 blocks use a coarse 0–18 or constant alphabet.
- The winter 2024/25 campaign includes blocks with an offset scale, where single-return ground echoes read about 51 instead of 2–8.

The build and verify both enforce the following:

- decoded record count equals the header count
- the decoded return-number histogram for returns 1..5 equals the header's points-by-return
- kept + synthetic equals the header count
- each tile has at least 40 distinct values
- no single value covers 80 % or more of a tile
- at least 25 % of each tile's values are ≤ 10

## Accepted output

| Measure | Value |
|---|---|
| Tiles / samples | 24 (8 per year: 2022, 2023, 2024) |
| Header records | 264,821,073 |
| Synthetic records dropped | 1,521,836 (450 to 288,093 per tile) |
| Primary values = bytes | 263,299,237 |
| Smallest / median / largest sample | 8,701,790 / 10,391,527 / 14,416,945 values |
| Values over all tiles | p10 1, p50 4, p90 18, p99 64, mean 8.44, 256 distinct |
| Share of 0 / of values ≤ 10 / of 255 | 9.9 % / 79.5 % / 0.33 % |

Spread by year:

| Year | p50 | p90 | p99 | Mean | Share 0 | Share 255 |
|---|---|---|---|---|---|---|
| 2022 | 4 | 16 | 46 | 7.19 | 9.9 % | 0.03 % |
| 2023 | 4 | 22 | 87 | 10.42 | 10.1 % | 0.78 % |
| 2024 | 4 | 16 | 60 | 7.74 | 9.6 % | 0.18 % |

Strict v2 result:

- Verdict OK. best_bf 1.854, top operation `zl.tokenize_numeric`, gap −2.4 %.
- Nearest family: `boreas_velodyne_alpha_prime_intensity_u8`, at fdist 0.283, d_bf 0.214, c_top3 0.217. Not a clone.
- No redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0. All 24 tiles were re-decoded through the whole-file path and re-extracted with `struct.iter_unpack`; bytes, hashes, histograms, header histograms and manifest totals all matched.
  - Caveat: `decode_points` is `iter_chunks` joined, so verify re-runs the same decoder.
  - Decoder integrity rests on the return-number versus points-by-return equality, and on each chunk's consumed bytes matching the chunk table.
  - My own decode of the first 400k records of `347_5668` (88,081 synthetic) matched the sample prefix exactly.
- **Build is local:** `build.sh` has no network calls. It re-validates every LAZ file against the pinned size, sha256 and header fields.
- **Rights and field meaning:** I opened both pinned PDFs. The license text covers the exact product, and page 4 of the user information confirms User Data = pulse width. There are no credentials in any script.
- **Bytes:**
  - Per-tile low end is the same in every tile: share of 0 7.8–13.5 %, mode 1 or 2, odd codes 47–50 %.
  - The streams carry 4.0–4.7 bits per value, with lag-1 r 0.06–0.55 and 7–10 % repeats of the previous value.
  - The data is natural and structured; nothing is degenerate or widened.
- **Homogeneity fingerprint:** I decoded every 8th chunk of every tile and computed User Data per class and return type.
  - Single-return ground echoes have p10 0–1 and p50 3–6 in 23 tiles. The 2025 offset regime does not appear.
  - Tile `423_5755` (2023-11-22) has wider ground echoes (p50 8, p90 39). Its last-of-multi echoes (p50 3, p90 17) are identical to the same-day tile `434_5760`, which points to terrain broadening rather than a rescale.
- **The 255 code:**
  - In the 2023-02/03 tiles, 255 sits about 98 % on single-return echoes, mostly class 2, with normal intensity (median about 43k, the same as other points) and typical neighbours (about 5). There it behaves like a "width not determined" code.
  - In the 2022-12 tile it sits on low-intensity multi-return vegetation, consistent with saturation.
  - The manifest's "255 is native saturation" wording is therefore only partly accurate. The code is native, kept unchanged, and is 0.33 % of all values (at most 2.7 % of one tile), so it does not break homogeneity.
- **Novelty:** `novelty.py` term, type, instrument and archive queries found no echo-width family locally, in the registry, in the ledger or downstream. `--url` crashes on an existing recipe URL ("Invalid IPv6 URL"); a manual grep found no other use of the 3dm_l_las source.
- **Re-runs:** The listing and `3dm_meta.zip` are republished weekly. A re-run fails if Geobasis NRW re-delivers a pinned tile with a different size, timestamp or sha256.
