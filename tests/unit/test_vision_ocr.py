"""Unit and MockGameWindow visual/OCR/safety tests for tankpilot.vision (M2B)."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from tankpilot.mock_game.state import MockGameConfig, MockGameStateMachine, MockScene
from tankpilot.mock_game.window import MockGameWindow, render_snapshot_bgr
from tankpilot.vision import (
    DigitOcrEngine,
    ResolutionScaler,
    SafetyGuard,
    SceneRecognizer,
    TemplateRegistry,
    WinrtOcrEngine,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MOCK_TEMPLATES_DIR = REPO_ROOT / "assets" / "templates" / "mock"
REAL_TEMPLATES_DIR = REPO_ROOT / "assets" / "templates" / "real"


# ----------------------------------------------------------------------
# 1. ResolutionScaler & Resolution Matrix Tests
# ----------------------------------------------------------------------


def test_scaler_supported_and_rejected_matrix() -> None:
    real_scaler = ResolutionScaler(allow_mock_scaled=False)

    # Verified 16:9 resolutions + supported DPI scales (including 2625x1470 @ 175% DPI real captures)
    for w, h in ((1920, 1080), (2560, 1440), (2625, 1470), (3840, 2160)):
        for dpi in (100, 125, 150, 175, 200):
            chk = real_scaler.check_resolution(w, h, dpi_percent=dpi, source_mode="real")
            assert chk.supported is True
            assert chk.status == "supported"
            assert chk.is_verified is True
            assert chk.is_16_9 is True

    # Mock scaled 16:9 sizes rejected in real mode, allowed only when mock explicitly marked
    for w, h in ((1280, 720), (960, 540)):
        chk_real = real_scaler.check_resolution(w, h, source_mode="real")
        assert chk_real.supported is False
        assert chk_real.status == "unsupported"

        chk_mock = real_scaler.check_resolution(w, h, source_mode="mock")
        assert chk_mock.supported is True
        assert chk_mock.status == "supported"
        assert chk_mock.is_verified is False
        assert chk_mock.reason == "mock_16_9_scaled"

    # Non-16:9 aspect ratios and untested resolutions strictly rejected
    for bad_w, bad_h in ((1024, 768), (1920, 1200), (2560, 1080), (3440, 1440), (1600, 900)):
        chk = real_scaler.check_resolution(bad_w, bad_h, source_mode="mock")
        assert chk.supported is False
        assert chk.status == "unsupported"

    # Exclusive fullscreen strictly rejected even at 1920x1080
    chk_fs = real_scaler.check_resolution(1920, 1080, is_exclusive_fullscreen=True, source_mode="real")
    assert chk_fs.supported is False
    assert chk_fs.status == "unsupported"
    assert chk_fs.reason == "exclusive_fullscreen_unsupported"


def test_scaler_coordinate_and_downsample_roundtrip() -> None:
    scaler = ResolutionScaler()
    roi = (0.37, 0.78, 0.63, 0.90)
    ref_box = scaler.norm_roi_to_reference(roi)
    assert ref_box == (710, 842, 1210, 972)

    frame_4k = np.zeros((2160, 3840, 3), dtype=np.uint8)
    down, sx, sy = scaler.resize_to_reference(frame_4k)
    assert down.shape == (1080, 1920, 3)
    assert sx == pytest.approx(2.0)
    assert sy == pytest.approx(2.0)

    phys_box = scaler.map_box_to_physical(ref_box, 3840, 2160)
    assert phys_box == (1420, 1684, 2420, 1944)
    cx, cy = scaler.map_point_to_physical(960, 540, 2560, 1440)
    assert (cx, cy) == (1280, 720)


# ----------------------------------------------------------------------
# 2. MockGameWindow Live Recognition & Dual OCR Across Resolutions
# ----------------------------------------------------------------------


@pytest.mark.parametrize("res", [(1920, 1080), (2560, 1440), (3840, 2160)])
def test_recognizer_all_scenes_and_dual_ocr_on_mock_window(qapp: object, res: tuple[int, int]) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    win = MockGameWindow(state_machine=sm, resolution=res, borderless=True)
    win.show()

    recognizer = SceneRecognizer(source_mode="mock")
    assert recognizer.winrt_ocr.available is True

    try:
        # 1. LOBBY + HUD verification via BOTH WinRT OCR and OpenCV DigitOcrEngine
        lobby_frame = win.grab_bgr()
        res_lobby = recognizer.recognize_scene(lobby_frame, read_hud=True)
        assert res_lobby.scene == "LOBBY"
        assert res_lobby.confidence >= 0.90
        assert res_lobby.is_popup is False
        assert res_lobby.is_unknown is False
        assert res_lobby.resolution_check.supported is True
        assert res_lobby.hud is not None
        assert res_lobby.hud.gold == 1000
        assert res_lobby.hud.exp == 500
        assert (res_lobby.hud.daily_done, res_lobby.hud.daily_total) == (0, 3)

        # Explicit WinRT OCR path check
        hud_winrt = recognizer.read_hud_numbers(lobby_frame, scene="LOBBY", force_engine="winrt")
        assert hud_winrt.gold == 1000
        assert hud_winrt.exp == 500
        assert (hud_winrt.daily_done, hud_winrt.daily_total) == (0, 3)

        # Explicit OpenCV deterministic digit fallback check
        hud_digits = recognizer.read_hud_numbers(lobby_frame, scene="LOBBY", force_engine="digits")
        assert hud_digits.gold == 1000
        assert hud_digits.exp == 500
        assert (hud_digits.daily_done, hud_digits.daily_total) == (0, 3)

        # 2. MODE_SELECT
        sm.open_mode_select()
        assert recognizer.recognize_scene(win.grab_bgr()).scene == "MODE_SELECT"
        sm.back_to_lobby()

        # 3. MATCHMAKING
        sm.start_battle()
        assert recognizer.recognize_scene(win.grab_bgr()).scene == "MATCHMAKING"

        # 4. IN_BATTLE (with HP + timer OCR)
        sm.tick(sm.config.effective_matchmaking_duration_s + 0.02)
        sm.tick(sm.config.effective_battle_duration_s * 0.4)
        battle_frame = win.grab_bgr()
        res_battle = recognizer.recognize_scene(battle_frame, read_hud=True)
        assert res_battle.scene == "IN_BATTLE"
        assert res_battle.hud is not None
        assert res_battle.hud.hp == sm.battle_hp
        assert res_battle.hud.hp_max == 100
        assert res_battle.hud.battle_timer_s is not None

        hud_battle_digits = recognizer.read_hud_numbers(
            battle_frame, scene="IN_BATTLE", force_engine="digits"
        )
        assert hud_battle_digits.hp == sm.battle_hp
        assert hud_battle_digits.hp_max == 100
        assert hud_battle_digits.battle_timer_s is not None

        # 5. BATTLE_SETTLEMENT
        sm.tick(sm.config.effective_battle_duration_s * 0.7)
        settle_frame = win.grab_bgr()
        res_settle = recognizer.recognize_scene(settle_frame, read_hud=True)
        assert res_settle.scene == "BATTLE_SETTLEMENT"
        assert res_settle.hud is not None
        assert res_settle.hud.gold == sm.gold
        assert res_settle.hud.exp == sm.exp
        assert res_settle.hud.settlement_gold_delta == sm.last_gold_delta
        assert res_settle.hud.settlement_exp_delta == sm.last_exp_delta
        assert res_settle.hud.settlement_result is not None
        assert "VICTORY" in res_settle.hud.settlement_result.upper()

        hud_settle_digits = recognizer.read_hud_numbers(
            settle_frame, scene="BATTLE_SETTLEMENT", force_engine="digits"
        )
        assert hud_settle_digits.settlement_gold_delta == sm.last_gold_delta
        assert hud_settle_digits.settlement_exp_delta == sm.last_exp_delta
        sm.continue_from_settlement()

        # 6. DAILY_TASKS
        sm.daily_progress = 3
        sm.open_daily_tasks()
        assert recognizer.recognize_scene(win.grab_bgr()).scene == "DAILY_TASKS"
        sm.back_to_lobby()

        # 7. Popups (prioritized before underlying LOBBY)
        sm.trigger_unknown_popup()
        res_pop_unk = recognizer.recognize_scene(win.grab_bgr())
        assert res_pop_unk.scene == "POPUP_UNKNOWN"
        assert res_pop_unk.is_popup is True
        sm.dismiss_popup()

        sm.trigger_network_error()
        res_pop_net = recognizer.recognize_scene(win.grab_bgr())
        assert res_pop_net.scene == "POPUP_NETWORK_ERROR"
        assert res_pop_net.is_popup is True
        sm.retry_network()

        sm.trigger_shop_guard()
        shop_frame = win.grab_bgr()
        res_pop_shop = recognizer.recognize_scene(shop_frame)
        assert res_pop_shop.scene == "POPUP_SHOP_GUARD"
        assert res_pop_shop.is_popup is True

        # Performance stats populated
        stats = recognizer.stats.snapshot()
        assert stats.frames_processed >= 9
        assert stats.avg_recognize_ms > 0.0
        assert stats.avg_ocr_ms > 0.0
    finally:
        win.close()


# ----------------------------------------------------------------------
# 3. Unknown / Corrupted / Unsupported Frame Detection
# ----------------------------------------------------------------------


def test_recognizer_detects_unknown_and_unsupported_frames() -> None:
    recognizer = SceneRecognizer(source_mode="mock")

    # Blank black frame -> UNKNOWN
    black = np.zeros((1080, 1920, 3), dtype=np.uint8)
    r_black = recognizer.recognize_scene(black)
    assert r_black.scene == "UNKNOWN"
    assert r_black.is_unknown is True
    assert r_black.reason == "blank_or_solid_frame"

    # Random corrupted noise frame -> UNKNOWN (below threshold)
    rng = np.random.default_rng(42)
    noise = rng.integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
    r_noise = recognizer.recognize_scene(noise)
    assert r_noise.scene == "UNKNOWN"
    assert r_noise.is_unknown is True
    assert r_noise.confidence < 0.85

    # Non-16:9 frame -> UNKNOWN with unsupported resolution
    non_16_9 = rng.integers(0, 255, size=(768, 1024, 3), dtype=np.uint8)
    r_bad_res = recognizer.recognize_scene(non_16_9)
    assert r_bad_res.scene == "UNKNOWN"
    assert r_bad_res.is_unknown is True
    assert r_bad_res.resolution_check.supported is False
    assert r_bad_res.resolution_check.status == "unsupported"

    # Exclusive fullscreen rejected even for valid 1920x1080 frame
    r_fs = recognizer.recognize_scene(noise, is_exclusive_fullscreen=True)
    assert r_fs.scene == "UNKNOWN"
    assert r_fs.resolution_check.supported is False
    assert r_fs.resolution_check.reason == "exclusive_fullscreen_unsupported"

    assert recognizer.stats.snapshot().unknown_count == 4


# ----------------------------------------------------------------------
# 4. WinRT OCR Loop Safety & Digit Fallback
# ----------------------------------------------------------------------


def test_winrt_ocr_safe_inside_running_asyncio_loop(qapp: object) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)
    scaler = ResolutionScaler()
    crop, _ = scaler.crop_norm_roi(frame, (0.70, 0.02, 0.82, 0.07))

    engine = WinrtOcrEngine()
    assert engine.available is True

    async def call_from_async_context() -> str:
        res = engine.recognize(crop)
        assert res.success is True
        return res.normalized_text

    text = asyncio.run(call_from_async_context())
    assert "1000" in text


def test_recognizer_falls_back_to_digits_when_winrt_unavailable(
    qapp: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)

    recognizer = SceneRecognizer(source_mode="mock")
    monkeypatch.setattr(type(recognizer.winrt_ocr), "available", property(lambda _self: False))

    hud = recognizer.read_hud_numbers(frame, scene="LOBBY")
    assert hud.gold == 1000
    assert hud.exp == 500
    assert (hud.daily_done, hud.daily_total) == (0, 3)
    assert "opencv_digits" in hud.ocr_engine_used


# ----------------------------------------------------------------------
# 5. SafetyGuard Irreversible & Credential Protection Tests
# ----------------------------------------------------------------------


def test_safety_guard_blocks_shop_traps_and_credentials(qapp: object) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    recognizer = SceneRecognizer(source_mode="mock")

    # Lobby shop trap button ("购买钻石 Confirm Purchase")
    lobby_frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)
    blk_lobby_trap = recognizer.check_action_safe(lobby_frame, target_name="lobby_shop_trap_btn")
    assert blk_lobby_trap.allowed is False

    # Even with an anonymous target_name, ROI + OCR blocks the shop trap button!
    lobby_trap_roi = recognizer.registry.get_click_roi("lobby_shop_trap_btn")
    assert lobby_trap_roi is not None
    blk_anon_roi = recognizer.check_action_safe(lobby_frame, roi=lobby_trap_roi)
    assert blk_anon_roi.allowed is False

    # Popup shop trap button ("购买 Confirm Purchase")
    sm.trigger_shop_guard()
    shop_frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)
    shop_trap_roi = recognizer.registry.get_click_roi("popup_shop_confirm_trap")
    assert shop_trap_roi is not None
    blk_popup_trap = recognizer.check_action_safe(shop_frame, roi=shop_trap_roi)
    assert blk_popup_trap.allowed is False

    # OCR-only keyword blocking (no dangerous target_name or manifest ROI)
    guard_only = SafetyGuard(ocr_engine=recognizer.winrt_ocr)
    blk_ocr_only = guard_only.check_click_target(shop_frame, roi=shop_trap_roi)
    assert blk_ocr_only.allowed is False
    assert any(kw in blk_ocr_only.matched_keywords for kw in ("购买", "Confirm Purchase"))

    # Safe buttons remain allowed
    ok_start = recognizer.check_action_safe(lobby_frame, target_name="lobby_start_btn")
    assert ok_start.allowed is True
    ok_cancel = recognizer.check_action_safe(shop_frame, target_name="popup_shop_cancel")
    assert ok_cancel.allowed is True

    # Credential auto-typing strictly forbidden
    assert guard_only.check_text_input("my_secret_pass", field_name="password").allowed is False
    assert guard_only.check_text_input("123456", field_name="游戏账号").allowed is False
    assert guard_only.check_text_input("购买钻石").allowed is False
    assert guard_only.match_forbidden_keywords("Display Settings") == []
    assert "Pay" in guard_only.match_forbidden_keywords("Pay Now")


# ----------------------------------------------------------------------
# 6. Hot-Reload & Mock <-> Real Manifest Switching Tests
# ----------------------------------------------------------------------


def test_real_example_manifest_is_placeholder_and_safe() -> None:
    example_path = REAL_TEMPLATES_DIR / "manifest.example.json"
    assert example_path.is_file()
    assert (REAL_TEMPLATES_DIR / "schema_readme.md").is_file()

    reg = TemplateRegistry(source_mode="real", manifest_path=example_path)
    assert reg.source_mode == "real"
    assert reg.status == "placeholder_needs_real_captures"
    assert reg.is_ready is False

    recognizer = SceneRecognizer(registry=reg)
    dummy = np.random.default_rng(1).integers(0, 255, size=(1080, 1920, 3), dtype=np.uint8)
    res = recognizer.recognize_scene(dummy)
    assert res.scene == "UNKNOWN"
    assert res.is_unknown is True
    assert "templates_not_ready" in res.reason


def test_hot_reload_and_source_mode_switch(tmp_path: Path, qapp: object) -> None:
    # Build isolated templates_root with both mock/ and real/ directories
    tpl_root = tmp_path / "templates"
    mock_dir = tpl_root / "mock"
    real_dir = tpl_root / "real"
    shutil.copytree(MOCK_TEMPLATES_DIR, mock_dir)
    shutil.copytree(MOCK_TEMPLATES_DIR, real_dir)

    real_manifest_path = real_dir / "manifest.json"
    real_data = json.loads(real_manifest_path.read_text(encoding="utf-8"))
    real_data["source_mode"] = "real"
    real_data["status"] = "ready"
    real_manifest_path.write_text(json.dumps(real_data, indent=2), encoding="utf-8")

    recognizer = SceneRecognizer(source_mode="mock", templates_root=tpl_root)
    assert recognizer.registry.source_mode == "mock"
    initial_reloads = recognizer.registry.reload_count

    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    lobby_frame = render_snapshot_bgr(sm.snapshot(), 1920, 1080)
    assert recognizer.recognize_scene(lobby_frame).source_mode == "mock"

    # Switch mock -> real
    recognizer.switch_source_mode("real")
    assert recognizer.registry.source_mode == "real"
    assert recognizer.registry.reload_count == initial_reloads + 1
    res_real = recognizer.recognize_scene(lobby_frame)
    assert res_real.source_mode == "real"
    assert res_real.scene == "LOBBY"

    # Modify manifest threshold on disk and verify auto hot-reload detects mtime change
    time.sleep(0.02)
    real_data["scenes"]["LOBBY"]["threshold"] = 0.99999
    real_manifest_path.write_text(json.dumps(real_data, indent=2), encoding="utf-8")

    reloaded = recognizer.registry.reload_if_changed()
    assert reloaded is True
    assert recognizer.registry.scenes["LOBBY"].threshold == pytest.approx(0.99999)


@pytest.mark.parametrize("res", [(1280, 720), (960, 540)])
def test_mock_scaled_resolutions_and_multichannel_matching(qapp: object, res: tuple[int, int]) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    frame = render_snapshot_bgr(sm.snapshot(), *res)

    for channel in ("bgr", "luma"):
        recognizer = SceneRecognizer(source_mode="mock", channel=channel)  # type: ignore[arg-type]
        result = recognizer.recognize_scene(frame, read_hud=True)
        assert result.scene == "LOBBY"
        assert result.confidence >= 0.90
        assert result.resolution_check.supported is True
        assert result.resolution_check.is_verified is False
        assert result.resolution_check.reason == "mock_16_9_scaled"
        assert result.hud is not None
        assert result.hud.gold == 1000
        assert result.hud.exp == 500
        assert (result.hud.daily_done, result.hud.daily_total) == (0, 3)

    # Verify Otsu binary template cache & matching works cleanly as well
    reg = TemplateRegistry(source_mode="mock")
    scaler = ResolutionScaler(allow_mock_scaled=True)
    bin_match = reg.match_template(
        frame, "lobby_start_btn", channel="binary", threshold=0.80, scaler=scaler
    )
    assert bin_match.matched is True
    assert bin_match.score >= 0.80


def test_safety_guard_blocks_all_forbidden_chinese_and_english_keywords() -> None:
    guard = SafetyGuard()
    for text in (
        "立即购买",
        "充 值 中心",
        "确认消费 648",
        "钻石兑换",
        "Confirm Purchase",
        "Pay $9.99",
        "Buy Gems",
        "请输入账号",
        "登录密码",
    ):
        hits = guard.match_forbidden_keywords(text)
        assert hits, f"Expected forbidden keyword hit for {text!r}"

