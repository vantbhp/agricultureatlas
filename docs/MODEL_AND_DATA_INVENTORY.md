# Model, Data & Scientific Lifecycle Inventory — Agriculture Atlas

**Project:** Agriculture Atlas Open-Science Initiative (`https://agricultureatlas.org`)  
**Repository:** `https://github.com/vantbhp/agricultureatlas`  
**Principal Investigator:** Van Le (Lê Thành Văn) — ORCID: [`0009-0005-3514-106X`](https://orcid.org/0009-0005-3514-106X) (`van.le@agricultureatlas.org`)  
**Zenodo Archive:** Version v1.0.0 DOI [`10.5281/zenodo.24465446`](https://doi.org/10.5281/zenodo.24465446) · Concept DOI [`10.5281/zenodo.24465445`](https://doi.org/10.5281/zenodo.24465445)

This inventory separates every dataset, foundation model, deterministic physics module, and published artifact in Agriculture Atlas into four explicit scientific lifecycle stages so reviewers, grant committees, and downstream researchers can verify what is **implemented and runnable today** versus what is **approved research access** or **grant-gated for GPU compute**. No unmeasured neural benchmarks are claimed.

---

## Stage 1: Approved Research Access (Upstream Non-Commercial Programs)

Access to these upstream platforms is approved strictly for non-commercial open-science research and verification. Raw upstream data and proprietary platform artifacts are **never** redistributed in this repository.

| Resource | Access Status | Role in Agriculture Atlas | Governance & Usage Boundary |
| :--- | :--- | :--- | :--- |
| **Google Earth Engine (GEE)** | **Approved Non-Commercial Research Access** | Satellite preprocessing & non-commercial Earth Observation (EO) extraction pipelines for Vietnam H3 agro-ecological cells | Strictly non-commercial research only; subject to GEE Non-Commercial Terms of Service |
| **Google DeepMind WeatherNext** | **Approved Non-Commercial Research Access** | Independent cross-model atmospheric hindcast verification against `AA-SKU-1` | Strictly non-commercial research verification only; weights/outputs not redistributed |
| **Microsoft Planetary Computer STAC** | **Public Open Access** | Copernicus Sentinel-1 SAR, Sentinel-2 L2A, Sentinel-3 SLSTR, NASA SMAP, and DEM ingestion target | Open agency data (ESA Copernicus Open Access, NASA Earthdata Open Policy); attribution required |
| **ECMWF AIFS-ENS 2.0 (`ecmwf/aifs-ens-2.0`)** | **Public Open Access (`CC-BY-4.0`)** | Independent cross-model atmospheric hindcast verification baseline | `CC-BY-4.0`; attribution to ECMWF required |
| **Overture Maps Foundation** | **Public Open Access** | Agricultural `land_use` (`paddy`, `cropland`, `orchard`, `farmland`, `aquaculture`, `vineyard`) and `water` themes | Theme-specific open licenses (`ODbL 1.0` / `CDLA-Permissive-2.0`) |

---

## Stage 2: Integrated & Custom Fine-Tuned Research Pipelines

This stage distinguishes **(a) deterministic software implemented and unit-tested today on CPU** from **(b) custom neural fine-tuning and downscaling workflows engineered for GPU compute grants** (metrics remain explicitly unmeasured until compute is provisioned).

### 2A. Implemented & Verifiable Today (Offline CPU — `pytest -v`)

| Component | Repository Path | Implementation Status | Verification |
| :--- | :--- | :--- | :--- |
| **Deterministic FAO-56 Penman-Monteith Agro-Physics on Uber H3** | `services/agriatlas-gateway/app/core/agro_physics_engine.py` | **Implemented (Tier-1)** | 7 bounded reference indices (`et0_mm_day`, `soil_moisture_root_zone`, `gdd_accumulated`, `salinity_risk_index`, `frost_risk_index`, `leaf_wetness_hours`, `crop_stress_gravity_score`) verified via `tests/test_agro_physics_and_api.py` |
| **Sub-5 KB (`< 5,120 B`) `zlib` Offline H3 Delta Codec** | `services/agriatlas-gateway/app/core/agro_physics_engine.py` | **Implemented (Tier-1)** | Lossless 14-day round-trip encode/decode across all 5 Vietnam zones (`VN_MKD`, `VN_CH`, `VN_RRD_NWM`, `VN_CCC`, `VN_HS_TS`) |
| **ClickHouse H3 Zero-Leakage & PostGIS Overture Schemas** | `migrations/001_*.sql`, `migrations/002_*.sql` | **Implemented (Tier-1)** | Enforces `model_init_time_utc <= valid_time_utc` causal lock and `country_code = 'VN'` sovereignty lock (incl. Hoàng Sa & Trường Sa) |
| **FastAPI Gateway, Astro Portal, Web Atlas & Zero-Literacy Mobile Prototype** | `services/agriatlas-gateway/`, `apps/` | **Implemented (Tier-1)** | 4 mandatory UI states (`Loading`, `Empty`, `Error`, `Populated`), typography & regulatory KTTV copy checks |

### 2B. Custom Fine-Tuned & Multi-Modal Research Pipelines (Grant-Gated GPU Execution)

| Pipeline | Upstream Base Models (License) | Research Objective | Execution Status |
| :--- | :--- | :--- | :--- |
| **Microsoft Aurora v1.5 Custom Agro-Downscaling (`AA-SKU-1`)** | `microsoft/aurora` (`MIT`: `v1.5`, `v1.5-ensemble`, `0.1-finetuned`, `wave`, `air-pollution`, `small`) + `nvidia/cbottle` (`cBottle-SR`, `Apache-2.0`) + `nvidia/fourcastnet3` (`Apache-2.0`) | Kilometer-scale agro-climatological downscaling coupled to deterministic FAO-56 physics on Uber H3; independent hindcast audit vs. ECMWF AIFS-ENS 2.0 & WeatherNext | **Preregistered / Grant-Gated (Tier-2)** — pending GPU compute allocation; hindcast metrics unmeasured |
| **Chronos-2 Time-Series Agro-Forecasting Pipeline** | `amazon/chronos-2` (`Apache-2.0`) | Probabilistic multivariate time-series modeling of H3 virtual agro-sensor trajectories (soil moisture, ET0, salinity & GDD anomalies) with strict causal `model_init_time_utc <= valid_time_utc` splits | **Planned / Grant-Gated (Tier-2)** — architecture specified for zero-leakage ClickHouse H3 backtesting; metrics unmeasured |
| **All-Weather EO SAR + Thermal Fusion (`AA-SKU-2`)** | `ibm-esa-geospatial/TerraMind-1.0-base` (`Apache-2.0`), `FM4CS/THOR-1.0-base` (`Apache-2.0`), optical baseline `ibm-nasa-geospatial/Prithvi-EO-2.0-300M-TL` (`Apache-2.0`) | Cloud-penetrating Sentinel-1 SAR + Sentinel-3 SLSTR thermal LST fusion for tropical monsoon croplands | **Preregistered / Grant-Gated (Tier-2)** — pending GPU compute allocation; metrics unmeasured |
| **Vietnamese Agronomic Reasoning & Speech (`AA-SKU-3`)** | `Qwen/Qwen3.8-27B`, `nvidia/Qwen3.8-27B-NVFP4`, `Qwen/Qwen3.6-35B-A3B`, `Qwen/Qwen3-ASR-1.7B`, `pnnbao-ump/VieNeu-TTS-v3-Turbo` (`Apache-2.0`) | Grounded Vietnamese agronomic dialogue and multi-dialect Northern/Central/Southern voice synthesis | **Preregistered / Grant-Gated (Tier-2)** — pending GPU compute allocation; WER/MOS unmeasured |
| **Offline Pocket Edge Stack (`AA-SKU-4`)** | Tier-0: `timm/mobilenetv4_conv_small.e2400_r224_in1k` + `VieNeu-TTS-v3-Nano`; Tier-1: `google/gemma-4-E2B-it` / `Qwen/Qwen3.5-0.8B` + `Qwen3-ASR-0.6B-hf` (`Apache-2.0`) | 100% offline leaf pathology screening and voice-first UI on \$50–\$70 Android devices (2–4 GB RAM) using open VN datasets (`minhhungg/rice-disease-dataset`, `durian-disease-vinh-long`, `Project-AgML/*`) | **Preregistered / Grant-Gated (Tier-2)** — datasets cataloged; training & device profiling unmeasured |

---

## Stage 3: Published Open Artifacts

All published v1.0.0 first-party artifacts are permanently archived, citable, and publicly verifiable:

| Artifact | Persistent Identifier / Location | License | Status |
| :--- | :--- | :--- | :--- |
| **Zenodo Version v1.0.0 Archive (PDF/A Technical Report + Release Snapshot)** | DOI: [`10.5281/zenodo.24465446`](https://doi.org/10.5281/zenodo.24465446) | **CC-BY-4.0** (Report) / **Apache-2.0** (Code) | **Published** |
| **Zenodo Concept DOI (Always Resolves to Latest Release)** | DOI: [`10.5281/zenodo.24465445`](https://doi.org/10.5281/zenodo.24465445) | **CC-BY-4.0** / **Apache-2.0** | **Published** |
| **First-Party Open-Source Repository** | [`https://github.com/vantbhp/agricultureatlas`](https://github.com/vantbhp/agricultureatlas) | **Apache-2.0** (`LICENSE` + `NOTICE`) | **Published** |
| **Technical Report v1.0.0 (Markdown, PDF/A & BibTeX)** | `docs/technical-report/AGRICULTURE_ATLAS_TECHNICAL_REPORT_V1.md` & `.pdf` & `references.bib` | **CC-BY-4.0** (`DATA_LICENSE.md`) | **Published** |
| **Scholarly Citation & Archive Metadata** | `CITATION.cff` (CFF 1.2.0) & `.zenodo.json` | **CC-BY-4.0** | **Published** |
| **Live Public Research Portal** | [`https://agricultureatlas.org`](https://agricultureatlas.org) (`/research`, `/vi/research`, `/en/chat`, `/vi/chat`) | **Apache-2.0** / **CC-BY-4.0** | **Published** |

---

## Stage 4: License, Redistribution & Regulatory Boundaries

1. **First-Party Code & Adapters (`Apache-2.0`):** All source code, SQL schemas, FastAPI services, physics equations, offline delta codecs, tests, and future first-party fine-tuning scripts/LoRA adapters authored by Agriculture Atlas are licensed under the **Apache License, Version 2.0** (see [`LICENSE`](../LICENSE) and [`NOTICE`](../NOTICE)).
2. **First-Party Reports & Derived Reference Tables (`CC-BY-4.0`):** The Technical Report, scientific documentation, and original reference agronomic datasets created by Agriculture Atlas are licensed under **CC-BY-4.0** (see [`DATA_LICENSE.md`](../DATA_LICENSE.md)).
3. **Third-Party Base Model Weights & Upstream Data (No Redistribution):** This repository does **not** bundle or redistribute third-party foundation model weights or raw upstream Earth-observation archives. Downstream users must download upstream weights and datasets directly from their authoritative providers and comply with each provider's license (including strictly non-commercial terms for GEE Non-Commercial Research and Google DeepMind WeatherNext, and `LFM Open License v1.0` for the isolated non-core comparison baseline `LiquidAI/LFM3-Omni-2B-GGUF`).
4. **Strict Non-Commercial Air-Gap:** Agriculture Atlas is operated as a 100% non-commercial, non-profit open-science initiative aligned with UN SDG #2 (Zero Hunger) and UN SDG #13 (Climate Action), with zero shared codebases, model weights, databases, or cloud credits with any commercial entity.
5. **Vietnam Hydrometeorology Regulatory Boundary (Law No. 90/2015/QH13 & Decree No. 38/2016/ND-CP):** All outputs are **reference agronomic indices** (*chỉ số nông học tham khảo*) and are **not** official hydrometeorological forecasts or statutory disaster warnings. Any public multi-week forward-looking product remains gated on formal Vietnamese legal review.
