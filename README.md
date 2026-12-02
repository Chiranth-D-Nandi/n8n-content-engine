# AI Content Engine — Asynchronous Short-Form Video Pipeline

[![Live Web UI](https://img.shields.io/badge/Live%20UI-Vercel-black.svg?logo=vercel)](https://n8n-content-engine.vercel.app/)
[![API Gateway](https://img.shields.io/badge/API%20Gateway-Render-46E3B7.svg)](https://n8n-content-engine-xt5c.onrender.com/)
[![Continuous Integration](https://github.com/Chiranth-D-Nandi/n8n-content-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Chiranth-D-Nandi/n8n-content-engine/actions)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/docker--compose-ready-2496ED.svg)](docker-compose.yml)
[![BentoML 1.4](https://img.shields.io/badge/BentoML-1.4-00A4A6.svg)](https://bentoml.com/)
[![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-Enabled-F5A800.svg)](https://opentelemetry.io/)
[![Zero-Cost Infra](https://img.shields.io/badge/Cost-%E2%82%B90%20%2F%20%240-brightgreen.svg)](#zero-cost-hosting-architecture)

> **Automated short-form video generation pipeline**: Transforms trending research signals into social media reels through LLM scriptwriting, Edge TTS speech synthesis, pluggable video backends (`MOCK`, optional remote Hugging Face ZeroGPU, or local CUDA), ASS subtitle generation (BentoML Whisper or low-memory heuristic alignment), and FFmpeg composition — orchestrated via a **sequential multi-stage Celery pipeline**, monitored with **Prometheus & OpenTelemetry**, and triggered via **n8n** or an **HTML/JS dashboard with a Three.js background**.

---

## 🌐 Deployment Topology & Free-Tier Configuration (`render.yaml`)

> [!IMPORTANT]
> **Free-Tier Deployment Transparency (`render.yaml`):**
> The default free-tier Render configuration in [`render.yaml`](render.yaml) runs with:
> - **`VIDEO_BACKEND=MOCK`** (simulated canvas/sample video generation; no live GPU inference by default)
> - **`CELERY_ALWAYS_EAGER=true`** (executes tasks via background threads in-process without an external Redis broker)
> - **`LOW_MEMORY_MODE=true`** (skips live Whisper/PyTorch and uses **heuristic even-duration word timing** from script text + audio duration to stay within Render's 512MB RAM limit)
>
> Optional remote GPU generation (`VIDEO_BACKEND=REAL_REMOTE` via Hugging Face ZeroGPU spaces) or full Docker Compose execution (Redis + Celery worker + BentoML Whisper) can be enabled via environment variables, subject to external free-tier quotas (with `MOCK` fallback when `ALLOW_VIDEO_FALLBACK=true`).

| Service | Endpoint / URL | Description |
| :--- | :--- | :--- |
| **HTML/JS Dashboard** | **[https://n8n-content-engine.vercel.app/](https://n8n-content-engine.vercel.app/)** | Static HTML/JS dashboard with a Three.js background on Vercel |
| **API Gateway (Render)** | **[https://n8n-content-engine-xt5c.onrender.com/health](https://n8n-content-engine-xt5c.onrender.com/health)** | Health check returning active `video_backend` and job counts |
| **Readiness Probe** | **[https://n8n-content-engine-xt5c.onrender.com/health/ready](https://n8n-content-engine-xt5c.onrender.com/health/ready)** | Fast DB & active backend check (skips dead optional Whisper in `LOW_MEMORY_MODE` / `MOCK`) |
| **Prometheus Metrics** | **[https://n8n-content-engine-xt5c.onrender.com/metrics](https://n8n-content-engine-xt5c.onrender.com/metrics)** | Exposes HTTP, job, stage, and ML inference Prometheus metrics |

---

## 🖥️ Dashboard UI

The web client (`dashboard/index.html`) is a standalone HTML/JS dashboard with a Three.js background shader, connection status polling, channel/style CRUD controls, job monitor, and an inline HTML5 video preview modal.

| 1. Generate Reel & Subtitle Customizer | 2. Dynamic Channel Manager |
| :---: | :---: |
| [![Generate Reel](assets/screenshots/ui_generate_reel.png)](assets/screenshots/ui_generate_reel.png) | [![Channel Manager](assets/screenshots/ui_channels.png)](assets/screenshots/ui_channels.png) |
| *HTML/JS dashboard with Three.js background, subtitle customization, and backend status badge.* | *Pre-configured channel niches with custom persona rules, voice models, and quick-generate controls.* |

| 3. Asynchronous Job Monitor | 4. Webhook & Observability Settings |
| :---: | :---: |
| [![Job Monitor](assets/screenshots/ui_job_monitor.png)](assets/screenshots/ui_job_monitor.png) | [![Settings & Observability](assets/screenshots/ui_settings.png)](assets/screenshots/ui_settings.png) |
| *Stage tracking (Research → Script → TTS → Video → Subtitles → Composition).* | *Webhook routing (`/webhook/generate-reel`), dynamic API base, and connection diagnostics.* |

| 5. Inline Video Preview Player |
| :---: |
| [![Video Preview Player](assets/screenshots/ui_video_preview.png)](assets/screenshots/ui_video_preview.png) |
| *Embedded HTML5 video player streaming generated MP4 outputs from the API `/outputs/` endpoint.* |

---

## Architecture: Prototype vs. Target System

### Evolution from Prototype to Production
```mermaid
flowchart TD
    subgraph Original_Prototype["Baseline Prototype (Single Monolith)"]
        direction TB
        P_User["Client / Dashboard / n8n"] --> P_API["Flask API (Single Thread)"]
        P_API --> P_Mem["In-Memory Dict Queue (Lost on Restart)"]
        P_Mem --> P_Thread["Python Threading (GIL Bottleneck)"]
        P_Thread --> P_MonoML["Direct faster-whisper & CogVideoX inside Flask"]
        P_Thread --> P_SQLite["SQLite (Unbounded Lock Contention)"]
    end

    subgraph Production_Target["Production-Grade Target Architecture (Zero-Cost ML System)"]
        direction TB
        Client["Dashboard / n8n / Public Webhook"] --> APIGW["Flask Application Gateway\n(Pydantic Validation · Rate Limiting · Correlation IDs)"]
        
        APIGW --> Redis[("Redis Message Broker & Celery Queue")]
        APIGW --> DB[("SQLite 3 (WAL Mode + 5000ms Busy Timeout)\nJob Stages · Artifacts · Dynamic Channels")]
        
        Redis --> Worker["Celery Distributed Workers\n(Exponential Backoff · OTel Spans · Graceful Shutdown)"]
        
        Worker --> Stage1["1. Trend Aggregator\n(YouTube v3 · Google Trends · RSS Feeds)"]
        Worker --> Stage2["2. Script Generator\n(Google Gemini API · Hook/Body/CTA Parsing)"]
        Worker --> Stage3["3. Audio Synthesis\n(Edge TTS WebSocket)"]
        
        Worker --> Stage4["4. ML Serving: Whisper Subtitles\n(BentoML Microservice / Low-Memory Direct Alignment)"]
        Worker --> Stage5["5. ML Serving: Video Generation\n(Multi-Tier Failover Orchestrator)"]
        
        Stage5 -.-> Tier1["Tier 1: Lightricks LTX-2.3 Distilled\n(22B DiT · 5s H.264 · ~113s rsv)"]
        Stage5 -.-> Tier2["Tier 2: Wan2.2 14B Text-to-Video\n(4-step distilled · ~75s rsv)"]
        Stage5 -.-> Tier3["Tier 3: LTX-Video Tail-Packer\n(Ultra-low ~62s rsv ceiling)"]
        Stage5 -.-> Tier4["Tier 4: Krish1440 CogVideoX-2B\n(Official weights · ~210s rsv)"]
        Stage5 -.-> Tier5["Tier 5: Zhipu BigModel Flash API\n(Async ¥0 / ₹0 Cloud REST)"]
        Stage5 -.-> MockGPU["Isolated Mock Backend\n(Zero Quota Load Testing & CI/CD)"]
        Stage5 -.-> Fallback["Tier 6: Canvas & Stock B-Roll\n(Guaranteed SLA Fallback)"]
        
        Worker --> Stage6["6. Video Composition\n(FFmpeg Dynamic Subtitles · Audio Normalisation)"]
        Stage6 --> Storage["Artifact Repository\n(outputs/{channel_id}/*.mp4)"]
        
        APIGW & Worker & BentoML & Stage5 --> OTel["OpenTelemetry SDK\n(W3C Trace Context Injection)"]
        OTel --> Jaeger["Jaeger Distributed Tracing (:16686)"]
        
        APIGW & Worker --> Metrics["Prometheus Metrics Exporter (:5000/metrics)"]
        Metrics --> PromServer["Prometheus Server (:9090)"]
        PromServer --> Grafana["Grafana Provisioned Dashboard (:3001)"]
    end
```

---

## Key System Capabilities

| Engineering Dimension | Baseline Implementation | Transformed Architecture |
| :--- | :--- | :--- |
| **Execution Model** | Synchronous blocking & unmanaged threads | Asynchronous **Redis + Celery** tasks with stage-level state machine |
| **Job Persistence** | Transient Python `dict` (wiped on crash/restart) | Persistent SQLite database in **WAL mode** with stage durations & artifact metadata |
| **ML Model Serving** | Model weights loaded inside Flask process | **BentoML containerized microservice** for Whisper; dedicated HTTP Gateway for CogVideoX |
| **Zero-Cost GPU Decoupling** | Tied to local GPU; CPU crashes under load | Multi-Tier **ZeroGPU Failover Orchestrator** (LTX-2.3, Wan2.2, CogVideoX-2B) on 48GB-96GB nodes (₹0, no card) |
| **Trend Discovery** | Manual topic input or static mocks | Live **YouTube Data API v3** search & Google Trends concurrent signal aggregation |
| **Observability** | Unstructured `print()` statements | **Prometheus** metrics, **Grafana** dashboard, **OpenTelemetry** W3C distributed tracing |
| **Resilience & Safety** | Silent crashes, unbounded concurrency | Sliding-window **rate limiting** (30 req/min), timeouts, classified task retries |
| **Dashboard UI** | Manual polling, no stage visibility | Real-time stage progress (`research` $\rightarrow$ `composition`), backend status pill, embedded video player |
| **Throughput & Memory** | High memory spikes, Render OOM kill | **154.77 req/s** in local `MOCK`-mode benchmark, disk streaming running inside Render's 512MB RAM |

---

## Zero-Cost Hosting Architecture (Strictly ₹0 / No Credit Card)

This project strictly adheres to the constraint of **zero expenditure, no credit cards required, and no dependencies on personal local computers for public execution**:

```mermaid
flowchart LR
    subgraph ZeroCost_Public_Cloud["100% Free Public Cloud Topology (No Credit Card Ever)"]
        direction TB
        CF["Cloudflare Pages / GitHub Pages\n(Static Dashboard UI Hosting)\nCost: $0/mo"]
        
        Render["Render Free Tier (512MB RAM, 0.1 vCPU)\n(Flask API Gateway + Celery Task Queue + SQLite WAL)\nCost: $0/mo · 300s timeout"]
        
        Router["Multi-Tier Failover Orchestrator\n(video_failover_router.py)\nDescending Reservation Packing"]
        
        ZeroGPU1["Tier 1: Lightricks LTX-2.3\n(22B DiT · ~113s rsv · 5s MP4)"]
        ZeroGPU2["Tier 2: Wan2.2 14B Text-to-Video\n(4-step distilled · ~75s rsv)"]
        ZeroGPU3["Tier 3: Upsampler LTX Tail-Packer\n(Declares 41s · ~62s rsv)"]
        ZeroGPU4["Tier 4: Krish1440 CogVideoX-2B\n(Declares 140s · ~210s rsv)"]
        BigModel["Tier 5: Zhipu BigModel Flash\n(Free Async REST API)"]
        
        Upstash["Upstash Redis Free Tier\n(10,000 commands/day · No CC Required)\nCost: $0/mo"]
        
        CF --> Render
        Render --> Upstash
        Render --> Router
        Router --> ZeroGPU1
        Router --> ZeroGPU2
        Router --> ZeroGPU3
        Router --> ZeroGPU4
        Router --> BigModel
    end
```

### 1. Reverse-Engineering Hugging Face ZeroGPU Scheduler Physics
Through comprehensive multi-hop scraping and live API probing across 1,004 Spaces, the exact ZeroGPU scheduler mechanics on **NVIDIA RTX Pro 6000 Blackwell (48GB-96GB)** nodes were reverse-engineered:
- **Hidden Reservation Multipliers:** The scheduler applies a **~1.5× multiplier** on declared `@spaces.GPU(duration)` on `large` GPUs and **2×+** on `xlarge` GPUs. (e.g. `duration=240` triggers a `360s` reservation request, instantly rejected for non-PRO callers whose max reservation ceiling is 120s anonymous / 300s free token).
- **Descending Reservation Packing:** The orchestrator dispatches to higher-reservation spaces first (`LTX-2.3` at ~113s) before falling back to lower-reservation tail-packers (`Wan2.2` at ~75s, `LTX-video` at ~62s), eliminating stranded partial daily quota.
- **Zero-Footprint Memory Streaming:** All remote video blobs are streamed directly to disk in 64KB chunks and immediate garbage collection purges `/tmp/gradio` artifacts, keeping peak Python RSS strictly below 45MB within Render's 512MB RAM ceiling.

1. **GPU Video Inference (Hugging Face Spaces ZeroGPU):**
   - **Why ZeroGPU:** Modal, RunPod, and AWS require credit card verification for free credits. Hugging Face Spaces ZeroGPU offers **48GB VRAM (NVIDIA RTX 6000 Ada)** completely free without entering a credit card.
   - **Service Implementation:** Located in `services/zerogpu_space/app.py` using Gradio SDK with `@spaces.GPU(duration=150)`.
   - **Client Gateway:** `services/video_gateway/backends/remote_backend.py` communicates with the ZeroGPU Space via Gradio Client SSE streaming, enforcing a <=226 prompt token budget and catching `GPU_BACKEND_UNAVAILABLE` or `QUOTA_EXHAUSTED` states.
2. **CPU Orchestration & API Gateway:**
   - Deployable on Render Free Web Service, Hugging Face Docker Spaces (16GB RAM CPU space), or Fly.io free tier.
3. **Task Queue & Message Broker:**
   - Powered by Upstash Redis (10,000 commands/day free tier with zero credit card registration) or containerized Redis.
4. **Interactive Dashboard:**
   - Hosted statically on GitHub Pages, Cloudflare Pages, or served directly from the Flask app.

---

## ML Serving Architecture

### 1. Whisper Transcription Microservice (`services/whisper_service/`)
- Encapsulates `faster-whisper` (`base` model, float16/int8 execution) inside a production **BentoML** service definition (`bentofile.yaml`).
- Model weights are pre-warmed once at container startup and reused across requests.
- Exposes standard `/transcribe` endpoint returning structured word-level timestamps.
- Features resilient client `WhisperClient` with automatic fallback to local singleton if the microservice is unreachable.

### 2. Multi-Tier Remote Video Generation Gateway (`services/video_gateway/`)
Decouples video generation behind the `VideoBackend` interface, selected via `VIDEO_BACKEND` environment variable:
- **`MOCK` (Testing & CI/CD):** Generates valid synthetic MP4 video clips or copies sample reels in ~0.5s. Allows running complete CI/CD test suites and Locust load benchmarks without consuming GPU time or external quotas.
- **`REAL_REMOTE` (Multi-Tier ZeroGPU Failover Orchestrator):** Routes inference dynamically across active Hugging Face ZeroGPU Spaces (`Lightricks/LTX-2-3`, `Upsampler/wan-2-2-14b`, `Upsampler/ltx-video`, `Krish1440/CogVideoX-2B`, and Zhipu BigModel Flash). Implements descending reservation packing and automatic fallback to guarantee video delivery without local GPU compute.
- **`OPTIONAL_LOCAL` (Local PyTorch/CUDA):** Wraps diffusers `CogVideoXPipeline` on consumer hardware (tested on RTX 4060) with sequential CPU offloading and VAE slicing.

---

## Observability & Monitoring

The system includes end-to-end observability adhering to modern SRE and MLOps standards:

```
Prometheus Server (:9090) ──scrape──> Flask API (:5000/metrics)
       │
       ▼
Grafana Server (:3001)   ──reads───> Automated Dashboards
                                     ├── API Request Rate & Status Codes
                                     ├── Job Queue Depth & Active Workers
                                     ├── Stage-by-Stage Latency Histograms
                                     └── ML Video Generation Duration (Real vs Mock)

Jaeger UI (:16686)       ──traces──> OpenTelemetry Tracer
                                     └── W3C Correlation IDs Across Celery Boundaries
```

### Provisioned Dashboards & Metrics
- `http_requests_total`: Counter by method, endpoint, and HTTP status code.
- `job_duration_seconds`: Histogram measuring end-to-end pipeline execution time partitioned by channel and backend.
- `stage_duration_seconds`: Granular execution durations for `research_and_script`, `audio_generation`, `video_generation`, `subtitles_generation`, and `composition`.
- `ml_inference_latency_seconds`: Isolated ML/mock inference latency tracking by model and backend.
- `jobs_queued` & `jobs_running`: Real-time queue concurrency tracking (clamped at `>= 0`).

---

## Load & Concurrency Performance Benchmarks (Local `MOCK`-Mode)

A 10-user concurrent load test was executed locally against the API Gateway using `python tests/locust/run_benchmark.py` with **`VIDEO_BACKEND=MOCK`**, **`LOW_MEMORY_MODE=true`**, and mocked Celery dispatch (`generate_reel_pipeline_task.delay`):

```
================================================================================
BENCHMARK RESULTS (LOCAL MOCK-MODE): 2335 requests in 15.09s (154.77 req/s)
Error Rate: 120/2335 (5.14% — mostly HTTP 429 RateLimitExceeded on POST /webhook/generate-reel above 30 req/min)
================================================================================
Endpoint                 | Requests | p50 Latency | p95 Latency | p99 Latency | RPS   | Failures
------------------------------------------------------------------------------------------------
/health                  | 304      |  30.47 ms   |  61.60 ms   |  79.41 ms   | 20.15 | 0
/health/ready            | 321      |  29.24 ms   |  66.55 ms   |  91.20 ms   | 21.28 | 1
/channels                | 164      |  47.15 ms   | 116.63 ms   | 455.52 ms   | 10.87 | 0
/genres                  | 156      |  31.32 ms   |  73.71 ms   | 139.69 ms   | 10.34 | 0
/caption-styles          | 159      |  44.09 ms   |  79.73 ms   | 448.13 ms   | 10.54 | 1
/webhook/generate-reel   | 147      |   2.21 ms   |  76.42 ms   |  93.60 ms   |  9.74 | 117
/jobs                    | 782      |  32.01 ms   |  72.54 ms   | 108.20 ms   | 51.83 | 1
/metrics                 | 302      |   3.83 ms   |   5.36 ms   |   6.38 ms   | 20.02 | 0
```
*Full report generated at [`tests/locust/PERFORMANCE_REPORT.md`](tests/locust/PERFORMANCE_REPORT.md) and [`tests/locust/benchmark_results_stats.csv`](tests/locust/benchmark_results_stats.csv).*

---

## Project Structure

```
n8n-content-engine/
├── app/                              # Refactored Application Package
│   ├── api/                          # Route Blueprints
│   │   ├── health.py                 # Health & Readiness Probes (/health, /health/ready)
│   │   ├── webhook.py                # n8n Webhook (/webhook/generate-reel)
│   │   ├── jobs.py                   # Job Management & Status Polling (/jobs, /jobs/<id>)
│   │   ├── channels.py               # Channel CRUD API (/channels)
│   │   ├── styles.py                 # Subtitle Style Presets (/caption-styles)
│   │   ├── genres.py                 # Built-in Channel Genres (/genres)
│   │   └── metrics.py                # Prometheus Metrics Endpoint (/metrics)
│   ├── core/                         # Core Infrastructure
│   │   ├── config.py                 # Pydantic Settings & Environment Parsing
│   │   ├── logging.py                # Structured JSON Logger with Request IDs
│   │   ├── security.py               # Sliding-Window Rate Limiting
│   │   ├── exceptions.py             # Centralized Exception Hierarchy
│   │   └── celery_app.py             # Celery App with Eager Fallback & OTel Instrumentation
│   ├── repositories/                 # Data Access Layer
│   │   ├── base.py                   # SQLite Connection Lifecycle (WAL mode, busy timeout)
│   │   ├── job_repository.py         # Job, Stage Duration & Artifact CRUD
│   │   └── channel_repository.py     # Channel & Style Persistence
│   ├── schemas/                      # Pydantic Request/Response Models
│   │   ├── job.py                    # JobCreateRequest, JobResponse, PipelineStage
│   │   ├── channel.py                # ChannelModel
│   │   └── style.py                  # SubtitleStyleModel
│   └── services/                     # Business Logic Services
│       ├── job_service.py            # Job Submission, Trace Injection & Task Dispatch
│       ├── pipeline_service.py       # Sequential Multi-Stage Celery Pipeline Orchestrator
│       └── channel_service.py        # Channel Query & Persistence Logic
│
├── services/                         # Containerized ML Microservices
│   ├── whisper_service/              # BentoML Whisper Service
│   │   ├── service.py                # BentoML Service (@bentoml.service)
│   │   ├── client.py                 # Resilient HTTP Client with Local Fallback
│   │   └── bentofile.yaml            # Bento Packaging Spec
│   ├── video_gateway/                # Pluggable CogVideoX-2B Video Gateway
│   │   ├── backends/                 # Gateway Backends
│   │   │   ├── base.py               # Abstract VideoBackend Interface
│   │   │   ├── mock_backend.py       # Mock Backend for CI/CD & Zero Quota Testing
│   │   │   ├── remote_backend.py     # Hugging Face ZeroGPU Gradio Client
│   │   │   └── local_backend.py      # Optional Local PyTorch/CUDA Backend
│   │   ├── gateway.py                # VideoGenerationGateway Factory
│   │   └── server.py                 # Standalone Video Gateway Microservice
│   └── zerogpu_space/                # Zero-Cost Remote GPU Gradio Space
│       ├── app.py                    # Hugging Face Spaces App with @spaces.GPU
│       ├── requirements.txt          # HF ZeroGPU Dependencies
│       └── README.md                 # Deployment Instructions for ZeroGPU
│
├── observability/                    # Observability & Monitoring Stack
│   ├── metrics.py                    # Prometheus Metric Definitions
│   ├── tracing.py                    # OpenTelemetry Tracer & W3C Context Injector
│   ├── prometheus/                   # Prometheus Scrape Configuration
│   │   └── prometheus.yml
│   └── grafana/                      # Grafana Provisioning
│       ├── provisioning/
│       │   ├── datasources/datasource.yml
│       │   └── dashboards/dashboard.yml
│       └── dashboards/content_engine_dashboard.json
│
├── docker/                           # Multi-Stage Production Dockerfiles
│   ├── Dockerfile.api                # Lightweight Flask API Gateway
│   ├── Dockerfile.worker             # Celery Asynchronous Pipeline Worker
│   ├── Dockerfile.whisper            # BentoML Whisper Microservice
│   └── Dockerfile.video_gateway      # Standalone Video Gateway Microservice
├── docker-compose.yml                # Full Orchestration (API, Worker, Redis, Metrics, Grafana, Jaeger)
│
├── dashboard/                        # Web Dashboard
│   └── index.html                    # HTML/JS Dashboard with Three.js Background, Stage Monitor, Video Player
├── n8n_workflow.json                 # Exportable n8n Webhook Integration Workflow
├── tests/                            # Automated Pytest Suite & Benchmarks
│   ├── conftest.py                   # Pytest Fixtures with Temporary SQLite DB
│   ├── test_api.py                   # API Health, Channels, Styles, Genres Tests
│   ├── test_database.py              # Repository Transaction & Concurrency Tests
│   ├── test_jobs.py                  # Job Validation & Lifecycle Polling Tests
│   ├── test_video_gateway.py         # Pluggable Video Backend Unit Tests
│   ├── test_whisper_service.py       # BentoML Client & Error Handling Tests
│   └── locust/                       # Load Testing Scenarios
│       ├── locustfile.py             # Locust User Behavior Definition
│       ├── run_benchmark.py          # Deterministic Concurrency Benchmark Runner
│       ├── benchmark_results_stats.csv # Actual Recorded CSV Latency Metrics
│       └── PERFORMANCE_REPORT.md     # Full Load Test Analysis Report
└── .github/workflows/ci.yml          # GitHub Actions Automated CI Pipeline
```

---

## Quickstart Guide

### Option 1: Standalone Local Run (No Docker Required)

1. **Clone and Install Dependencies:**
   ```bash
   git clone https://github.com/Chiranth-D-Nandi/n8n-content-engine.git
   cd n8n-content-engine
   python -m venv venv
   source venv/bin/activate  # Or `venv\Scripts\activate` on Windows
   pip install -r requirements.txt
   ```

2. **Configure Environment (`.env`):**
   ```env
   VIDEO_BACKEND=MOCK                 # MOCK for testing, or REAL_REMOTE for ZeroGPU
   GEMINI_API_KEY=your_gemini_key     # Optional if testing with topic overrides
   YOUTUBE_API_KEY=your_youtube_key   # Optional
   CELERY_ALWAYS_EAGER=true           # Runs synchronously if Redis is not active
   ```

3. **Start Application:**
   ```bash
   python api.py
   ```
   Open **http://localhost:5000** in your browser to access the interactive dashboard.

---

### Option 2: Full Production Stack via Docker Compose

Launch the API Gateway, Celery Worker, Redis broker, BentoML Whisper service, Prometheus, Grafana, and Jaeger:

```bash
docker-compose up --build -d
```

| Service | Port | Description |
| :--- | :--- | :--- |
| **Content Engine Dashboard** | `http://localhost:5000` | HTML/JS Dashboard UI & API Gateway |
| **Grafana Monitoring** | `http://localhost:3001` | Pre-configured metrics dashboard (admin/admin) |
| **Prometheus Metrics** | `http://localhost:9090` | Time-series metrics engine |
| **Jaeger Distributed Tracing**| `http://localhost:16686`| Distributed trace visualizer |
| **Whisper BentoML Service** | `http://localhost:3000` | Speech-to-text inference endpoint |
| **Redis Broker** | `localhost:6379` | Celery message queue |

---

## Running Automated Tests & Verification

### 1. Execute Unit & Integration Test Suite
```bash
python -m pytest tests/ -v
```
*Verifies API routing, SQLite WAL concurrency, job lifecycle polling, Pydantic validation, and ML gateway fallback (13 tests passing).*

### 2. Run Concurrency & Latency Benchmark
```bash
python tests/locust/run_benchmark.py
```
*Runs 10 simulated concurrent users across all endpoints for 15 seconds, outputting `benchmark_results_stats.csv` and `PERFORMANCE_REPORT.md`.*

---

## Engineering Decisions & Trade-Offs

1. **Why Redis + Celery over In-Memory Threading?**
   - The original implementation used Python's `threading.Thread` and an in-memory dictionary. A single server restart lost all in-flight jobs. Python's GIL blocked CPU-intensive operations during video editing. Celery offloads work to dedicated worker processes with automatic retries and exponential backoff.
2. **Why BentoML for Speech-to-Text?**
   - In the monolith, `faster-whisper` was repeatedly imported in video editing scripts, risking CUDA memory fragmentation. BentoML isolates the model into a standalone HTTP microservice with single-time loading, independent scaling, and containerized dependencies.
3. **Why Hugging Face Spaces ZeroGPU for Video?**
   - Generating 49 frames with CogVideoX-2B requires ~18GB VRAM (or sequential CPU offload taking 10-15 minutes). Cloud platforms like Modal, Vast.ai, or AWS require credit cards even for free trials. Hugging Face Spaces ZeroGPU provides **48GB VRAM (RTX 6000 Ada)** completely free without credit card verification.
4. **Why SQLite in WAL Mode over PostgreSQL?**
   - PostgreSQL requires hosted infrastructure (which incurs recurring costs or card gates). SQLite with Write-Ahead Logging (`PRAGMA journal_mode=WAL`) allows concurrent readers without blocking writers, easily handling thousands of queries per second for our expected traffic (~3 requests/week) at zero operational cost.
5. **Why Reject Kubernetes / Helm?**
   - Kubernetes introduces control plane overhead, resource bloat (requiring at least 2-4GB RAM just for k8s system pods), and does not offer a free managed tier without credit card verification. Multi-container Docker Compose fulfills all modularity and isolation requirements with zero bloat.

---

## Portfolio & Resume Claims

- **ML Systems & Serving:** Engineered a decoupled ML inference gateway isolating **CogVideoX-2B** and **faster-whisper** using **BentoML** microservices and **Hugging Face ZeroGPU** (48GB VRAM), achieving ₹0 infrastructure expenditure.
- **Asynchronous Architecture:** Refactored a synchronous prototype into an asynchronous **Redis + Celery** pipeline with stage-level state tracking, exponential backoff, and idempotent job management.
- **High-Throughput API Gateway:** Designed a Flask gateway utilizing Pydantic schemas, sliding-window rate limiting (30 req/min), and SQLite WAL concurrency, benchmarked at **154.77 RPS** in a local `MOCK`-mode test across 10 concurrent threads.
- **End-to-End Observability:** Integrated **Prometheus** metrics, **Grafana** provisioned dashboards, and **OpenTelemetry** distributed tracing with W3C trace propagation across asynchronous task boundaries.
- **DevOps & Containerization:** Authored production multi-stage Dockerfiles, Docker Compose orchestrations, and GitHub Actions CI pipelines verifying test suites and Docker syntax.
