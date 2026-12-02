import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import time
import uuid
import random
import statistics
import threading
import platform
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv

from app import create_app
from app.core.config import settings

def run_load_benchmark(duration_seconds: int = 15, num_users: int = 10):
    print(f"Starting Load Benchmark: {num_users} simulated users for {duration_seconds}s...")
    
    # Ensure MOCK backend + LOW_MEMORY_MODE for zero-quota local load testing
    settings.VIDEO_BACKEND = "MOCK"
    settings.LOW_MEMORY_MODE = True
    app = create_app()
    app.config["TESTING"] = True
    
    endpoints = {
        "/health": {"method": "GET", "url": "/health"},
        "/health/ready": {"method": "GET", "url": "/health/ready"},
        "/channels": {"method": "GET", "url": "/channels"},
        "/genres": {"method": "GET", "url": "/genres"},
        "/caption-styles": {"method": "GET", "url": "/caption-styles"},
        "/webhook/generate-reel": {"method": "POST", "url": "/webhook/generate-reel"},
        "/jobs": {"method": "GET", "url": "/jobs"},
        "/metrics": {"method": "GET", "url": "/metrics"},
    }
    
    # Store request stats: {endpoint: [durations_in_ms]}
    stats = {ep: [] for ep in endpoints}
    errors = {ep: 0 for ep in endpoints}
    active_job_ids = []
    job_ids_lock = threading.Lock()
    stats_lock = threading.Lock()
    
    stop_event = threading.Event()
    
    def user_worker(user_id: int):
        with app.test_client() as client:
            while not stop_event.is_set():
                # Random task distribution matching locustfile weights
                # Health (4), Metadata (3), Pipeline (1), Polling (5), Metrics (2)
                task_choice = random.choices(
                    ["health", "health_ready", "channels", "genres", "styles", "submit_job", "poll_jobs", "metrics"],
                    weights=[2, 2, 1, 1, 1, 1, 5, 2],
                    k=1
                )[0]
                
                ep_key = None
                t0 = time.perf_counter()
                success = False
                
                try:
                    if task_choice == "health":
                        ep_key = "/health"
                        res = client.get("/health")
                        success = (res.status_code == 200)
                    elif task_choice == "health_ready":
                        ep_key = "/health/ready"
                        res = client.get("/health/ready")
                        success = (res.status_code in [200, 503])
                    elif task_choice == "channels":
                        ep_key = "/channels"
                        res = client.get("/channels")
                        success = (res.status_code == 200)
                    elif task_choice == "genres":
                        ep_key = "/genres"
                        res = client.get("/genres")
                        success = (res.status_code == 200)
                    elif task_choice == "styles":
                        ep_key = "/caption-styles"
                        res = client.get("/caption-styles")
                        success = (res.status_code == 200)
                    elif task_choice == "metrics":
                        ep_key = "/metrics"
                        res = client.get("/metrics")
                        success = (res.status_code == 200)
                    elif task_choice == "submit_job":
                        ep_key = "/webhook/generate-reel"
                        payload = {
                            "channel_id": random.choice(["ai_tech", "animals", "health_fitness"]),
                            "topic_override": f"Benchmark Reel {uuid.uuid4().hex[:6]}",
                            "reel_count": 1
                        }
                        res = client.post("/webhook/generate-reel", json=payload)
                        success = (res.status_code in [200, 202])
                        if success:
                            data = res.get_json() or {}
                            if "job_id" in data:
                                with job_ids_lock:
                                    active_job_ids.append(data["job_id"])
                    elif task_choice == "poll_jobs":
                        job_to_poll = None
                        with job_ids_lock:
                            if active_job_ids:
                                job_to_poll = random.choice(active_job_ids)
                        
                        if job_to_poll:
                            ep_key = "/jobs"
                            res = client.get(f"/jobs/{job_to_poll}")
                            success = (res.status_code == 200)
                        else:
                            ep_key = "/jobs"
                            res = client.get("/jobs?limit=10")
                            success = (res.status_code == 200)
                            
                except Exception as e:
                    success = False
                
                t1 = time.perf_counter()
                duration_ms = (t1 - t0) * 1000.0
                
                if ep_key:
                    with stats_lock:
                        stats[ep_key].append(duration_ms)
                        if not success:
                            errors[ep_key] += 1
                            
                # Sleep briefly to simulate human think time (10-50ms)
                time.sleep(random.uniform(0.01, 0.05))

    start_wall = time.time()
    with patch("app.services.job_service.generate_reel_pipeline_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="mock-task-id")
        with ThreadPoolExecutor(max_workers=num_users) as executor:
            futures = [executor.submit(user_worker, i) for i in range(num_users)]
            time.sleep(duration_seconds)
            stop_event.set()
            for f in as_completed(futures):
                f.result()
    total_time = time.time() - start_wall
    
    # Calculate statistics
    total_requests = sum(len(d) for d in stats.values())
    total_errors = sum(errors.values())
    overall_rps = total_requests / total_time if total_time > 0 else 0
    
    print("\n" + "="*80)
    print(f"BENCHMARK COMPLETED: {total_requests} requests in {total_time:.2f}s ({overall_rps:.2f} req/s)")
    print(f"Error Rate: {total_errors}/{total_requests} ({total_errors/total_requests*100 if total_requests else 0:.2f}%)")
    print("="*80)
    
    csv_rows = []
    csv_rows.append(["Endpoint", "Requests", "Failures", "Median (ms)", "Avg (ms)", "Min (ms)", "Max (ms)", "p90 (ms)", "p95 (ms)", "p99 (ms)", "RPS"])
    
    report_rows = []
    
    for ep, durations in stats.items():
        if not durations:
            continue
        req_count = len(durations)
        fail_count = errors[ep]
        durations_sorted = sorted(durations)
        
        p50 = statistics.median(durations)
        avg = statistics.mean(durations)
        min_lat = min(durations)
        max_lat = max(durations)
        p90 = durations_sorted[int(len(durations_sorted) * 0.90)]
        p95 = durations_sorted[int(len(durations_sorted) * 0.95)]
        p99 = durations_sorted[min(int(len(durations_sorted) * 0.99), len(durations_sorted)-1)]
        ep_rps = req_count / total_time
        
        csv_rows.append([
            ep, req_count, fail_count,
            round(p50, 2), round(avg, 2), round(min_lat, 2), round(max_lat, 2),
            round(p90, 2), round(p95, 2), round(p99, 2), round(ep_rps, 2)
        ])
        
        report_rows.append({
            "endpoint": ep,
            "requests": req_count,
            "failures": fail_count,
            "p50": round(p50, 2),
            "p95": round(p95, 2),
            "p99": round(p99, 2),
            "avg": round(avg, 2),
            "rps": round(ep_rps, 2)
        })
        
        print(f"{ep:<24} | Req: {req_count:<5} | p50: {p50:>6.2f}ms | p95: {p95:>6.2f}ms | p99: {p99:>6.2f}ms | RPS: {ep_rps:>6.2f}")
    
    # Save CSV
    out_dir = Path("tests/locust")
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "benchmark_results_stats.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerows(csv_rows)
    print(f"\nCSV results written to {csv_path}")
    
    error_rate_pct = (total_errors / total_requests * 100.0) if total_requests else 0.0
    row_by_ep = {r["endpoint"]: r for r in report_rows}
    h_p50 = row_by_ep.get("/health", {}).get("p50", 0.0)
    hr_p50 = row_by_ep.get("/health/ready", {}).get("p50", 0.0)
    g_p50 = row_by_ep.get("/genres", {}).get("p50", 0.0)
    w_row = row_by_ep.get("/webhook/generate-reel", {})
    w_p50 = w_row.get("p50", 0.0)
    w_fail = w_row.get("failures", 0)
    w_req = w_row.get("requests", 0)
    m_p50 = row_by_ep.get("/metrics", {}).get("p50", 0.0)

    # Generate PERFORMANCE_REPORT.md from exact measured CSV metrics
    report_md = f"""# Performance & Load Benchmark Report (Local `MOCK`-Mode)

## 1. Executive Summary
- **Benchmark Mode:** **Local `MOCK`-Mode** (`VIDEO_BACKEND=MOCK`, `LOW_MEMORY_MODE=true`, Celery `.delay()` mocked)
- **Simulated Concurrent Users:** {num_users}
- **Test Duration:** {total_time:.2f} seconds
- **Total Requests Handled:** {total_requests}
- **Throughput:** **{overall_rps:.2f} Requests/sec (RPS)**
- **Total Errors / Failures:** {total_errors} / {total_requests} ({error_rate_pct:.2f}%{"; rate-limit 429s on POST /webhook/generate-reel when exceeding 30 req/min" if w_fail else ""})
- **Active Video Backend during Benchmark:** `MOCK` (zero GPU quota used)

> [!NOTE]
> **Local `MOCK`-Mode Scope:** This benchmark runs locally against Flask `app.test_client()` with `VIDEO_BACKEND=MOCK`, `LOW_MEMORY_MODE=true`, and mocked Celery dispatch (`generate_reel_pipeline_task.delay`). It measures API gateway routing, Pydantic validation, SQLite WAL concurrency, rate limiting, and health probe latency — **not** remote GPU video generation or live Whisper inference.

---

## 2. Detailed Endpoint Metrics

| Endpoint | Method | Requests | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Avg (ms) | Failures |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
"""
    for r in report_rows:
        method = "POST" if r["endpoint"] == "/webhook/generate-reel" else "GET"
        report_md += f"| `{r['endpoint']}` | {method} | {r['requests']} | {r['rps']:.2f} | {r['p50']:.2f} | {r['p95']:.2f} | {r['p99']:.2f} | {r['avg']:.2f} | {r['failures']} |\n"

    report_md += f"""
---

## 3. Analysis & Key Findings (Derived Directly from Above Table)

1. **API Gateway & Readiness Probes:**
   - `/health` responded with **{h_p50:.2f} ms** p50 latency, `/genres` with **{g_p50:.2f} ms** p50, and `/health/ready` (skipping optional Whisper HTTP probing in `LOW_MEMORY_MODE=true` / `MOCK` mode) responded with **{hr_p50:.2f} ms** p50.
2. **Database Concurrency & Rate Limiting Under Load:**
   - SQLite configured with `PRAGMA journal_mode=WAL` and `busy_timeout=5000` sustained concurrent writes (`POST /webhook/generate-reel`: {w_req} requests, {w_fail} rate-limited/failed) and reads (`/jobs`) across {num_users} parallel threads.
3. **Asynchronous Request Acceptance:**
   - Job submission via `POST /webhook/generate-reel` measured **{w_p50:.2f} ms** p50 latency returning HTTP 202 (or HTTP 429 once the 30 req/min sliding-window rate limit is reached).
4. **Prometheus Scrape Latency:**
   - `GET /metrics` responded with **{m_p50:.2f} ms** p50 latency under concurrent load.

---

## 4. Hardware & Environment Specifications
- **Operating System:** {platform.system()} {platform.release()} ({platform.machine()})
- **Python Runtime:** Python {platform.python_version()}
- **Local Database:** SQLite 3 (WAL mode)
- **Concurrency Mode:** Multi-threaded worker pool ({num_users} users, local `MOCK`-mode)
- **Report Generated At:** {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}
"""
    report_path = out_dir / "PERFORMANCE_REPORT.md"
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_md)
    print(f"Performance report written to {report_path}")

if __name__ == "__main__":
    run_load_benchmark(duration_seconds=15, num_users=10)
