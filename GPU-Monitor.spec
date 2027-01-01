# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import ssl

ssl_policy = Path(ssl.__file__).with_name('codex-rejected-cas.pem')
ssl_data = [(str(ssl_policy), '.')] if ssl_policy.is_file() else []


a = Analysis(
    ['monitor/app.py'],
    pathex=[],
    binaries=[],
    datas=[('monitor/probe.py', '.'), ('monitor/gpu-monitor.ico', '.')] + ssl_data,
    hiddenimports=['win32ctypes.core.cffi._authentication', 'win32ctypes.core.ctypes._authentication'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'numpy', 'pandas', 'IPython'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='GPU-Monitor',
    icon='monitor/gpu-monitor.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='GPU-Monitor',
)
