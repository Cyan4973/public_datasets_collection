# MESSENGER MASCS VIRS visible-channel raw spectra int16 development

## Outcome

Accepted `nasa_pds_messenger_mascs_virs_vis_spectra_i16` from the NASA PDS
Geosciences Node volume `MESSMAS_1001` (data set
`MESS-E/V/H-MASCS-2-VIRS-EDR-V1.0`).

- **What a sample is:** one VIRS visible-channel EDR observation file. It holds
  the raw detector DN of the 512-element Si array grating spectrograph (about
  300-1050 nm), pixels 0..361, for every spectrum along a Mercury ground track.
  The interleaved on-board dark spectra are included.
- **Novelty:** it is the corpus's first passive reflected-light point
  spectrometer family. Raw array-spectrometer DN spectra already exist at
  16 bits (ChemCam LIBS EDR, SHERLOC Raman), so novelty is recorded as new
  content in a known modality.
- **Breadth (zlsim):** rated OK. The nearest family is
  `nasa_heasarc_batse_cont_counts_i16` at distance 0.0794 (loss 0.166).
  `lcls_mec_line_visar_streak_u16` (0.0816) and ChemCam (0.106) compress it
  within 3%, but both are far above the 0.05 distance threshold.

## Source and rights

- **Source:** `https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mascs-2-virs-edr-v1/messmas_1001/`
- **Products:** 407 `virsve_<phase>_<yyddd>_<hhmmss>.dat` tables with their
  PDS3 labels, plus `label/virs.fmt` (22,240 bytes, MD5
  `59878a04c992cedf9f5bb7c52ac66f9b`).
- **Downloaded bytes:** 202,797,123 for the tables and labels, plus 22,240 for
  the FMT.
- **Pinning:** `sources.tsv` (SHA-256
  `a8400ec7348300f8332accc348b51145f8eb8c7cfa24fab36a8bd3243f6c33a8`) lists
  for every file:
  - URL, byte size, and the MD5 from `index/md5.tab`;
  - row count, INT_TIME, PERIOD, DARK_FREQ and dark-row count.
- **Licence basis:**
  - NASA SMD scientific information policy: "information produced from
    SMD-funded scientific research activities be made publicly available".
  - MESSENGER is a NASA Discovery mission; MASCS was built by LASP. The EDRs
    are archived for anonymous access in NASA PDS.
  - The volume has no explicit CC/PD text and states no restriction.
  - This is the same basis as the accepted MESSENGER GRS, ChemCam, Diviner and
    PIXL recipes.

## Shape and conversion

**Row layout.** Each EDR row is 1102 bytes:

- a 78-byte big-endian header (timing, geometry, TEMP_1/TEMP_2, lamp flags,
  BINNING, START_PIXEL, END_PIXEL, SPECTRUM_NUMBER);
- `SPECTRUM_DATA`, 512 x 2-byte MSB_INTEGER, zero-padded after END_PIXEL.

**Signedness.** The SIS (`document/virsedrsis.txt`, item 24) calls it "MSB
Integer ... the uncompressed spectrum at full 16-bit resolution". Every other
integer column is unsigned. The mission EDR-to-CDR code reads the spectrum as
signed int16 and uses 32767 as the saturation code and 0 as the invalid
marker.

**Conversion.** For each row, the recipe asserts that pixels 362-511 are zero,
keeps pixels 0..361 unchanged, and writes them little-endian. Header fields go
to the index as metadata only.

**Selection for homogeneity:**

- **Days:** every 30th of the 1509 Mercury-orbit day directories
  (`index % 30 == 15`), which gives 50 days. 42 of them hold qualifying
  products.
- **Products:** VIS channel only (the NIR `virsne` detector is excluded). A
  product needs at least 50 rows, and every row must have BINNING=1, pixels
  0..361, both lamps off, a contiguous SPECTRUM_NUMBER, and one
  INT_TIME/PERIOD/DARK_FREQ for the whole file. The label must show
  TARGET_NAME MERCURY, VIRSVIS and a MERCURY ORBIT phase. 38 of the 445
  products with at least 50 rows were binned or windowed readouts and were
  excluded.
