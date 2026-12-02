# Performance & Load Benchmark Report (Local `MOCK`-Mode)

## 1. Executive Summary
- **Benchmark Mode:** **Local `MOCK`-Mode** (`VIDEO_BACKEND=MOCK`, `LOW_MEMORY_MODE=true`, Celery `.delay()` mocked)
- **Simulated Concurrent Users:** 10
- **Test Duration:** 15.09 seconds
- **Total Requests Handled:** 2335
- **Throughput:** **154.77 Requests/sec (RPS)**
- **Total Errors / Failures:** 120 / 2335 (5.14%; rate-limit 429s on POST /webhook/generate-reel when exceeding 30 req/min)
- **Active Video Backend during Benchmark:** `MOCK` (zero GPU quota used)

> [!NOTE]
> **Local `MOCK`-Mode Scope:** This benchmark runs locally against Flask `app.test_client()` with `VIDEO_BACKEND=MOCK`, `LOW_MEMORY_MODE=true`, and mocked Celery dispatch (`generate_reel_pipeline_task.delay`). It measures API gateway routing, Pydantic validation, SQLite WAL concurrency, rate limiting, and health probe latency — **not** remote GPU video generation or live Whisper inference.

---

## 2. Detailed Endpoint Metrics

| Endpoint | Method | Requests | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Avg (ms) | Failures |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `/health` | GET | 304 | 20.15 | 30.47 | 61.60 | 79.41 | 34.04 | 0 |
| `/health/ready` | GET | 321 | 21.28 | 29.24 | 66.55 | 91.20 | 34.48 | 1 |
| `/channels` | GET | 164 | 10.87 | 47.15 | 116.63 | 455.52 | 60.51 | 0 |
| `/genres` | GET | 156 | 10.34 | 31.32 | 73.71 | 139.69 | 38.38 | 0 |
| `/caption-styles` | GET | 159 | 10.54 | 44.09 | 79.73 | 448.13 | 51.01 | 1 |
| `/webhook/generate-reel` | POST | 147 | 9.74 | 2.21 | 76.42 | 93.60 | 14.04 | 117 |
| `/jobs` | GET | 782 | 51.83 | 32.01 | 72.54 | 108.20 | 37.45 | 1 |
| `/metrics` | GET | 302 | 20.02 | 3.83 | 5.36 | 6.38 | 3.95 | 0 |

---

## 3. Analysis & Key Findings (Derived Directly from Above Table)

1. **API Gateway & Readiness Probes:**
   - `/health` responded with **30.47 ms** p50 latency, `/genres` with **31.32 ms** p50, and `/health/ready` (skipping optional Whisper HTTP probing in `LOW_MEMORY_MODE=true` / `MOCK` mode) responded with **29.24 ms** p50.
2. **Database Concurrency & Rate Limiting Under Load:**
   - SQLite configured with `PRAGMA journal_mode=WAL` and `busy_timeout=5000` sustained concurrent writes (`POST /webhook/generate-reel`: 147 requests, 117 rate-limited/failed) and reads (`/jobs`) across 10 parallel threads.
3. **Asynchronous Request Acceptance:**
   - Job submission via `POST /webhook/generate-reel` measured **2.21 ms** p50 latency returning HTTP 202 (or HTTP 429 once the 30 req/min sliding-window rate limit is reached).
4. **Prometheus Scrape Latency:**
   - `GET /metrics` responded with **3.83 ms** p50 latency under concurrent load.

---

## 4. Hardware & Environment Specifications
- **Operating System:** Windows 11 (AMD64)
- **Python Runtime:** Python 3.13.5
- **Local Database:** SQLite 3 (WAL mode)
- **Concurrency Mode:** Multi-threaded worker pool (10 users, local `MOCK`-mode)
- **Report Generated At:** 2026-12-02 10:46:51 UTC
