from collections import deque
from datetime import datetime
import time
from typing import NamedTuple

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QToolTip, QWidget


WINDOW = 120


class Sample(NamedTuple):
    stamp: float
    interval: float
    host: tuple
    cards: dict
    time: str
    gap: bool


class LiveCharts(QWidget):
    expired = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.samples = deque()
        self.gpu = None
        self.gpu_index = None
        self.disconnected = False
        self.setMouseTracking(True)
        self.setMinimumHeight(116)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    def sizeHint(self):
        return QSize(0, 90 + 3 * self.fontMetrics().height())

    def refresh(self):
        now = time.monotonic()
        expired = False
        while self.samples and now - self.samples[0].stamp > WINDOW:
            self.samples.popleft()
            expired = True
        if expired:
            self.expired.emit()
        self.update()

    def clear(self):
        self.samples.clear()
        QToolTip.hideText()
        self.expired.emit()
        self.update()

    def record(self, data, interval):
        now = time.monotonic()
        ram, available = data["ram"], data["available"]
        host = (data["cpu"], 100 * (1 - available / ram) if ram and available is not None else None)
        cards = {c["uuid"]: (c["util"], 100 * c["used"] / c["total"]
                             if c["total"] and c["used"] is not None else None, c["used"])
                 for c in data["cards"]}
        # 相邻采集耗时可能不同，较慢的一轮会拉长两次结果之间的间隔。
        previous = self.samples[-1] if self.samples else None
        gap = bool(previous and (self.disconnected or
                                 now - previous.stamp > 1.6 * max(previous.interval, interval)))
        self.samples.append(Sample(now, interval, host, cards, datetime.now().strftime("%H:%M:%S"), gap))
        self.disconnected = False
        self.refresh()

    def statistics(self):
        readings = [s.cards[self.gpu] for s in self.samples if self.gpu in s.cards]
        loads = [r[0] for r in readings if r[0] is not None]
        memory = [r[2] for r in readings if r[2] is not None]
        return (sum(loads) / len(loads) if loads else None, max(memory) if memory else None)

    def plot_rect(self, left, width):
        font = QFont(self.font())
        font.setPixelSize(max(13, self.font().pixelSize() - 2))
        metrics = QFontMetrics(font)
        x = left + 21 + metrics.horizontalAdvance("100%")
        top = self.fontMetrics().height() + 27
        return QRectF(x, top, left + width - 16 - x, self.height() - top - metrics.height() - 15)

    def mouseMoveEvent(self, event):
        width = (self.width() - 16) / 2
        gpu = event.x() < width
        plot = self.plot_rect(0 if gpu else width + 16, width)
        if not self.samples or not plot.contains(QPointF(event.pos())):
            QToolTip.hideText()
            return
        target = time.monotonic() - WINDOW * (plot.right() - event.x()) / plot.width()
        sample = min(self.samples, key=lambda s: abs(s.stamp - target))
        if abs(sample.stamp - target) > max(1, sample.interval / 2):
            QToolTip.hideText()
            return
        readings = sample.cards.get(self.gpu) if gpu else sample.host
        if readings is None:
            QToolTip.hideText()
            return
        names = ("GPU 利用率", "显存") if gpu else ("CPU", "内存")
        parts = [sample.time]
        for name, reading in zip(names, readings):
            parts.append(name + ("  —" if reading is None else f"  {reading:.1f}%"))
        if sample.gap:
            parts.append("采样中断后恢复")
        QToolTip.showText(event.globalPos(), "\n".join(parts), self)

    def leaveEvent(self, event):
        QToolTip.hideText()
        super().leaveEvent(event)

    def draw_axes(self, painter, left, width):
        painter.save()
        font = QFont(self.font())
        font.setPixelSize(max(13, self.font().pixelSize() - 2))
        painter.setFont(font)
        metrics = painter.fontMetrics()
        line = metrics.height()
        plot = self.plot_rect(left, width)
        x, top, span, height = plot.getRect()
        grid = QColor("#2A3544")
        labels = QColor("#8D9EB2")
        for percent in (0, 50, 100):
            y = top + height * (1 - percent / 100)
            painter.setPen(grid)
            painter.drawLine(QPointF(x, y), QPointF(x + span, y))
            painter.setPen(labels)
            painter.drawText(QRectF(left + 8, y - line/2, x - left - 17, line),
                             Qt.AlignRight | Qt.AlignVCenter, f"{percent}%")
        for seconds in range(WINDOW, -1, -30):
            pos = x + span * (1 - seconds / WINDOW)
            painter.setPen(grid)
            painter.drawLine(QPointF(pos, top + height), QPointF(pos, top + height + 4))
            text = f"{seconds} 秒前" if seconds else "现在"
            text_width = metrics.horizontalAdvance(text) + 4
            start = min(pos - text_width/2, left + width - 8 - text_width)
            painter.setPen(labels)
            painter.drawText(QRectF(start, top + height + 7, text_width, line),
                             Qt.AlignCenter, text)
        painter.restore()
        return plot

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        width = (self.width() - 16) / 2
        for panel, names in enumerate((("利用率", "显存"), ("CPU", "内存"))):
            gpu = panel == 0
            left = panel * (width + 16)
            painter.setPen(QColor("#283646"))
            painter.setBrush(QColor("#18222F"))
            painter.drawRoundedRect(QRectF(left, 0, width, self.height()-1), 8, 8)
            painter.setPen(QColor("#E1E9F5"))
            title = "GPU 趋势" if gpu else "主机趋势"
            if gpu and self.gpu_index is not None:
                title = f"GPU {self.gpu_index} 趋势"
            painter.drawText(QRectF(left + 16, 8, width / 2, 24), Qt.AlignVCenter, title)
            plot = self.draw_axes(painter, left, width)
            latest = self.samples[-1] if self.samples else None
            current = latest.host if latest else None
            if gpu and latest:
                current = latest.cards.get(self.gpu)
            painter.setPen(QPen(QColor("#F59E0B"), 1, Qt.DashLine))
            for sample in self.samples:
                if sample.gap:
                    x = plot.right() - plot.width() * (now - sample.stamp) / WINDOW
                    painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            for index, name in enumerate(names):
                color = QColor(("#4ECDC4", "#78a7ff")[index])
                painter.setPen(QPen(color, 2))
                path = QPainterPath()
                last = None
                for sample in self.samples:
                    stamp = sample.stamp
                    values = sample.cards.get(self.gpu, (None, None)) if gpu else sample.host
                    value = values[index]
                    if value is None or now - stamp > WINDOW:
                        last = None
                        continue
                    point = QPointF(plot.right() - plot.width() * (now - stamp) / WINDOW,
                                    plot.bottom() - plot.height() * value / 100)
                    if last is None or sample.gap:
                        path.moveTo(point)
                        painter.drawPoint(point)
                    else:
                        path.lineTo(point)
                    last = stamp
                painter.drawPath(path)
                value = current[index] if current else None
                text = name + (f"  {value:.1f}%" if value is not None else "  —")
                painter.drawText(QRectF(left + width - 218 + index * 104, 8, 100, 24), Qt.AlignVCenter, text)
