# OSTM/Jason-2 GDR-D 20 Hz Ku-band altimeter range int32 development

## Outcome

Accepted `ncei_jason2_gdr_d_ku_20hz_altimeter_range_i32`. It holds the native int32 20 Hz Ku-band corrected altimeter range (`range_20hz_ku`) of the OSTM/Jason-2 Poseidon-3 radar altimeter, one sample per Final GDR version d half-orbit pass file archived by NOAA NCEI.

It is distinct from the accepted `ncei_jason3_sgdr_ku_power_waveform_i32`, which is a different mission (Jason-3), a different product (S-GDR) and a different quantity (104-gate echo power waveforms). It is also distinct from `nasa_pds_lola_rdr_spot_radius_range_i32`, which holds lunar laser two-way range in mm. This recipe holds the retracked satellite-to-sea-surface radar range: a smooth orbit-driven 0.1 mm fixed-point series spanning about 2e8 counts, with cm-level 20 Hz noise. Strict v2 rates it STRONG (nearest family fdist 0.4358).

## Source and rights

- Source: https://www.ncei.noaa.gov/data/oceans/jason2/gdr_d/gdr/cycleNNN/ (GDR-D-only tree; the mixed GDR-D/GDR-F `gdr/gdr/` tree is not used)
- Files: 762 netCDF-3 classic pass files (`JA2_GPN_2PdP<cycle>_<pass>_*.nc`), cycles 002, 153 and 303, passes 001-254. Upstream size, ETag and Last-Modified are pinned per file in `sources.tsv`, together with the SHA-256 of each stored header and range block (observed 2026-12-20).
- Bytes fetched: 257,319,281 (header prefix plus the exact `range_20hz_ku` block per file); whole files would total 4,761,962,488 bytes
- Producer: CNES (SALP), per the global attributes; distributed by NOAA NCEI (Accession 0043269)
- License: NCEI ISO 19115-2 record `gov.noaa.nodc:OSTM-Jason2-xGDR` gives `accessLevel: public`. Its constraints are only a "Cite as: NOAA/NESDIS OSPO; NOAA/NESDIS OSDPD (2008). OSTM/Jason-2 Level-2 Geophysical Data Records (GDR), 2008 to 2019 ..." request plus Distribution and Use liability disclaimers. The record's distribution link is the parent `https://www.ncei.noaa.gov/data/oceans/jason2/`. This is the same basis as the accepted Jason-3 S-GDR recipe. No U.S. public-domain claim is made.

## Shape and conversion

The natural record is one GDR half-orbit pass (about 56 minutes). A sample is the whole `range_20hz_ku` variable, an `n x 20` matrix (n = 2,941-3,313 one-second frames) in source C order. Because time is contiguous across rows, the flattened stream is one continuous 20 Hz time series.

`download.sh` range-fetches the header, parses it with a self-tested pure-stdlib netCDF-3 parser, and checks the magic, the pinned global and variable attributes, cycle and pass against the file name, the dims (time, meas_ind = 20), non-record layout, vsize = time·80 and no overlap. It then range-fetches exactly `[begin, begin+vsize)`.

The stored big-endian int32 values are emitted unchanged as little-endian int32. Range in m = 1,300,000 + v × 1e-4. `_FillValue` 2147483647 is kept in place, and fill_count and fill_fraction are recorded per sample. Build and verify share one drop rule: a pass is dropped when fill exceeds 0.80 or it has fewer than 1,000 valid values. Any valid value outside 1,250-1,450 km is fatal.

`references` (the processing software) is uniform within each cycle and differs between cycles: L2 V4.2p1, V4.2p1p4p6 and V5.3p9p10. All three are labelled GDR version d, with identical header layout.

## Accepted output

- Source files validated: 762 (3 of 292 complete reference-orbit cycles: first, middle and last)
- Passes dropped: 0
- Primary samples: 762
- Primary values: 49,019,680
- Primary bytes: 196,078,720
- Minimum sample: 58,820 values
- Median sample: 64,900 values
- Maximum sample: 66,260 values
- Overall fill fraction: 0.316437 (per pass 0.065-0.721, median 0.301)
- Valid value range: 350,926,247 .. 561,489,821 (1,335.09 .. 1,356.15 km)

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` rerun by the judge: selftest ok, every sample re-derived on an independent array/byteswap path and compared byte for byte, index and manifest totals matched (18 s, local files only).
- Independent struct decode of the raw `.be` blocks for 10 samples across all three cycles equals the stored samples exactly.
- Byte entropies 7.996/7.996/7.945/3.306 bits (top byte 0x14-0x21 plus 0x7F fill), so the 32-bit width is genuine.
- Median |Δ| within rows (about 5,450 counts) equals the median across row boundaries (about 5,420 counts), so the stream is continuous and not interleaved. 20 Hz second-difference noise p50 is about 1,300 counts.
- Homogeneity across software releases:
  - Headers of cycles 002, 153 and 303 have the identical 177-variable set and identical `range_20hz_ku` attributes, including the instrumental-corrections comment.
  - Per-cycle median fill (0.294, 0.302, 0.303), median |Δ| (5,498, 5,509, 5,510), distinct values (about 45k) and noise (p50 1,284, 1,289, 1,317) are indistinguishable.
- Rights: the judge fetched the NCEI ISO XML and confirmed accessLevel public, citation-only constraints and the jason2/ distribution link.
- Novelty:
  - `novelty.py` finds no URL or term collisions outside this candidate, and no members for the type, instrument or archive keys.
  - The nearest semantic relatives are the LOLA laser range and the Jason-3 waveforms, so the label is `new_content_same_modality`, not `new_quantity`.
  - Strict v2 STRONG, with no redundant series, sibling clones, fill or interleave flags.
- Minor notes, not blocking:
  - `scripts/__pycache__` is regenerated because `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`; it is gitignored.
  - All three cycles fall in July-September, so seasonal spread is narrow.
  - `novelty.py --url` crashes on scheme-prefixed URLs with "Invalid IPv6 URL" (tool quirk); the scheme-less form was used.
