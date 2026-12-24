# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onefile --noconsole spec for TankPilotUpdateHelper.exe."""

from pathlib import Path

ROOT_DIR = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT_DIR / "assets" / "icons" / "tankpilot.ico"
ENTRY_SCRIPT = ROOT_DIR / "tankpilot" / "licensing" / "update_helper.py"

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
    "PySide6",
    "shiboken6",
    "cv2",
    "numpy",
    "winrt",
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
]

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(ROOT_DIR)],
    binaries=[],
    datas=[],
    hiddenimports=["psutil"],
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
    a.binaries,
    a.datas,
    [],
    name="TankPilotUpdateHelper",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)
