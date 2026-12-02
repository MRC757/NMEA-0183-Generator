# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for NMEA Tool.
Produces a one-folder distribution under dist/NMEA_Tool/.
Run with:  python -m PyInstaller nmea_tool.spec
"""

import sys
from pathlib import Path

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        # Include the resources folder (icons, etc.) if it ever has real files
        ('resources', 'resources'),
        # MIT license notice must accompany distributed copies
        ('LICENSE', '.'),
    ],
    hiddenimports=[
        # PySide6 plugins that PyInstaller sometimes misses
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtWidgets',
        # pyserial
        'serial',
        'serial.tools',
        'serial.tools.list_ports',
        'serial.tools.list_ports_windows',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'numpy',
        'scipy',
        'pandas',
        'PIL',
        'cv2',
        'test',
        'unittest',
        # Unused Qt modules (see _UNUSED_QT below)
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtPdf',
        'PySide6.QtNetwork',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Drop Qt components the app doesn't use: QML/Quick (and the virtual keyboard
# built on them), PDF, and QtNetwork with the TLS / network-information /
# TUIO-touch plugins that depend on it. The app uses QtCore, QtGui and
# QtWidgets only, and does its networking with Python sockets. Saves ~20 MB.
_UNUSED_QT = (
    'qt6quick', 'qt6qml', 'qt6pdf', 'qt6network', 'qt6virtualkeyboard',
    '/qtqml', '/qtquick', '/qtpdf', '/qtnetwork',
    '/plugins/tls/', '/plugins/networkinformation/', 'qtuiotouchplugin',
    '/plugins/imageformats/qpdf', 'qtvirtualkeyboardplugin',
)


def _keep(entry):
    dest = '/' + entry[0].replace(chr(92), '/').lower()   # chr(92) = backslash
    return not any(pattern in dest for pattern in _UNUSED_QT)


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='NMEA_Tool',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # No console window (windowed app)
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='version_info.txt',  # Windows version resource
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='NMEA_Tool',
)
