# nasa_pds_juno_uvs_edr_analog_count_rate_i32

This recipe collects the total event rate of the Juno Ultraviolet Spectrograph
(UVS, SwRI) photon-counting detector, a microchannel plate. The detector's
analog counter reads it every 0.1 s, and the archive publishes it in Hz, which
is counts per interval × 10. One sample is one perijove observation product:
the complete `COUNT_RATE` column of its `ANALOG_COUNT_RATE_TABLE`, in row
(time) order, stored as little-endian int32.

- Source: NASA PDS Atmospheres Node, PDS3 volume `jnouvs_2001`
  (`JNO-J-UVS-2-EDR-V1.0`, PDS4 bundle `urn:nasa:pds:juno_uvs`),
  <https://pds-atmospheres.nmsu.edu/PDS/data/jnouvs_2001/>.
- License: NASA science data license. Data from NASA-led missions that carry
  no restrictive notice are CC0
  (<https://science.data.nasa.gov/about/license>). The AAREADME, the ERRATA
  file and the labels carry no such notice. Cite Gladstone et al. 2017, SSR
  213:447, doi:10.1007/s11214-014-0040-z.
- Scope: all 69 perijove observation products in the volume
  (`UVS_ENG_<sclk>_<yyyyddd>_PnnOBS_V01`): PJ3–PJ70 and PJ74, from 2016-12-11
  to 2025-07-11. Tables hold 198,445–485,703 rows each (median 462,446), for
  26,055,219 rows in total. The realized primary output is 26,055,152 values
  (67 rows with a NaN SCLK_TIME dropped: 50 in P70, 17 in P67) and
  104,220,608 bytes in 69 samples; no product was withheld. The download is about 328.6 MB: 312.9 MB of FITS byte
  ranges plus 15.7 MB of labels.

## Files

| file | role |
|---|---|
| `files.tsv` | pinned inventory: orbit dir, product, perijove, label pointer records, ROWS, slice bytes, label size and SHA-256, full-FITS MD5 (informational), start/stop time, probe table SHA-256 for 9 products |
| `discover.sh`, `scripts/discover.py` | how `files.tsv` was resolved (directory listings → PnnOBS selection → labels); not run by the pipeline |
| `download.sh` | labels plus one HTTP byte range per FITS file (header record + table), resumable, with semantic validation |
| `build.sh` → `scripts/uvs_edr.py build` | decode `>di` rows → int32 samples, index, `ingest_stats.json` |
| `verify.sh` → `scripts/verify_uvs.py` | independent re-derivation, byte compare, index, withheld-set and manifest checks |
| `scripts/selftest_uvs.py` | synthetic end-to-end and negative-path self-test (run by all three scripts) |

## Selection

The `DATA/` tree holds 958 FITS products. Each orbit has one **perijove
observation** product, `PnnOBS`, which records the close pass over Jupiter's
poles and disk. That gives 69 products, from orbit 3 to orbit 74. Orbits 1–2,
71–73 and 75–83 have none in the volume. The other products are different
observing regimes, all far from Jupiter:

- approach observations (`APnOBS`);
- synoptic (`SY`), calibration (`CA`) and raster (`RA`) observations from
  apojove;
- cruise products.

In those products Jupiter is a point source, and the rates mostly stay below
65535. In an orbit-40 `P40CA1` slice probed by the scout, the maximum was
52,310. These products are excluded. Every perijove product is taken. None is
capped or subsampled.

## Byte-range acquisition

The FITS products are 0.2–1.0 GB each, mostly photon lists, and are never
downloaded whole. The detached PDS3 label gives the record pointers
`^ANALOG_COUNT_RATE_HEADER = ("<file>.FIT", H)` and
`^ANALOG_COUNT_RATE_TABLE = ("<file>.FIT", H+1)`, with `RECORD_BYTES = 2880`,
plus `ROWS` and `ROW_BYTES = 12`. `download.sh` requests the bytes
`[(H-1)·2880, H·2880 + 12·ROWS)` of the FITS file. That is the 2880-byte FITS
header record of the extension followed by its data rows, between 2.4 and
5.8 MB per product. Each request must come back as HTTP 206. A
`--max-filesize` guard stops a server that ignores the range from sending the
whole product. Partial `.part` files resume from their current size; I tested
this on the real P74 product.

Pinning:

- Labels are pinned by size and SHA-256.
- A whole-slice SHA-256 cannot be pinned without fetching every slice. For the
  9 products probed during authoring (P12, P26, P40, P45, P50, P56, P62, P70,
  P74), the table SHA-256 is pinned.
- Every slice is semantically validated before promotion. The checks cover
  the FITS header cards, the SCLK origin within 1 h of the file-name SCLK, at
  least 99% increasing steps, and at least 95% steps of 0.09–0.11 s.
- `download.sh` writes `slices.sha256`, and `build.sh` refuses any slice that
  changed after download.

## Conversion

The FITS header record must read:

- `XTENSION='BINTABLE'`, `BITPIX=8`, `NAXIS=2`, `NAXIS1=12`, `NAXIS2=ROWS`;
- `TFIELDS=2`, `TTYPE1='SCLK_TIME'` with `TFORM1='D'`,
  `TTYPE2='COUNT_RATE'` with `TFORM2='J'`;
- `EXTNAME='Analog Count Rates'`;
- no `TZERO2` and no `TSCAL2`.

Each row unpacks as `>di`. `COUNT_RATE` is written unchanged as `<i`.

From P19 on, the PDS3 labels describe the column as `MSB_UNSIGNED_INTEGER`
instead of `MSB_INTEGER`. The FITS header, which defines the bytes, still says
`TFORM2='J'` with no offset (checked for P03, P19 and P74), and every value
is non-negative and at most 655,350. The two readings therefore give the same
numbers. The recipe decodes signed int32 and treats any negative value as an
error, which withholds the product.

## Missing values and withholding

- Rows whose `SCLK_TIME` is NaN or Inf are no-data rows, so they are dropped
  and counted (`dropped_fill_rows`). P70 begins with 50 such rows, all with
  `COUNT_RATE = 0`. P67 has 17 such rows with nonzero `COUNT_RATE`. They are
  dropped as well, because a value with no valid clock cannot be placed in
  the sequence. No other product has any. If more than 1% of a product's rows are dropped, the
  build fails.
- Zero rates on valid rows are kept. They are real dark intervals.
- A product is withheld and recorded in `ingest_stats.json` if any value lies
  outside [0, 655350] or if its maximum is ≤ 65535. The build fails if more
  than 10% of products are withheld. None was withheld in the realized build.
- `verify.sh` re-applies this policy from its own parse. It also rejects any
  sample with fewer than 1,000 values, fewer than 32 distinct values, one
  value covering more than 50% of rows, or zero range.

## Width honesty and statistics (authoring probes)

These are full-table statistics for the 9 products probed during authoring,
plus PJ3 from the scout card:

| product | rows | > 65535 | max | top value share | distinct | p50 |
|---|---|---|---|---|---|---|
| P03 | 467,681 | 35.4% | 655,350 | – | 37,811 | 6,650 |
| P12 | 467,683 | 36.6% | 626,340 | 0.5% | 38,104 | 10,830 |
| P26 | 462,446 | 43.2% | 619,960 | 3.3% | 48,884 | 17,670 |
| P40 | 359,642 | 0.8% | 655,350 | 2.4% | 7,319 | 3,220 |
| P45 | 341,642 | 1.9% | 655,350 | 0.7% | 11,610 | 18,500 |
| P50 | 251,682 | 25.3% | 655,350 | 0.8% | 37,310 | 1,840 |
| P56 | 251,702 | 2.2% | 655,350 | 0.8% | 10,073 | 2,630 |
| P62 | 251,522 | 2.7% | 655,350 | 1.3% | 11,390 | 1,670 |
| P70 | 263,819 | 28.3% | 655,350 | 5.4% | 42,698 | 1,030 |
| P74 | 198,445 | 4.1% | 655,350 | 5.6% | 12,639 | 730 |

Every probed product goes above 65535. The fraction varies from pass to pass
with pass geometry and pointing: P40, P45, P56, P62 and P74 sit at 1–4%,
while P03, P12, P26, P50 and P70 sit at 25–43%. In all probes, every value is a multiple of 10,
there are no negative values, and the zero fraction is at most 0.5%. Nothing
comes close to the 80% fill warning.

The index records the fraction above 65535 for every sample. In the realized
build (all 69 products), between 0.77% and 56.6% of each product's values lie
above 65535 (median 4.8%; PJ3–PJ28 mostly 20–57% (PJ5 7%), PJ29 onward 0.8–7%,
except P50 and P70 at 25% and 28%). Every product reaches at least 446,580,
and 0 of 69 are withheld. The most common single value covers at most 7.3%
of any product.

## Homogeneity

The family has one instrument, one FITS extension, one column and one unit:
Hz on an exact ×10 lattice with a 655,350 ceiling. There is one cadence,
0.1 s, and one observing regime, the perijove pass. The DIGITAL count-rate
table, sampled every 1 ms on a ×1000 lattice, is a different regime and is
not fetched. `SCLK_TIME` is used for validation only. The stream holds one
scalar per row; nothing is interleaved.

Tables grew shorter over the mission: about 467 k rows up to PJ36, about
360 k from PJ37, and about 252 k from PJ49. The orbit shrank and the perijove
windows got shorter. The quantity and the lattice do not change.

## Novelty

No Juno UVS recipe exists, and neither the registry nor the ledger has an
entry for it. `novelty.py` crashes with `Invalid IPv6 URL`, an unrelated
problem caused by an existing recipe's URL, so I grepped manually. Related
families, none of them an int32 UV detector count rate:

- `nasa_pds_juno_mwr_perijove_receiver_counts_u16`: microwave radiometer
  counts;
- `mast_fuse_fuv_ttag_raw_pha_u8`: far-UV pulse heights;
- `mast_hst_cos_fuv_rawtag_photon_time_f32`: photon arrival times;
- `rhessi_obssumm_compressed_count_rate_codes_u8`: compressed X-ray
  count-rate codes;
- `cloudnet_neumayer_minimpl_raw_copol_count_rate_f32`: lidar photon count
  rate.

Risk: Strict v2 may still place this near other spin-modulated or
Poisson-count 32-bit families. Only the byte-level gate can settle that.
