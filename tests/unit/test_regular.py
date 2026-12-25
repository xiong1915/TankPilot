from unittest.mock import Mock

import numpy as np
import pytest

from tankpilot.core.config import TaskConfig
from tankpilot.engine.modes import ComprehensiveMode
from tankpilot.vision import regular


@pytest.mark.parametrize("label", ["常规训练", "天梯模式", "", "常规模式"])
def test_real_entry_requires_left_regular_and_waits_for_manual_cost(monkeypatch, label):
    engine = Mock()
    engine.recognize.side_effect = [Mock(text=t) for t in (
        [label, "天梯模式", "进入游戏"] if label == "常规模式" else [label]*4
    )]
    monkeypatch.setattr(regular, "WinrtOcrEngine", lambda: engine)
    ctx = Mock(frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8))
    mode = ComprehensiveMode(TaskConfig(source_mode="real"))
    if label == "常规模式":
        mode._handle_mode_select(ctx)
        mode._last_action_time = 0
        mode._handle_mode_select(ctx)
        assert mode._mode_selected
        ctx.click_roi.assert_not_called()
    else:
        with pytest.raises(RuntimeError, match="未确认"):
            mode._handle_mode_select(ctx)
        ctx.click_roi.assert_not_called()
    ctx.click_target.assert_not_called()


@pytest.mark.parametrize("text", ["常规战斗进入", "天梯进入", "常规训练进入", "常规战斗", "进入"])
def test_lobby_requires_regular_battle_and_enter(monkeypatch, text):
    engine = Mock()
    engine.recognize.return_value = Mock(text=text)
    monkeypatch.setattr(regular, "WinrtOcrEngine", lambda: engine)
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    assert regular.regular_lobby(frame) == (text == "常规战斗进入")


def test_real_lobby_opens_menu_then_solo_only_once(monkeypatch):
    mode = ComprehensiveMode(TaskConfig(source_mode="real"))
    ctx = Mock()
    monkeypatch.setattr(regular, "regular_lobby", lambda frame: True)
    monkeypatch.setattr(regular, "solo_entry", lambda frame: (.966, .822, .980, .835))
    for _ in range(3):
        mode._last_action_time = 0
        mode._handle_lobby(ctx)
    assert [c.kwargs["target_name"] for c in ctx.click_roi.call_args_list] == [
        "lobby_start_btn", "lobby_solo_btn"
    ]
    ctx.click_target.assert_not_called()


def test_real_lobby_no_solo_no_second_click(monkeypatch):
    mode = ComprehensiveMode(TaskConfig(source_mode="real"))
    ctx = Mock()
    monkeypatch.setattr(regular, "regular_lobby", lambda frame: True)
    monkeypatch.setattr(regular, "solo_entry", lambda frame: None)
    mode._handle_lobby(ctx)
    mode._last_action_time = 0
    with pytest.raises(RuntimeError, match="单人模式"):
        mode._handle_lobby(ctx)
    ctx.click_roi.assert_called_once()

@pytest.mark.parametrize(("labels", "expected"), [
    (["匹配时长00:14", "取氵肖匹配"], "MATCHMAKING"),
    (["配时长00:33", "取消匹配"], "MATCHMAKING"),
    (["匹配时长00:14", "返回大厅"], None),
    (["", "49.2公里/小时", "75605/74450"], "IN_BATTLE"),
    (["", "49.2公里/小时", "左甲", "", ""], None),
    (["", "", ""], None),
])
def test_match_phase_requires_paired_regions(monkeypatch, labels, expected):
    engine = Mock()
    engine.recognize.side_effect = [Mock(text=t) for t in labels]
    monkeypatch.setattr(regular, "WinrtOcrEngine", lambda: engine)
    assert regular.match_phase(np.zeros((1080, 1920, 3), dtype=np.uint8)) == expected


