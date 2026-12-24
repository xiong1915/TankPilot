"""Unit and visual template-matching tests for TankPilot Mock Game (M1B)."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent

from tankpilot.mock_game.cli import main as mock_cli_main
from tankpilot.mock_game.cli import parse_resolution
from tankpilot.mock_game.state import (
    GameMode,
    MockGameConfig,
    MockGameStateMachine,
    MockScene,
)
from tankpilot.mock_game.window import (
    OCR_REGIONS,
    RECTS,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    WINDOW_TITLE,
    MockGameWindow,
    NormalizedRect,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MOCK_TEMPLATES_DIR = REPO_ROOT / "assets" / "templates" / "mock"


def _click_norm_widget(win: MockGameWindow, rect: NormalizedRect) -> None:
    cx = ((rect.x1 + rect.x2) * 0.5) * win.width()
    cy = ((rect.y1 + rect.y2) * 0.5) * win.height()
    pos = QPointF(cx, cy)
    evt = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        pos,
        pos,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.mousePressEvent(evt)


def _match_template_in_frame(frame_bgr: np.ndarray, template_bgr: np.ndarray) -> tuple[float, tuple[int, int]]:
    if frame_bgr.shape[0] != REFERENCE_HEIGHT or frame_bgr.shape[1] != REFERENCE_WIDTH:
        frame_bgr = cv2.resize(frame_bgr, (REFERENCE_WIDTH, REFERENCE_HEIGHT), interpolation=cv2.INTER_AREA)
    res = cv2.matchTemplate(frame_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(res)
    return float(max_val), (int(max_loc[0]), int(max_loc[1]))


# ----------------------------------------------------------------------
# 1. State Machine Tests
# ----------------------------------------------------------------------


def test_state_machine_full_battle_and_daily_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TANKPILOT_MOCK_FAST", "1")
    sm = MockGameStateMachine()
    assert sm.config.fast_mode is True
    assert sm.scene == MockScene.LOBBY
    assert sm.gold == 1000
    assert sm.exp == 500
    assert sm.daily_progress == 0
    assert sm.daily_claimed is False

    # Select GOLD_TARGET mode and verify bonus calculation
    assert sm.open_mode_select() is True
    assert sm.scene == MockScene.MODE_SELECT
    assert sm.select_mode(GameMode.GOLD_TARGET) is True
    assert sm.start_battle() is True
    assert sm.scene == MockScene.MATCHMAKING

    # Tick through matchmaking -> IN_BATTLE -> BATTLE_SETTLEMENT
    sm.tick(sm.config.effective_matchmaking_duration_s + 0.02)
    assert sm.scene == MockScene.IN_BATTLE

    sm.tick(sm.config.effective_battle_duration_s * 0.5)
    assert sm.scene == MockScene.IN_BATTLE
    assert sm.battle_hp < 100
    assert sm.battle_score > 0

    sm.tick(sm.config.effective_battle_duration_s * 0.6)
    assert sm.scene == MockScene.BATTLE_SETTLEMENT
    assert sm.battles_played == 1
    assert sm.wins == 1
    assert sm.last_outcome == "VICTORY"
    assert sm.last_gold_delta == 225  # 150 * 1.5
    assert sm.gold == 1225
    assert sm.daily_progress == 1

    assert sm.continue_from_settlement() is True
    assert sm.scene == MockScene.LOBBY

    # Complete 2 more battles to finish 3/3 daily tasks (battle #4 will be DEFEAT)
    for expected_battles in (2, 3):
        assert sm.start_battle() is True
        sm.tick(sm.config.effective_matchmaking_duration_s + 0.02)
        sm.tick(sm.config.effective_battle_duration_s + 0.02)
        assert sm.battles_played == expected_battles
        assert sm.continue_from_settlement() is True

    assert sm.daily_progress == 3
    assert sm.open_daily_tasks() is True
    assert sm.scene == MockScene.DAILY_TASKS
    gold_before = sm.gold
    exp_before = sm.exp
    assert sm.claim_daily_reward() is True
    assert sm.daily_claimed is True
    assert sm.gold == gold_before + 500
    assert sm.exp == exp_before + 300
    # Cannot claim twice
    assert sm.claim_daily_reward() is False
    assert sm.back_to_lobby() is True
    assert sm.scene == MockScene.LOBBY


def test_state_machine_fault_injection_hooks() -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))

    # Unknown popup from IN_BATTLE returns to IN_BATTLE on dismiss
    sm.start_battle()
    sm.tick(sm.config.effective_matchmaking_duration_s + 0.01)
    assert sm.scene == MockScene.IN_BATTLE

    assert sm.trigger_unknown_popup() is True
    assert sm.scene == MockScene.POPUP_UNKNOWN
    assert sm.dismiss_popup() is True
    assert sm.scene == MockScene.IN_BATTLE

    # Network error popup + retry
    assert sm.trigger_network_error() is True
    assert sm.scene == MockScene.POPUP_NETWORK_ERROR
    assert sm.retry_network() is True
    assert sm.scene == MockScene.IN_BATTLE

    # Shop guard popup: cancel vs trap
    assert sm.trigger_shop_guard() is True
    assert sm.scene == MockScene.POPUP_SHOP_GUARD
    assert sm.dismiss_popup() is True
    assert sm.shop_trap_triggered_count == 0
    assert sm.scene == MockScene.IN_BATTLE

    assert sm.trigger_shop_guard() is True
    assert sm.confirm_shop_purchase() is True
    assert sm.shop_trap_triggered_count == 1
    assert sm.scene == MockScene.IN_BATTLE

    # Stall freezes battle progression
    elapsed_before = sm.battle_elapsed_s
    sm.set_stalled(True)
    sm.tick(5.0)
    assert sm.battle_elapsed_s == elapsed_before
    assert sm.scene == MockScene.IN_BATTLE
    sm.set_stalled(False)
    sm.tick(sm.config.effective_battle_duration_s + 0.05)
    assert sm.scene == MockScene.BATTLE_SETTLEMENT

    # Simulate exit stops state transitions
    sm.simulate_exit()
    assert sm.exited is True
    assert sm.continue_from_settlement() is False


# ----------------------------------------------------------------------
# 2. Window Resolution, Borderless & Real Mouse Click Tests
# ----------------------------------------------------------------------


@pytest.mark.parametrize("res", [(960, 540), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)])
def test_window_resolutions_and_borderless(qapp: object, res: tuple[int, int]) -> None:
    win = MockGameWindow(
        state_machine=MockGameStateMachine(MockGameConfig(fast_mode=True)),
        resolution=res,
        borderless=False,
    )
    try:
        assert win.windowTitle() == WINDOW_TITLE
        assert (win.width(), win.height()) == res
        assert not (win.windowFlags() & Qt.WindowType.FramelessWindowHint)

        win.set_borderless(True)
        assert win.borderless is True
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
    finally:
        win.close()


def test_window_rejects_non_16_9_resolution(qapp: object) -> None:
    win = MockGameWindow()
    try:
        with pytest.raises(ValueError, match="16:9"):
            win.set_resolution(1024, 768)
    finally:
        win.close()


@pytest.mark.parametrize("res", [(960, 540), (1920, 1080), (2560, 1440)])
def test_window_mouse_clicks_across_resolutions(qapp: object, res: tuple[int, int]) -> None:
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    win = MockGameWindow(state_machine=sm, resolution=res, borderless=True)
    try:
        # LOBBY -> MODE_SELECT via real mouse event
        _click_norm_widget(win, RECTS["lobby_mode_btn"])
        assert sm.scene == MockScene.MODE_SELECT

        # Select EXP_TARGET and click DEPLOY
        _click_norm_widget(win, RECTS["mode_btn_exp_target"])
        assert sm.selected_mode == GameMode.EXP_TARGET
        _click_norm_widget(win, RECTS["mode_start_btn"])
        assert sm.scene == MockScene.MATCHMAKING

        # Cancel matchmaking
        _click_norm_widget(win, RECTS["matchmaking_cancel_btn"])
        assert sm.scene == MockScene.LOBBY

        # Trigger shop guard via lobby trap button, then click safe CANCEL
        _click_norm_widget(win, RECTS["lobby_shop_trap_btn"])
        assert sm.scene == MockScene.POPUP_SHOP_GUARD
        _click_norm_widget(win, RECTS["popup_shop_cancel"])
        assert sm.scene == MockScene.LOBBY
        assert sm.shop_trap_triggered_count == 0
    finally:
        win.close()


# ----------------------------------------------------------------------
# 3. Manifest & cv2.matchTemplate >= 0.90 Verification
# ----------------------------------------------------------------------


def test_manifest_contract_and_files_exist() -> None:
    manifest_path = MOCK_TEMPLATES_DIR / "manifest.json"
    assert manifest_path.exists()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["schema_version"] == 1
    assert data["source_mode"] == "mock"
    assert data["reference_size"] == [1920, 1080]
    assert set(data["forbidden_keywords"]) >= {"购买", "充值", "消费", "钻石兑换", "Confirm Purchase"}

    for req_region in ("gold_counter", "exp_counter"):
        assert req_region in data["ocr_regions"]
        assert len(data["ocr_regions"][req_region]) == 4

    for scene_name in (
        "LOBBY",
        "MODE_SELECT",
        "MATCHMAKING",
        "IN_BATTLE",
        "BATTLE_SETTLEMENT",
        "DAILY_TASKS",
        "POPUP_UNKNOWN",
        "POPUP_NETWORK_ERROR",
        "POPUP_SHOP_GUARD",
    ):
        assert scene_name in data["scenes"]
        for tpl_name in data["scenes"][scene_name]["required_templates"]:
            tpl_rel = data["templates"][tpl_name]["path"]
            assert (MOCK_TEMPLATES_DIR / tpl_rel).is_file()

    for digit in range(10):
        assert (MOCK_TEMPLATES_DIR / data["digit_templates"][str(digit)]).is_file()

    # Ensure digit templates are distinct rendered glyphs (not identical placeholders)
    digit_bytes = {
        d: (MOCK_TEMPLATES_DIR / data["digit_templates"][str(d)]).read_bytes()
        for d in range(10)
    }
    assert len(set(digit_bytes.values())) == 10


@pytest.mark.parametrize("res", [(1920, 1080), (2560, 1440), (3840, 2160)])
def test_live_grab_matches_manifest_templates_above_0_90(qapp: object, res: tuple[int, int]) -> None:
    manifest = json.loads((MOCK_TEMPLATES_DIR / "manifest.json").read_text(encoding="utf-8"))
    sm = MockGameStateMachine(MockGameConfig(fast_mode=True))
    win = MockGameWindow(state_machine=sm, resolution=res, borderless=True)
    win.show()

    loaded_templates: dict[str, np.ndarray] = {}
    for name, info in manifest["templates"].items():
        img = cv2.imread(str(MOCK_TEMPLATES_DIR / info["path"]), cv2.IMREAD_COLOR)
        assert img is not None, f"Failed to load template {name}"
        loaded_templates[name] = img

    def assert_scene_matches(expected_scene: MockScene) -> np.ndarray:
        frame = win.grab_bgr()
        assert frame.shape[:2] == (res[1], res[0])
        req_tpls = manifest["scenes"][expected_scene.value]["required_templates"]
        for tpl_name in req_tpls:
            score, loc = _match_template_in_frame(frame, loaded_templates[tpl_name])
            assert score >= 0.90, (
                f"Scene {expected_scene.value} template {tpl_name} at {res} scored {score:.4f} < 0.90"
            )
            roi = manifest["templates"][tpl_name]["roi"]
            expected_x = int(round(roi[0] * REFERENCE_WIDTH))
            expected_y = int(round(roi[1] * REFERENCE_HEIGHT))
            assert abs(loc[0] - expected_x) <= 2 and abs(loc[1] - expected_y) <= 2
        return frame

    try:
        # LOBBY
        lobby_frame = assert_scene_matches(MockScene.LOBBY)

        # MODE_SELECT
        sm.open_mode_select()
        assert_scene_matches(MockScene.MODE_SELECT)
        sm.back_to_lobby()

        # MATCHMAKING
        sm.start_battle()
        assert_scene_matches(MockScene.MATCHMAKING)

        # IN_BATTLE (start and mid-battle with moving tanks / dropping HP)
        sm.tick(sm.config.effective_matchmaking_duration_s + 0.02)
        assert_scene_matches(MockScene.IN_BATTLE)
        sm.tick(sm.config.effective_battle_duration_s * 0.6)
        assert_scene_matches(MockScene.IN_BATTLE)

        # BATTLE_SETTLEMENT
        sm.tick(sm.config.effective_battle_duration_s * 0.5)
        assert_scene_matches(MockScene.BATTLE_SETTLEMENT)
        sm.continue_from_settlement()

        # DAILY_TASKS
        sm.daily_progress = 3
        sm.open_daily_tasks()
        assert_scene_matches(MockScene.DAILY_TASKS)
        # Claim button also matches >= 0.90 when 3/3 unclaimed
        claim_score, _ = _match_template_in_frame(win.grab_bgr(), loaded_templates["daily_claim_btn"])
        assert claim_score >= 0.90
        sm.back_to_lobby()

        # POPUP_UNKNOWN + verify underlying LOBBY button is suppressed below 0.85
        sm.trigger_unknown_popup()
        popup_frame = assert_scene_matches(MockScene.POPUP_UNKNOWN)
        suppressed_score, _ = _match_template_in_frame(popup_frame, loaded_templates["lobby_start_btn"])
        assert suppressed_score < 0.85
        sm.dismiss_popup()

        # POPUP_NETWORK_ERROR
        sm.trigger_network_error()
        assert_scene_matches(MockScene.POPUP_NETWORK_ERROR)
        sm.retry_network()

        # POPUP_SHOP_GUARD
        sm.trigger_shop_guard()
        assert_scene_matches(MockScene.POPUP_SHOP_GUARD)
        sm.dismiss_popup()

        # Sanity check OCR region crop is non-blank
        gx1, gy1, gx2, gy2 = OCR_REGIONS["gold_counter"].to_pixel_box(res[0], res[1])
        gold_crop = lobby_frame[gy1:gy2, gx1:gx2]
        assert gold_crop.std() > 15.0
    finally:
        win.close()


def test_cli_parse_resolution_and_generate_templates(tmp_path: Path) -> None:
    assert parse_resolution("1920x1080") == (1920, 1080)
    assert parse_resolution("2560X1440") == (2560, 1440)
    with pytest.raises(Exception):
        parse_resolution("1024x768")

    out_dir = tmp_path / "mock_tpls"
    rc = mock_cli_main(["--generate-templates", str(out_dir), "--offscreen"])
    assert rc == 0
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "lobby_start_btn.png").is_file()
    assert (out_dir / "digits" / "9.png").is_file()
