# ICOADS IMMA1 ship visual wave height/period uint8 development

## Outcome

Accepted `ncei_icoads_imma1_ship_visual_wave_height_period_u8`. It is the first ICOADS family in the corpus: human visual sea-state estimates reported by Voluntary Observing Ships, taken from the IMMA core of the ICOADS Release 3.0 final-untrim monthly files.

The nearest existing families are a different material:
- `noaa_ndfd_conus_marine_wave_height_decimetre_u8`: forecaster/model raster grids.
- `noaa_ndbc_stdmet_dominant_wave_period_centisec_u16`: buoy instrument spectra-derived periods.
- downstream `ndbc_wvht`: 64-bit buoy significant wave height.

Strict v2 measured STRONG on all three series.

## Source and rights

- Source: NOAA NCEI ICOADS R3.0 archive, final-untrim monthly IMMA1 files `IMMA1_R3.1.0_YYYY-MM.gz`, from https://www.ncei.noaa.gov/data/international-comprehensive-ocean-atmosphere/v3/archive/final-untrim/
- Selection: 55 files, months 1968-01 + 7k for k = 0..54 (through 1999-07). The 7-month step gives each calendar month 4–5 files.
- Download size: 2,410,281,889 bytes. Names, sizes and listing mtimes are pinned in `scripts/pinned_files.tsv`, and the SHA-256 of every file is recorded in `SHA256SUMS` at download.
- Rights:
  - The NCEI ISO metadata for this exact object (gov.noaa.ncdc:C01595, "ICOADS Release 3.1 Final, Individual Reports in IMMA1", linking to the final-untrim URL) carries only a citation request and use/distribution liability disclaimers, with no use restriction.
  - The NCEI product page says "These products are freely distributed worldwide."
  - This is a U.S. federal NOAA distribution, on the same basis as the accepted NCEI recipes.
- Citation: Freeman et al. 2017, doi:10.1002/joc.4775.

## Shape and conversion

**Natural record.** One natural record is one monthly IMMA1 file, the archive's distribution unit. Within it, reports interleave many ships in source deck/time order. Each primary sample holds one IMMA core field for one month, in stored record order, with blanks dropped.

**Series.**
- `wh_wind_wave_height_half_metre_u8`: core field 45 WH, columns 101–102, 0.5 m units.
- `sh_swell_height_half_metre_u8`: core field 48 SH, columns 107–108, 0.5 m units.
- `wp_wind_wave_period_seconds_u8`: core field 44 WP, columns 99–100, whole seconds.

**Conversion.** The 2-character field goes through `int()` into one uint8, with no rescaling. Rare codes (WH/SH 99 and the >=30 tail, WP 99) are kept as stored.

**Filters.**
- Ship platforms only: attachment-1 PT 0–5. This removes the NDBC buoy and C-MAN instrumental waves that ICOADS stores in the same fields.
- Records whose Immt attachment flags measured waves (WMI 1–9) are dropped: 63 records.
- For WP, values with WX=1 (period converted from code, per the IMMA1 doc) are dropped: 1,474,052 values.
- WH/SH=67 from deck 732 is treated as missing. This is a placeholder that the deck writes with WD/WP/SD/SP blank in 1974–1981. It removes 53,140 WH and 40,483 SH values.

**Records and lines.**
- 40,114,136 lines in total. 22,053,452 are Uida/Rean-qc/Ivad secondary lines, which are skipped.
- 18,060,684 records, of which 10,381,635 ship records are kept.
- Dropped: 7,666,884 records for non-ship PT, 12,102 for blank PT, and 0 for missing attachment 1.

## Accepted output

- Primary samples: 165 (55 per series), with no excluded samples.
- Primary values and bytes: 18,767,179.
  - WH: 7,687,015 values; per sample 68,735–187,628.
  - SH: 5,588,119 values; per sample 47,268–140,000.
  - WP: 5,492,045 values; per sample 7,039–144,503. The 1968–1969 samples are small because of WX=1 code conversions.
- Median sample: 117,910 values.
- Value sets:
  - WH and SH: 0–99, with only 0.15% / 0.24% of values >=30.
  - WP: 0–30 plus 99.
  - Modes are WH 1 (27.0%), SH 3 (16.6%) and WP 3 s (21.8%).
- Aggregate decoded SHA-256 (index order series_id, year_month): `8f56e0554fe50f3295a52db6e6d3501009e6eeb629e73b71b496a6273291b1c6`
- Strict v2: STRONG.

  | series | nearest family | fdist | best_bf | gap_pct |
  |---|---|---|---|---|
  | WH | `tr_ood:meped_tel0_e2_codes_u8` | 0.515 | 2.78 | -0.01 |
  | SH | `gnomad_..._format_dp_read_depth_u8` | 0.490 | 2.42 | -0.38 |
  | WP | `cern_..._track_silicon_hit_counts_u8:vtx` | 0.489 | 2.58 | -0.03 |

  There are no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py` PASS with no warnings.
- I ran `verify.sh` myself and it passed: the SHA256SUMS check plus the independent re-derivation of every byte, index field, ingest counter and manifest total.
- I wrote my own stdlib parser (gzip text and fixed columns, without the attachment walk). It matched the stored WH/SH/WP bytes exactly for 1975-01 and 1990-03. For 1999-07 it was off by exactly the 34 WMI-measured records my parser did not drop.
- Per-deck probes (1975-01, 1990-03, 1999-07):
  - All major decks (926, 927, 128, 888, 892, 792, 254) share the same WH/SH/WP climatology.
  - The deck-732 value 67 is a placeholder: 7,066 of 33,943 deck-732 WH values in 1975-01, with WD/WP/SD/SP blank on sample records. The rest of that deck is normal.
  - The SH=0 share varies by deck (reporting practice for the calm/no-swell code), not by units.
- Text extracted from `R3.0-imma1_short.pdf` confirms:
  - WH and SH are in 0.5 m units.
  - WP has been in seconds since 1968, with WX=1 marking code conversion.
  - NDBC buoy waves are stored in WH/WP, which the PT filter removes.
  - The R3.0 final product omits DUPS>2. Ship records showed only DUPS 0/1/2, and exact repeated keys were 23 of 202,778 (1975-01) and 59 of 199,907 (1990-03).
- Rights: I fetched NCEI ISO metadata C01595 and C00967 (the R3.1 and R3.0 Final IMMA1 individual reports) and the NCEI product page.
- Novelty: I ran `novelty.py --terms` and the type/instrument/archive lookups, which found no ICOADS family anywhere. `--url` crashes on an unrelated malformed URL in another recipe, so I grepped by hand instead.
- No credentials in any script, no personal data emitted (call signs are not written).
- Minor nit, not blocking: the README's per-sample WP range says "7k-200k", but the realized maximum is 144,503.
