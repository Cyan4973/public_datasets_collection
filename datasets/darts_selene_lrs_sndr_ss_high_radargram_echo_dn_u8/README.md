# SELENE (Kaguya) LRS Level-5 high-resolution subsurface radargrams, native 8-bit echo-power DN

`darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8`

## What is collected

The SELENE/Kaguya Lunar Radar Sounder (LRS, 5 MHz HF sounder, 2007-2009)
"Sounder high-resolution subsurface cross section" ver.2 products
(`SDR_Bscan_high`, PDS dataset `SLN-L-LRS-5-SNDR-SS-HIGH-V2.0`), from the
ISAS/JAXA DARTS PDS3 archive. Each product is one 10-minute B-scan
(about 1000 km of ground track). The recipe takes one product from each of
32 evenly spaced mission buckets, and 31 buckets yield one. Each product's
IMAGE object is written unchanged as one raw uint8 sample.

- Layout. The ver.2 IMAGE is LINES × LINE_SAMPLES and is stored row-major.
  LINE_SAMPLES = 12000 is the along-track pulse axis (600 s × 20 Hz). The
  HEADER container before the image has exactly 12000 41-byte per-pulse
  entries, one per column. LINES (1031..1722 in this selection) is the
  range/delay axis: about 75 m per line, varying with delay and altitude.
  The format description (document/LRS_Format_en_V01.pdf, §1.4 (2)) says
  ver.2 "rotates the IMAGE object data array by 90 degrees" relative to the
  ver.1 float product. The axis names in the scout card were inverted. The
  stored order is kept; nothing is transposed.
- Value. DN is a log echo-power code:
  `Echo power [dBW/m^2] = (255-DN)*(Pmax-Pmin)/255 + Pmin`.
  Pmax and Pmin come from each label's IMAGE NOTE. DN 0 is the strongest
  echo and DN 255 the floor. The archive also inserts "dummy data" for its
  delay-time, altitude and along-track interval corrections (format
  description §3.3.2, Figures 3-9..3-11), and blank HEADER entries for the
  inserted pulse columns. Those archived pixels are kept as stored.
- Auxiliary metadata (not samples). Each index row carries Pmax, Pmin,
  start/stop time, shape, and DN statistics. `filtered/<id>/selection.tsv`
  also records the counts of valid and blank header entries, and the
  along-pulse versus along-range mean |ΔDN| as an axis sanity check.

## Homogeneity: one regime

- One instrument, mode and product: LRS SDR-W, SS-high ver.2, 8-bit
  LSB unsigned, 1 band.
- Full 10-minute frames only: LINE_SAMPLES = RECORD_BYTES = 12000.
  Products cut at day or operation boundaries (5..11920 pulses), the odd
  12001 and 12155 frames, and the early 7533/8080-type products are
  excluded.
- A narrow per-product dB stretch. Probing showed Pmax from -59 to -97 and
  Pmin from -175 to -221 dBW/m^2 across the mission. The selection keeps
  Pmin in [-206, -199] and Pmax in [-80, -70]. Realized: Pmin -206.0..-199.2
  (6.8 dB), Pmax -79.2..-71.6, so one DN step is 0.47..0.53 dB in every
  sample.

## Selection (deterministic, `discover.sh`, run 2026-12-23)

1. Parse the 257 day directories (20071120..20081108) of the dataset root.
2. Split them in date order into 32 contiguous buckets.
3. In each bucket, walk the days in order. For each day, walk up to 20
   labels in listing (time) order. The first label passing every regime
   check wins the bucket. 194 labels were examined in total.
4. HEAD each chosen `.img` and pin its Content-Length (which must equal
   FILE_RECORDS × RECORD_BYTES) and ETag. Pin each label's size and sha256.

Result: 31 products from 2007-11-20 to 2008-09-05, with sub-spacecraft
latitudes spanning both poles. The last bucket (2008-10-12..11-08) holds
only short fragments and contributes none. The pinned list is in
`sources.tsv`.

## Scripts

