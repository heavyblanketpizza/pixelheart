"""Shared event processing and cleanup for Qt tests."""

import time
import unittest

from PySide6.QtCore import QCoreApplication, QEvent


class QtTestCase(unittest.TestCase):
    gui_timeout_seconds = 3

    def wait_until(self, predicate, message="Background GUI operation did not finish"):
        deadline = time.monotonic() + self.gui_timeout_seconds
        while True:
            QCoreApplication.processEvents()
            if predicate():
                return
            if time.monotonic() >= deadline:
                self.fail(message)
            time.sleep(0.005)

    def doCleanups(self):
        try:
            return super().doCleanups()
        finally:

            from meetcute.game_connection import reset_game_connection
            reset_game_connection()




            if QCoreApplication.instance() is not None:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
