"""Consistent sections and compatibility hints for Discovery field selectors."""
from PySide6 import QtCore, QtWidgets


FIELD_SECTIONS = ("Metadata", "Clusters", "Manual Groups", "Nearest Neighbors")


def grouped_field_names(names, sections):
    for title in FIELD_SECTIONS:
        fields = [name for name in names if sections.get(name, "Metadata") == title]
        if fields:
            yield title, fields


def first_field_index(combo):
    return next((i for i in range(combo.count()) if combo.itemData(i)
                 and combo.model().item(i).isEnabled()), -1)


def add_field_options(combo, names, labels, sections, *, disabled_reasons=None):
    """Keep every field visible; select only enabled fields, never section headings."""
    initially_empty = combo.count() == 0
    for section_index, (title, fields) in enumerate(grouped_field_names(names, sections)):
        if section_index:
            combo.insertSeparator(combo.count())
        combo.addItem(title)
        heading = combo.model().item(combo.count() - 1)
        heading.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        for name in fields:
            combo.addItem(labels.get(name, name), name)
            item = combo.model().item(combo.count() - 1)
            reason = (disabled_reasons or {}).get(name, "")
            item.setEnabled(not reason)
            item.setToolTip(reason)
    if initially_empty:
        combo.setCurrentIndex(first_field_index(combo))


def add_field_list_heading(list_widget, title):
    heading = QtWidgets.QListWidgetItem(title)
    heading.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
    font = heading.font()
    font.setBold(True)
    heading.setFont(font)
    list_widget.addItem(heading)
