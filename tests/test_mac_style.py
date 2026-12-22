"""mac_style.py: 暗い配色の仕上げ (Fusion + 色の組 + 追加のスタイルシート)。"""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt5 import QtCore, QtGui, QtWidgets

import mac_style


@pytest.fixture
def restore_app_theme(qapp):
    """アプリ全体の見た目を変えるテストのあとで元に戻す (他のテストに持ち込まない)。"""
    sheet, palette = qapp.styleSheet(), QtGui.QPalette(qapp.palette())
    style = qapp.style().objectName() or None
    prop = qapp.property(mac_style.THEME_PROPERTY)
    yield
    qapp.setStyleSheet(sheet)
    base = QtWidgets.QStyleFactory.create(style) if style else None
    if base is not None:
        qapp.setStyle(base)
    qapp.setPalette(palette)
    qapp.setProperty(mac_style.THEME_PROPERTY, prop)


@pytest.fixture
def qt_warnings():
    """Qt の警告 (スタイルシートを読めないときなど) を集める。"""
    messages = []

    def handler(mode, _context, message):
        if mode != QtCore.QtDebugMsg:
            messages.append(message)

    previous = QtCore.qInstallMessageHandler(handler)
    yield messages
    QtCore.qInstallMessageHandler(previous)


def test_write_icons_makes_every_image(qapp, tmp_path):
    icons = mac_style.write_icons(tmp_path / "theme")
    assert set(icons) == set(mac_style.ICONS)
    for name, path in icons.items():
        folder = tmp_path / "theme"
        assert path == (folder / f"{name}.png").as_posix()
        for suffix, scale in (("", 1), ("@2x", 2)):
            image = QtGui.QImage(str(folder / f"{name}{suffix}.png"))
            shape = mac_style.ICONS[name][0]
            assert image.width() == mac_style.ICON_SIZE[shape] * scale
            # 透明なだけの画像ではない
            assert any(image.pixelColor(x, y).alpha() > 0
                       for x in range(image.width()) for y in range(image.height()))


