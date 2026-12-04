"""Display-only units; the figure and measurement solver still exchange pixels."""
from PySide6 import QtCore, QtWidgets

from FiguresArea.measurements import FONT_SIZES, MM_SIZES


class SettingsUnits:
    def __init__(self):
        self.dimensions = 'px'
        self.fonts = 'px'

    def factor(self, key, dpi):
        unit = self.fonts if key in FONT_SIZES else self.dimensions if key in MM_SIZES else 'px'
        return {'px': 1., 'mm': dpi / 25.4, 'in': dpi, 'pt': dpi / 72}[unit]

    def change(self, kind, unit, widgets, dpi):
        keys = FONT_SIZES if kind == 'fonts' else MM_SIZES
        previous = {key: (widget.value() * self.factor(key, dpi),
                          widget.minimum() * self.factor(key, dpi), widget.maximum() * self.factor(key, dpi))
                    for key, widget in widgets.items() if key in keys and isinstance(widget, QtWidgets.QDoubleSpinBox)}
        setattr(self, kind, unit)
        for key, (value, minimum, maximum) in previous.items():
            widget = widgets[key]
            with QtCore.QSignalBlocker(widget):
                factor = self.factor(key, dpi)
                widget.setDecimals(0 if unit == 'px' else 3)
                widget.setRange(minimum / factor, maximum / factor)
                widget.setSingleStep(1 if unit in {'px', 'pt'} else .1)
                widget.setSuffix(' ' + unit)
                widget.setValue(value / factor)
