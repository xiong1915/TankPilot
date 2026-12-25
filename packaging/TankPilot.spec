# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir --noconsole spec for TankPilot desktop client."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT_DIR = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT_DIR / "assets" / "icons" / "tankpilot.ico"
ENTRY_SCRIPT = ROOT_DIR / "tankpilot" / "ui" / "app.py"
HELPER_EXE = ROOT_DIR / "dist" / "TankPilotUpdateHelper.exe"

if not HELPER_EXE.exists():
    raise FileNotFoundError(
        f"TankPilotUpdateHelper.exe not found at {HELPER_EXE}. "
        "Build TankPilotUpdateHelper.spec first."
    )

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
        collect_submodules("tankpilot")
        + collect_submodules("tankpilot.ui.pages")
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
            "httpx",
            "httpcore",
            "h11",
            "anyio",
            "certifi",
            "idna",
        ]
    )
)

datas = [
    (str(ROOT_DIR / "assets" / "TERMS_DEFAULT.md"), "assets"),
    (str(ROOT_DIR / "assets" / "CAPTURE_CHECKLIST.md"), "assets"),
    (str(ROOT_DIR / "assets" / "public_keys_dev.json"), "assets"),
    (str(ROOT_DIR / "assets" / "icons"), "assets/icons"),
    (str(ROOT_DIR / "assets" / "templates"), "assets/templates"),
]
PROD_PUBLIC_KEYS = ROOT_DIR / "assets" / "public_keys_prod.json"
if PROD_PUBLIC_KEYS.is_file():
    datas.append((str(PROD_PUBLIC_KEYS), "assets"))
datas += collect_data_files("winrt", includes=["**/*.pywinrt"])
datas += collect_data_files("certifi")

binaries = [
    (str(HELPER_EXE), "."),
]

a = Analysis(
    [str(ENTRY_SCRIPT)],
    pathex=[str(ROOT_DIR)],
    binaries=binaries,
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
    name="TankPilot",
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
    name="TankPilot",
)