@pytest.mark.parametrize("tabs,back", [
    ("奖励结算战场统计个人统计", "返回"),
    ("奖励结算战场统计个人统计", "前往靶场"),
    ("战场统计个人统计", "返回"),
])
def test_settlement_only_returns_once_from_reward_page(monkeypatch, tabs, back):
    engine = Mock()
    engine.recognize.side_effect = [Mock(text=t) for t in [tabs, back, back, back]*2]
    monkeypatch.setattr(regular, "WinrtOcrEngine", lambda: engine)
    ctx = Mock(frame_bgr=np.zeros((1080, 1920, 3), dtype=np.uint8))
    mode = ComprehensiveMode(TaskConfig(source_mode="real"))
    for _ in range(2):
        mode._handle_settlement(ctx)
    if "奖励结算" in tabs and back == "返回":
        ctx.click_roi.assert_called_once_with((.715, .719, .730, .739), target_name="settlement_continue_btn")
    else:
        ctx.click_roi.assert_not_called()
    ctx.click_target.assert_not_called()


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["我方队伍敌方队伍", "等待其他玩家加入"], "BATTLE_LOADING"),
        (["我方队伍敌方队伍", "无关文字", "", "", ""], None),
        (["", "作战装置选择", "确定05后自动关闭"], "BATTLE_LOADOUT"),
        (["", "作战装置选择", "取消", ""], None),
        (["", "", "布置大厅场景中28%"], "LOBBY_LOADING"),
        (["", "", ""], None),
    ],
)
def test_transition_phase_requires_paired_regions(monkeypatch, labels, expected):
    engine = Mock()
    engine.recognize.side_effect = [Mock(text=t) for t in labels]
    monkeypatch.setattr(regular, "WinrtOcrEngine", lambda: engine)
    assert regular.transition_phase(np.zeros((1470, 2625, 3), dtype=np.uint8)) == expected


def test_real_battle_policy_guards_and_safe_pulses(monkeypatch):
    from tankpilot.capture.window_finder import WindowInfo
    from tankpilot.core.license_gate import (
        LicenseCheckError,
        TestBypassGate,
        get_license_gate,
        set_license_gate,
    )
    from tankpilot.engine.battle_policy import REAL_BATTLE_ALLOWED_KEYS, RealBattlePolicy
    from tankpilot.engine.input_ctrl import InputController, UipiBlockedError

    class _RecordingAdapter:
        def __init__(self):
            self.events = []

        def mouse_move_client(self, hwnd, x, y):
            self.events.append(("move", hwnd, x, y))

        def mouse_down_client(self, hwnd, x, y, button="left"):
            self.events.append(("mdown", hwnd, x, y, button))

        def mouse_up_client(self, hwnd, x, y, button="left"):
            self.events.append(("mup", hwnd, x, y, button))

        def key_down(self, hwnd, vk, key_name):
            self.events.append(("kdown", hwnd, key_name))

        def key_up(self, hwnd, vk, key_name):
            self.events.append(("kup", hwnd, key_name))

    def _make_win(title="巅峰坦克", fg=True, uipi=True, minimized=False):
        return WindowInfo(
            hwnd=4242,
            title=title,
            class_name="UnityWndClass",
            process_id=1234,
            process_name="dftk_game.exe",
            exe_path="",
            exists=True,
            visible=True,
            minimized=minimized,
            is_foreground=fg,
            client_width=3840,
            client_height=2160,
            client_left=0,
            client_top=0,
            window_rect=(0, 0, 3840, 2160),
            extended_bounds=(0, 0, 3840, 2160),
            is_borderless=True,
            dpi=168,
            scaling=1.75,
            uipi_accessible=uipi,
            uipi_error="" if uipi else "UIPI blocked",
        )

    adapter = _RecordingAdapter()
    ctrl = InputController(hwnd=4242, adapter=adapter, key_hold_seconds=0.01)
    frame_4k = np.zeros((2160, 3840, 3), dtype=np.uint8)
    frame_2625 = np.zeros((1470, 2625, 3), dtype=np.uint8)

    # 1. Foreground game + confirmed IN_BATTLE -> bounded 'w' pulse, zero mouse clicks
    win_state = [_make_win(fg=True)]
    policy = RealBattlePolicy(
        cooldown_seconds=1.5,
        pulse_seconds=0.05,
        window_inspector=lambda _h: win_state[0],
    )
    monkeypatch.setattr(regular, "match_phase", lambda _f: "IN_BATTLE")
    monkeypatch.setattr(regular, "read_battle_hud", lambda _f: {"speed_kmh": 45.0, "hp": 74450, "hp_max": 74450})

    # 0. Fail-closed LicenseGate must block battle input when unlicensed
    with pytest.raises(LicenseCheckError):
        policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=9.0)
    assert adapter.events == []

    prev_gate = get_license_gate()
    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    set_license_gate(TestBypassGate("unit-battle-policy"))
    try:
        d1 = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=10.0)
        assert d1.executed is True
        assert d1.key == "w"
        assert d1.key in REAL_BATTLE_ALLOWED_KEYS
        assert adapter.events == [("kdown", 4242, "w"), ("kup", 4242, "w")]

        # 2. Cooldown blocks immediate second pulse
        d_cd = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=10.5)
        assert d_cd.executed is False
        assert d_cd.reason == "cooldown"

        # 3. Repeated low speed triggers alternating anti-stuck steering ('a' then 'd')
        monkeypatch.setattr(regular, "read_battle_hud", lambda _f: {"speed_kmh": 0.0, "hp": 74450, "hp_max": 74450})
        d2 = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=12.0)
        assert d2.executed is True and d2.key == "w"  # stall #1
        d3 = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=14.0)
        assert d3.executed is True and d3.key == "a" and d3.reason == "anti_stuck_steer"
        d4 = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=16.0)
        assert d4.executed is True and d4.key == "d" and d4.reason == "anti_stuck_steer"

        # 4. Losing foreground focus immediately blocks input
        adapter.events.clear()
        win_state[0] = _make_win(fg=False)
        d_bg = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=20.0)
        assert d_bg.executed is False
        assert d_bg.reason == "window_not_foreground"
        assert adapter.events == []

        # 5. Assistant window title is strictly blocked
        win_state[0] = _make_win(title="TankPilot 巅峰坦克助手 v0.1.0", fg=True)
        d_ast = policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=22.0)
        assert d_ast.executed is False
        assert d_ast.reason == "assistant_window_blocked"

        # 6. UIPI restricted window raises UipiBlockedError
        win_state[0] = _make_win(fg=True, uipi=False)
        with pytest.raises(UipiBlockedError):
            policy.step(frame_bgr=frame_4k, input_ctrl=ctrl, now=24.0)

        # 7. Resolution switch guard blocks emission on transition frame
        win_state[0] = _make_win(fg=True, uipi=True)
        d_res = policy.step(frame_bgr=frame_2625, input_ctrl=ctrl, now=26.0)
        assert d_res.executed is False
        assert d_res.reason == "resolution_changed_guard"

        # 8. Unconfirmed scene refuses input
        monkeypatch.setattr(regular, "match_phase", lambda _f: None)
        d_unconf = policy.step(frame_bgr=frame_2625, input_ctrl=ctrl, now=28.0)
        assert d_unconf.executed is False
        assert d_unconf.reason == "not_confirmed_in_battle"
        assert adapter.events == []
    finally:
        set_license_gate(prev_gate)


