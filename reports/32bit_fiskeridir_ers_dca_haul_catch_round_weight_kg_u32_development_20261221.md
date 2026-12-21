# Fiskeridirektoratet ERS DCA catch round weight uint32 development

## Outcome

Accepted `fiskeridir_ers_dca_haul_catch_round_weight_kg_u32`. It collects the skipper-estimated catch round weight (`Rundvekt`, integer kg) of every haul × species catch line in the Norwegian ERS electronic-logbook DCA (Detailed Catch and Activity) messages. There is one sample per closed calendar year, 2011-2025.

How it relates to existing families:
- **`fiskeridir_landing_notes_product_weight_10g_u32` (same publisher).** That family reads a different product, the `uttrekk/fangstdata` sales notes, and a different quantity: buyer-weighed net product weight on a 10 g lattice.
- **`ices_datras_hl_catch_category_weight_g_u32` (scientific trawl surveys).** That family holds weighed catch in grams.
- **This family** holds human at-sea estimates in whole kg. They show strong round-number modes (10/50/100/200 kg) and a heavy pelagic tail into the millions of kg.

## Source and rights

- **Source:** Fiskeridirektoratet open data, "Åpne data: elektronisk rapportering (ERS)". The files are `https://register.fiskeridir.no/vms-ers/ERS/elektronisk-rapportering-ers-YYYY.zip`, 15 zips totalling 403,826,773 bytes.
- **What is read:** only the member `elektronisk-rapportering-ers-YYYY-fangstmelding-dca.csv`. It is a semicolon-separated UTF-8 CSV with a BOM and 114 columns.
- **Pinning:** `years.tsv` pins each zip's size and the DCA member's name, sizes, CRC32 and offset. `zip_sha256.txt` pins each zip's SHA-256. The field documentation PDF `datadokumentasjon-ers-rapport-varnivaa-5-140121.pdf` is pinned by SHA-256 `2341cf5b…0773`.
- **Licence:** NLOD. The dataset page says "All bruk av data fra Fiskeridirektoratet er underlagt Norsk lisens for offentlige data (NLOD)", and `download.sh` re-checks that sentence on every run. The publisher licence page says NLOD data "kan fritt viderebrukes", and requires the attribution "Kilde: Fiskeridirektoratet".
- **Licence version:** the licence page links both the generic NLOD URL and NLOD 1.0; the manifest labels it NLOD 2.0. Both versions are permissive attribution licences.
- **Personal data:** the dataset page states "Dataene som legges ut inneholder ikke personopplysninger". The open-data scope is vessels of 15 m and over. Only the numeric weight is emitted; vessel identifiers, names, positions and times are never written.

## Shape and conversion

- **What `Rundvekt` is:** the publisher's documentation defines it as "Vekt i kilo (rundvekt) … Fangst i kilo rundvekt per fiskeslag … Legges inn av skipper … Estimert uttak av ressurs per art".
- **Encoding:** each non-empty value is a plain non-negative decimal integer. It is stored exactly as little-endian uint32, with no scaling, in published row order.
- **Message versions:** the documentation says "Ny meldingsversjon vil fullstendig erstatte forrige versjon". A lineage is (callsign, Meldingsår, Meldingsnummer). Only the Melding ID with the highest (version, ID) is kept. This drops 1-104 rows per year, 512 in total.
- **Empty and zero values:** empty `Rundvekt` marks activity rows without catch (21-32k per year) and is skipped. Reported zeros (539-1,683 per year) are kept.
- **Whale and tuna lines:** whale harpoon lines (0-699 per year) and bluefin-tuna per-fish lines are the same field and unit, and are kept.

## Accepted output

- Samples: 15, one per closed year 2011-2025 (2026 is in progress and excluded)
- Primary values: 4,703,735
- Primary bytes: 18,814,940
- Minimum sample: 273,671 values (2014)
- Median sample: 313,954 values
- Maximum sample: 359,959 values (2023)
- Distinct values: 15,839-18,823 per year, 44,313 overall
- Values above 65,535: 4,305-6,807 per year (about 2%). Yearly maxima are 1.1-3.2 million kg, except 2012 (8,000,000 and 4,000,000, likely entry errors, kept as published).
- Median value: 192-405 kg. Mode: 100 kg in 2011-2021 and 10 kg in 2022-2025, each at about 2%. Nonzero multiples of 100: 15.4-25.9%.
- Aggregate decoded SHA-256 (samples concatenated in year order): `4e1ab8ae148d985f0f71ae2eab1ffcb5cfba804e97c64964144caa8bbbf33d35`
- Strict v2: STRONG. The nearest family is `kepler_ffi_orig_raw_counts_i32` (fdist 0.488, d_bf 12.7%, c_top3 15.5%). Best bruteforce ratio 3.04 (`zl.tokenize_numeric_sorted`), production gap -1.12%. No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** re-ran `gate.py`: PASS with no warnings.
- **Verify:** re-ran `verify.sh`: exit 0, all 15 samples re-derived byte for byte by the independent DictReader path in 78 s. `build.sh` reads local zips only.
- **Bytes:** decoded every sample with `struct '<I'`. Index min, max, count and sha256 match. Per year I checked the percentiles, the mode table, the count above 16 bits and the adjacent-duplicate share (2-4%). The distributions are consistent with logbook estimates in kg. The data is not sorted, not degenerate, and not a widened u16.
- **Source CSV:**
  - 2012 and 2025 have 0 exact duplicate rows. The 34 repeated catch keys in 2025 are all BFT per-fish lines that differ in other columns.
  - Melding IDs do not overlap at all across 2020/2021, 2021/2022 and 2024/2025, so no haul appears in two samples.
  - In 2011, all 19 multi-ID lineages are v1/v2 pairs of identical hauls. There are no same-version collisions and no empty callsigns.
- **Documentation:** extracted the PDF text streams with the stdlib and confirmed the meaning and unit of `Rundvekt` and the replacement rule for `Meldingsversjon`.
- **Rights:** read the licence sentence and the no-personal-data sentence in the saved dataset page, and fetched the publisher licence page (the NLOD version note is above).
- **Novelty:**
  - `novelty.py --url` crashes in this environment, so I grepped by hand for the source host and path. The only other hit is the sibling sales-note recipe, which uses a different file.
  - `--terms` finds 0 downstream hits.
  - `--type/--instrument` finds no same measurement type and no same instrument line.
- **Minor documentation discrepancies (not blocking):**
  - The card and screener say vessels of 12 m and over; the page says 15 m.
  - The builder summary quotes 15-23% multiples of 100; the actual range is 15.4-25.9%, which the README states correctly.
  - The 423 MB download figure is the driver's transfer count; the pinned zips total 403.8 MB.
  - A correction sent across the new year would not be linked to its original, because Meldingsår is part of the lineage key. With zero cross-file overlap, this affects at most a negligible number of rows.
