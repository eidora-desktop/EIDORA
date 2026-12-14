"""Typography for the native Model Zoo README preview."""

from PySide6 import QtGui, QtWidgets


_CALLOUT_COLORS = {
    "NOTE": "#539bf5",
    "TIP": "#3da86b",
    "IMPORTANT": "#966bd4",
    "WARNING": "#c98a24",
    "CAUTION": "#df5b5b",
}


def show_model_card(browser: QtWidgets.QTextBrowser, markdown: str) -> None:
    browser.setMarkdown(markdown)
    document = browser.document()
    document.setDocumentMargin(18)
    block = document.begin()
    while block.isValid():
        cursor = QtGui.QTextCursor(block)
        fmt = block.blockFormat()
        level = fmt.headingLevel()
        first_word = block.text().split(maxsplit=1)[:1]
        marker = first_word[0] if first_word else ""
        kind = marker[2:-1] if marker.startswith("[!") and marker.endswith("]") else ""
        if level:
            fmt.setTopMargin(0 if block == document.begin() else 20)
            fmt.setBottomMargin(5)
            cursor.setBlockFormat(fmt)
            heading = QtGui.QTextCharFormat()
            scale = {1: 1.85, 2: 1.4}.get(level, 1.15)
            heading.setFontPointSize(browser.fontInfo().pointSizeF() * scale)
            heading.setFontWeight(QtGui.QFont.Weight.Bold)
            cursor.select(QtGui.QTextCursor.SelectionType.BlockUnderCursor)
            cursor.mergeCharFormat(heading)
        elif (fmt.intProperty(QtGui.QTextFormat.Property.BlockQuoteLevel) == 1
              and kind in _CALLOUT_COLORS
              and not fmt.nonBreakableLines()
              and not block.begin().fragment().charFormat().fontFamilies()):
            block = _format_callout(block, kind)
            continue
        elif cursor.currentFrame() == document.rootFrame() and not fmt.nonBreakableLines():
            fmt.setBottomMargin(4 if cursor.currentList() else 8)
            fmt.setLineHeight(115, QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            cursor.setBlockFormat(fmt)
        block = block.next()
    browser.verticalScrollBar().setValue(0)


def _format_callout(block: QtGui.QTextBlock, kind: str) -> QtGui.QTextBlock:
    """Move the quoted body into a padded cell, retaining its rich text."""
    cursor = QtGui.QTextCursor(block)
    cursor.setPosition(block.position() + len(kind) + 3)
    following = block.next()
    while following.isValid() and following.blockFormat().intProperty(QtGui.QTextFormat.Property.BlockQuoteLevel):
        words = following.text().split(maxsplit=1)
        if words and words[0] in {f"[!{name}]" for name in _CALLOUT_COLORS}:
            break
        following = following.next()
    end = following.position() - 1 if following.isValid() else cursor.document().characterCount() - 1
    while cursor.position() < end and cursor.document().characterAt(cursor.position()).isspace():
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.NextCharacter)
    cursor.setPosition(end, QtGui.QTextCursor.MoveMode.KeepAnchor)
    body = cursor.selection()
    cursor.setPosition(block.position())
    cursor.setPosition(end, QtGui.QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    cursor.setBlockFormat(QtGui.QTextBlockFormat())
    table_format = QtGui.QTextTableFormat()
    table_format.setWidth(QtGui.QTextLength(QtGui.QTextLength.Type.PercentageLength, 100))
    table_format.setBorder(0)
    table_format.setCellSpacing(0)
    table_format.setCellPadding(10)
    table = cursor.insertTable(1, 1, table_format)
    cell = table.cellAt(0, 0)
    cell_format = cell.format().toTableCellFormat()
    accent = QtGui.QColor(_CALLOUT_COLORS[kind])
    background = QtGui.QColor(accent)
    background.setAlpha(48)
    cell_format.setBackground(background)
    cell_format.setLeftBorder(4)
    cell_format.setLeftBorderStyle(QtGui.QTextFrameFormat.BorderStyle.BorderStyle_Solid)
    cell_format.setLeftBorderBrush(accent)
    cell.setFormat(cell_format)
    content = cell.firstCursorPosition()
    label = QtGui.QTextCharFormat()
    label.setFontWeight(QtGui.QFont.Weight.Bold)
    content.insertText(kind.title(), label)
    if not body.isEmpty():
        content.insertBlock(QtGui.QTextBlockFormat(), QtGui.QTextCharFormat())
        content.insertFragment(body)
    return following