- `download.sh` fetches 31 `.lbl` and 31 `.img` files: 447,096,000 +
  83,795 bytes. The DARTS server returns `accept-ranges: none`, so each file
  is fetched whole into `.part`, with stall-based limits and no
  `--max-time`. Each file is validated, then renamed. Re-runs skip accepted
  files. Validation:
  - each label's size and sha256 match the pins, and the label passes the
    regime checks;
  - each image's size and ETag match the pins;
  - every non-blank header entry starts with an ISO time inside the label
    START/STOP window;
  - the image is not constant.

  At the end `SHA256SUMS` is written.
- `build.sh` first runs the synthetic self-test (`scripts/selftest_lrs.py`),
  then slices each IMAGE object (offset 41 × 12000 bytes, to end of file).
  It applies the keep rule (drop the product if one DN covers ≥ 80% or fewer
  than 32 distinct DN values occur), writes the samples, `selection.tsv` and
  `samples.jsonl`.
- `verify.sh` (`scripts/verify_lrs.py`) shares no code with the build path.
  It re-parses every label with its own parser, re-slices every IMAGE
  object, and byte-compares every sample. It re-derives the keep rule, and
  checks the checksums, the index fields, global degeneracy, the floors and
  the manifest totals.

## License

The DARTS dataset page `darts:sln-l-lrs-5-sndr-ss-high-v2.0` lists the ISAS
data policy (https://www.isas.jaxa.jp/en/researchers/data-policy/) as its
license, with ISAS/JAXA as distributor. The policy reads: "open data can be
used free of charge, either for commercial or non-commercial purposes. They
may be copied, forwarded or modified". It follows the Government of Japan
Standard Terms of Use 2.0 and says it is "compatible with Creative Commons
BY 4.0". The accepted DARTS recipes (Akebono PWS, Yohkoh SXT) rest on the
same basis. Credit: ISAS/JAXA and the SELENE (KAGUYA) team / SELENE Data
Archive.

## Novelty and nearest families

- Local radar-sounder material:
  - `nasa_pds_sharad_radargram_f32`: processed float radargram;
  - `nasa_pds_sharad_edr_raw_echo_i8`: raw signed ADC echoes;
  - MALA GPR i32 traces.
- There is no 8-bit log-power radargram.
- The earlier SELENE LRS L2 range-compressed waveform u16 attempt was
  rejected as a Strict v2 clone of census weights. Its retry condition
  invites a different LRS product level. This is the L5 B-scan, a different
  quantity (log power) and encoding (u8 DN).
- The MARSIS u8 echo-code candidate was rejected.
- Scout Strict v2 probe on 2 products: nearest
  `met_painting_rgb_plane_u8` (fdist 0.361), then the MOLA AEDR energy
  family (0.476).
- Full-set Strict v2 (`zlsim.py gate`, 31 products, build phase): verdict
  STRONG, not redundant. Nearest neighbours: `met_painting_rgb_plane_u8`
  (tr_ood) at fdist 0.454 (d_bf 0.213, c_top3 0.272), then the local met
  painting family (0.471) and the met interleaved training family (0.498).
  Own best_bf is 1.424 versus met painting at 1.762, and the production gap
  is -0.11%. There are no fill, sibling or interleave warnings, and
  mode_share is 0.23.

## Known caveats

- The DN scale is set per product (dynamic-range stretch to the product's
  Pmax/Pmin). It is narrowed by the selection windows, not eliminated.
- DN 255 mixes the genuine echo floor with archive-inserted dummy pixels.
  The two cannot be told apart from the image alone. A build-phase check on
  6 of the real products (2026-12-23) showed the structure. Every pulse column
  holds a 1024-line valid window (last non-255 row minus first = 1023). The
  window shifts by altitude/delay correction and is padded with DN 255 above
  and below, forming slanted wedges. In products with along-track interval
  insertion, rows are almost entirely 255 (164 such rows in
  LRS_SWH_RV20_20080208033958). So the dummy value is 255, and LINES - 1024
  wedge lines per column are padding. Across the set, DN 255 is 11.8% of all
  bytes (per product 0.7%..40.5%). It is kept as stored (collect, don't
  prepare). The minimum-DN (surface echo) row moves smoothly along the
  12000-pulse axis, which confirms the range-line × pulse orientation.
- Per-file `.img` sha256 is not pinned before download (447 MB). Size and
  ETag are pinned instead, and `SHA256SUMS` is recorded at download.
