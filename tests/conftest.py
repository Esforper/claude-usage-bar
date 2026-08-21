from __future__ import annotations

import os

import pytest

# Must be set before the first QApplication so the UI tests need no desktop.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
