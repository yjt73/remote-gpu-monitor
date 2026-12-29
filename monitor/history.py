from collections import deque
import time

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget


WINDOW = 120


class LiveCharts(QWidget):
    def __init__(self):
        super().__init__()
        self.samples = deque()
        self.gpu = None
        self.setMinimumHeight(116)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    def sizeHint(self):
        return QSize(0, 90 + 3 * self.fontMetrics().height())

    def refresh(self):
        now = time.monotonic()
        while self.samples and now - self.samples[0][0] > WINDOW:
            self.samples.popleft()
        self.update()

    def record(self, data, interval):
        now = time.monotonic()
        host = (data["cpu"], 100 * (1 - data["available"] / data["ram"]))
        cards = {c["uuid"]: (c["util"], 100 * c["used"] / c["total"]
                             if c["total"] and c["used"] is not None else None)
                 for c in data["cards"]}
        self.samples.append((now, interval, host, cards))
        self.refresh()

    def draw_axes(self, painter, left, width):
        painter.save()
        font = QFont(self.font())
        font.setPixelSize(max(13, self.font().pixelSize() - 2))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        line = metrics.height()
        x = left + 12 + metrics.horizontalAdvance("100%") + 9
        top = self.fontMetrics().height() + 20
        span = left + width - 16 - x
        height = self.height() - top - line - 15
        grid = QColor("#34414e")
        labels = QColor("#a7b9cb")
        step = 25 if height >= 4 * (line + 2) else 50
        for percent in range(0, 101, step):
            y = top + height * (1 - percent / 100)
            painter.setPen(grid)
            painter.drawLine(QPointF(x, y), QPointF(x + span, y))
            painter.setPen(labels)
            painter.drawText(QRectF(left + 8, y - line/2, x - left - 17, line),
                             Qt.AlignRight | Qt.AlignVCenter, f"{percent}%")
        for seconds in range(WINDOW, -1, -30):
            pos = x + span * (1 - seconds / WINDOW)
            painter.setPen(grid)
            painter.drawLine(QPointF(pos, top), QPointF(pos, top + height + 4))
            text = f"{seconds} 秒前" if seconds else "现在"
            text_width = metrics.horizontalAdvance(text) + 4
            start = min(pos - text_width/2, left + width - 8 - text_width)
            painter.setPen(labels)
            painter.drawText(QRectF(start, top + height + 7, text_width, line),
                             Qt.AlignCenter, text)
        painter.restore()
        return QRectF(x, top, span, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        width = (self.width() - 12) / 2
        for panel, names in enumerate((("CPU", "内存"), ("利用率", "显存"))):
            left = panel * (width + 12)
            painter.setPen(QColor("#34414e"))
            painter.setBrush(QColor("#1b232d"))
            painter.drawRoundedRect(QRectF(left, 0, width, self.height()-1), 8, 8)
            plot = self.draw_axes(painter, left, width)
            latest = self.samples[-1] if self.samples else None
            current = latest[2] if latest else None
            if panel and latest:
                current = latest[3].get(self.gpu)
            for index, name in enumerate(names):
                color = QColor(("#44d9d1", "#78a7ff")[index])
                painter.setPen(QPen(color, 2))
                path = QPainterPath()
                last = None
                for stamp, interval, host, cards in self.samples:
                    values = cards.get(self.gpu, (None, None)) if panel else host
                    value = values[index]
                    if value is None or now - stamp > WINDOW:
                        last = None
                        continue
                    point = QPointF(plot.right() - plot.width() * (now - stamp) / WINDOW,
                                    plot.bottom() - plot.height() * value / 100)
                    if last is None or stamp - last > 1.6 * interval:
                        path.moveTo(point)
                        painter.drawPoint(point)
                    else:
                        path.lineTo(point)
                    last = stamp
                painter.drawPath(path)
                value = current[index] if current else None
                text = name + (f"   {value:.1f}%" if value is not None else "   —")
                legend_width = (width - 32) / len(names)
                painter.drawText(QRectF(left + 16 + index * legend_width, 6, legend_width,
                                        self.fontMetrics().height() + 2),
                                 Qt.AlignVCenter, text)
