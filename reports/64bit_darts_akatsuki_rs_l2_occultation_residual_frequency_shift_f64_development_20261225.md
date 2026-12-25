# Akatsuki RS L2 occultation residual X-band frequency shift float64 development

## Outcome

Accepted `darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64`. It holds
every Level-2 Venus radio-occultation Doppler table that the Usuda 64 m station
(UDSC64) recorded in the Akatsuki/PLANET-C/VCO Radio Science archive
`VCO-V-RS-3-OCC-V1.0`.

This is the corpus's first radio-occultation Doppler-residual family. The
closest local material is the absolute DSN carrier-frequency observable
(`pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64`) and two-way ODF
Doppler (`nasa_pds_mro_rss_odf_two_way_doppler_i32`). This recipe instead emits the
publisher's observed-minus-predicted residual of a one-way USO downlink,
recorded open-loop. The absolute ~8.41 GHz observed and predicted columns are
deliberately not emitted.

## Source and rights

- Source: ISAS/JAXA DARTS, `https://data.darts.isas.jaxa.jp/pub/pds3/vco-v-rs-3-occ-v1.0/`,
  volumes `vcors_1001`..`vcors_1005`
- Download: five whole volume zips, 176,389,730 bytes, pinned by
  Content-Length, Last-Modified and ETag (the server sends no Range support).
  SHA-256 is recorded in `SHA256SUMS` after strict validation and re-checked by
  verify.
- DOI: 10.17597/isas.darts/vco-00014 (Murakami, Ando, Imamura, Yamamoto,
  Hashimoto, 2017)
- License: ISAS/JAXA Data Policy. Open data may be used free of charge for
  commercial or non-commercial purposes and may be copied, forwarded or
  modified. Attribution is "ISAS/JAXA" and modifications must be stated. The
  policy follows the Government of Japan Standard Terms of Use 2.0 and is
  compatible with CC BY 4.0.

The volume documents (`aareadme.txt`, `errata.txt`, `catalog/dataset.cat`) add
no third-party restriction. This is the same rights basis as the accepted
`darts_*` recipes.

## Shape and conversion

Each natural record is one Level-2 `DOPPLER_TABLE`: one complete ingress/egress
occultation pass at one station. The table is fixed-width ASCII with 276-byte
CRLF records and 17 columns, about 65.5 ms per row.

The primary stream is column 12, `RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT`
(Hz, `F15.6`). The recipe locates it by NAME in every detached label and asserts
START_BYTE 192, BYTES 15 and no fill constant. Each value is parsed once to
IEEE-754 binary64 and written little-endian in row order.

Every row passes an exact-decimal check that observed − predicted equals the
residual within 2e-6 Hz. The rule dropping rows whose observed frequency is the
invalid constant dropped 0 rows.

Only UDSC64 passes are kept. The 25 WHM30 and 7 IDSN32 passes are a different
quantisation regime: 6.7-7.6% and 65-80% of their rows sit on the 2^-16 Hz
lattice, against 100% for UDSC64. In addition, 7 of those 32 passes overlap
UDSC64 passes in time.

Each pass contains three natural regimes. Counts are from the judge's block
classification of the stored bytes:

- about 48% above-atmosphere baseline: a 0.5-6 Hz USO offset with 0.04-0.4 Hz
  row-to-row fit noise;
- about 11% atmospheric ingress/egress Doppler excess, from hundreds to
  thousands of Hz;
- about 40.6%, in 50 of 52 passes, a deep segment recorded while the
  spacecraft is behind the planet and no carrier is received.

In the deep segment, the publisher's sinc fit follows the first-stage frequency
model: a smooth ramp reaching ±208 kHz, plus roughly uniform noise of about
±1.7 kHz. No publisher column flags these rows: SIGMA and SIGNAL QUALITY carry
their invalid constants throughout, and the signal-level flag covers 16.9% of
rows inconsistently. The rows are therefore kept as published.

The recipe README's figure of "about 30%" counts only values with |residual| >
10 kHz. It understates this segment, which in 7 passes stays below 10 kHz.

## Accepted output

- Source products validated: 84 (all volumes, all labels)
- Selected products: 52 (UDSC64), 2016-03-03 to 2024-04-24
- Primary samples: 52
- Primary values: 2,730,152
- Primary bytes: 21,841,216
- Minimum sample: 20,141 values
- Median sample: 54,473.5 values
- Maximum sample: 87,890 values
- Realized range: -208,083.034 Hz to +201,375 Hz
- Values with |residual| > 10 kHz: 819,417 (30.0%)
- Rows with an invalid signal level (kept): 460,878 (16.9%)
- float32-exact share: 0.2-0.9% per pass (float64 is the honest width)

The local build and the independent byte-for-byte verification both completed
successfully against the five validated zips.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings. `verify.sh`, run by the judge:
  `verify OK` (52 samples, 2,730,152 values, 21,841,216 bytes).
- build.sh uses only local zips. No network or credentials in any script
  (grep). The download log shows all 5 volumes validated, 84 products and 52
  selected.
- Bytes, decoded with struct:
  - The first values (0.631958, 0.753601 Hz) and the per-block ranges match a
    Hz residual.
  - The deep segment is 100% on the 2^-16 Hz lattice, so it is publisher
    output.
  - Modal share is 0.0005; no fill.
  - Cross-pass value overlap is at most 39%, from small lattice values, not
    duplication.
  - All digests are distinct.
- I checked the label columns (DISTANCE, SIGNAL LEVEL, SIGMA, SIGNAL QUALITY)
  for a publisher flag that would justify trimming the no-carrier rows. None is
  usable. Trimming would need a local threshold and would break the natural
  table boundary, so whole tables are the faithful collection.
- Rights: the judge fetched the ISAS policy page with curl on 2026-12-25 and
  confirmed the commercial-use, modification, attribution and CC BY 4.0
  compatibility passages. A keyword search of the volume documents found no
  restriction.
- Novelty:
  - `novelty.py --terms` matched only this staging recipe and its ledger row.
  - `--type radio_occultation_doppler_residual`, `--instrument Akatsuki` and
    `--archive DARTS` returned 0 matches.
  - `novelty.py --url` crashes on an invalid-IPv6 URL elsewhere in the corpus,
    a tool bug. A host/path grep of `datasets/`, the registry and the ledger is
    clean.
- Strict v2 (driver):
  - Verdict OK. The nearest family is `tr_ood:galileo_inav_cuc_rad_f64` at
    fdist 0.135, but d_bf 0.41 and c_top3 0.51, so not a clone.
  - gap_pct 10.38.
  - No redundant-series, sibling, fill or interleave warnings.
