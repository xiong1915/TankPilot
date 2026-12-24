<#
.SYNOPSIS
    TankPilot 60-120s short stress test (default 75s) driving MockGameWindow + TaskRunner +
    SceneRecognizer + real SQLite. Samples CPU%, RSS MB, handles, FPS, OCR latency, and
    diagnostic disk usage every 5s and asserts no unbounded resource leaks.
#>
[CmdletBinding()]
param(
    [ValidateRange(10, 600)]
    [int]$DurationSeconds = 75,
    [ValidateRange(1, 30)]
    [int]$SampleIntervalSeconds = 5
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "tankpilot")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\tankpilot") { "D:\TankPilot" } else { throw "Cannot locate TankPilot root." }
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

$StressPy = @'
from __future__ import annotations

import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

duration_s = float(sys.argv[1])
sample_interval_s = float(sys.argv[2])

temp_root = Path(tempfile.mkdtemp(prefix="tankpilot-short-stress-"))
try:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["TANKPILOT_ENV"] = "dev"
    os.environ["TANKPILOT_ALLOW_TEST_BYPASS"] = "1"
    os.environ["TANKPILOT_CONFIG_DIR"] = str(temp_root / "config")
    os.environ["TANKPILOT_DATA_DIR"] = str(temp_root / "data")
    os.environ["TANKPILOT_IDENTITY_DIR"] = str(temp_root / "identity")

    from PySide6.QtWidgets import QApplication

    from tankpilot.core.config import AppConfig, StopCondition, StopConditionsConfig, TaskConfig
    from tankpilot.core.db import TankPilotDB
    from tankpilot.core.license_gate import TestBypassGate, reset_license_gate, set_license_gate
    from tankpilot.core.paths import get_paths
    from tankpilot.engine import InputController, MockWindowInputAdapter, TaskRunner
    from tankpilot.engine.metrics import ResourceMetricsCollector
    from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine
    from tankpilot.mock_game.window import MockGameWindow, ensure_fonts_loaded
    from tankpilot.vision.recognizer import SceneRecognizer

    set_license_gate(TestBypassGate("short-stress"))
    app = QApplication.instance() or QApplication([])
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)

    ensure_fonts_loaded()
    sm = MockGameStateMachine(
        MockGameConfig(fast_mode=True, fast_matchmaking_duration_s=0.10, fast_battle_duration_s=0.22)
    )
    win = MockGameWindow(state_machine=sm, resolution=(1920, 1080), borderless=True, tick_interval_ms=20)
    win.show()

    recognizer = SceneRecognizer(source_mode="mock")
    metrics = ResourceMetricsCollector(enable_gpu_probe=False)
    input_ctrl = InputController(
        hwnd=1,
        safety_guard=recognizer.safety_guard,
        scaler=recognizer.scaler,
        adapter=MockWindowInputAdapter(win),
        click_hold_seconds=0.004,
        key_hold_seconds=0.004,
    )

    frame_lock = threading.Lock()
    shared = {"frame": win.grab_bgr(), "frame_seq": 0}
    ocr_latencies_ms: list[float] = []
    frame_times: list[float] = []

    def refresh_frame() -> None:
        img = win.grab_bgr()
        now = time.perf_counter()
        with frame_lock:
            shared["frame"] = img
            shared["frame_seq"] += 1
            frame_times.append(now)
            if len(frame_times) > 120:
                del frame_times[:60]

    def frame_provider():
        with frame_lock:
            return shared["frame"].copy()

    app_cfg = AppConfig(
        fps_idle=15.0,
        fps_active=25.0,
        fps_low_resource=8.0,
        diagnostic_screenshot_enabled=True,
        diagnostic_quota_mb=10,
    )
    task_cfg = TaskConfig(
        mode="comprehensive",
        source_mode="mock",
        stop_conditions=StopConditionsConfig(
            operator="ANY",
            conditions=[StopCondition(type="duration_seconds", value=int(duration_s) + 5)],
        ),
        action_delay_ms=35,
    )

    runner = TaskRunner(
        db=db,
        app_config=app_cfg,
        task_config=task_cfg,
        preset_name="short-stress",
        recognizer=recognizer,
        input_ctrl=input_ctrl,
        metrics_collector=metrics,
        frame_provider=frame_provider,
    )

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(interval=None)
    samples: list[dict[str, float]] = []
    errors = 0

    sid = runner.start()
    t0 = time.monotonic()
    next_sample = t0
    last_ocr_probe = t0

    print("elapsed_s,cpu_pct,rss_mb,handles,fps,ocr_ms,battles,errors,diag_mb", flush=True)
    while (time.monotonic() - t0) < duration_s:
        app.processEvents()
        refresh_frame()

        now = time.monotonic()
        if now - last_ocr_probe >= 1.0:
            last_ocr_probe = now
            img_copy = frame_provider()
            o_t0 = time.perf_counter()
            rec = recognizer.recognize_scene(img_copy, read_hud=True)
            ocr_ms = (time.perf_counter() - o_t0) * 1000.0
            ocr_latencies_ms.append(ocr_ms)
            if rec.scene == "UNKNOWN":
                pass

        if now >= next_sample:
            next_sample += sample_interval_s
            mem_mb = proc.memory_info().rss / (1024.0 * 1024.0)
            cpu_pct = proc.cpu_percent(interval=None)
            handles = float(proc.num_handles()) if hasattr(proc, "num_handles") else 0.0
            snap = runner.get_status_snapshot()
            if snap.state in ("FAULTED", "EMERGENCY_STOPPED"):
                errors += 1
            diag_bytes = sum(p.stat().st_size for p in paths.diagnostics_dir.rglob("*") if p.is_file())
            diag_mb = diag_bytes / (1024.0 * 1024.0)
            fps = 0.0
            if len(frame_times) >= 2:
                dt = frame_times[-1] - frame_times[0]
                if dt > 0:
                    fps = (len(frame_times) - 1) / dt
            avg_ocr = statistics.mean(ocr_latencies_ms[-5:]) if ocr_latencies_ms else 0.0
            row = {
                "elapsed_s": now - t0,
                "cpu_pct": cpu_pct,
                "rss_mb": mem_mb,
                "handles": handles,
                "fps": fps,
                "ocr_ms": avg_ocr,
                "battles": float(snap.battles_total),
                "errors": float(errors),
                "diag_mb": diag_mb,
            }
            samples.append(row)
            print(
                f"{row['elapsed_s']:.1f},{row['cpu_pct']:.1f},{row['rss_mb']:.2f},"
                f"{int(row['handles'])},{row['fps']:.1f},{row['ocr_ms']:.2f},"
                f"{int(row['battles'])},{int(row['errors'])},{row['diag_mb']:.3f}",
                flush=True,
            )

        time.sleep(0.02)

    runner.stop("short_stress_complete")
    runner.wait(timeout=3.0)
    app.processEvents()

    final_snap = runner.get_status_snapshot()
    sess = db.get_run_session(sid)
    battles_total = sess.battles_total if sess else final_snap.battles_total
    rss_vals = [s["rss_mb"] for s in samples]
    handle_vals = [s["handles"] for s in samples]
    rss_start = rss_vals[0]
    rss_end = rss_vals[-1]
    rss_peak = max(rss_vals)
    rss_growth = rss_end - rss_start
    handles_start = handle_vals[0]
    handles_end = handle_vals[-1]
    handles_delta = handles_end - handles_start
    diag_end_mb = samples[-1]["diag_mb"]

    print("\n=== Short Stress Summary ===")
    print(f"Duration        : {time.monotonic() - t0:.1f}s")
    print(f"Battles         : {battles_total}")
    print(f"Errors          : {errors}")
    print(f"RSS Start/Peak/End : {rss_start:.2f} / {rss_peak:.2f} / {rss_end:.2f} MB (delta={rss_growth:+.2f} MB)")
    print(f"Handles Start/End  : {int(handles_start)} / {int(handles_end)} (delta={int(handles_delta):+d})")
    print(f"Avg OCR Latency : {statistics.mean(ocr_latencies_ms):.2f} ms")
    print(f"Diagnostics Dir : {diag_end_mb:.3f} MB (limit={app_cfg.diagnostic_quota_mb} MB)")

    win.close()
    db.close()
    reset_license_gate()

    assert battles_total >= 5, f"Expected >= 5 battles during stress run, got {battles_total}"
    assert errors == 0, f"Unexpected runner fault errors: {errors}"
    assert rss_growth < 150.0, f"RSS grew abnormally by {rss_growth:.2f} MB"
    assert handles_delta < 250, f"Handle count grew abnormally by {handles_delta}"
    assert diag_end_mb <= app_cfg.diagnostic_quota_mb + 0.5, f"Diagnostics exceeded quota: {diag_end_mb:.2f} MB"
    print("[SHORT STRESS PASS] No unbounded memory/handle/disk leak detected.")
finally:
    shutil.rmtree(temp_root, ignore_errors=True)
'@

$TmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "tp_short_stress_$([guid]::NewGuid().ToString('N')).py")
try {
    [System.IO.File]::WriteAllText($TmpPy, $StressPy, [System.Text.UTF8Encoding]::new($false))
    & $VenvPython $TmpPy "$DurationSeconds" "$SampleIntervalSeconds"
    $rc = $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $TmpPy -Force -ErrorAction SilentlyContinue
}
if ($rc -ne 0) {
    throw "Short stress test failed (rc=$rc)"
}
Write-Host "Short stress test passed (${DurationSeconds}s) [模拟环境测试通过]." -ForegroundColor Green
