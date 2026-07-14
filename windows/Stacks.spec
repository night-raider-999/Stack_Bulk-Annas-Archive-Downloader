# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all, collect_submodules

webview_datas, webview_binaries, webview_hidden = collect_all("webview")
hiddenimports = collect_submodules("stacks") + webview_hidden + [
    "clr",
    "webview.platforms.edgechromium",
]

a = Analysis(
    ["../src/stacks/windows.py"],
    pathex=["../src"],
    binaries=webview_binaries,
    datas=webview_datas + [
        ("../web", "web"),
        ("../files", "files"),
        ("../VERSION", "."),
        ("../LICENSE", "."),
        ("../THIRD_PARTY_NOTICES.md", "."),
        ("../.build-helpers/aria2", "helpers/aria2"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["gunicorn"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Stacks",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon="stacks.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="Stacks",
)
