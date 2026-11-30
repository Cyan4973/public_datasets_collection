# LCLS MEC line-VISAR streak-camera uint16 development

## Outcome

Accepted `dataverse_lcls_mec_ti_shock_visar_streak_u16`. It is one primary series, `lcls_mec_line_visar_streak_u16`, of raw line-VISAR (velocity interferometer) streak-camera frames from the LCLS Matter-in-Extreme-Conditions laser-shock experiment behind *High-pressure melt dynamics in shock-compressed titanium*.

No local or downstream family contains streak-camera, VISAR or high-energy-density shock-diagnostic material. Each frame is a space x sweep-time interferogram: fringes along the probe line, time along the streak sweep. In shot records the fringes shift and fade after shock breakout. Novelty is labelled `new_source`, a new instrument class within the known modality of 2D uint16 detector rasters. Measured breadth is OK: the nearest family is `ign_lidarhd_terrainmapper_intensity_u16` at feature distance 0.0456 with 4.8% compression loss, so it is not compression-equivalent.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/EDIFTX, version 1.0, RELEASED 2026-04-28. Depositor: Soderlind, Saransh (LLNL).
- License: CC0 1.0. The version JSON declares `{name: "CC0 1.0", uri: http://creativecommons.org/publicdomain/zero/1.0, rightsIdentifier: CC0-1.0}`, with `termsOfUse` and `termsOfAccess` null.
- All 140 deposit files are `restricted=false`. `download.sh` re-validates the license, the release state, and each pinned file's id, name, directory, size, MD5 and restricted flag before fetching.
- Access is the anonymous Dataverse access API, which answers with a 303 to a presigned S3 URL; ranges are honoured for resume. No credentials are involved.

## Shape and conversion

- Natural record: one VISAR leg (`visar1` or `visar2`) of one LCLS run, delivered as one uncompressed single-strip little-endian TIFF of 2,752,634 B.
- IFD0 is parsed per file, with no fixed offset assumed. The parser asserts 1344x1024, 16 bits per sample, Compression 1, SampleFormat 1 or absent, no Predictor, one strip of 2,752,512 B, and no second IFD.
- The strip bytes are copied verbatim as one row-major 1024x1344 LE uint16 sample. There is no rescaling, cropping, flipping or dark subtraction.
- Scope: all 68 VISAR files in the deposit, covering runs 432–467 (446–447 are absent upstream) x 2 legs. The 72 Epix10ka float32 XRD quad frames, a different detector, are excluded; the r361 CeO2 calibration set is among them.
- `record_role` (shot or reference) is inferred from the directory layout and the dataset description. It is metadata only and does not affect the bytes.

## Accepted output

- Primary samples: 68 (34 visar1, 34 visar2; 34 shot, 34 reference)
- Primary values: 93,585,408 (1,376,256 per frame)
- Primary bytes: 187,170,816
- Downloaded bytes: 187,284,482 (99.94% kept)
- Global value range: 964..36,774
- Per-frame minimum (dark floor): 964–1648
- Per-frame maximum: 23,670–36,774 for runs 432–435, 5,097–16,299 for runs 436–467
- Distinct values per frame: 3,217–30,382
- Fraction of pixels below 2500 counts: references 0.6–39%, shots 23–89.7%. No frame is flagged `mostly_dark`.
- Aggregate SHA-256 of the samples in index order: `d7a6e0ed1f05ed3133602f2a7229e3006ab0d3b99c693c9aac031f8c9a65eaaa`

## Judge checks

- `python3 tools/autocollect/gate.py staging/dataverse_lcls_mec_ti_shock_visar_streak_u16`: PASS with no warnings.
- `bash staging/.../verify.sh`, re-run by the judge: `verify_summary=ok samples=68 bytes=187170816`. It uses an independent tag reader, a byte-for-byte strip comparison, and rechecks SHA-256, min/max and totals.
- `build.sh` and both helper scripts contain no network calls. A credential-pattern grep is clean.
- TIFF tag dump of two source files: a minimal baseline IFD, strip at offset 122, no SampleFormat, Predictor or ImageDescription tags.
- Width honesty: the low 4 bits are uniform (0.060–0.065 per value) on seven frames across both legs and both roles, so these are not widened 12-bit codes, and the maximum of 36,774 uses the high byte.
- Structure: row means are flat in time for references and drop at breakout for shots. Row-band autocorrelation along the columns turns negative at lag 16, a fringe period of about 30 px.
- Label sanity: the ratio of the last 200 rows to the first 200 rows is 0.97–1.13 for every reference and 0.18–0.90 for every shot, so the classes separate completely.
- Near-duplicates: pairwise correlations between frames are 0.08–0.73, about 0.05% of pixels are identical, and all 68 SHA-256 values are distinct.
- Rights: read the pinned version JSON directly (CC0 1.0, RELEASED v1.0, all files `restricted=false`, no custom terms).
- Novelty: `novelty.py --url` matches only the host, with different DOIs. `--terms` VISAR, streak, LCLS and shock-compressed find no recipe, registry or downstream match. `--type/--instrument/--archive` return 0.
- Homogeneity: one instrument system, one unit (counts) and one integer lattice. The legs share the dark floor and differ only in brightness (visar2 about 0.79x visar1). The step down after run 435 is a probe-intensity change on the same camera.