- **Invalid-value gate:** drop a product with more than 0.1% zeros, or one
  that is constant. Nothing was dropped.
- **Illumination gate:** a non-dark spectrum counts as lit when its mean
  exceeds the product's median dark-row mean by more than 50 DN. A product
  with fewer than 1% lit spectra is dropped.
  - 28 products were dropped: 27 with no lit spectra and one with 1 of 214.
    They are dark-only passes with a value range of 138-646 DN.
  - The next product kept has 2.2% lit spectra.

**Kept variation:**

- Integration times of 1 s (130 products) and 2 s (249 products).
- Interleaved darks, 6,650 of 180,524 rows.
- 15 hot perihelion products from 2012-08-20, with a dark level above
  -20,000 DN, on the continuous thermal dark-current curve. They are flagged in
  the index by `dark_level_dn` and `temp_1_median_c`.

## Accepted output

| Item | Value |
|---|---|
| Products pinned | 407 |
| Products dropped by the illumination gate | 28 |
| Primary samples | 379 (one EDR file each) |
| Rows (spectra) | 180,524, of which 6,650 are darks |
| Primary values | 65,349,688 |
| Primary bytes | 130,699,376 |
| Values per sample | 18,100 minimum, 113,306 median, 902,104 maximum |
| Value range | -31,582..23,188 |
| Zero (invalid) or 32767 (saturated) values | none |
| Days | 42, from 2011-04-24 to 2015-04-07 |
| Products by phase | orb 82, ob2 110, ob3 133, ob4 50, ob5 4 |
| DARK_FREQ | 5 (16 products), 10 (47), 20 (169), 40 (147) |

## Judge checks

- **gate.py:** PASS, no warnings (values 65,349,688; median 113,306).
- **verify.sh, run by the judge:** `verify=ok samples=379 values=65349688
  bytes=130699376 dropped=28`. It is an independent decoder that re-hashes
  the MD5s, re-checks labels, FMT and readout config, re-derives both gates
  and the index metadata, and byte-compares every sample.
- **Local-only build:** `build.sh` and `virs.py` contain no network code. Only
  `discover.py` uses curl, and it is metadata-only and not used for rebuilds.
  The download directory holds exactly the 815 pinned files. No credential
  patterns appear in any script.
- **Bytes:**
  - I decoded 8 samples with `array`/`struct`, and checked 7 byte-exact
    against raw source rows (first, middle and last row).
  - Lit-minus-dark mean spectra are smooth and red-peaked. Dark rows are flat
    at the offset.
  - A full scan of 180,524 rows found no flat rows (range under 20 DN) and no
    adjacent-pixel jumps over 8000 DN; the largest jump is 1716 DN.
  - The hot samples cross 0 smoothly (thousands of sign changes per sample),
    which confirms that the signed reading is continuous. The code 0 never
    appears while ±1..4 do, consistent with 0 being the invalid marker.
  - Dark level rises monotonically with TEMP_1 for both integration times. I
    therefore kept the hot products instead of cutting them at an arbitrary
    threshold.
- **Documents:**
  - Fetched `document/virsedrsis.txt`: the signedness and the 16-bit,
    zero-padded definition match the recipe.
  - Fetched `errata.txt`: the missing-packet notes are covered by the
    contiguous-SPECTRUM_NUMBER rule and the zero gate (0 zeros in the output).
  - Fetched `aareadme.txt`: no restriction text.
- **Rights:** I opened the NASA SMD policy page; the quote is accurate.
- **Novelty:** `novelty.py --url/--terms/--vocabulary/--type/--instrument/--archive`.
  There is no other MASCS or VIRS recipe, registry row or downstream entry.
  The same archive has only the MESSENGER GRS gamma spectra (a different
  instrument and volume).
- **Cosmetic note:** the series `description` gives the dark level as
  "about -31,200..-29,800 DN". The `filtering` field and the README correctly
  document the full -31,450..+14,300 DN dark range across temperatures.
