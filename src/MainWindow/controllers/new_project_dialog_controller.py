from pathlib import Path

from PySide6 import QtWidgets

from project.service import ProjectService
from shared.naming import name_error
from shared.qt.ui_loader import load_ui


def choose_new_project(service: ProjectService) -> tuple[str, Path] | None:
    dialog = load_ui("MainWindow", "ui/new_project.ui", None)
    name = dialog.findChild(QtWidgets.QLineEdit, "edit_name")
    warning = dialog.findChild(QtWidgets.QLabel, "label_name_error")
    location = dialog.findChild(QtWidgets.QLineEdit, "edit_location")
    destination = dialog.findChild(QtWidgets.QLabel, "label_destination")
    browse = dialog.findChild(QtWidgets.QPushButton, "button_browse")
    buttons = dialog.findChild(QtWidgets.QDialogButtonBox, "buttons")
    buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Create")
    location.setText(str(service.workspace_root))
    known_names = [project.name for project in service.list_known_projects()]

    def refresh():
        path = service.available_project_path(name.text(), parent=Path(location.text()))
        destination.setText(f"Project folder: {path}")
        error = name_error(name.text(), known_names, normalize=lambda value: service.normalize_name(value).casefold())
        if not error and (Path(location.text()) / service.normalize_name(name.text())).exists():
            error = "This name already exists."
        warning.setText(error)
        warning.setVisible(bool(error))
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(not error)
        return not error

    def accept():
        if refresh():
            dialog.accept()

    def choose():
        folder = QtWidgets.QFileDialog.getExistingDirectory(dialog, "Project Location", location.text())
        if folder:
            location.setText(folder)
            refresh()

    connections = [(name.textChanged, refresh), (browse.clicked, choose),
                   (buttons.accepted, accept), (buttons.rejected, dialog.reject)]
    for signal, slot in connections:
        signal.connect(slot)
    refresh()
    try:
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            return name.text(), Path(location.text())
        return None
    finally:
        for signal, slot in connections:
            signal.disconnect(slot)
