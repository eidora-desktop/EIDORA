from __future__ import annotations

import sys

from PySide6 import QtCore, QtWidgets
from shared.diagnostics.service import record_failure


def show_error(parent: QtWidgets.QWidget | None, title: str, message: str) -> None:
    error = sys.exception()
    guidance = record_failure(title, error if error is not None else message)
    dialog = QtWidgets.QMessageBox()
    dialog.setWindowTitle(title)
    dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    dialog.setIcon(QtWidgets.QMessageBox.Icon.Critical)
    summary = "Could not " + title.removesuffix(" Failed").lower() if title.endswith(" Failed") else title
    dialog.setText(summary)
    if guidance:
        dialog.setInformativeText(guidance)
    if (error is None or isinstance(error, ValueError)) and len(str(message)) <= 160 and "\n" not in str(message) and not guidance:
        dialog.setInformativeText(str(message))
    else:
        dialog.setDetailedText(str(message))
    dialog.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
    dialog.exec()


def show_info(parent: QtWidgets.QWidget | None, title: str, message: str) -> None:
    QtWidgets.QMessageBox.information(parent, title, message)



def confirm_action(parent, title, message, buttons=None, default=None, *, warning=False):
    """Keep existing return codes while naming the action and safe alternative."""
    standard = QtWidgets.QMessageBox.StandardButton
    buttons = buttons or (standard.Yes | standard.No)
    cancel = standard.Cancel if buttons & standard.Cancel else standard.No
    action = {
        "Create MET Example": "Download Example",
        "Relocate Storage": "Copy and Use Folder",
        "Remove Downloaded Resources": "Remove Resources",
        "Replace original vector data": "Replace Vectors",
        "Reset General Settings": "Reset Settings",
    }.get(title, title)
    dialog = QtWidgets.QMessageBox()
    dialog.setWindowTitle(title)
    dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    dialog.setIcon(QtWidgets.QMessageBox.Icon.Warning if warning else QtWidgets.QMessageBox.Icon.Question)
    dialog.setText(message)
    dialog.setStandardButtons(buttons)
    accept = standard.Yes if buttons & standard.Yes else standard.Reset
    dialog.button(accept).setText(action)
    dialog.button(cancel).setText("Cancel")
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    return dialog.exec()


def confirm_warning(parent, title, message, buttons=None, default=None):
    return confirm_action(parent, title, message, buttons, default, warning=True)
