<#
.SYNOPSIS
    Standalone 8-hour TankPilot endurance stress test outputting CSV time-series:
    timestamp,cpu_pct,rss_mb,handles,fps,ocr_ms,battles,errors,gpu_pct,gpu_status
#>
[CmdletBinding()]
param(
    [ValidateRange(5, 172800)]
    [int]$DurationSeconds = 28800,
    [ValidateRange(1, 600)]
    [int]$SampleIntervalSeconds = 30,
    [string]$OutputCsv = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$CandidateRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = if (Test-Path (Join-Path $CandidateRoot "tankpilot")) { $CandidateRoot } elseif (Test-Path "D:\TankPilot\tankpilot") { "D:\TankPilot" } else { throw "Cannot locate TankPilot root." }
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"

if (-not $OutputCsv) {
    $LogsDir = Join-Path $RepoRoot "logs"
    New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
    $Stamp = (Get-Date).ToString("yyyyMMdd_HHmmss")
    $OutputCsv = Join-Path $LogsDir "stress_8h_$Stamp.csv"
}

$StressRunnerPy = @'
from __future__ import annotations

import csv
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil

duration_s = float(sys.argv[1])
sample_interval_s = float(sys.argv[2])
output_csv = Path(sys.argv[3]).resolve()
output_csv.parent.mkdir(parents=True, exist_ok=True)

temp_root = Path(tempfile.mkdtemp(prefix="tankpilot-stress8h-"))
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

    set_license_gate(TestBypassGate("stress-8h"))
    app = QApplication.instance() or QApplication([])
    paths = get_paths(ensure_dirs=True)
    db = TankPilotDB(paths.db_path)

    ensure_fonts_loaded()
    sm = MockGameStateMachine(
        MockGameConfig(fast_mode=True, fast_matchmaking_duration_s=0.15, fast_battle_duration_s=0.35)
    )
    win = MockGameWindow(state_machine=sm, resolution=(1920, 1080), borderless=True, tick_interval_ms=30)
    win.show()

    recognizer = SceneRecognizer(source_mode="mock")
    metrics = ResourceMetricsCollector(enable_gpu_probe=True)
    input_ctrl = InputController(
        hwnd=1,
        safety_guard=recognizer.safety_guard,
        scaler=recognizer.scaler,
        adapter=MockWindowInputAdapter(win),
        click_hold_seconds=0.005,
        key_hold_seconds=0.005,
    )

    frame_lock = threading.Lock()
    shared = {"frame": win.grab_bgr()}
    frame_times: list[float] = []
    ocr_samples_ms: list[float] = []

    def refresh_frame() -> None:
        img = win.grab_bgr()
        now = time.perf_counter()
        with frame_lock:
            shared["frame"] = img
            frame_times.append(now)
            if len(frame_times) > 120:
                del frame_times[:60]

    def frame_provider():
        with frame_lock:
            return shared["frame"].copy()

    runner = TaskRunner(
        db=db,
        app_config=AppConfig(fps_idle=10.0, fps_active=20.0, fps_low_resource=5.0, diagnostic_quota_mb=50),
        task_config=TaskConfig(
            mode="comprehensive",
            source_mode="mock",
            stop_conditions=StopConditionsConfig(
                operator="ANY",
                conditions=[StopCondition(type="duration_seconds", value=int(duration_s) + 60)],
            ),
            action_delay_ms=50,
        ),
        preset_name="stress-8h",
        recognizer=recognizer,
        input_ctrl=input_ctrl,
        metrics_collector=metrics,
        frame_provider=frame_provider,
    )

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(interval=None)
    errors = 0

    with output_csv.open("w", newline="", encoding="utf-8") as csv_fh:
        writer = csv.writer(csv_fh)
        writer.writerow(["timestamp", "cpu_pct", "rss_mb", "handles", "fps", "ocr_ms", "battles", "errors", "gpu_pct", "gpu_status"])
        csv_fh.flush()

        import msvcrt
        print("Press Esc for emergency stop", flush=True)
        runner.start()
        t0 = time.monotonic()
        next_sample = t0
        last_ocr = t0

        while (time.monotonic() - t0) < duration_s:
            if msvcrt.kbhit() and msvcrt.getwch() == "\x1b":
                runner.emergency_stop("stress_escape")
                errors += 1
                break
            app.processEvents()
            refresh_frame()
            now = time.monotonic()

            if now - last_ocr >= 5.0:
                last_ocr = now
                o0 = time.perf_counter()
                recognizer.recognize_scene(frame_provider(), read_hud=True)
                ocr_samples_ms.append((time.perf_counter() - o0) * 1000.0)
                if len(ocr_samples_ms) > 50:
                    del ocr_samples_ms[:25]

            if now >= next_sample:
                next_sample += sample_interval_s
                snap = runner.get_status_snapshot()
                if snap.state in ("FAULTED", "EMERGENCY_STOPPED"):
                    errors += 1
                fps = 0.0
                if len(frame_times) >= 2 and (frame_times[-1] - frame_times[0]) > 0:
                    fps = (len(frame_times) - 1) / (frame_times[-1] - frame_times[0])
                sample = metrics.latest
                row = [
                    datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    f"{proc.cpu_percent(interval=None):.1f}",
                    f"{proc.memory_info().rss / (1024.0 * 1024.0):.2f}",
                    str(proc.num_handles() if hasattr(proc, "num_handles") else 0),
                    f"{fps:.1f}",
                    f"{(statistics.mean(ocr_samples_ms[-5:]) if ocr_samples_ms else 0.0):.2f}",
                    str(snap.battles_total),
                    str(errors),
                    f"{sample.gpu_usage_percent:.1f}" if sample and sample.gpu_usage_percent is not None else "",
                    sample.gpu_status if sample else "pending",
                ]
                writer.writerow(row)
                csv_fh.flush()
                print(",".join(row), flush=True)

            time.sleep(0.03)

    runner.stop("stress_8h_done")
    stopped = runner.wait(timeout=3.0)
    metrics.close()
    win.close()
    db.close()
    reset_license_gate()
    if errors or not stopped:
        raise SystemExit("Stress interrupted or failed")
    print(f"Stress 8h CSV saved to: {output_csv}")
finally:
    shutil.rmtree(temp_root, ignore_errors=True)
'@

Write-Host "Starting TankPilot 8-hour endurance stress test (DurationSeconds=$DurationSeconds, CSV=$OutputCsv) ..." -ForegroundColor Cyan
$TmpPy = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), "tp_stress8h_$([guid]::NewGuid().ToString('N')).py")
try {
    [System.IO.File]::WriteAllText($TmpPy, $StressRunnerPy, [System.Text.UTF8Encoding]::new($false))
    & $VenvPython $TmpPy "$DurationSeconds" "$SampleIntervalSeconds" "$OutputCsv"
    $rc = $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $TmpPy -Force -ErrorAction SilentlyContinue
}
if ($rc -ne 0) { throw "stress_8h.ps1 failed (rc=$rc)" }
