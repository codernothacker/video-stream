"""Supervisor: keep K batched workers alive for as long as the site runs.

Why it exists: on the L4, two TensorRT workers died of CUDA out-of-memory and their cameras were never
analysed. The plain launcher didn't notice (WHAT_BROKE #23). A building can't call anyone at 3 a.m., so
the pipeline has to notice and fix itself.

Every 2 s, for each worker:
  exited          -> restart after a backoff (2 s, doubling to 60 s; reset after 5 healthy minutes)
  loop stalled    -> heartbeat file older than --hang-timeout (after --startup-grace) -> SIGKILL + restart
  memory too high -> RSS above --mem-limit-mb, or grown more than --mem-growth-limit-mb since the worker
                     warmed up (end of --startup-grace) -> graceful restart (leak protection). The growth
                     form needs no per-box number: it works the same for a 0.5 GB Mac worker and a 6 GB L4 one.
A worker restarted more than 5 times in 10 minutes is marked "degraded" (still retried, slower) so a
dashboard can alert on it. The supervisor itself is the one process that must never restart.

Exports on :--supervisor-port: vs_worker_up, vs_worker_restarts_total{reason}, vs_worker_rss_mb,
vs_worker_degraded, vs_gpu_busy_pct, vs_gpu_mem_used_mb, vs_supervisor_start_timestamp.
Writes events to <run-dir>/events.jsonl and PIDs to <run-dir>/pids/ (chaos uses them to kill workers).

With --floor-calib it also runs the cross-camera matcher (pipeline/matcher.py) as one more "worker", with the
same restart, hang and memory rules; its heartbeat comes from its receive loop.

--worker-env 1,3,5:MALLOC_ARENA_MAX=2 runs some workers with extra environment variables, so two settings
can be compared side by side under the exact same load and faults (the L4 memory A/B test).
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections import Counter, deque
from pathlib import Path

import psutil
from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

from . import store
from .events import log_event
from .common import install_stop, matcher_cmd, parse_cams, split_groups, worker_cmd
from .sysmon import gpu_mem_used_mb, gpu_util_pct

BACKOFF_MIN, BACKOFF_MAX, HEALTHY_RESET_S = 2.0, 60.0, 300.0
DEGRADED_RESTARTS, DEGRADED_WINDOW_S = 5, 600.0


class Worker:
    def __init__(self, wid: int, cams: list[int], cmd: list[str], run_dir: Path, env: dict | None = None):
        self.wid, self.cams, self.cmd, self.run_dir = wid, cams, cmd, run_dir
        self.env = env or {}
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.next_start = 0.0
        self.backoff = BACKOFF_MIN
        self.restarts: Counter = Counter()
        self.recent: deque = deque()
        self.degraded = False
        self.rss_mb = 0.0
        self.base_rss_mb: float | None = None      # RSS once warmed up, for --mem-growth-limit-mb

    @property
    def heartbeat_file(self) -> Path:
        return self.run_dir / f"heartbeat_w{self.wid}"

    @property
    def pid_file(self) -> Path:
        return self.run_dir / "pids" / f"worker{self.wid}.pid"


class SupervisorCollector:
    def __init__(self, workers: list[Worker], started: float):
        self.workers, self.started = workers, started
        self.gpu_pct = self.gpu_mem = None

    def collect(self):
        lab = ["worker"]
        up = GaugeMetricFamily("vs_worker_up", "1 if the worker process is running", labels=lab)
        deg = GaugeMetricFamily("vs_worker_degraded", "1 if the worker keeps dying", labels=lab)
        rss = GaugeMetricFamily("vs_worker_rss_mb", "Worker resident memory (MB)", labels=lab)
        rst = CounterMetricFamily("vs_worker_restarts", "Worker restarts by reason", labels=["worker", "reason"])
        for w in self.workers:
            name = f"w{w.wid}"
            up.add_metric([name], 1.0 if w.proc and w.proc.poll() is None else 0.0)
            deg.add_metric([name], 1.0 if w.degraded else 0.0)
            rss.add_metric([name], w.rss_mb)
            for reason in ("exited", "hung", "memory"):
                rst.add_metric([name, reason], w.restarts[reason])
        yield from (up, deg, rss, rst)
        for name, help_, v in [("vs_gpu_busy_pct", "GPU busy %", self.gpu_pct),
                               ("vs_gpu_mem_used_mb", "GPU memory in use (MB)", self.gpu_mem),
                               ("vs_supervisor_start_timestamp", "When the supervisor started", self.started)]:
            g = GaugeMetricFamily(name, help_)
            if v is not None:
                g.add_metric([], v)
            yield g


def _start(w: Worker, a):
    log = open(w.run_dir / f"worker{w.wid}.log", "a")
    log.write(f"\n=== {time.strftime('%F %T')} start\n")
    log.flush()
    w.proc = subprocess.Popen(w.cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                              env={**os.environ, **w.env})
    w.started = time.time()
    w.base_rss_mb = None
    w.heartbeat_file.unlink(missing_ok=True)
    w.pid_file.write_text(str(w.proc.pid))
    log_event(w.run_dir, "worker_started", worker=w.wid, pid=w.proc.pid, cams=w.cams, env=w.env)


def parse_worker_env(specs: list[str]) -> dict[int, dict[str, str]]:
    """['1,3,5:MALLOC_ARENA_MAX=2', ...] -> {1: {'MALLOC_ARENA_MAX': '2'}, 3: {...}, 5: {...}}"""
    out: dict[int, dict[str, str]] = {}
    for spec in specs or []:
        wids, _, assign = spec.partition(":")
        var, eq, val = assign.partition("=")
        if not (wids and var and eq):
            raise SystemExit(f"--worker-env {spec!r}: expected WORKERS:VAR=VALUE, e.g. 1,3,5:MALLOC_ARENA_MAX=2")
        for wid in parse_cams(wids):
            out.setdefault(wid, {})[var] = val
    return out


def _on_death(w: Worker, reason: str, detail: str = ""):
    now = time.time()
    w.restarts[reason] += 1
    w.recent.append(now)
    while w.recent and now - w.recent[0] > DEGRADED_WINDOW_S:
        w.recent.popleft()
    if now - w.started > HEALTHY_RESET_S:
        w.backoff = BACKOFF_MIN               # it had been healthy for a while: try again quickly
    was = w.degraded
    w.degraded = len(w.recent) > DEGRADED_RESTARTS
    if w.degraded and not was:
        log_event(w.run_dir, "worker_degraded", worker=w.wid, restarts_10min=len(w.recent))
    log_event(w.run_dir, "worker_died", worker=w.wid, reason=reason, detail=detail,
              uptime_s=round(now - w.started, 1), restart_in_s=round(w.backoff, 1))
    w.proc = None
    w.next_start = now + w.backoff
    w.backoff = min(BACKOFF_MAX, w.backoff * 2)


def _kill(w: Worker, sig=signal.SIGKILL):
    try:
        os.killpg(w.proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        w.proc.wait(10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(w.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        w.proc.wait(5)


def run_supervised(a):
    run_dir = Path(a.run_dir)
    (run_dir / "pids").mkdir(parents=True, exist_ok=True)
    store.connect(run_dir / "counts.db").close()
    if not a.metrics_port:
        a.metrics_port = 9100
    groups = split_groups(parse_cams(a.cams), a.workers)
    envs = parse_worker_env(getattr(a, "worker_env", []))
    workers = [Worker(wid, g, worker_cmd(a, wid, g), run_dir, envs.get(wid)) for wid, g in enumerate(groups)]
    if getattr(a, "floor_calib", None):          # M7: one cross-camera matcher, supervised like a worker
        workers.append(Worker(len(groups), [], matcher_cmd(a, len(groups)), run_dir))
    started = time.time()
    collector = SupervisorCollector(workers, started)
    REGISTRY.register(collector)
    start_http_server(a.supervisor_port, addr="127.0.0.1")
    (run_dir / "pids" / "supervisor.pid").write_text(str(os.getpid()))
    log_event(run_dir, "supervisor_started", pid=os.getpid(), workers=len(workers),
              cams=sum(len(g) for g in groups), metrics_ports=[a.metrics_port + w.wid for w in workers])

    stop = threading.Event()
    install_stop(stop)

    def gpu_poll():                           # nvidia-smi / ioreg can take a moment: keep it off the main loop
        while not stop.wait(5):
            collector.gpu_pct, collector.gpu_mem = gpu_util_pct(), gpu_mem_used_mb()
    threading.Thread(target=gpu_poll, daemon=True).start()

    deadline = time.time() + a.duration if a.duration > 0 else float("inf")
    while not stop.is_set() and time.time() < deadline:
        now = time.time()
        for w in workers:
            if w.proc is None:
                if now >= w.next_start:
                    _start(w, a)
                continue
            code = w.proc.poll()
            if code is not None:
                _on_death(w, "exited", f"exit code {code}")
                continue
            try:
                w.rss_mb = psutil.Process(w.proc.pid).memory_info().rss / 1e6
            except psutil.Error:
                pass
            if now - w.started > a.startup_grace:
                if w.base_rss_mb is None and w.rss_mb:
                    w.base_rss_mb = w.rss_mb
                    log_event(run_dir, "worker_warm", worker=w.wid, pid=w.proc.pid, rss_mb=round(w.rss_mb, 1))
                hb = w.heartbeat_file.stat().st_mtime if w.heartbeat_file.exists() else w.started
                if now - hb > a.hang_timeout:
                    _kill(w)
                    _on_death(w, "hung", f"no heartbeat for {now - hb:.0f}s")
                    continue
            if a.mem_limit_mb and w.rss_mb > a.mem_limit_mb:
                _kill(w, signal.SIGTERM)       # graceful: lets the worker flush its unfinished minute
                _on_death(w, "memory", f"rss {w.rss_mb:.0f} MB > {a.mem_limit_mb:.0f} MB")
                continue
            growth_limit = getattr(a, "mem_growth_limit_mb", 0)
            if growth_limit and w.base_rss_mb and w.rss_mb > w.base_rss_mb + growth_limit:
                _kill(w, signal.SIGTERM)
                _on_death(w, "memory", f"rss {w.rss_mb:.0f} MB grew > {growth_limit:.0f} MB "
                                       f"past its warmed-up {w.base_rss_mb:.0f} MB")
        stop.wait(2)

    log_event(run_dir, "supervisor_stopping", uptime_s=round(time.time() - started, 1),
              restarts={f"w{w.wid}": dict(w.restarts) for w in workers})
    for w in workers:
        if w.proc and w.proc.poll() is None:
            _kill(w, signal.SIGTERM)
    log_event(run_dir, "supervisor_stopped")
