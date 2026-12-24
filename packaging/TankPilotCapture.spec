# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir --noconsole spec for standalone TankPilot Capture tool."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT_DIR = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT_DIR / "assets" / "icons" / "tankpilot.ico"
ENTRY_SCRIPT = ROOT_DIR / "tankpilot" / "capture_tool" / "main.py"

PROHIBITED_EXCLUDES = [
    "YOLO",
    "ultralytics",
    "onnxruntime",
    "onnx",
    "torch",
    "torchvision",
    "torchaudio",
    "cuda",
    "pycuda",
    "cupy",
    "tensorrt",
    "tensorflow",
    "keras",
    "transformers",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
]

hidden_imports = sorted(
    set(
        collect_submodules("tankpilot.core")
        + collect_submodules("tankpilot.capture")
        + collect_submodules("tankpilot.capture_tool")
        + collect_submodules("winrt")
        + collect_submodules("cryptography")
        + [
            "PySide6.QtCore",
            "PySide6.QtGui",
            "PySide6.QtWidgets",
            "PySide6.QtSvg",
            "shiboken6",
            "cv2",
            "numpy",
            "cryptography",
            "psutil",
        ]
    )
)

datas = [
    (str(ROOT_DIR / "assets" / "CAPTURE_CHECKLIST.md"), "assets"),
    (str(ROOT_DIR / "assets" / "icons"), "assets/icons"),
]
datas += collect_data_files("winrt", includes=["**/*.pywinrt"])

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=PROHIBITED_EXCLUDES,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TankPilotCapture",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TankPilotCapture",
)
