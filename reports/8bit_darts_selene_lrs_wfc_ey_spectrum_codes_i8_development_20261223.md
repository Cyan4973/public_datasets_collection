# SELENE LRS WFC Ey spectrum int8 development

## Outcome

`darts_selene_lrs_wfc_ey_spectrum_codes_i8` is accepted. It comes from the ISAS/JAXA DARTS PDS3 archive SLN-L-LRS-4-WFC-SPECTRUM-V1.0.

The family contains native signed 8-bit electric-field intensity spectra from the Waveform Capture (WFC) receiver of the Lunar Radar Sounder on SELENE (Kaguya), measured on the Ey dipole. Each spectrum has 351 frequency bins from 0 to 1005.855 kHz, and the receiver produces one spectrum every 8 s.

**Relation to other recipes:**
- **Akebono** (`darts_akebono_pws_spw_n2_topside_ionogram_rx_i8`): also from DARTS, but a different product. Akebono is an active topside-sounder echo raster (frequency × delay); this is a passive natural-wave spectrogram (time × frequency).
- **Rejected SELENE LRS u16** (`darts_selene_lrs_sounder_range_compressed_waveform_u16`): its retry condition named the WFC spectra as the path to try next. This recipe follows it.

**Novelty:** plasma-wave spectral intensity already exists at 8 bits in the corpus (Voyager-1 PWS spectrum analyzer u8). This family is therefore new content in a known modality.

## Source and rights

- **Source:** anonymous HTTPS at https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0/. The archive has 410 day directories, each holding 12 two-hour CDF files `LRS_WFC_V010_<yyyymmddhh0000>.cdf` (CDF 2.7, uncompressed, Generation_date 20091110).
- **Pinned scope:** 960 files over 80 days, totalling 402,316,612 bytes. Each file's exact size comes from a HEAD request and is pinned in `sources.tsv`. Per-file sha256 values are recorded at download time in `SHA256SUMS`, and `verify.sh` re-checks them.
- **License:** the DARTS dataset page lists ISAS/JAXA as copyright holder and the ISAS data policy as license. The policy:
  - allows free commercial and non-commercial use, copying and modification;
  - requires the credit "ISAS/JAXA";
  - follows the Government of Japan Standard Terms of Use 2.0;
  - says it is compatible with CC BY 4.0.
- **Rules_of_use:** each CDF's `Rules_of_use` attribute asks users to contact the LRS PI and the WFC data manager before presentations or publication, and to send reprints. This is a courtesy and authorship request, the same kind as in the accepted Akebono recipe. The README quotes it without the contact details. The `Acknowledgement` attribute and the instrument citations (Ono et al. 2008; Kasahara et al. 2008) are recorded.

## Shape and conversion

- **Natural record:** one two-hour CDF. A sample is the kept `Ey` records of that file, written row-major as `[spectra][351]` in stored record and frequency order. The bytes are copied unchanged from the CDF_INT1 variable.
- **Decoding:** a pure-stdlib CDF v2 reader follows CDR → GDR → zVDR → VXR (nested and next-chained) → VVR. It aligns `Ey`, `Mode`, `Gain`, `PostGap` and `Epoch` by record number, never by concatenation.
- **Checks on every file:**
  - the variable set and types;
  - the Ey attributes: UNITS dB, FILLVAL -100, VALIDMIN -80, VALIDMAX 80;
  - the sha256 of the 351-bin Frequency grid against a pinned value.
- **Keep rule:**
  - Mode == 30 (0x1E: Y channel, both bands, FFT) and Gain == 24;
  - PostGap != 32 (PDC-TI error);
  - all 351 values within -80..80.

  Files keeping fewer than 50 spectra are skipped.
- **Why one receiver state:** the other states differ in mean level by up to about 30 codes, and some use a different generation process (WAVE mode, e.g. state (14, 26)).
- **Why spectra are dropped rather than edited:** the valid-range filter removes fill values and a documented period-4 artefact in the top 8 bins (about 937–1006 kHz). Spectra are dropped whole; nothing is edited.
- **Units:** the reference level of the dB codes is not documented in the archive, so the values are described as intensity codes.

## Accepted output

| | |
|---|---|
| Files decoded | 960 (no refused CDF features) |
| File decisions | 629 kept, 305 `no_rows`, 26 `few_rows` |
| Ey records seen | 738,857 |
| Dropped as other state | 532,641 |
| Dropped for PostGap error | 5,367 |
| Dropped as out of valid range | 18,925 |
| Records passing the filter | 181,924 (181,466 in emitted samples) |
| Primary samples | 629, from 73 of 80 days, 2007-12 to 2008-09 |
| Primary values / bytes | 63,694,566 |
| Rows per sample | min 54, median 249, max 834 (351 columns each) |
| Values per sample | min 18,954, median 87,399, max 292,734 |
| Distribution | 148 distinct codes, range -80..70, modal -11 at 4.86% |
| Strict v2 | OK. Nearest `ascad_atmega8515_raw_trace_i8`: fdist 0.196, d_bf 0.195, c_top3 0.195. Best ratio 1.97 (`zl.delta_int`), gap_pct -6.34 |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it reported verify OK with the same totals. Its reader is independent of the build reader: it scans CDF records linearly, re-derives all 960 file decisions and byte-compares all 629 samples.
- **Bytes:** I parsed every sample with struct.
  - The row count matches the index everywhere.
  - None of the 181,466 rows is repeated, either within a sample or globally.
  - No frequency column is constant or has sd below 1.
  - Per-sample mean ranges -16.0..+3.2 and sd 7.0..15.7.
  - Per-sample distinct codes are at least 60, and the maximum modal share is 7.5%.
  - The tails are smooth, with only 9 values at -80, so nothing is clipped at the valid limits.
  - I found no column pairs that are byte-identical in every sample.
- **CDF metadata:** I decoded a pinned file with the recipe's reader.
  - Ey CATDESC 'Electric Field average intensity (Y-channel)', UNITS dB.
  - The Mode and Gain VAR_NOTEs match the README.
  - The Frequency grid is strictly increasing (0–9.77 kHz at 76.9 Hz, then 10.38–1005.855 kHz).
  - The file's states were (30, 24) and (14, 26). That confirms the state pin.
- **Rights:** I opened the ISAS data policy and the DARTS dataset page myself. The page lists ISAS/JAXA as copyright holder and the policy as license. No script contains credentials, and no personal data is emitted.
- **Novelty:** the `novelty.py` term search finds no SELENE WFC material in datasets, the registry, the ledger or downstream. The `--url` mode crashed with a ValueError inside the tool, so I grepped manifests for the DARTS host instead.
  - The type, instrument and archive query shows three plasma_wave_spectral_density families (Voyager PWS u8, EMFISIS f32, Wind TNR f64) and none with the same instrument line.
  - The driver's Strict v2 run shows no redundant series, sibling clones, fill warnings or interleave warnings.
- **Volume:** 629 samples is well above the 50+ guidance. 63.7 MB from 402 MB downloaded is a coherent, evenly spaced bounded subset of the roughly 200 MB available in the window.
