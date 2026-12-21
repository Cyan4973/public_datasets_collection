# Juno UVS EDR analog detector count rate int32 development

## Outcome

Accepted `nasa_pds_juno_uvs_edr_analog_count_rate_i32`. Each sample is the total event rate of the Juno Ultraviolet Spectrograph (UVS, SwRI) microchannel-plate photon-counting detector over one perijove pass. The rate is read by the analog counter every 0.1 s and published in Hz (counts per interval × 10).

The corpus already has other Juno families:
- MWR raw receiver counts, u16;
- JunoCam framelets, u8;
- FGM field, f64;
- NAIF orbit SPK, f64.

It also has other count-rate families at other widths: RHESSI compressed codes (u8), BATSE and GBM channel counts (16-bit), and Cloudnet MiniMPL count rate (f32). None of them is a 32-bit integer UV detector total rate, swept by the spacecraft spin over 4–5 decades.

## Source and rights

- Source: NASA PDS Atmospheres Node, PDS3 volume `jnouvs_2001` (JNO-J-UVS-2-EDR-V1.0), <https://pds-atmospheres.nmsu.edu/PDS/data/jnouvs_2001/>.
- Products: all 69 perijove observation EDRs `UVS_ENG_<sclk>_<yyyyddd>_PnnOBS_V01` in `DATA/ORBIT-xx/` (PJ3–PJ70 and PJ74, 2016-12-11 to 2025-07-11).
- License: CC0 1.0 under the NASA science data license (<https://science.data.nasa.gov/about/license>): data from NASA-led missions "are licensed as Creative Commons Zero" unless marked with a restrictive notice. The volume's AAREADME.TXT and ERRATA.TXT carry no such notice.
- Citation: Gladstone et al. 2017, Space Sci Rev 213:447, doi:10.1007/s11214-014-0040-z.

## Shape and conversion

The detached PDS3 label of each product gives the record pointers `^ANALOG_COUNT_RATE_HEADER`/`TABLE` (RECORD_BYTES 2880), plus ROWS and ROW_BYTES 12.
- `download.sh` fetches one HTTP byte range per FITS file: the 2880-byte extension header record plus 12·ROWS table bytes, 2.4–5.8 MB each. The 0.2–1.0 GB FITS products are never downloaded whole.
- Labels are pinned by size and SHA-256. Full-table SHA-256 is pinned for 9 products. Every slice is validated semantically (FITS cards, SCLK origin, cadence) and its hash is recorded at download time.
- The FITS header must read BINTABLE, NAXIS1 12, NAXIS2 = ROWS, TTYPE1/2 SCLK_TIME/COUNT_RATE, TFORM D/J, EXTNAME 'Analog Count Rates', with no TZERO/TSCAL.
- Rows are unpacked as `>di`, and COUNT_RATE is written unchanged as `<i`. SCLK_TIME is used for validation only.
- Rows with a non-finite SCLK_TIME are dropped and counted, and more than 1% such rows in a product is fatal. In the realized build that is 50 leading zero rows in P70 and 17 trailing rows in P67.
- A product with values outside [0, 655350], or one that never exceeds 65535, would be withheld. None was.

## Accepted output

- Products: 69 of 69, 0 withheld.
- Primary samples: 69, one series `juno_uvs_analog_count_rate_i32`.
- Primary values: 26,055,152 (26,055,219 source rows − 67 NaN-clock rows).
- Primary bytes: 104,220,608.
- Sample size: 198,445–485,703 values (median 462,446).
- Download: 328,583,987 bytes (312.9 MB slices + 15.7 MB labels).
- Values above 65535: 5,395,052 (20.7%); per product 0.77%–56.6% (median 4.8%). The per-product maximum is 446,580–655,350, and every sample uses bits 16–19.
- All values are ≥ 0 and on the ×10 lattice. There are 7,319–49,312 distinct values per product, the top value covers ≤ 7.3%, and the zero fraction is ≤ 0.5%.
- Strict v2: OK. best_bf 4.76 (zl.range_pack); nearest family fdist 0.281 (AOMIC face indices, not a clone); transformer gap −0.23%.

## Judge checks

- `gate.py` PASS with no warnings. I re-ran `verify.sh`: selftest ok, verify ok, 69 samples, 26,055,152 values, 104,220,608 bytes.
- `build.sh` reads only `.data/downloads/`. No script contains credentials.
- A live range GET of P03 (header record + 2,000 rows, HTTP 206) is byte-identical to the local slice.
- I decoded all 69 samples with `struct`. Quantiles, lattice, sign, bits used, distinct counts and top-value share all confirm the claims above.
- Identical leading 4 KB in a few samples traced to the natural ~700-row detector-off zero lead-in. Only 12 of 404,586 non-constant 64-value windows recur across samples, so there is no duplication.
- I inspected the FITS header directly: TFORM2 'J', TUNIT2 'Hz', no TZERO/TSCAL.
- I inspected the NaN-clock rows in P67 and P70.
- P21 carries a published 9,386-row, mostly-zero segment two days after the main pass, inside the label's START/STOP range. It is kept as part of the natural record.
- I fetched the license page, AAREADME and ERRATA myself.
- `novelty.py` crashes on an unrelated existing recipe URL (`Invalid IPv6 URL`, a tooling issue to fix separately). I ran it through a /tmp wrapper that tolerates bad URLs. No URL, registry or downstream match. No family shares the measurement type or instrument line. Downstream count-rate families exist only at 8 and 16 bits.
- Novelty is labeled `new_source`: a new instrument and data product. Count-rate time series exist at other widths, so it is not `new_modality`.
