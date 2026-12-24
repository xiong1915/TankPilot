"""Read-only indicators for the real full-client mode picker."""
import cv2
import numpy as np

from tankpilot.vision.ocr_winrt import WinrtOcrEngine, compact_text


def regular_entry(frame: np.ndarray) -> tuple[float, float, float, float] | None:
    h, w = frame.shape[:2]
    if not 1.75 <= w/h <= 1.81:
        return None
    engine = WinrtOcrEngine()

    def read(crop, width):
        scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
        return compact_text(engine.recognize(scaled).text)

    # Isolate the cyan lettering on the left card against its animated background.
    title = frame[int(.28*h):int(.36*h), int(.29*w):int(.38*w)]
    mask = np.where(title[:, :, 0] > 145, 0, 255).astype(np.uint8)
    if not any("常规模式" in read(src, size) for src, size in ((title, 2625), (mask, 2250), (title, 1920), (mask, 3400))):
        return None
    row = frame[int(.29*h):int(.36*h), int(.43*w):int(.52*w)]
    if "天梯" not in read(row, 2625):
        return None
    button = frame[int(.53*h):int(.56*h), int(.31*w):int(.37*w)]
    if any("进入游戏" in read(button, width) for width in (2625, 1920, 2250, 3400)):
        return (.329, .539, .350, .552)
    return None


def regular_lobby(frame: np.ndarray) -> bool:
    """Require both labels in the bottom-right control, ignoring chat text."""
    h, w = frame.shape[:2]
    if not 1.75 <= w/h <= 1.81:
        return False
    crop = frame[int(.80*h):int(.94*h), int(.89*w):int(.99*w)]
    engine = WinrtOcrEngine()
    for width in (2625, 3400):
        scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
        text = compact_text(engine.recognize(scaled).text)
        if "常规战斗" in text and "进入" in text and "天梯" not in text and "训练" not in text:
            return True
    return False


def solo_entry(frame: np.ndarray) -> tuple[float, float, float, float] | None:
    """Check the expanded party menu, with solo on the right and free on the left."""
    h, w = frame.shape[:2]
    if not 1.75 <= w/h <= 1.81:
        return None
    engine = WinrtOcrEngine()

    def has(label, left, top, right, bottom):
        crop = frame[int(top*h):int(bottom*h), int(left*w):int(right*w)]
        for width in (1920, 2625, 5250, 7875):
            scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
            if label in compact_text(engine.recognize(scaled).text):
                return True
        return False

    if (has("单人模式", .95, .775, 1, .86)
            and has("自由模式", .87, .765, .92, .855)
            and has("进入游戏", .90, .86, 1, .93)):
        return (.966, .822, .980, .835)
    return None

def match_phase(frame: np.ndarray) -> str | None:
    """Read independent HUD regions. A HUD alone never authorizes input."""
    import re

    h, w = frame.shape[:2]
    if h < 540 or not 1.75 <= w/h <= 1.81:
        return None
    engine = WinrtOcrEngine()

    def read(x, y, right, bottom, width):
        crop = frame[int(y*h):int(bottom*h), int(x*w):int(right*w)]
        scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
        return compact_text(engine.recognize(scaled).text)

    timer = read(.45, .68, .58, .74, 2625)
    if "时长" in timer and "配时长" not in timer:
        timer = read(.45, .68, .58, .74, 3840)
    if re.search(r"配时长\d{1,3}[:：]\d{2}", timer):
        cancel = read(.59, .68, .66, .74, 2625).replace("氵肖", "消")
        if "取消匹配" in cancel:
            return "MATCHMAKING"
        return None
    for width in (3840, 2625):
        speed = read(0, .59, .21, .65, width)
        if "公里/小时" in speed:
            bar = frame[int(.500*h):int(.504*h), int(.045*w):int(.085*w)]
            if cv2.inRange(bar, (215, 205, 45), (255, 249, 105)).mean() > 160:
                return "IN_BATTLE"
            hp = read(0, .43, .21, .60, width)
            if (re.search(r"\d{3,7}/\d{3,7}", hp)
                    or re.search(r"\d{3,7}/\d{3,7}", read(.03, .48, .17, .54, width))):
                return "IN_BATTLE"
    return None


def settlement_return(frame: np.ndarray) -> tuple[float, float, float, float] | None:
    """Require the reward tabs and the separate right-side return label."""
    h, w = frame.shape[:2]
    if h < 540 or not 1.75 <= w/h <= 1.81:
        return None
    engine = WinrtOcrEngine()

    def read(left, right, bottom, width):
        crop = frame[int(.69*h):int(bottom*h), int(left*w):int(right*w)]
        scaled = cv2.resize(crop, None, fx=width/w, fy=width/w)
        return compact_text(engine.recognize(scaled).text)

    tabs = read(.40, .64, .76, 2625)
    if not all(label in tabs for label in ("奖励结算", "战场统计", "个人统计")):
        return None
    if any(read(.69, .76, .78, size) == "返回" for size in (2625, 1920, 3400)):
        return (.715, .719, .730, .739)
    return None
