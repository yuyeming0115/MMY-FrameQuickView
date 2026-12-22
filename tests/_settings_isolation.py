# -*- coding: utf-8 -*-
"""测试用 QSettings 隔离工具（修复 2026-12-22 真实配置被清空事故）。

⚠ Qt6 在 Windows 上的坑（实测）：
    QSettings("组织", "应用") 双参数构造**固定使用 NativeFormat（注册表）**；
    QSettings.setDefaultFormat(QSettings.IniFormat) 与
    QSettings.setPath(QSettings.IniFormat, ...) 对它完全无效
    （fileName() 仍返回 HKCU\\Software\\MMY\\FrameQuickView）。
    因此测试里直接 `QSettings("MMY", "FrameQuickView").clear()` 会清空
    **用户真实配置**（快捷钉固目录、穿戴记忆、布局……全部丢失）。

正确隔离方式：显式 QSettings(str(ini), QSettings.IniFormat)，同时把
src.app.QSettings 的模块级工厂也替换成同一 ini，让 MainWindow 读写同一测试副本。

用法：
    from tests._settings_isolation import isolate_settings
    S = isolate_settings("mXX")   # 建临时 ini + 重定向 src.app.QSettings
    settings = S()                # 用于断言/清空，只动临时 ini
    win = MainWindow()            # 也只读写临时 ini
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings


def isolate_settings(tag: str = "fqv_test"):
    """建独立临时 ini，并把 src.app.QSettings 重定向过去，返回 S() 工厂。"""
    import src.app as appmod

    root = Path(tempfile.mkdtemp(prefix=f"{tag}_"))
    ini = root / "settings.ini"

    def factory(*_args, **_kwargs):
        return QSettings(str(ini), QSettings.IniFormat)

    appmod.QSettings = factory
    return factory
