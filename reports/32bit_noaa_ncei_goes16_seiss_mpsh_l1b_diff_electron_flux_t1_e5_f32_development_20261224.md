# GOES-16 SEISS MPS-HI differential electron flux float32: development

## Outcome

Accepted `noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32`. It is the first collection of a GOES-R SEISS Magnetospheric Particle Sensor High Energy (MPS-HI) product, and the first geostationary energetic-electron flux family in the corpus.

Related families:
- The only other SEISS recipe is `noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16`. It reads different files (`seis-l1b-sgps`) and a different quantity (spacecraft telemetry DN).
- `energetic_particle_flux` was previously present only at 64 bits: the Van Allen Probes REPT L3 and RBSPICE recipes from CDAWeb.

## Source and rights

- Source: NOAA NCEI, `https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-mpsh/YYYY/MM/ops_seis-l1b-mpsh_g16_dYYYYMMDD_v0-0-0.nc`. These are daily NetCDF4/HDF5 aggregations, algorithm OR_SEIS-L1b-ALG-MPSH_v01r00.
- Inventory: `files.tsv` pins 265 files with name, Content-Length (30.8-51.2 MB each, 11.53 GB in whole files) and listing timestamp. `download.sh` fails if a file is no longer listed or its timestamp has changed.
- Rights: U.S. Government work by NOAA/NESDIS (17 U.S.C. 105).
  - The NCEI ISO record `gov.noaa.ncei.swx:seis-l1b-mpsh-goesr` has exactly this collection's title. It carries only a citation request, the NCEI liability disclaimer and a provisional-maturity no-warranty `useLimitation`. There is no use or access restriction.
  - Every file carries `license = "Unclassified data."` and institution `DOC/NOAA/NESDIS`, and build and verify check both.

## Shape and conversion

- Natural record: one GOES-16 UTC day, i.e. one daily file and 86,400 rows at 1 s.
- Selection: every 10th day from 2018-01-01 to 2025-04-04, 266 rule dates, fixed before looking at the data. 2019-07-25 is absent upstream and no substitute is taken.
- Download: HTTP Range requests fetch a 256 KiB head, a 64 KiB tail and the exact stored ranges of the 43 `DiffElectronFluxes` chunks (2048,5,10), read from the v1 chunk B-tree. Realized download: 3,346,837,317 bytes.
- Decode: zlib-inflate each chunk to exactly 409,600 B and invert the 4-byte shuffle. Take element `[telescope 0, band 4]` of each 50-element row, and write the stored float32 words unchanged in little-endian order.
- Axis order: pinned by the shape (86400,5,10), by `_Netcdf4Coordinates` [3,0,1] when present (15 early-2021 files omit it), and by the decoded labels `direction_label[0]='Telescope-1'` and `energy_electron_label[4]='ElectronEnergyBand-5'`.
- Excluded: the other 4 telescopes, which are look-direction siblings, and the other 9 bands, which are different flux regimes.
- Missing values: the product `_FillValue` word 0xF2FC6F7C (≈-1e31) is kept in place, matching the accepted XRS and SGPS siblings. A day is dropped if more than 10% of its values are fill/NaN or it has fewer than 1,000 distinct valid values. Only 2019-02-25 was dropped (16.5% fill).

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 264 (86,400 float32 each) |
| Primary values | 22,809,600 |
| Primary bytes | 91,238,400 |
| Fill words | 44,837 (0.20%), on 112 days; worst day 6.74% |
| NaN | 0 |
| Negative values | 0 |
| Zeros | 461,931 (2.0%), quiet-time counts |
| distinct valid values per day | 8,331 to 85,949 (median 75,125) |
| Value range | 0 to 10,309.2 cm-2 sr-1 s-1 keV-1 |
| Years | 2018 to 2025, 34-37 days per full year |
| HDF5 superblock | v0 on 122 days, v2 on 142 |
| Aggregate SHA-256 (samples concatenated in date order) | `05a55e2dd20aa101c512d21b4ca58286106bb885bc73771abd0e21cdc154fb70` |
| Strict v2 | OK; best_bf 1.513; top op `zl.sparse_num`; gap -0.58% |
| Nearest neighbour | `local:opensky_states:opensky_heading_deg`; fdist 0.0675, d_bf 0.1255, c_top3 0.173, gap -11.5% (not a clone) |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: `verify=ok samples=264 bytes=91238400 dropped=['2019-02-25'] fill_values=44837`.
  - `build.sh` and `verify.sh` use only local files.
  - The verifier is independent of the build code: it re-assembles the pieces itself, resolves links by creation order, gathers element 4 straight from the four byte lanes, recounts by bit pattern and byte-compares every sample.
- **Bytes** (8 samples spread over 2018-2025, read with `struct`):
  - The low end sits on a count lattice with a step of about 5.59 and ~1e-4 jitter. The step is the same in every year, so there is no calibration break.
  - Values use the full float32 mantissa, so the width is honest.
  - No duplicate days: all 264 hashes are unique.
  - Chunk-boundary differences match the series-wide statistics.
- **Axis order on physics:** I decoded all 50 columns of one chunk on 2018-01-01 and on 2022-02-19. Within each telescope, flux falls from ~6e4 at band index 0 to zero or negative at bands 8-10. The emitted column sits mid-spectrum.
- **Rights:** I fetched and parsed the NCEI ISO XML myself and confirmed it contains no use restriction. A grep of all scripts found no credentials.
- **Novelty:**
  - `novelty.py --terms` and the `--type`, `--instrument` and `--archive` queries find no MPS-HI or GOES particle-flux family locally, in the registry, the ledger or downstream.
  - `novelty.py --url` crashed on another recipe's malformed URL. That is a tooling issue, so I grepped the manifests for the host and path instead: only the SGPS recipe matches.
- **Volume:** the download is about 37:1 against kept bytes, but it already fetches only the chunk ranges of the target variable. All 50 channels share each chunk, so no leaner fetch exists. The kept signal is 91 MB of natural daily records.
