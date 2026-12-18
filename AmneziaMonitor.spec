# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: один файл dist\AmneziaMonitor.exe (без консоли, значок в трее).
# Сборка: powershell -ExecutionPolicy Bypass -File build_exe.ps1
import os
from PyInstaller.utils.hooks import collect_submodules

ROOT = SPECPATH
# Готовый многоразмерный .ico (16…256). Если файла нет — собираем из мастер-PNG.
icon_path = os.path.join(ROOT, "assets", "brand", "AmneziaMonitor.ico")
if not os.path.isfile(icon_path):
    try:
        from PIL import Image
        master = Image.open(os.path.join(ROOT, "assets", "brand", "icon-1024.png")).convert("RGBA")
        os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
        icon_path = os.path.join(ROOT, "build", "AmneziaMonitor.ico")
        master.save(icon_path, format="ICO", sizes=[
            (16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256),
        ])
    except Exception as e:  # без значка .exe всё равно соберётся
        print("WARNING: icon not generated:", e)
        icon_path = None

hidden = [
    "amnezia_monitor", "app_main", "app_settings", "app_window", "hostkeys", "secrets_store", "dashboard", "dashboard_api", "dns_setup", "blockcheck", "updater", "version",
    "theme", "cascade", "demo_data", "yaml", "requests", "pystray._win32", "PIL.Image", "PIL.ImageDraw",
    "webview", "webview.platforms.winforms", "webview.platforms.edgechromium",
    "clr", "clr_loader", "pythonnet",
] + collect_submodules("paramiko")

wv_datas, wv_bins = [], []
try:
    from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs
    from pathlib import Path
    wv_datas += collect_data_files("webview", subdir="lib")
    wv_bins += collect_dynamic_libs("webview")
    import webview
    lib = Path(webview.__file__).resolve().parent / "lib"
    native = lib / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll"
    if native.is_file():
        wv_datas.append((str(native), "win-x64"))
    for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll",
                 "WebBrowserInterop.x64.dll"):
        found = lib / name
        if found.is_file():
            wv_datas.append((str(found), "webview/lib"))
except Exception as e:
    print("WARNING: webview files not collected:", e)

a = Analysis(
    [os.path.join(ROOT, "app_main.py")],
    pathex=[ROOT],
    binaries=wv_bins,
    datas=[
        (os.path.join(ROOT, "dashboard.html"), "."),
        # оформление: героини (webp) и флаги (svg, flag-icons, MIT) — /theme/... в панели
        (os.path.join(ROOT, "theme_assets", "heroines"), os.path.join("theme_assets", "heroines")),
        (os.path.join(ROOT, "theme_assets", "flags"), os.path.join("theme_assets", "flags")),
        (os.path.join(ROOT, "theme_assets", "backgrounds"), os.path.join("theme_assets", "backgrounds")),
        (os.path.join(ROOT, "deploy", "amnezia-dns-log-cleanup.sh"), "deploy"),
        (os.path.join(ROOT, "deploy", "amnezia-dns-log-cleanup.service"), "deploy"),
        (os.path.join(ROOT, "deploy", "amnezia-dns-log-cleanup.timer"), "deploy"),
        # трей читает icon-1024.png, панель — icon-128.png и favicon.ico
        (os.path.join(ROOT, "assets", "brand", "icon-1024.png"), os.path.join("assets", "brand")),
        (os.path.join(ROOT, "assets", "brand", "icon-128.png"), os.path.join("assets", "brand")),
        (os.path.join(ROOT, "assets", "brand", "favicon.ico"), os.path.join("assets", "brand")),
    ] + wv_datas,
    hiddenimports=hidden,
    excludes=["tkinter", "IPython", "matplotlib", "numpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AmneziaMonitor",
    debug=False,
    strip=False,
    upx=False,          # UPX чаще вызывает ложные срабатывания антивирусов
    console=False,      # окно консоли не нужно: управление через значок в трее и веб-панель
    icon=icon_path,
    runtime_tmpdir=None,
)