def test_write_icons_failure_falls_back(qapp, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert mac_style.write_icons(blocker / "theme") is None
    sheet = mac_style.extra_qss(None)
    assert "url(" not in sheet
    assert "QCheckBox::indicator" in sheet           # 枠は画像なしでも出る


def test_extra_qss_fills_every_placeholder(qapp, tmp_path, qt_warnings):
    icons = mac_style.write_icons(tmp_path)
    sheet = mac_style.extra_qss(icons)
    for name in mac_style.ICONS:
        assert "{" + name + "}" not in sheet
    assert f'url("{icons["up_dim"]}")' in sheet
    assert f'url("{icons["up"]}")' in sheet
    # QSS として読めるか (読めないと Qt は警告を出してシート全体を捨てる)
    for probe in (QtWidgets.QCheckBox(), QtWidgets.QSpinBox(), QtWidgets.QPushButton()):
        probe.setStyleSheet(sheet)
        probe.ensurePolished()
    assert not [m for m in qt_warnings if "stylesheet" in m.lower()], qt_warnings


def test_apply_app_theme_is_idempotent(qapp, tmp_path, restore_app_theme):
    base = "QWidget { background:#15171c; }"
    qapp.setStyleSheet(base)
    assert mac_style.apply_app_theme(qapp, tmp_path)
    assert mac_style.apply_app_theme(qapp, tmp_path)
    sheet = qapp.styleSheet()
    assert sheet.startswith(base)                    # 元コードのシートは残す
    assert sheet.count(mac_style._MARKER) == 1
    assert qapp.property(mac_style.THEME_PROPERTY).lower() == "fusion"
    pal = qapp.palette()
    # 一覧の 1 行おきの行が白くならない
    assert pal.color(QtGui.QPalette.AlternateBase).lightness() < 60
    assert pal.color(QtGui.QPalette.Base).lightness() < 60


def _fake_window():
    merge = SimpleNamespace(
        merge_btn=QtWidgets.QPushButton("merge"),
        export_btn=QtWidgets.QPushButton("stl"),
        export_dicom_btn=QtWidgets.QPushButton("dicom"),
        opt_box=QtWidgets.QGroupBox("options"))
    merge.opt_box.setCheckable(True)
    merge.opt_box.setChecked(False)
    return SimpleNamespace(merge_panel=merge)


def test_mark_primary_buttons(qapp):
    window = _fake_window()
    assert mac_style.mark_primary_buttons(window) == 3
    assert window.merge_panel.merge_btn.property("primary") is True
    # 元コードの作りが変わってボタンが無くても落ちない
    assert mac_style.mark_primary_buttons(SimpleNamespace()) == 0


def test_hide_collapsed_frame_follows_checkbox(qapp):
    window = _fake_window()
    box = window.merge_panel.opt_box
    assert mac_style.hide_collapsed_frame(window)
    assert box.property("collapsed") is True
    box.setChecked(True)
    assert box.property("collapsed") is False
    box.setChecked(False)
    assert box.property("collapsed") is True
    assert not mac_style.hide_collapsed_frame(SimpleNamespace())


def test_icon_key_is_the_same_every_launch(qapp, tmp_path):
    code = "import mac_style; print(mac_style.icon_key())"
    keys = {subprocess.run([sys.executable, "-c", code], cwd=Path(mac_style.__file__).parent,
                           env=dict(os.environ, PYTHONHASHSEED=seed), capture_output=True,
                           text=True, check=True).stdout for seed in ("1", "2")}
    assert keys == {mac_style.icon_key() + "\n"}
    icons = mac_style.write_icons(tmp_path)
    png = Path(next(iter(icons.values())))
    written = png.stat().st_mtime_ns
    assert mac_style.write_icons(tmp_path) == icons and png.stat().st_mtime_ns == written


def test_icons_mixed_with_another_version_are_redrawn(qapp, tmp_path):
    # 絵の違う版が同時に描くと、両方の印が残って絵が混ざっていることがある
    icons = mac_style.write_icons(tmp_path)
    check = tmp_path / "check.png"
    check.write_bytes(b"not the current drawing")
    (tmp_path / ".icons-0123456789ab").touch()
    assert mac_style.write_icons(tmp_path) == icons
    assert not QtGui.QImage(str(check)).isNull()
    assert not (tmp_path / ".icons-0123456789ab").exists()


def test_icon_cleanup_only_removes_generated_files(qapp, tmp_path):
    notes = tmp_path / ".icons-notes"
    notes.write_text("keep")
    stale = tmp_path / ".icons-0123456789ab"
    stale.touch()
    unmarked = tmp_path / "0123456789ab"
    unmarked.mkdir()
    empty = tmp_path / "0123456789ae"
    empty.mkdir()
    old, mixed = tmp_path / "0123456789ac", tmp_path / "0123456789ad"
    for folder in (old, mixed):
        folder.mkdir()
        (folder / ".done").touch()
        (folder / "check@2x.png").touch()
    for folder in (unmarked, mixed):
        (folder / "unrelated.txt").write_text("keep")
    assert mac_style.write_icons(tmp_path)
    assert notes.read_text() == "keep" and empty.is_dir()
    assert not stale.exists() and not old.exists()
    for folder in (unmarked, mixed):
        assert list(folder.iterdir()) == [folder / "unrelated.txt"]
        assert (folder / "unrelated.txt").read_text() == "keep"


@pytest.mark.parametrize("during_cleanup", [True, False])
def test_interleaved_icon_rebuilds(qapp, tmp_path, monkeypatch, during_cleanup):
    stale = tmp_path / ".icons-0123456789ab"
    stale.touch()
    unlink, replace = Path.unlink, os.replace
    published = []

    def rebuild():
        # 片方を止めて別のプロセスで最後まで描く
        code = ("import mac_style, sys; "
                "assert mac_style.write_icons(sys.argv[1]) is not None")
        subprocess.run([sys.executable, "-c", code, str(tmp_path)],
                       cwd=Path(mac_style.__file__).parent, check=True, timeout=30)

    def remove(path, *args, **kwargs):
        if during_cleanup and path == stale:
            rebuild()
        return unlink(path, *args, **kwargs)

    def publish(src, dst):
        if not during_cleanup and not published:
            rebuild()
            published.append(Path(dst).name)
            raise PermissionError("別の起動が置き換え中")     # Windows の一時的な拒否
        assert Path(src).parent == tmp_path and Path(src) != Path(dst)
        published.append(Path(dst).name)
        replace(src, dst)

    monkeypatch.setattr(Path, "unlink", remove)
    monkeypatch.setattr(os, "replace", publish)
    assert mac_style.write_icons(tmp_path) is not None
    assert not stale.exists()
    stamp = f".icons-{mac_style.icon_key()}"
    pngs = {f"{name}{suffix}.png" for name in mac_style.ICONS for suffix in ("", "@2x")}
    assert {p.name for p in tmp_path.iterdir()} == pngs | {stamp}
    assert all(not QtGui.QImage(str(tmp_path / name)).isNull() for name in pngs)
    assert stamp in published                          # 掃除した側も最後まで描いて印を置く
    if not during_cleanup:
        assert published[0] == published[1]            # 拒まれた置き換えをやり直した
        assert published[-1] == stamp and set(published[:-1]) == pngs
