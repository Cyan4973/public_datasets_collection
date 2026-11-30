# Cassini CIRS FP1 raw interferogram int16 development

## Outcome

Accepted `nasa_pds_cassini_cirs_fp1_interferogram_i16`. It holds raw, uncalibrated Fourier-transform interferograms from the far-infrared focal plane (FP1, 10-600 cm-1 thermopile) of the Cassini Composite Infrared Spectrometer, at 0.5 cm-1 full spectral resolution, in native signed 16-bit ADC counts.

No raw Fourier-transform-spectrometer interferogram family exists locally, in staging, in the registry or downstream at any width. The nearest relatives are calibrated spectra (NOAA-20 CrIS SDR f32, AfSIS FTIR absorbance f32) and other Cassini instruments (VIMS qube i16, RPWS waveform u8, ISS u8), which are different material. Novelty is labelled `new_source` (a new instrument and quantity in the raw 1-D ADC-record space), matching how comparable recipes were labelled. Measured breadth: OK, with nearest family `hypervelocity_impact_adc_i16` at 0.118.

## Source and rights

- Source: NASA PDS Atmospheres Node, `https://atmos.nmsu.edu/PDS/data/cocirs_<yymm>/DATA/TSDR/UNCALIBR/IFGM<yymmddhh>.{LBL,DAT,VAR}`
- Data set: `CO-S-CIRS-2/3/4-TSDR-V4.0` (PDS3, volumes published 2018)
- Pins: per-product LBL and DAT size and MD5 in `sources.tsv`; the DAT MD5 equals the label's `MD5 checksum of table`. VAR size and ETag are pinned. Kept row and value counts are pinned per product, and the total of 93,532,295 kept values is pinned in `download.sh`.
- Rights: NASA PDS public mission archive under the NASA SMD science-information policy. This is the same basis as the accepted Cassini VIMS, RPWS and ISS recipes and the LRO Diviner recipe. The pinned `AAREADME.TXT` imposes no restriction.

## Shape and conversion

The `.DAT` index has 11-byte little-endian rows (SCET u32, DET i8, NPTS i16, VAR pointer u32). Each pointer addresses a VAX variable-length record: a u16 length word (= 2·NPTS), then NPTS LSB int16 values, then a trailing u16 length word.

`download.sh` fetches the LBL and DAT, then only the kept FP1 records of the VAR, using multi-range GETs of at most 80 ranges each. Every part's Content-Range is validated against the request and the pinned VAR size, and every length word against 2·NPTS. Validated records are stored verbatim as `<product>.FP1VAR`.

Kept rows: DET 0 (FP1; the CIRS tutorial says "detector 0 refers to FP1") with 2700 <= NPTS <= 3000. This drops 891 of 34,316 FP1 rows: low and mid resolution (NPTS 100-2699) and rare over-length scans (3100-19600). FP3 and FP4 (DET 1-40) are excluded.

Each sample holds one IFGM product's kept interferograms, values copied unchanged and in SCET order. This follows the per-product precedent of the RPWS WBR and Diviner recipes. A single interferogram (about 2,780 values) is itself above the median floor, and the auxiliary NPTS series lets the sample be re-split into interferograms exactly.

Product choice (`discover.py`, 2026-11-30): in each volume cocirs_0407..1709, shortlist the full-resolution-dominated products (more than 3,800 listed VAR bytes per DAT row and at least 1,100 rows). Take the candidate nearest the median rank that passes the label, MD5, pointer-chain and VAR-size checks with at least 100 kept rows. cocirs_0501 has no qualifying product. The selection deliberately favours full-resolution products, so it is not a uniform sample of instrument time.

## Accepted output

- Primary `cirs_fp1_ifgm_i16`: 158 samples, 93,532,295 int16 values, 187,064,590 bytes
- Interferograms: 33,425 (100-288 per product)
- Sample size: min 282,732 (IFGM14081600), median 605,378.5, max 839,757 (IFGM08112104) values
- Coverage: 2004-07-03 to 2017-09-12. Phases: TOUR PRE-HUYGENS 6, TOUR 41, EQUINOX MISSION 27, SOLSTICE MISSION 84
- Value range: -32,523..32,149 globally. Typical products stay within about -20,000..+6,000.
- Auxiliary: `cirs_fp1_ifgm_npts_i16` (66,850 bytes) and `cirs_fp1_ifgm_scet_u32` (133,700 bytes)
- Download: 191,803,073 bytes. The same products' full VAR files total 1.63 GB.

## Judge checks

- `gate.py` passed with no warnings, and my own `verify.sh` run passed (17 s). verify.py independently re-derives and byte-compares all 158 samples.
- `build.py` reads only local `.data/downloads` files plus `sources.tsv` and `download_plan.tsv`. The download log shows no retries or ETag changes.
- Source fidelity: three VAR records (IFGM13112208 #57, IFGM05081816 #3, IFGM16122220 #120) fetched by small range GETs are byte-identical to the local FP1VAR extracts.
- Bytes, inspected with struct over all samples:
  - The NPTS sums match the value counts, and SCET increases strictly (Unix seconds).
  - Single-sided interferograms: centerburst at about 0.03·N in 99.7% of scans, plus 54 reversed scans.
  - Wings sit near -60 counts with a standard deviation of 7.6-17.3 (p1-p99). Peak-to-peak amplitude p50 is 11,945.
  - 16,284 distinct values, mode share 2.1%, order-0 entropy 6.68 bits per value.
  - LSB parity is balanced, so there are no widened codes. No interferogram repeats within a product.
- Outliers: 5 of 33,425 interferograms (in IFGM05072612, IFGM11110800 and IFGM17081704) hold alternating ±30k corruption-like values. They are kept unchanged as archived, which the README discloses.
- Amplitude groups (about 12k vs about 24k peak-to-peak) are block-contiguous within products. That fits scene or pointing changes, not a second scale. One instrument, detector, resolution class and ADC unit throughout.
- Rights: I fetched the NASA SMD policy page and read the pinned AAREADME.TXT. The rights precedent is the four accepted NASA PDS recipes above. The scripts contain no credentials.
- Novelty:
  - `novelty.py --url`: host-level hits only (InSight APSS, a Juno staging draft).
  - Terms: only unrelated hits (LiCSAR InSAR, AfSIS FTIR absorbance, the imec UWB "cir" substring).
  - `--type`, `--instrument` and `--archive` each return 0 members.
  - The vocabulary has no raw FTS interferogram.
