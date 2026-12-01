# Agriculture Atlas — 6-Month Open-Science Engineering Roadmap (Dec 2026 – May 2027)

**Principal Investigator & Sole Maintainer:** Van Le (Lê Thành Văn) — ORCID: [`0009-0005-3514-106X`](https://orcid.org/0009-0005-3514-106X)  
**Repository:** `https://github.com/vantbhp/agricultureatlas` (`Apache-2.0` code / `CC-BY-4.0` report & docs)  
**Archive DOI:** [`10.5281/zenodo.24465446`](https://doi.org/10.5281/zenodo.24465446) (v1.0.0) · [`10.5281/zenodo.24465445`](https://doi.org/10.5281/zenodo.24465445) (Concept)

This roadmap defines concrete, verifiable open-science software engineering milestones over the next six months (`Dec 2026 – May 2027`). As a solo-maintained public-good codebase spanning deterministic agro-physics, geospatial SQL schemas, FastAPI services, Astro web portals, and zero-literacy Flutter mobile interfaces, AI coding-agent maintainer support (such as OpenAI Codex and Anthropic Claude) directly accelerates test generation, packaging, CI/CD hardening, and reproducible documentation while keeping every claim strictly grounded in runnable code.

---

## Milestone 1 (Dec 2026): CI/CD, Security Hardening & SPDX Compliance
- **SPDX & Attribution Hygiene:** Canonical `Apache-2.0` `LICENSE` detection + `NOTICE` file + 4-stage `docs/MODEL_AND_DATA_INVENTORY.md`.
- **Automated CI Pipeline:** GitHub Actions workflow (`.github/workflows/ci.yml`) running `pytest -v` on every push and pull request across deterministic physics, API endpoints, static build integrity, and air-gapped brand hygiene.
- **Security & Secret Scanning Hardening:** Add automated static checks (Ruff, mypy strict typing on `services/agriatlas-gateway`, and secret-leak guardrails) so external contributors can submit PRs safely.

## Milestone 2 (Jan 2027): FAO-56 Penman-Monteith Regression & Edge-Case Verification Suite
- **Reference Benchmark Tables:** Expand `tests/test_agro_physics_and_api.py` with property-based (`hypothesis`) and golden-value regression tests anchored to **FAO Irrigation and Drainage Paper No. 56 (Allen et al., 1998)** worked examples (Examples 17–20) across elevation, latitude, vapor pressure deficit, and net radiation edge cases.
- **Zero-Leakage Causal Validation:** Add automated SQL/schema contract tests verifying `model_init_time_utc <= valid_time_utc` invariants and `country_code = 'VN'` sovereignty constraints (including Hoàng Sa & Trường Sa).
- **Offline `< 5 KB` Codec Stress Testing:** Fuzz-test `build_h3_agro_delta_packet` / `decode_h3_agro_delta_packet` across extreme agro-ecological inputs to guarantee strict `< 5,120 B` payload compliance and lossless decoding.

## Milestone 3 (Feb 2027): `agriatlas-h3` Standalone Python Package (`PyPI`)
- **Extract Reusable Library:** Package the deterministic FAO-56 Penman-Monteith physics engine, 7 Virtual Agro-Sensor Twin indicators, 3-color Zero-Literacy traffic light classifier, and `< 5 KB` `zlib` H3 delta codec into a standalone, zero-heavy-dependency Python package (`agriatlas-h3`) with `pyproject.toml`, full type stubs (`py.typed`), and CLI entrypoint.
- **PyPI & Zenodo v1.1.0 Release:** Publish `agriatlas-h3` to PyPI under `Apache-2.0` and mint Zenodo v1.1.0 under Concept DOI `10.5281/zenodo.24465445`.

## Milestone 4 (Mar 2027): Reproducible STAC / ClickHouse / PostGIS Ingestion Harness
- **Open EO Ingestion CLI:** Implement a deterministic, resumable STAC client targeting **Microsoft Planetary Computer** (`Sentinel-1 SAR`, `Sentinel-2 L2A`, `Sentinel-3 SLSTR`, `SMAP`, `DEM`) and **Overture Maps** `land_use`/`water` parquet extracts, mapping tiles directly to `h3_res7` / `h3_res8` partitions.
- **Local Docker Compose Reference Stack:** Provide a reproducible CPU-only `docker-compose.yml` spinning up ClickHouse, PostGIS, and `agriatlas-gateway` with synthetic/sample Vietnam H3 fixtures so any researcher can run end-to-end queries locally without cloud credentials.

## Milestone 5 (Apr 2027): Hugging Face Model Cards, Dataset Cards & Interactive ZeroGPU Space
- **Transparent Model & Evaluation Cards:** Publish structured Hugging Face cards documenting the `AA-SKU-1`..`AA-SKU-4` evaluation protocols, license boundaries, and (once GPU compute grants are provisioned) reproducible hindcast/fine-tuning scripts for Microsoft Aurora v1.5 downscaling, Chronos-2 time-series backtesting, and TerraMind-1.0/THOR-1.0 EO fusion.
- **Interactive Hugging Face Space Demo:** Deploy a public, non-commercial Gradio/FastAPI Space allowing researchers to inspect Uber H3 virtual agro-sensor cells, test FAO-56 parameter sensitivity, and inspect `< 5 KB` offline delta packets interactively.

## Milestone 6 (May 2027): Zero-Literacy Mobile Codec & Bilingual Contributor Readiness
- **Flutter Offline Delta Parity:** Implement and unit-test a Dart `zlib` decoder in `apps/agriatlas-mobile-zero-literacy/` with bit-exact parity against Python `decode_h3_agro_delta_packet`, verifying `< 5 KB` packet hydration and 4 mandatory UI states (`Loading`, `Empty`, `Error`, `Populated`).
- **Open-Science Contributor Kit:** Add `CONTRIBUTING.md`, issue templates, and bilingual (`EN`/`VI`) agronomic terminology glossaries enforcing Vietnam Law No. 90/2015/QH13 & Decree No. 38/2016/ND-CP reference-index compliance.

---

## How Maintainer Coding Support Accelerates This Roadmap
1. **Test & Verification Leverage:** Automating FAO-56 numerical regression suites, property-based fuzzing, and cross-language Python/Dart codec parity tests.
2. **Packaging & API Ergonomics:** Refactoring `services/agriatlas-gateway` into a cleanly typed `agriatlas-h3` PyPI library without breaking existing FastAPI contracts.
3. **CI/CD & Security Maintenance:** Sustaining strict typing, linting, dependency hygiene, and air-gapped compliance checks across Python, TypeScript/Astro, SQL, and Dart with a solo maintainer.
