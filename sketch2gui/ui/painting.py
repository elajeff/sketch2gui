from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen


def paint_tick(painter: QPainter, box: QRectF) -> None:
    painter.setPen(QPen(QColor("#2563EB"), 2))
    painter.drawPolyline([QPointF(box.left() + box.width() * x, box.top() + box.height() * y)
                          for x, y in ((0.25, 0.5), (0.45, 0.72), (0.78, 0.28))])


def paint_chart(painter: QPainter, rect: QRectF, values: list[float]) -> None:
    """Draw the line chart shown on the canvas and in the preview."""
    left, right = rect.left() + 8, max(rect.left() + 9, rect.right() - 8)
    top, bottom = rect.top() + 8, max(rect.top() + 9, rect.bottom() - 8)
    painter.setPen(QPen(QColor("#E2E8F0"), 1))
    for level in (1, 2, 3):
        y = top + (bottom - top) * level / 4
        painter.drawLine(QPointF(left, y), QPointF(right, y))
    painter.setPen(QPen(QColor("#64748B"), 1.2))
    painter.drawLine(QPointF(left, top), QPointF(left, bottom))
    painter.drawLine(QPointF(left, bottom), QPointF(right, bottom))
    if len(values) < 2:
        painter.setPen(QColor("#64748B"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Add 2+ values in Properties")
        return
    magnitude = max(abs(value) for value in values) or 1.0
    values = [value / magnitude for value in values]
    low, high = min(values), max(values)
    span = high - low or 1.0
    points = [QPointF(left + (right - left) * index / (len(values) - 1),
                      bottom - (value - low) / span * (bottom - top))
              for index, value in enumerate(values)]
    painter.setPen(QPen(QColor("#2563EB"), 2.2))
    painter.drawPolyline(points)
    painter.setBrush(QColor("#2563EB"))
    for point in points:
        painter.drawEllipse(point, 2, 2)
