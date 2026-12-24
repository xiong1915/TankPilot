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