def test_local_44_custom_frames_phase_and_transition_replay():
    """Replay local 44 real CUSTOM captures (if present) verifying mutually exclusive phases."""
    import os
    from pathlib import Path
    import cv2

    custom_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "TankPilot" / "data" / "captures" / "CUSTOM"
    if not custom_dir.is_dir():
        pytest.skip("Local real CUSTOM captures not present on this host")
    pngs = sorted(custom_dir.glob("*.png"))
    if len(pngs) < 40:
        pytest.skip("Incomplete local real CUSTOM capture set")

    counts = {
        "MATCHMAKING": 0,
        "IN_BATTLE": 0,
        "SETTLEMENT": 0,
        "BATTLE_LOADING": 0,
        "BATTLE_LOADOUT": 0,
        "LOBBY_LOADING": 0,
    }
    hud_speed_hits = 0
    hud_hp_hits = 0
    settlement_silver_hits = 0

    for p in pngs:
        img = cv2.imdecode(np.frombuffer(p.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
        assert img is not None
        mp = regular.match_phase(img)
        sr = regular.settlement_return(img)
        tp = regular.transition_phase(img)

        # Mutual exclusivity check: no frame may match more than one category
        active = [x for x in (mp, "SETTLEMENT" if sr else None, tp) if x is not None]
        assert len(active) <= 1, f"Ambiguous classification on {p.name}: {active}"

        if mp in ("MATCHMAKING", "IN_BATTLE"):
            counts[mp] += 1
            if mp == "IN_BATTLE":
                hud = regular.read_battle_hud(img)
                if hud["speed_kmh"] is not None:
                    hud_speed_hits += 1
                if hud["hp"] is not None and hud["hp_max"] is not None:
                    hud_hp_hits += 1
        elif sr is not None:
            counts["SETTLEMENT"] += 1
            rewards = regular.read_settlement_rewards(img)
            assert rewards is not None
            if rewards["silver_delta"] == 13017 and rewards["exp_delta"] == 0:
                settlement_silver_hits += 1
        elif tp is not None:
            counts[tp] += 1

    assert counts["MATCHMAKING"] == 5
    assert counts["IN_BATTLE"] == 15
    assert counts["SETTLEMENT"] == 3
    assert counts["BATTLE_LOADING"] == 1
    assert counts["BATTLE_LOADOUT"] == 1
    assert counts["LOBBY_LOADING"] == 1
    assert hud_speed_hits >= 12
    assert hud_hp_hits >= 7
    assert settlement_silver_hits == 3


def test_task_runner_real_mode_ignores_loading_transitions_and_releases_keys_on_pause(
    monkeypatch, tmp_path
):
    from pathlib import Path
    from tankpilot.core.config import AppConfig
    from tankpilot.core.db import TankPilotDB
    from tankpilot.core.license_gate import TestBypassGate, get_license_gate, set_license_gate
    from tankpilot.engine.input_ctrl import InputController
    from tankpilot.engine.runner import TaskRunner
    from tankpilot.vision.recognizer import SceneRecognizer

    class _TrackingAdapter:
        def __init__(self):
            self.key_ups = []

        def mouse_move_client(self, hwnd, x, y):
            pass

        def mouse_down_client(self, hwnd, x, y, button="left"):
            pass

        def mouse_up_client(self, hwnd, x, y, button="left"):
            pass

        def key_down(self, hwnd, vk, key_name):
            pass

        def key_up(self, hwnd, vk, key_name):
            self.key_ups.append(key_name)

    adapter = _TrackingAdapter()
    ctrl = InputController(hwnd=0, adapter=adapter)
    # Simulate a held key prior to transition frame
    ctrl._held_vks[0x57] = "w"

    db = TankPilotDB(tmp_path / "runner_transition.db")
    # Provide non-blank 2625x1470 frames with real transition_phase mocked to BATTLE_LOADING
    rng = np.random.default_rng(7)
    loading_frame = rng.integers(30, 220, size=(1470, 2625, 3), dtype=np.uint8)
    frames_served = [0]

    def _provider():
        frames_served[0] += 1
        return loading_frame

    example_manifest = (
        Path(__file__).resolve().parents[2] / "assets" / "templates" / "real" / "manifest.example.json"
    )
    recognizer = SceneRecognizer(source_mode="real", manifest_path=example_manifest)

    monkeypatch.setenv("TANKPILOT_ALLOW_TEST_BYPASS", "1")
    prev_gate = get_license_gate()
    set_license_gate(TestBypassGate("unit-runner-transition"))
    monkeypatch.setattr(regular, "transition_phase", lambda _img: "BATTLE_LOADING")
    try:
        runner = TaskRunner(
            db=db,
            app_config=AppConfig(fps_idle=20.0, fps_active=20.0),
            task_config=TaskConfig(source_mode="real", mode="comprehensive"),
            recognizer=recognizer,
            input_ctrl=ctrl,
            frame_provider=_provider,
        )
        runner.start()
        try:
            # Let runner process > 5 frames (exceeding unknown_scene_patience=3)
            import time

            deadline = time.monotonic() + 3.0
            while frames_served[0] < 5 and time.monotonic() < deadline:
                time.sleep(0.03)
            snap = runner.get_status_snapshot()
            assert frames_served[0] >= 5
            assert snap.current_scene == "BATTLE_LOADING"
            assert snap.is_paused is False

            # Now simulate another held key and verify pause() immediately releases it
            ctrl._held_vks[0x41] = "a"
            runner.pause("test_pause")
            assert "a" in adapter.key_ups
        finally:
            runner.stop("test_done")
            runner.wait(timeout=3.0)
    finally:
        set_license_gate(prev_gate)
        db.close()
