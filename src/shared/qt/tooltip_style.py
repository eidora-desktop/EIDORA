"""Consistent timing for Qt interface tooltips, separate from canvas previews."""
from PySide6 import QtWidgets


INTERFACE_TOOLTIP_DELAY_MS = 1000


class InterfaceTooltipStyle(QtWidgets.QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QtWidgets.QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return INTERFACE_TOOLTIP_DELAY_MS
        if hint == QtWidgets.QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            # Require the full delay when moving between controls too.
            return 0
        return super().styleHint(hint, option, widget, returnData)
