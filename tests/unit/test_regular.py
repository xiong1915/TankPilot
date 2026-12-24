from unittest.mock import Mock

import numpy as np
import pytest

from tankpilot.core.config import TaskConfig
from tankpilot.engine.modes import ComprehensiveMode
from tankpilot.vision import regular


@pytest.mark.parametrize("label", ["常规训练", "天梯模式", "", "常规模式"])
def test_real_entry_requires_left_regular_and_clicks_once(monkeypatch, label):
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
        ctx.click_roi.assert_called_once_with((.329, .539, .350, .552), target_name="mode_regular_entry")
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
