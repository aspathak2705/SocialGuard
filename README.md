<div align="center">

<img src="frontend/public/favicon.svg" alt="SocialGuard Logo" width="84" height="84" />

# SocialGuard

**Explainable Multi-Signal Architecture with Evidence-Coverage Governance for Instagram Fake Account Investigation**

[![Python](https://img.shields.io/badge/Python-3.10.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.143.0-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19.3.0-61DAFB?style=for-the-badge&logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-6.0.2-3178C6?style=for-the-badge&logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![XGBoost](https://img.shields.io/badge/XGBoost-3.2.0-EC6B22?style=for-the-badge)](https://xgboost.readthedocs.io/)
[![SHAP](https://img.shields.io/badge/SHAP-0.49.1-8A2BE2?style=for-the-badge)](https://shap.readthedocs.io/)
[![Playwright](https://img.shields.io/badge/Playwright-1.63.0-2EAD33?style=for-the-badge&logo=playwright&logoColor=white)](https://playwright.dev/)
[![Status](https://img.shields.io/badge/Model_Status-PROVISIONAL-F59E0B?style=for-the-badge)](reports/paper/socialguard_ieee_paper.tex)

</div>

---

## Overview

**SocialGuard** is an end-to-end explainable AI (XAI) investigation platform for public Instagram accounts. Unlike black-box classifiers that silently impute missing fields or score unreachable profiles, SocialGuard strictly separates **target syntax validation**, **multi-adapter public evidence collection**, **evidence-coverage governance**, and **SHAP-grounded machine learning inference**.

### Key Capabilities
- **Strict Target Sanitization:** Canonicalizes `@username` handles and `instagram.com/<username>` URLs while rejecting private/loopback IPs, custom ports, query parameters, embedded credentials, and reserved system paths.
- **Triple-Adapter Ingestion:** Orchestrates `Playwright` (Chromium DOM + OpenGraph metadata), `Instaloader`, and `gallery-dl` concurrently with bounded timeouts and zero credential harvesting.
- **Evidence-Coverage Governance Gate ($\ge 50\%$):** Refuses ML inference (`HTTP 422`) when fewer than 4 of 7 core observable signals (`posts`, `followers`, `follows`, `profile_pic`, `biography`, `external_url`, `private`) are observed. Never fabricates missing avatars or counts.
- **Explainable XGBoost + Local SHAP:** Runs a 21-feature `XGBClassifier` (`sg-xgb-v1.0.0`) paired with local `shap.Explainer` attributions and a rule-grounded deterministic synthesis engine.
- **Durable Audit Persistence:** Stores collection runs, canonical observations, provenance metadata, assessments, and explanations in SQLite (`socialguard.db`) or PostgreSQL via SQLAlchemy.

---

## System Architecture

```mermaid
flowchart TD
    UI["React 19 + Vite + TypeScript UI<br/>(AccountAnalyzer)"] -->|"1. POST /api/v1/accounts/validate"| VAL["Target Sanitizer & Allowlist Validator"]
    VAL -->|"Valid Canonical Target"| PIPE["2. POST /api/v1/pipeline/process"]
    PIPE --> ORCH["CollectorOrchestrator<br/>(Bounded Timeouts & Concurrency)"]

    ORCH --> PW["Playwright Adapter<br/>(Public DOM & Meta Tags)"]
    ORCH --> INST["Instaloader Adapter<br/>(Profile Metadata API)"]
    ORCH --> GDL["gallery-dl Adapter<br/>(Media Structure Probe)"]

    PW --> NORM["Source Normalizers<br/>(Observed vs Not Returned)"]
    INST --> NORM
    GDL --> NORM

    NORM --> DEDUP["DeduplicationEngine &<br/>DataQualitySummary"]
    DEDUP -->|"run_id + CanonicalObservations"| GATE{"Coverage Gate<br/>&ge; 50% Core Signals?"}

    GATE -->|"No (< 50%)"| REFUSE["HTTP 422 / UI Notice<br/>Refuse Ungrounded Inference"]
    GATE -->|"Yes (&ge; 50%)"| FEAT["21-Feature Builder<br/>+ Provenance Tracker"]

    FEAT -->|"3. POST /api/v1/predictions/analyze"| XGB["XGBClassifier<br/>(sg-xgb-v1.0.0)"]
    XGB --> SHAP["Local SHAP Explainer +<br/>Deterministic XAI Synthesis"]
    SHAP --> DB[("SQLAlchemy DB<br/>SQLite / PostgreSQL")]
    SHAP --> UI
```

---

## Dataset & Feature Engineering

### Training Corpus & Stratified Splits
SocialGuard's classifier is trained on a deduplicated corpus of **692 curated Instagram profiles** (`data/processed/model_ready_dataset.csv`), partitioned with a fixed random seed (`42`) into stratified 50/50 genuine/fake splits:

| Partition | Total Samples | Genuine (Class 0) | Fake (Class 1) | Purpose |
|---|---|---|---|---|
| **Train** | 484 | 242 | 242 | Model fitting |
| **Validation** | 104 | 52 | 52 | Hyperparameter tuning |
| **Test Holdout** | 104 | 52 | 52 | Final metric verification |
| **Total** | **692** | **346** | **346** | Deduplicated canonical dataset |

### 21-Feature Vector (`MODEL_FEATURES`)
1. **Raw Profile Signals (8):** `profile_pic`, `description_length`, `external_url`, `private`, `posts`, `followers`, `follows`, `fullname_words`.
2. **Lexical Handle Signals (3):** `nums_length_username`, `nums_length_fullname`, `name_equals_username`.
3. **Derived Network & Density Ratios (7):** `follower_following_ratio`, `following_follower_ratio`, `total_visible_connections`, `has_biography`, `has_media`, `followers_per_media`, `following_minus_followers`.
4. **Logarithmic Scale Transforms (3):** `log_followers`, `log_follows`, `log_posts`.

---

## Methodology

1. **Target Validation (`app/schemas/account.py`):** Enforces `^[a-zA-Z0-9._]{1,30}$`, rejects consecutive/leading/trailing periods, restricts URLs to `instagram.com` / `www.instagram.com`, and blocks reserved paths (`/explore/`, `/reels/`, `/accounts/`, etc.).
2. **Multi-Adapter Acquisition (`app/collectors/`):**
   - `PlaywrightCollector` launches headless Chromium, verifies post-redirect hostnames against `ALLOWED_HOSTS`, detects login barriers (`LOGIN_WALL_ENCOUNTERED`), and parses public OpenGraph/DOM metadata (`og:title`, `og:image`, `description`, `<header>` privacy state, and external bio links).
   - `InstaloaderCollector` and `GalleryDlCollector` run in isolated worker/subprocess boundaries without bypassing rate limits or login walls.
3. **Normalization & Deduplication (`app/pipeline/`):** Converts adapter payloads into `CanonicalObservation` records with explicit `FieldAvailabilityStatus` (`observed`, `not_returned`, `unavailable`, `invalid`) and deterministic deduplication.
4. **Coverage Governance (`app/api/routes/predictions.py`):** Computes $r_{\text{cov}} = |C_{\text{obs}}| / 7$ across the 7 core profile signals. Rejects inference with `HTTP 422` whenever $r_{\text{cov}} < 0.50$.
5. **Model & Local XAI (`app/ml/model_service.py`, `app/services/explanation_service.py`):** Evaluates `XGBClassifier` (`100` estimators, `max_depth=4`, `lr=0.05`) and computes local SHAP attributions against a 50-sample background reference, generating deterministic summaries, key drivers, conflicting signals, and review guidance.
6. **Governance Status (`PROVISIONAL`):** Marked `PROVISIONAL` because candidate model selection referenced holdout scores and live platform traffic is more adversarial than curated benchmarks.

---

## Evaluation Results

### 1. Holdout Test Partition (`n = 104`, Stratified 50/50)
| Metric | Verified Score |
|---|---|
| **Accuracy** | **96.15%** (`0.961538`) |
| **Precision** | **94.44%** (`0.944444`) |
| **Recall** | **98.08%** (`0.980769`) |
| **F1-Score** | **96.23%** (`0.962264`) |
| **ROC-AUC** | **0.9893** (`0.989275`) |
| **PR-AUC** | **0.9888** (`0.988843`) |
| **Confusion Matrix** | `[[49, 3], [1, 51]]` |

### 2. 35-Case End-to-End System Evaluation Matrix
Evaluated across **10 live public Instagram candidates**, **10 controlled synthetic fake fixtures**, **5 unavailable profiles**, **5 partial profiles**, and **5 invalid URLs**:

| Metric (`n = 20` Labelled) | Observed Result | Notes |
|---|---|---|
| **Accuracy** | **95.00%** (`19/20`) | `TP=10, TN=9, FP=1, FN=0` |
| **Precision** | **90.91%** (`10/11`) | 1 FP on unverified `@nasa_jpl` (0 posts, 1 follower, 40 following) |
| **Recall** | **100.00%** (`10/10`) | All 10 fake fixtures flagged (`96.7%–99.3%`) |
| **F1-Score** | **95.24%** | Balanced precision/recall |
| **False Positive Rate** | **10.00%** (`1/10`) | **0.00%** (`9/9`) on verified official handles (`@nasajpl` verified `0.91%` fake prob) |
| **Guardrail Compliance** | **100.00%** (`15/15`) | 5/5 unavailable (`422`), 5/5 partial (`200`), 5/5 invalid URLs (`422`) |

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React `19.3.0`, TypeScript `6.0.2`, Vite `8.3.0`, Vitest `5.0.3` |
| **Backend API** | Python `3.10.11`, FastAPI `0.143.0`, Uvicorn `0.54.0`, Pydantic `2.14.0` |
| **ML & XAI** | XGBoost `3.2.0`, SHAP `0.49.1`, scikit-learn `1.7.2`, pandas `2.3.3`, numpy `2.2.6`, joblib `1.6.0` |
| **Collectors** | Playwright `1.63.0` (Chromium), Instaloader `4.15.3`, gallery-dl `1.32.16` |
| **Persistence** | SQLAlchemy `2.0.54`, Alembic `1.20.0`, SQLite (`socialguard.db`), PostgreSQL (`psycopg2-binary`) |

---

## Project Structure

```text
SocialGuard/
├── artifacts/phase4/models/       # Serialized XGBoost artifact & 21-feature manifest
├── backend/
│   ├── app/
│   │   ├── api/routes/            # accounts, acquisition, pipeline, predictions, health
│   │   ├── collectors/            # playwright, instaloader, gallery-dl, orchestrator
│   │   ├── core/                  # config, error handlers, logging
│   │   ├── db/                    # SQLAlchemy models, repositories, session
│   │   ├── ml/                    # feature_builder.py, model_service.py
│   │   ├── pipeline/              # normalizers, deduplication, pipeline service
│   │   ├── schemas/               # Pydantic request/response contracts
│   │   └── services/              # explanation_service.py, feature_dictionary.py
│   └── pyproject.toml
├── data/processed/                # Canonical & model-ready 692-profile CSVs
├── frontend/
│   └── src/
│       ├── features/account-analysis/  # AccountAnalyzer.tsx
│       ├── services/api.ts             # Typed API client
│       └── types/account.ts            # TypeScript contracts
└── reports/
    └── paper/                     # IEEEtran LaTeX paper + editable Word (.docx) generator
```

---

## Quick Start

### 1. Backend Setup
```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

### 2. Frontend Setup
```powershell
cd frontend
npm install
npm run dev
```

### 3. Run Verification Tests
```powershell
# Backend (70 tests)
.\backend\.venv\Scripts\python.exe -m pytest backend/tests

# Frontend tests & production build
cd frontend
npm test -- --run
npm run build
```

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Service liveness check |
| `GET` | `/api/v1/ready` | Subsystem readiness (DB dialect, ML model, collectors) |
| `POST` | `/api/v1/accounts/validate` | Canonicalize & validate Instagram handle/URL |
| `POST` | `/api/v1/pipeline/process` | Execute collectors, normalize, deduplicate, and persist `run_id` |
| `POST` | `/api/v1/predictions/analyze` | Enforce $\ge 50\%$ coverage gate, run XGBoost + SHAP, persist assessment |
| `GET` | `/api/v1/predictions/{request_id}` | Retrieve persisted assessment & explanation |
| `GET` | `/api/v1/predictions/status` | Inspect loaded model ID, feature count, and governance status |

---

## Research Paper
- **IEEEtran LaTeX Source:** [`reports/paper/socialguard_ieee_paper.tex`](reports/paper/socialguard_ieee_paper.tex)
- **Editable Word Preview:** [`reports/paper/socialguard_ieee_paper.docx`](reports/paper/socialguard_ieee_paper.docx) (regenerated from `.tex` via [`reports/paper/tex_to_docx.py`](reports/paper/tex_to_docx.py))
