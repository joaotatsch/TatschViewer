# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

block_cipher = None
root_dir = Path(".").resolve()

datas = []
if (root_dir / "assets").exists():
    datas.append(("assets", "assets"))
if (root_dir / "icones").exists():
    datas.append(("icones", "icones"))

# Se você tiver um ícone .icns para macOS, coloque em icones/tatschviewer.icns
icns_path = root_dir / "icones" / "tatschviewer.icns"
icon_file = str(icns_path) if icns_path.exists() else None

hiddenimports = [
    "vtkmodules",
    "vtkmodules.all",
    "vtkmodules.qt.QVTKRenderWindowInteractor",
    "vtkmodules.util",
    "vtkmodules.util.numpy_support",
    "SimpleITK",
    "pydicom",
    "pydicom.encoders",
    "pydicom.encoders.gdcm",
    "pydicom.encoders.pylibjpeg",
    "numpy",
]

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
    "PIL",
    "cv2",
    "torch",
    "tensorflow",
    "pytest",
    "mypy",
]

a = Analysis(
    ["main.py"],
    pathex=[str(root_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TatschViewer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX no macOS pode corromper assinaturas Mach-O
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,  # Gera nativo para a arquitetura do runner (arm64 no macos-latest)
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="TatschViewer",
)

app = BUNDLE(
    coll,
    name="TatschViewer.app",
    icon=icon_file,
    bundle_identifier="br.com.joaotatsch.tatschviewer",
    info_plist={
        "CFBundleName": "TatschViewer",
        "CFBundleDisplayName": "TatschViewer",
        "CFBundleShortVersionString": "2.0.0",
        "CFBundleVersion": "2.0.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
        "NSHumanReadableCopyright": "© 2026 João Tatsch. MIT License.",
    },
)
