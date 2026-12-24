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
