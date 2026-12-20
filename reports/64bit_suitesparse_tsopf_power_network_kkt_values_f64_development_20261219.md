# SuiteSparse TSOPF power-network KKT matrix values float64 development

## Outcome

I accepted `suitesparse_tsopf_power_network_kkt_values_f64` after two repair cycles. It holds the stored nonzero values of the SuiteSparse TSOPF matrices: interior-point Newton (KKT) linear systems of transient-stability-constrained optimal power flow, contributed by G. Geng (Institute of Power System, Zhejiang University, 2009). The recipe keeps exactly one matrix per distinct base network, as two primary float64 series:

- `tsopf_fs_values_f64`: Full-Space symmetric-indefinite `A`, lower triangle as stored. Networks of 9, 39, 162 and 300 buses.
- `tsopf_rs_values_f64`: Reduced-Space unsymmetric `Ck`, all entries. Networks of 678, 2052 and 2383 buses, which have no FS matrix.

This is new content in a modality the corpus already has (sparse-matrix values). `nist_matrix_market_sparse_matrices` holds Harwell-Boeing FEM matrices, and `suitesparse_parsec_dft_hamiltonian_values_f64` holds DFT Hamiltonians from the same archive. Power-system optimization KKT systems are a different quantity, and Strict v2 places both series far from every wired family.

## Source and rights

- Source: SuiteSparse Matrix Collection, group TSOPF (https://sparse.tamu.edu/TSOPF, ids 2219-2245, 27 matrices). Matrix Market tarballs come from `https://sparse.tamu.edu/MM/TSOPF/<name>.tar.gz`, which 301-redirects to the collection's R2 bucket.
- Download: 7 tarballs, 297,765,028 bytes. The exact size and R2 ETag of each tarball (plain MD5 or multipart `-N`) are pinned. The observed SHA-256s are recorded in `SHA256SUMS.observed`, for example `5e98186510f5cc14...` for TSOPF_RS_b2383_c1.
- License: CC BY 4.0. https://sparse.tamu.edu/about says "The matrices themselves are under the CC-BY 4.0 License" and asks that modifications be stated. The manifest carries the modification statement and the Davis & Hu (2011), Kolodziej et al. (2019) and G. Geng citations. The TSOPF group page carries no additional or conflicting terms, unlike the blocked Schenk groups.

## Shape and conversion

- **Natural record:** one TSOPF `.mtx` matrix file is one sample. The sample holds every stored entry value in Matrix Market column-major file order.
- **Decoding:** each value token goes through `float()` to binary64 and is written little-endian. Every token must re-render exactly (repr, `%.16g` or `%.17g`), so there is no float32 rounding. Symmetric storage is not expanded.
- **Not emitted:** row and column indices, header comments and the RHS `_b.mtx` members.
- **Structural checks in build:** banner per formulation, pinned n and stored count, index bounds, strict column-major order, FS lower-triangle storage, implied full nnz equal to the group-page nnz, and finiteness.
- **Population exclusions** (all measured):
  - **14 smaller contingency rungs:** 99.2-99.9% of their 16-value blocks occur verbatim in the largest rung of the same network.
  - **4 RS matrices of networks that also have an FS matrix:** 46.6-96.1% of their 8-value blocks occur verbatim in the FS matrix. zstd --long gains only 1.7-11% from them, while FS beyond RS still gains 31-48%.
  - **TSOPF_RS_b2383 and TSOPF_FS_b300:** same-pattern duplicates.
- **Guard:** a fatal check in both build and verify enforces at most one matrix per base network across both formulations.

## Accepted output

| series | samples | values | bytes | aggregate SHA-256 |
|---|---|---|---|---|
| tsopf_fs_values_f64 | 4 (b9_c6, b39_c30, b162_c4, b300_c3) | 9,434,515 | 75,476,120 | `08d4676acdbe93ac282864896f8faebafc804825ff741b0ff8e40b651a9bfe19` |
| tsopf_rs_values_f64 | 3 (b678_c2, b2052_c1, b2383_c1) | 31,714,218 | 253,713,744 | `78820902c8a455cebf6b24de23b14965b796d9b4ac1624a09fa59a6e3a167752` |
| total | 7 | 41,148,733 | 329,189,864 | |

- Sample sizes: smallest FS_b9_c6 with 75,801 values, largest RS_b2383_c1 with 16,171,169 values. Medians are 1,575,639 values (FS), 8,781,949 (RS) and 6,578,753 overall.
- Distinct values per sample: 656 to 762,837.
- Top-value fill: at most 9.5% (FS_b9_c6).
- float32-exact share: 0.4-19.4%.
- Explicit stored zeros: none.

## Judge checks

1. **Gate:** `gate.py` passes with no warnings.
2. **Verify:** I ran `verify.sh` myself (verify_ok, 51 s). Its second text-mode parser reproduced every per-sample SHA-256 and both aggregate hashes. My own decoder in `/tmp` reproduced FS_b9_c6 and FS_b39_c30 byte for byte.
3. **Bytes:** I inspected all 7 samples with `struct`.
   - Values are full-mantissa doubles: 99%+ of mantissas have a nonzero low byte. Signs are mixed and |x| spans about 1e-31 to 1.5e6.
   - Index min/max equals the recomputed values.
   - The repeated constants (1.0, -1.0, and the swing-equation time-step constants -0.6π and -1.2π) are natural block replication across time steps and contingencies.
   - zstd -19 --long compresses the samples 24-125x, because blocks repeat inside each matrix.
   - Compressed after another network's matrix, each sample still adds 99.3-100.2% of its own compressed size, so the samples do not repeat each other.
4. **Rights:** I read the license sentence in the downloaded about page and fetched the TSOPF group page, which shows no restrictive terms. The scripts hold no credentials.
5. **Novelty:**
   - `novelty.py --terms` matches nothing comparable, locally or downstream.
   - `--type`, `--instrument` and `--archive` find 0 matching measurement types and 0 instrument lines. The only shared archive is PARSEC, a different quantity.
   - `novelty.py --url` currently crashes ("Invalid IPv6 URL") on another recipe's malformed URL, a tooling issue. I grepped manifests for the host by hand instead: only PARSEC and this recipe use it.
6. **Strict v2:** the driver re-measured on the 7-sample build, with verdict STRONG.
   - FS: best_bf 113.1, gap -10.2%, nearest fdist 0.85.
   - RS: best_bf 4.37, gap -7.39%, nearest fdist 0.29 to `cell_current_f64`, which is not a clone (d_bf 1.70).
   - No redundant series, sibling clones, fill warnings or interleave warnings.
7. **Documentation note:** the README's Novelty paragraph still quotes the 11-sample figures (FS 0.52 / -11.37%, RS 0.36 / -3.48%), correctly labelled as not re-measured. The current figures are the ones above.
8. **Sample count:** 3-4 samples per series is below the soft guidance of about 5. It is the source's entire population of distinct networks, and every sample is multi-MB, so it is acceptable.
