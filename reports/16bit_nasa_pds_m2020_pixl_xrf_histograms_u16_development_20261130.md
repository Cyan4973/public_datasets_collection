# Mars 2020 PIXL micro-XRF detector-A spectra uint16 development

## Outcome

Accepted `nasa_pds_m2020_pixl_xrf_histograms_u16`: raw energy-dispersive
X-ray fluorescence spectra from the Mars 2020 Perseverance PIXL instrument.
Each sample is one raster position (PMC): the 4096-channel photon-count
histogram of silicon drift detector A, stored as native counts in
little-endian uint16.

It is the corpus's first X-ray fluorescence family. Related families differ:
- the FUSE and ROSAT pulse-height families are per-photon uint8 event streams,
  not histograms;
- BATSE CONT holds 16-channel time-binned gamma counts;
- ChemCam LIBS holds optical CCD DN.

Because 1-D instrument count spectra already exist locally, it is labelled
`new_source`, not `new_modality`. The measured zlsim breadth is OK: the
nearest family is `nvd_cpe_match_count` at distance 0.0808, compression loss
5.65%.

## Source and rights

- Source: NASA PDS4 bundle `urn:nasa:pds:mars2020_pixl`, collection
  `data_raw_spectroscopy`, PDS Geosciences Node, anonymous HTTPS.
- Selection:
  - candidates: every `PS__*ENA__*.CSV` in the 259 `sol_NNNNN/` listings,
    247 products, each in exactly one version;
  - sorted by file name;
  - 30 picks at index `floor((i + 0.5) * 247 / 30)`, content-blind.
- Pinned in `sources.tsv` (sha256
  `d97d0478aacf8d86d60f5b21755b5386d2605e0b151f495ea4e5f667d3e6984a`): URL,
  byte size and bundle-MD5-manifest MD5 for 30 CSVs and 30 XML labels.
- Download size: 352,998,604 bytes (350,985,835 CSV + 2,012,769 XML).
- License: NASA PDS public data under the NASA SMD scientific information
  policy ("information produced from SMD-funded scientific research
  activities be made publicly available"). This is the same
  `LicenseRef-NASA-PDS` basis as the accepted
  `nasa_pds_msl_chemcam_libs_edr_spectra_u16` and
  `nasa_pds_m2020_supercam_libs_mic_audio_i16`. The labels carry no
  restriction text.
- Citation: Allwood & Hurowitz (2021), doi:10.17189/1522645.

## Shape and conversion

- Natural record: one CSV row of an ENA product, i.e. one PMC spectrum from
  detector A in normal histogram mode.
- Columns `channel_1..channel_4096` are found by header name. They are
  cross-checked against the label's HISTOGRAM group (4096 × ASCII_Integer),
  the header offset and the record count.
- Decimal counts are written unchanged as uint16, 8,192 bytes per sample.
- A product with any non-integer value or any value above 65535 would be
  rejected whole; none was.
- SCLK, PMC and live_time go into the index as metadata only.
- A row with fewer than 100 total counts, or a constant row, is dropped.
  This removed exactly the 181 rows of the sol 439 (1 PMC) and sol 905
  (180 PMCs) products. They are X-ray-tube-off background readings: 60 s real
  time, 26–35 events, 99.2% zero channels. The cut sits in a clean gap: the
  highest dark row has 43 counts, the lowest kept row 188.
- Excluded products:
  - detector B (ENB);
  - bulk sums (EBA/EBB), which overflow u16;
  - max-value spectra (EMA/EMB);
  - EPN and EDA/EDB/EPD.

## Accepted output

- Products pinned: 30; products with samples: 28 (sols 138–1846).
- Source PMC rows: 38,204; dropped dark rows: 181.
- Primary samples: 38,023, each 4,096 values (median 4,096).
- Primary values: 155,742,208.
- Primary bytes: 311,484,416.
- Dataset maximum channel value: 14,974. At least 7,052 distinct values.
- Zero fraction: 0.5323. Per spectrum that is about 93 zeros below
  threshold, about 915 above the tube cutoff, and about 1,172 Poisson zeros
  inside the signal range.
- Counts per spectrum:

  | min | p1 | p10 | median | p90 | max |
  |---:|---:|---:|---:|---:|---:|
  | 188 | 39,736 | 70,717 | 99,847 | 122,909 | 755,907 |

- Live time per PMC: 4.3–51.5 s; most rasters run 8.3–9.8 s.

## Judge checks

- `gate.py` passed with no warnings (values 155,742,208, bytes 311,484,416,
  median 4,096, width 16).
- I re-ran `verify.sh` myself, and it passed with the totals above.
  - It is independent of the build: no import of `pixl.py`; regex label
    check and `bytes.split`/`struct` decode.
  - It byte-compares every sample and checks index order and fields, the
    directory listing, the dropped/rejected sets, the manifest totals and
    the degeneracy thresholds.
- `build.sh` reads only local downloads.
- Byte inspection (stdlib `struct`, scripts in `/tmp/autocollect/<id>/`):
  - no byte-identical duplicates among the 38,023 samples;
  - Fe Kα peak at channels 814–820 in every product from sol 138 to
    sol 1846, so the energy lattice is stable;
  - Si Kα maxima at channels 222–224;
  - first nonzero channel about 90, last about 2,900–3,800, consistent with
    the detector threshold and the 28 kV Rh tube.
- Dropped rows: confirmed tube-off from the source status columns (`num_events`
  31–35, `real_time` 60).
- Low-count kept rows: the 8 sol 1038 rows under 1,000 counts sit between
  normal positions (PMC 450–452 and 605–609). They are genuine low-signal
  readings.
- Novelty: `novelty.py` URL, terms, type, instrument and archive checks found
  no local, registry, ledger or downstream XRF/PIXL/APXS family.
- Rights: the SMD policy page was re-fetched and still carries the quoted
  sentence. The labels were checked for restriction text, and none was found.
