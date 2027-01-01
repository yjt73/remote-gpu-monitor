import ctypes
import html
import re
from pathlib import Path
import sys
import tempfile
import threading
import time
import winreg
from dataclasses import replace
from datetime import datetime
from http.client import HTTPException
from ipaddress import ip_address

from PyQt5.QtCore import Qt, QEvent, QProcess, QRect, QSize, QTimer, QUrl, pyqtSignal, QObject
from PyQt5.QtGui import QColor, QDesktopServices, QIcon, QPainter
from PyQt5.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QDialog,
    QFormLayout, QGraphicsOpacityEffect, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
    QMessageBox, QPlainTextEdit, QSizePolicy, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate,
    QListWidget, QListWidgetItem, QProgressBar, QTableWidget, QTableWidgetItem, QAbstractItemView)
import paramiko
import collector
import local_gpu
import updates
from history import LiveCharts


class TitleBarTheme(QObject):
    def eventFilter(self, widget, event):
        if (event.type() == QEvent.Show and isinstance(widget, (Dashboard, QDialog))
                and widget.isWindow()):
            hwnd = ctypes.c_void_p(int(widget.winId()))
            # Windows 11 的标题栏颜色使用 COLORREF (BGR)，旧系统回退到深色模式。
            for attribute, value in ((20, 1), (35, 0x1D1510), (36, 0xF0E8E2)):
                color = ctypes.c_uint(value)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(color), ctypes.sizeof(color))
        return False


class Feed(QObject):
    ready = pyqtSignal(dict, float)
    failed = pyqtSignal(str)

    def __init__(self, host, client=None):
        super().__init__()
        self.host = host
        self.client = client
        self.interval = 5
        self.wake = threading.Event()
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.wake.set()

    def run(self):
        while not self.stopped:
            self.wake.clear()
            start = time.monotonic()
            try:
                if self.host is None:
                    data = local_gpu.collect()
                else:
                    if self.client is None:
                        self.client = collector.connect(self.host)
                    data = collector.snapshot(self.client, self.host)
                elapsed = time.monotonic() - start
                delay = max(0.1, self.interval - elapsed)
                self.ready.emit(data, elapsed + delay)
            except Exception as exc:
                if self.client:
                    self.client.close()
                    self.client = None
                if isinstance(exc, paramiko.AuthenticationException):
                    message = "认证失败，请检查连接设置"
                elif isinstance(exc, paramiko.BadHostKeyException):
                    message = "服务器身份已变化，请核对主机密钥"
                elif self.host is not None and getattr(exc, "winerror", None) == 5:
                    message = "无法读取 Windows 凭据，请在桌面直接打开"
                else:
                    message = str(exc)[:100] or "连接失败"
                self.failed.emit(message)
                delay = 60 if isinstance(exc, (ValueError, paramiko.AuthenticationException)) else 10
            self.wake.wait(delay)
        if self.client:
            self.client.close()


def label(text, style=""):
    item = QLabel(text)
    item.setTextFormat(Qt.PlainText)
    item.setStyleSheet(style)
    return item


def value(number, unit, decimals=0):
    return "—" if number is None else f"{number:.{decimals}f}{unit}"


def memory(used, total):
    used_text = value(used / 1024 if used is not None else None, "", 1)
    total_text = value(total / 1024 if total is not None else None, "", 1)
    free = (total - used) / 1024 if total and used is not None and 0 <= used <= total else None
    return f"{used_text} / {total_text} GiB", value(free, " GiB", 1)


class ConnectionDialog(QDialog):
    completed = pyqtSignal(object, object, object)

    def __init__(self, parent, host=None):
        super().__init__(parent)
        self.previous = host
        self.connection = None
        self.setWindowTitle("连接设置" if host else "添加服务器")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(12)
        self.name = QLineEdit(host.name if host else "")
        self.name.setMaxLength(32)
        self.name.setPlaceholderText("可选，默认使用 IP 地址")
        self.address = QLineEdit(host.address if host else "")
        self.address.setPlaceholderText("IPv4 或 IPv6")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(host.port if host else 22)
        self.user = QLineEdit(host.user if host else "")
        self.user.setMaxLength(128)
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setPlaceholderText("留空使用该账号已保存的密码")
        form.addRow("服务器名称", self.name)
        form.addRow("IP 地址", self.address)
        form.addRow("SSH 端口", self.port)
        form.addRow("用户名", self.user)
        form.addRow("密码", self.secret)
        self.status = label("首次使用新账号时，请输入密码。")
        self.status.setWordWrap(True)
        form.addRow(self.status)
        actions = QHBoxLayout()
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        self.submit = QPushButton("连接并保存")
        self.submit.setDefault(True)
        self.submit.clicked.connect(self.connect_account)
        actions.addStretch()
        actions.addWidget(self.cancel)
        actions.addWidget(self.submit)
        form.addRow(actions)
        self.completed.connect(self.result_received)
        self.address.setFocus()

    def connect_account(self):
        user = self.user.text().strip()
        if not user or any(c.isspace() for c in user):
            self.status.setText("请输入有效的用户名。")
            return
        try:
            address = str(ip_address(self.address.text().strip()))
        except ValueError:
            self.status.setText("请输入有效的 IP 地址。")
            return
        try:
            host = collector.configure(self.name.text().strip() or address, address,
                                       self.port.value(), user, self.previous)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.start_connection(host)

    def start_connection(self, host):
        self.status.setText("正在验证账号并读取服务器数据…")
        self.setEnabled(False)
        threading.Thread(target=self.verify, args=(host, self.secret.text()), daemon=True).start()

    def verify(self, host, secret):
        client = None
        try:
            client = collector.connect(host, secret or None)
            data = collector.snapshot(client, host)
            collector.save_account(host, self.previous, secret)
        except Exception as exc:
            if client:
                client.close()
            self.completed.emit(host, None, exc)
        else:
            self.completed.emit(host, client, data)

    def reject(self):
        if self.isEnabled():
            super().reject()

    def result_received(self, host, client, result):
        self.setEnabled(True)
        if client:
            self.connection = (host, client, result)
            self.accept()
        elif isinstance(result, collector.UnknownKey) and not host.key:
            question = f"{host.endpoint}\n{result.key.split()[0]}\n{result.fingerprint}\n\n确认信任这台服务器并继续连接？"
            if QMessageBox.question(self, "首次连接 · 核对 SSH 指纹", question,
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.start_connection(replace(host, key=result.key))
            else:
                self.status.setText("已取消连接。")
        elif isinstance(result, paramiko.AuthenticationException):
            self.status.setText("登录失败，请检查用户名和密码。")
            self.secret.selectAll()
            self.secret.setFocus()
        elif isinstance(result, (paramiko.BadHostKeyException, collector.UnknownKey)):
            self.status.setText("服务器身份已变化，请核对 SSH 主机密钥。")
        else:
            self.status.setText(str(result)[:160] or "连接失败，请重试。")


class LoadBars(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        percent = index.data(Qt.UserRole)
        if percent is None:
            return
        rect = option.rect.adjusted(12, option.rect.height()-8, -12, -5)
        painter.fillRect(rect, QColor("#3b4856"))
        rect.setWidth(round(rect.width() * min(100, max(0, percent)) / 100))
        painter.fillRect(rect, QColor("#F59E0B" if percent >= 90 else "#4ECDC4"))


class MetricsTable(QTableWidget):
    def __init__(self, headers, widths):
        super().__init__(0, len(headers))
        self.widths = widths
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.horizontalHeader().setStretchLastSection(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def fit_columns(self):
        scale = self.viewport().width() / sum(width for col, width in enumerate(self.widths)
                                              if not self.isColumnHidden(col))
        for col, width in enumerate(self.widths[:-1]):
            if not self.isColumnHidden(col):
                self.setColumnWidth(col, int(width * scale))


def cell(view, row, col, text, percent=None, warning=False):
    item = view.item(row, col)
    if item is None:
        item = QTableWidgetItem()
        item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignLeft if col == 0 else Qt.AlignCenter))
        view.setItem(row, col, item)
    item.setText(text)
    item.setToolTip(html.escape(text))
    item.setData(Qt.UserRole, percent)
    item.setForeground(QColor("#F59E0B" if warning or (percent is not None and percent >= 90)
                              else "#E2E8F0"))


class GPUDetails(QDialog):
    def __init__(self, parent, card):
        super().__init__(parent)
        self.setWindowTitle("GPU 详情")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(16)
        title = label(f"GPU {card['index']}    {card['name'] or '—'}")
        title.setObjectName("metric")
        title.setWordWrap(True)
        layout.addWidget(title)

        panel = QFrame()
        panel.setObjectName("tile")
        form = QFormLayout(panel)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(12)
        self.fields = {}
        for key, name in (("driver", "驱动版本"), ("cuda", "CUDA 版本"),
                          ("bandwidth", "显存带宽利用率"), ("fan", "风扇"), ("perf", "P-State"),
                          ("bus", "PCI 地址"), ("persistence", "持久模式"),
                          ("display", "显示活动"), ("ecc", "ECC 未纠正错误"),
                          ("compute", "计算模式"), ("clock", "显存时钟")):
            field = label("—")
            field.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.fields[key] = field
            form.addRow(label(name, "color: #a3b6c9;"), field)
        layout.addWidget(panel)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        self.uuid = card["uuid"]
        self.update_fields(card, parent.versions)
        parent.feed.ready.connect(self.refresh)

    def refresh(self, data):
        card = next((card for card in data["cards"] if card["uuid"] == self.uuid), None)
        if card is None:
            self.reject()
        else:
            self.update_fields(card, data)

    def update_fields(self, card, versions):
        for key, field in self.fields.items():
            text = versions.get(key) if key in ("driver", "cuda") else card[key]
            if key == "clock":
                text = value(text, " MHz")
            elif key in ("bandwidth", "fan"):
                text = value(text, "%")
            elif key == "ecc":
                text = value(text, "")
            field.setText(text if text and text != "N/A" else "—")


class MetricTile(QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName("tile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(label(title, "color: #91A3B9;"))
        row.addStretch()
        self.amount = label("—")
        self.amount.setObjectName("reading")
        self.detail = label("", "color: #91A3B9; font-size: 13px;")
        row.addWidget(self.amount)
        row.addWidget(self.detail)
        layout.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setObjectName("hostBar")
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        layout.addWidget(self.bar)

    def update_value(self, amount, detail, percent):
        self.amount.setText(amount)
        self.detail.setText(detail)
        self.bar.setValue(round(max(0, min(100, percent or 0)) * 10))
        warning = percent is not None and percent >= 90
        if self.bar.property("warning") != warning:
            self.bar.setProperty("warning", warning)
            self.bar.style().polish(self.bar)


class GPUCard(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("tile")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(20)
        self.fields = {}
        self.bars = {}
        self.notes = {}
        for name in ("GPU 利用率", "剩余显存", "温度", "功耗"):
            if self.fields:
                divider = QFrame()
                divider.setObjectName("divider")
                divider.setFixedWidth(1)
                layout.addWidget(divider)
            column = QVBoxLayout()
            column.setSpacing(6)
            column.addWidget(label(name, "color: #91A3B9;"))
            field = label("—")
            core = name in ("GPU 利用率", "剩余显存")
            field.setObjectName("amount" if core else "readingLarge")
            column.addWidget(field)
            self.fields[name] = field
            if core:
                bar = QProgressBar()
                bar.setRange(0, 1000)
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setObjectName("memoryBar" if name == "剩余显存" else "gpuBar")
                self.bars[name] = bar
                column.addWidget(bar)
            else:
                column.addStretch()
            note = label("", "font-size: 12px; color: #91A3B9;")
            self.notes[name] = note
            column.addWidget(note)
            layout.addLayout(column, 3 if core else 2)
        self.bars["剩余显存"].setToolTip("进度条表示已用显存占比")
        self.notes["剩余显存"].setToolTip("峰值为最近 120 秒内的最高显存占用")

    def show_card(self, card):
        used, total = card["used"], card["total"]
        usage, free = memory(used, total)
        fields = self.fields
        fields["GPU 利用率"].setText(value(card["util"], "%"))
        fields["剩余显存"].setText(free)
        self.usage = usage
        self.bars["GPU 利用率"].setValue(round((card["util"] or 0) * 10))
        self.bars["剩余显存"].setValue(round(used / total * 1000) if total and used is not None else 0)
        fields["温度"].setText(value(card["temp"], " °C"))
        fields["功耗"].setText(value(card["watts"], " W"))
        self.notes["功耗"].setText("上限 " + value(card["limit"], " W"))
        fields["温度"].setStyleSheet("color: #F59E0B;" if (card["temp"] or 0) >= 80 else "")


class ViewToggle(QPushButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("padding-right: 36px;")

    def paintEvent(self, event):
        super().paintEvent(event)
        # Draw the arrow independently of platform font fallback.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() - 20, self.height() // 2)
        pen = painter.pen()
        pen.setColor(self.palette().buttonText().color())
        pen.setWidthF(1.5)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawLine(-7, 0, 7, 0)
        for side in (-1, 1):
            painter.drawLine(side * 7, 0, side * 3, -4)
            painter.drawLine(side * 7, 0, side * 3, 4)


class Server(QWidget):
    def __init__(self, dashboard, host, client=None, data=None):
        super().__init__()
        self.feed = Feed(host, client)
        self.dashboard = dashboard
        self.feed.interval = dashboard.interval.currentData()
        self.last = ""
        self.cards = []
        self.process_error = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        self.header = QWidget()
        head = QHBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        self.status = label("正在采集本机数据…" if host is None else "正在连接…")
        self.status.setWordWrap(True)
        head.addWidget(self.status, 1)
        self.versions = {}
        if host is not None:
            edit = QPushButton("连接设置")
            edit.clicked.connect(lambda: dashboard.configure(self))
            head.addWidget(edit)
            remove = QPushButton("删除")
            remove.clicked.connect(lambda: dashboard.remove(self))
            head.addWidget(remove)
        layout.addWidget(self.header)

        self.metrics = QWidget()
        layout.addWidget(self.metrics, 1)
        layout = QVBoxLayout(self.metrics)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        summary = QHBoxLayout()
        summary.setSpacing(16)
        self.system = [MetricTile(title) for title in ("CPU 利用率", "内存占用", "可用磁盘")]
        for tile in self.system:
            summary.addWidget(tile, 1)

        gpu_header = QHBoxLayout()
        self.gpu_name = label("")
        self.gpu_name.setObjectName("metric")
        gpu_header.addWidget(self.gpu_name)
        self.gpu_selector = MonitorComboBox()
        self.gpu_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.gpu_selector.setMinimumContentsLength(24)
        self.gpu_selector.currentIndexChanged.connect(self.select_gpu)
        gpu_header.addWidget(self.gpu_selector)
        gpu_header.addStretch()
        layout.addLayout(gpu_header)

        self.gpu_actions = QWidget()
        actions = QHBoxLayout(self.gpu_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(12)
        clear_trends = QPushButton("清除趋势")
        clear_trends.setToolTip("清空当前连接的 GPU 和主机趋势，从下次采集重新开始")
        clear_trends.setFixedHeight(36)
        actions.addWidget(clear_trends)
        self.details_button = QPushButton("GPU 详情")
        self.details_button.clicked.connect(lambda: self.show_gpu_details(self.gpu_selector.currentIndex(), 0))
        self.table_mode = ViewToggle()
        self.table_mode.toggled.connect(self.change_gpu_view)
        for button in (self.details_button, self.table_mode):
            button.setEnabled(False)
            button.setFixedHeight(36)
            actions.addWidget(button)
        self.gpu_card = GPUCard()
        layout.addWidget(self.gpu_card)
        self.gpus = MetricsTable(
            ["GPU / 型号", "利用率", "剩余显存", "显存占用", "温度", "功耗 / 上限"],
            [245, 90, 130, 155, 85, 155])
        self.gpus.setItemDelegate(LoadBars(self.gpus))
        self.gpus.currentCellChanged.connect(self.select_gpu)
        self.gpus.cellDoubleClicked.connect(self.show_gpu_details)
        self.gpus.setAccessibleDescription("双击 GPU 行查看详情")
        layout.addWidget(self.gpus)
        self.table_mode.setChecked(True)
        layout.addLayout(summary)
        self.charts = LiveCharts()
        clear_trends.clicked.connect(self.charts.clear)
        self.charts.expired.connect(self.update_statistics)
        layout.addWidget(self.charts, 1)
        self.process_title = label("GPU 进程")
        self.process_title.setObjectName("metric")
        process_header = QHBoxLayout()
        process_header.addWidget(self.process_title)
        process_header.addStretch()
        self.all_gpus = QPushButton("全部 GPU")
        self.all_gpus.setCheckable(True)
        self.all_gpus.setToolTip("开启后显示所有显卡的进程")
        self.all_gpus.toggled.connect(self.update_processes)
        process_header.addWidget(self.all_gpus)
        layout.addLayout(process_header)
        command_header = "程序名" if host is None else "命令"
        self.processes = MetricsTable(
            ["GPU", "PID", "类型", "用户", "显存", "SM %", "带宽 %", "CPU %", "内存 %", "运行时间", command_header],
            [58, 78, 56, 99, 98, 71, 74, 78, 75, 104, 209])
        if host is None:
            self.processes.horizontalHeaderItem(10).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.update_processes()
        self.processes.cellDoubleClicked.connect(self.show_command)
        layout.addWidget(self.processes, 2)

        self.feed.ready.connect(self.show_data)
        self.feed.failed.connect(self.error)
        if data:
            self.show_data(data)
        threading.Thread(target=self.feed.run, daemon=True).start()

    def error(self, message):
        self.header.show()
        self.dashboard.update_time(self, "")
        self.charts.disconnected = True
        self.status.setStyleSheet("color: #EF4444;")
        self.dashboard.set_status(self, "离线")
        if self.last:
            state = "采集失败" if self.feed.host is None else "已断开"
            self.status.setText(f"{state}  ·  上次更新 {self.last}  ·  {message}")
            if self.metrics.graphicsEffect() is None:
                effect = QGraphicsOpacityEffect(self.metrics)
                effect.setOpacity(0.55)
                self.metrics.setGraphicsEffect(effect)
        else:
            self.status.setText(message)

    def show_data(self, data, interval=None):
        if self.metrics.graphicsEffect() is not None:
            self.metrics.setGraphicsEffect(None)
        self.last = datetime.now().strftime("%H:%M:%S")
        self.status.setStyleSheet("color: #8D9EB2;")
        self.dashboard.set_status(self, "在线")
        host = self.feed.host
        self.header.setVisible(host is not None or not data["cards"])
        self.dashboard.update_time(self, self.last if host is None else "")
        source = "Windows" if host is None else f"{host.user} @ {host.endpoint}"
        self.status.setText(f"更新于 {self.last}" if host is None else f"{source}    ·    更新于 {self.last}")
        if not data["cards"]:
            self.status.setText(self.status.text() + "    ·    未检测到 GPU")
        self.versions = {key: data.get(key) for key in ("driver", "cuda")}
        ram, available = data["ram"], data["available"]
        used = ram - available if ram is not None and available is not None else None
        self.system[0].update_value(value(data["cpu"], "%", 1), "", data["cpu"])
        self.system[1].update_value(value(used, " GiB", 1), "/ " + value(ram, " GiB", 1),
                                    100 * used / ram if ram and used is not None else None)
        free, disk = data["free"], data["disk"]
        self.system[2].update_value(value(free, " TiB", 2), "/ " + value(disk, " TiB", 2),
                                    100 * (1 - free / disk) if disk and free is not None else None)
        self.system[2].setToolTip("进度条表示磁盘已用比例")
        self.cards = data["cards"]
        self.process_error = data["process_error"]
        self.all_gpus.setVisible(len(self.cards) > 1)
        self.charts.record(data, self.feed.interval if interval is None else interval)
        self.update_gpus()

    def fit_rows(self):
        row_height = 36
        self.gpus.verticalHeader().setDefaultSectionSize(row_height)
        self.processes.verticalHeader().setDefaultSectionSize(34)
        header = self.gpus.horizontalHeader().sizeHint().height()
        height = self.dashboard.height()
        available = height - 660
        visible_rows = max(1, min(8, len(self.cards), available // row_height))
        self.gpus.setFixedHeight(header + 2 + row_height * visible_rows)
        self.charts.setFixedHeight(max(116, min(220, height - 638)))

    def change_gpu_view(self, compact):
        self.gpu_card.setVisible(not compact and bool(self.cards))
        self.gpus.setVisible(compact and bool(self.cards))
        current, target = ("紧凑表格", "卡片视图") if compact else ("卡片视图", "紧凑表格")
        self.table_mode.setText(current)
        self.table_mode.setToolTip(f"点击切换到{target}")
        self.table_mode.setAccessibleName(f"当前为{current}，点击切换到{target}")
        self.gpu_selector.setVisible(not compact and len(self.cards) > 1)
        self.gpu_name.setVisible(compact or len(self.cards) <= 1)
        self.gpu_name.setText("GPU 列表" if compact else self.gpu_selector.currentText())
        self.table_mode.setEnabled(bool(self.cards))
        self.details_button.setEnabled(bool(self.cards))

    def update_gpus(self):
        self.gpus.blockSignals(True)
        self.gpu_selector.blockSignals(True)
        names = [f"GPU {card['index']}    {card['name'] or '—'}" for card in self.cards]
        if names != [self.gpu_selector.itemText(i) for i in range(self.gpu_selector.count())]:
            self.gpu_selector.clear()
            self.gpu_selector.addItems(names)
        self.change_gpu_view(self.table_mode.isChecked())
        self.gpus.setRowCount(len(self.cards))
        self.fit_rows()
        selected = 0
        for row, card in enumerate(self.cards):
            if card["uuid"] == self.charts.gpu:
                selected = row
            used, total = card["used"], card["total"]
            percent = 100 * used / total if total and used is not None else None
            cell(self.gpus, row, 0, f"{card['index']}    {card['name'] or '—'}")
            model = self.gpus.item(row, 0)
            model.setToolTip(html.escape(model.text()) + "<br>双击查看 GPU 详情")
            cell(self.gpus, row, 1, value(card["util"], "%"), card["util"])
            usage, free = memory(used, total)
            cell(self.gpus, row, 2, free, percent)
            self.gpus.item(row, 2).setToolTip(f"已用 {usage} · 剩余 {free}")
            cell(self.gpus, row, 3, usage)
            cell(self.gpus, row, 4, value(card["temp"], " °C"), warning=(card["temp"] or 0) >= 80)
            power = 100 * card["watts"] / card["limit"] if card["limit"] and card["watts"] is not None else None
            cell(self.gpus, row, 5, f"{value(card['watts'], ' W')} / {value(card['limit'], ' W')}", power)
        self.gpus.blockSignals(False)
        self.gpu_selector.blockSignals(False)
        self.select_gpu(selected if self.cards else -1)

    def select_gpu(self, row):
        card = self.cards[row] if 0 <= row < len(self.cards) else None
        if card:
            self.gpu_selector.blockSignals(True)
            self.gpus.blockSignals(True)
            self.gpu_card.show_card(card)
            self.gpu_selector.setCurrentIndex(row)
            if self.gpus.currentRow() != row:
                self.gpus.selectRow(row)
            self.gpus.blockSignals(False)
            self.gpu_selector.blockSignals(False)
        self.charts.gpu = card["uuid"] if card else None
        self.charts.gpu_index = card["index"] if card else None
        self.charts.update()
        self.update_statistics()
        self.update_processes()

    def update_statistics(self):
        average, peak = self.charts.statistics()
        peak_gib = peak / 1024 if peak is not None else None
        self.gpu_card.notes["GPU 利用率"].setText(f"近 120 秒平均  {value(average, '%', 1)}")
        if self.cards:
            self.gpu_card.notes["剩余显存"].setText(
                f"已用 {self.gpu_card.usage}  ·  峰值 {value(peak_gib, ' GiB', 1)}")

    def show_gpu_details(self, row, col):
        if 0 <= row < len(self.cards):
            dialog = GPUDetails(self, self.cards[row])
            dialog.exec_()
            dialog.deleteLater()

    def update_processes(self):
        local = self.feed.host is None
        cards = [card for card in self.cards if self.all_gpus.isChecked() or card["uuid"] == self.charts.gpu]
        jobs = [(card["index"], job) for card in cards for job in card["jobs"]]
        jobs.sort(key=lambda pair: pair[1].get("memory") if pair[1].get("memory") is not None else -1,
                  reverse=True)
        scope = f"GPU {self.charts.gpu_index}" if len(self.cards) > 1 and not self.all_gpus.isChecked() else "GPU"
        note = "部分信息不可用" if self.process_error else ""
        if jobs and all(job.get("memory") is None for _, job in jobs):
            note = "无法获取进程显存"
        self.process_title.setText(f"{scope} 进程    {len(jobs)}" + (f"    ·    {note}" if note else ""))
        if local:
            changed = False
            for col, key in enumerate(("user", "memory", "sm", "bandwidth", "cpu", "ram", "elapsed"), 3):
                hidden = not any(job.get(key) is not None for _, job in jobs)
                if self.processes.isColumnHidden(col) != hidden:
                    self.processes.setColumnHidden(col, hidden)
                    changed = True
            if changed:
                self.processes.fit_columns()
        self.processes.setRowCount(len(jobs))
        for row, (index, job) in enumerate(jobs):
            command = job.get("command") or "—"
            program = job.get("program") or command
            fields = (str(index), job["pid"], job.get("kind") or "—", job.get("user") or "—",
                      value(job["memory"] / 1024 if job["memory"] is not None else None, " GiB", 2),
                      value(job.get("sm"), ""),
                      value(job.get("bandwidth"), ""), value(job.get("cpu"), "", 1),
                      value(job.get("ram"), "", 1), job.get("elapsed") or "—", program if local else command)
            for col, text in enumerate(fields):
                cell(self.processes, row, col, text)
            self.processes.item(row, 0).setTextAlignment(Qt.AlignCenter)
            item = self.processes.item(row, 10)
            item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            item.setToolTip(html.escape(command))
            item.setData(Qt.UserRole, command)

    def show_command(self, row, col):
        dialog = QDialog(self)
        dialog.setWindowTitle("程序路径" if self.feed.host is None else "进程命令")
        dialog.resize(720, 250)
        layout = QVBoxLayout(dialog)
        command = QPlainTextEdit(self.processes.item(row, 10).data(Qt.UserRole))
        command.setReadOnly(True)
        layout.addWidget(command)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        dialog.exec_()
        dialog.deleteLater()


class MonitorComboBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QComboBox {combobox-popup: 0; padding: 7px 33px 7px 13px; border: none;}
            QComboBox:focus {color: #65e6d9;}
            QComboBox::drop-down {width: 30px; border: none; background: transparent;}
            QComboBox::down-arrow {image: none;}
            QComboBox QAbstractItemView {
                background: #1A2330; border: none; outline: none;
                selection-background-color: #27494e; selection-color: #65e6d9;
            }
            QComboBox QAbstractItemView::item {padding: 6px 12px; border-radius: 4px;}
            QComboBox QAbstractItemView::item:hover {background: #314355;}
            QComboBox QAbstractItemView::item:selected {background: #27494e; color: #65e6d9;}
        """)
        view = self.view()
        view.setItemDelegate(QStyledItemDelegate(view))
        view.setSpacing(1)
        view.window().setObjectName("intervalPopup")
        view.window().setStyleSheet("""
            QFrame#intervalPopup {
                background: #1A2330;
                border: 1px solid #2e3b49;
                border-left-color: #232e3a;
                border-right-color: #232e3a;
            }
        """)

    def showPopup(self):
        # Fusion 的弹出层高度未计入自定义选项的内边距，按当前字号重新计算。
        view = self.view()
        height = sum(view.sizeHintForRow(row) + 2 * view.spacing() for row in range(self.count()))
        view.setMinimumHeight(height)
        super().showPopup()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor("#50d9cb" if self.view().isVisible() else "#b2c5d7"))
        x, y = self.width() - 17, self.height() // 2
        direction = -1 if self.view().isVisible() else 1
        painter.drawLine(x - 5, y - 2 * direction, x, y + 3 * direction)
        painter.drawLine(x, y + 3 * direction, x + 5, y - 2 * direction)


class LocalToggle(QCheckBox):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("监控本地 GPU")
        self.setFixedSize(44, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        checked = self.isChecked()
        track = QRect(0, 2, 44, 24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#55D8C1" if checked else "#46596c"))
        painter.drawRoundedRect(track, 12, 12)
        painter.setBrush(QColor("#102c30" if checked else "#e3edf6"))
        painter.drawEllipse(track.x() + (23 if checked else 3), track.y() + 3, 18, 18)


def installed_uninstaller():
    """只允许当前安装实例启动其注册的 Inno Setup 卸载程序。"""
    if not getattr(sys, "frozen", False):
        return None
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\GPU-Monitor_is1"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as entry:
            executable = Path(winreg.QueryValueEx(entry, "UninstallString")[0].strip('"')).resolve()
        current = Path(sys.executable).resolve()
        if (current == executable.parent / "bin" / "GPU-Monitor.exe"
                and re.fullmatch(r"unins\d{3}\.exe", executable.name, re.IGNORECASE)
                and executable.is_file()):
            return executable
    except (OSError, ValueError):
        return None
    return None


class SettingsDialog(QDialog):
    checked = pyqtSignal(str, str)
    available = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle("设置")
        self.setObjectName("settingsDialog")
        self.setFixedWidth(520)
        self.options = QVBoxLayout(self)
        self.options.setContentsMargins(26, 18, 28, 26)
        self.options.setSpacing(18)
        head = QHBoxLayout()
        head.addWidget(label("设置", "font-size: 21px; font-weight: bold;"))
        head.addStretch()
        close = QPushButton("×")
        close.setObjectName("closeSettings")
        close.setAccessibleName("关闭设置")
        close.setFixedSize(26, 26)
        close.clicked.connect(self.reject)
        head.addWidget(close)
        self.options.addLayout(head)
        self.local_toggle = LocalToggle()
        self.add_option("监控本地 GPU", "在左侧列表中显示本机并采集 GPU 数据", self.local_toggle)
        self.auto_updates = LocalToggle()
        self.auto_updates.setAccessibleName("自动检查更新")
        self.auto_updates.setChecked(collector.settings().value("autoUpdates", True, type=bool))
        self.add_option("自动检查更新", "启动时及运行期间每小时检查 GitHub 正式版", self.auto_updates)
        self.update_button = QPushButton("检查更新")
        self.update_button.setFixedSize(112, 38)
        self.update_button.setAutoDefault(False)
        self.update_button.setCursor(Qt.PointingHandCursor)
        self.update_button.clicked.connect(self.check_update)
        self.update_note = self.add_option("软件更新", f"当前版本 v{updates.VERSION}", self.update_button)
        self.update_note.setTextFormat(Qt.RichText)
        self.update_note.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.update_note.linkActivated.connect(self.open_release)
        self.release_tag = ""
        self.checked.connect(self.show_result)
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(3600000)
        self.update_timer.timeout.connect(self.check_update)
        self.auto_updates.toggled.connect(self.toggle_updates)
        if self.auto_updates.isChecked() and "--check" not in sys.argv:
            self.update_timer.start()
            QTimer.singleShot(2500, self.check_on_start)
        self.uninstaller = installed_uninstaller()
        uninstall = QPushButton("卸载软件")
        uninstall.setFixedSize(112, 38)
        uninstall.setObjectName("uninstall")
        uninstall.setAutoDefault(False)
        uninstall.setCursor(Qt.PointingHandCursor)
        uninstall.clicked.connect(self.uninstall)
        if self.uninstaller:
            description = "卸载安装版会清除已保存的连接和 SSH 密码，\n便携版也会失去这些连接。"
        else:
            description = "便携版需关闭程序后手动删除所在文件夹。\n已保存的连接和 SSH 密码会保留。"
        self.add_option("卸载 GPU Monitor", description, uninstall)

    def check_on_start(self):
        if self.update_timer.isActive():
            self.check_update()

    def toggle_updates(self, enabled):
        collector.settings().setValue("autoUpdates", enabled)
        if enabled:
            self.update_timer.start()
            self.check_update()
        else:
            self.update_timer.stop()

    def check_update(self):
        if not self.update_button.isEnabled():
            return
        self.update_button.setEnabled(False)
        self.update_button.setText("检查中…")
        threading.Thread(target=self.fetch_release, daemon=True).start()

    def fetch_release(self):
        try:
            result = updates.latest_update()
        except (OSError, ValueError, EOFError, RecursionError, HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, FileNotFoundError):
                result = "", "缺少运行文件，请重新安装或解压"
            elif isinstance(reason, TimeoutError):
                result = "", "连接超时，请稍后重试"
            elif isinstance(reason, ValueError):
                result = "", "无法解析版本信息"
            else:
                result = "", "无法连接 GitHub，请稍后重试"
        try:
            self.checked.emit(*result)
        except RuntimeError:
            pass  # The window was destroyed during the request.

    def show_result(self, tag, error):
        self.update_button.setEnabled(True)
        self.update_button.setText("重新检查" if error else "检查更新")
        if not error:
            self.release_tag = tag
            self.available.emit(tag)
        status = error or (f"可更新至 {tag}" if tag else "已是最新版本")
        text = f"当前版本 v{updates.VERSION}  ·  {status}"
        if self.release_tag:
            text += '<br><a href="release" style="color:#4ECDC4">查看更新说明并下载 ↗</a>'
        self.update_note.setText(text)
        self.adjustSize()

    def open_release(self):
        if self.release_tag and not QDesktopServices.openUrl(
                QUrl(f"{updates.RELEASES}/tag/{self.release_tag}")):
            QMessageBox.warning(self, "无法打开浏览器", f"请访问 {updates.RELEASES}")

    def uninstall(self):
        if not self.uninstaller:
            folder = Path(sys.executable).resolve().parent
            if not getattr(sys, "frozen", False):
                folder = Path(__file__).resolve().parent.parent
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                QMessageBox.warning(self, "无法打开目录", "请在文件资源管理器中打开程序所在目录。")
            return
        message = "将关闭 GPU Monitor 并启动卸载程序。确认卸载后，安装版和便携版共用的连接及 SSH 密码都会被清除。"
        if QMessageBox.question(self, "卸载 GPU Monitor", message,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        started, _ = QProcess.startDetached(str(self.uninstaller), [], str(self.uninstaller.parent))
        if not started:
            QMessageBox.warning(self, "卸载失败", "无法启动卸载程序，请从 Windows 的「已安装的应用」重试。")
            return
        self.close()
        self.parent().close()

    def add_option(self, title, description, control):
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        self.options.addWidget(divider)
        row = QHBoxLayout()
        row.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(6)
        text.setAlignment(Qt.AlignVCenter)
        text.addWidget(label(title, "font-size: 16px; font-weight: bold;"))
        note = label(description, "font-size: 13px; color: #91A3B9;")
        note.setWordWrap(True)
        text.addWidget(note)
        row.addLayout(text, 1)
        row.addWidget(control, 0, Qt.AlignVCenter)
        self.options.addLayout(row)
        return note


class ServerListDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(0, 0, -1, -10)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(Qt.NoPen)
        background = "#20363D" if selected else "#1A2330"
        if not selected and option.state & QStyle.State_MouseOver:
            background = "#24313F"
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(rect, 8, 8)
        status = index.data(Qt.UserRole)
        color = {"在线": "#4ECDC4", "离线": "#EF4444", "连接中": "#8D9EB2"}[status]
        painter.setBrush(QColor(color))
        painter.drawEllipse(rect.x() + 12, rect.y() + 15, 9, 9)
        font = painter.font()
        font.setPixelSize(16 if selected else 15)
        font.setBold(selected)
        painter.setFont(font)
        painter.setPen(QColor("#E2E8F0"))
        text = painter.fontMetrics().elidedText(index.data(), Qt.ElideRight, rect.width() - 40)
        painter.drawText(rect.adjusted(31, 6, -9, -25), Qt.AlignVCenter, text)
        font.setPixelSize(12)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#9BB8C1" if selected else "#8D9EB2"))
        platform = index.data(Qt.UserRole + 1)
        painter.drawText(rect.adjusted(31, 29, -9, -6), Qt.AlignVCenter, f"{platform} · {status}")
        painter.restore()


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GPU 监控")
        self.setMinimumSize(1060, 680)
        self.resize(1280, 840)
        page = QHBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(12, 20, 12, 20)
        navigation.setSpacing(0)
        title = label("GPU Monitor", "font-size: 19px; font-weight: bold; padding-left: 8px;")
        navigation.addWidget(title)
        navigation.addSpacing(28)
        navigation.addWidget(label("服务器连接", "font-size: 13px; color: #8D9EB2; padding-left: 1px;"))
        navigation.addSpacing(12)
        self.tabs = QListWidget()
        self.tabs.setItemDelegate(ServerListDelegate(self.tabs))
        self.tabs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tabs.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tabs.setCursor(Qt.PointingHandCursor)
        navigation.addWidget(self.tabs)
        navigation.addSpacing(4)
        add = QPushButton("+  添加服务器")
        add.setObjectName("addServer")
        add.setFixedHeight(38)
        add.setCursor(Qt.PointingHandCursor)
        add.clicked.connect(lambda: self.configure())
        navigation.addWidget(add)
        navigation.addStretch()
        notice = QPushButton()
        notice.setCursor(Qt.PointingHandCursor)
        notice.hide()
        navigation.addWidget(notice)
        settings = QPushButton("⚙    设置")
        settings.setObjectName("settings")
        settings.setCursor(Qt.PointingHandCursor)
        navigation.addWidget(settings)
        self.settings_dialog = SettingsDialog(self)
        notice.clicked.connect(self.settings_dialog.open)
        self.settings_dialog.available.connect(lambda tag: notice.setText(f"发现新版 {tag}"))
        self.settings_dialog.available.connect(lambda tag: notice.setVisible(bool(tag)))
        self.local_toggle = self.settings_dialog.local_toggle
        settings.clicked.connect(self.settings_dialog.open)
        page.addWidget(sidebar)
        layout = QVBoxLayout()
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        page.addLayout(layout, 1)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.heading = label("")
        self.heading.setObjectName("title")
        top.addWidget(self.heading)
        self.updated = label("", "font-size: 13px; color: #91A3B9;")
        top.addWidget(self.updated)
        top.addStretch()
        top.addWidget(label("刷新间隔", "color: #8D9EB2;"))
        self.interval = MonitorComboBox()
        self.interval.setFixedHeight(36)
        for seconds in (1, 2, 5, 10):
            self.interval.addItem(f"{seconds} 秒", seconds)
        self.interval.setCurrentIndex(self.interval.findData(5))
        self.interval.currentIndexChanged.connect(self.set_interval)
        top.addWidget(self.interval)
        refresh = QPushButton("立即刷新")
        refresh.setFixedHeight(36)
        refresh.clicked.connect(self.refresh)
        top.addWidget(refresh)
        self.action_stack = QStackedWidget()
        self.action_stack.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        top.addWidget(self.action_stack)
        layout.addLayout(top)
        self.stack = QStackedWidget()
        # 隐藏的多卡页不应限制当前页面的窗口高度。
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.tabs.currentRowChanged.connect(self.switch_server)
        layout.addWidget(self.stack, 1)
        self.empty = label("在「设置」中开启本机监控，或添加服务器", "color: #9eafc1;")
        self.empty.setObjectName("metric")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.servers = []
        for host in collector.hosts():
            self.add_server(Server(self, host))
        self.local_toggle.setChecked(collector.settings().value("monitorLocal", False, type=bool))
        if self.local_toggle.isChecked():
            self.add_server(Server(self, None), 0)
        self.local_toggle.toggled.connect(self.toggle_local)
        self.update_visibility()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for server in self.servers:
            server.fit_rows()

    def switch_server(self, row):
        if 0 <= row < len(self.servers):
            self.stack.setCurrentIndex(row)
            server = self.servers[row]
            self.action_stack.setCurrentWidget(server.gpu_actions)
            self.update_time(server, server.last if server.feed.host is None and not server.charts.disconnected else "")
            title = self.tabs.item(row).text()
            self.heading.setText(self.heading.fontMetrics().elidedText(title, Qt.ElideRight, 280))
            self.heading.setToolTip(html.escape(title))
        else:
            self.heading.clear()
            self.updated.clear()

    def update_time(self, server, stamp):
        if self.stack.currentWidget() is server:
            self.updated.setText(f"更新于 {stamp}" if stamp else "")

    def set_status(self, server, status):
        if server in self.servers:
            self.tabs.item(self.servers.index(server)).setData(Qt.UserRole, status)

    def update_visibility(self):
        self.empty.setVisible(not self.servers)
        self.tabs.setVisible(bool(self.servers))
        self.tabs.setMaximumHeight(self.tabs.count() * 67)
        self.stack.setVisible(bool(self.servers))
        self.action_stack.setVisible(bool(self.servers))

    def toggle_local(self, enabled):
        config = collector.settings()
        config.setValue("monitorLocal", enabled)
        config.sync()
        if enabled:
            self.add_server(Server(self, None), 0)
            self.tabs.setCurrentRow(0)
            self.switch_server(0)
        else:
            self.detach(next(server for server in self.servers if server.feed.host is None))
        if config.status() != config.NoError:
            QMessageBox.warning(self, "保存失败", "无法保存本地监控设置。")

    def add_server(self, server, index=None):
        host = server.feed.host
        if index is None:
            index = len(self.servers)
        self.servers.insert(index, server)
        self.stack.insertWidget(index, server)
        self.action_stack.insertWidget(index, server.gpu_actions)
        server.fit_rows()
        item = QListWidgetItem("本机" if host is None else host.name)
        item.setSizeHint(QSize(0, 67))
        item.setToolTip("Windows 本地 GPU" if host is None else html.escape(f"{host.user} @ {host.endpoint}"))
        item.setData(Qt.UserRole, "在线" if server.last else "连接中")
        item.setData(Qt.UserRole + 1, "Windows" if host is None else "Linux")
        self.tabs.insertItem(index, item)
        if self.tabs.currentRow() < 0:
            self.tabs.setCurrentRow(0)
        self.update_visibility()

    def detach(self, server):
        index = self.servers.index(server)
        server.feed.stop()
        self.servers.remove(server)
        self.stack.removeWidget(server)
        self.action_stack.removeWidget(server.gpu_actions)
        server.gpu_actions.deleteLater()
        self.tabs.takeItem(index)
        self.switch_server(self.tabs.currentRow())
        server.deleteLater()
        self.update_visibility()

    def configure(self, server=None):
        dialog = ConnectionDialog(self, server.feed.host if server else None)
        if dialog.exec_() == QDialog.Accepted:
            new = Server(self, *dialog.connection)
            index = self.servers.index(server) if server else len(self.servers)
            if server:
                self.detach(server)
            self.add_server(new, index)
            self.tabs.setCurrentRow(index)
        dialog.deleteLater()

    def remove(self, server):
        host = server.feed.host
        prompt = f"删除 {host.user} @ {host.endpoint} 的连接及本机保存的密码？"
        if QMessageBox.question(self, "删除连接", prompt, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            collector.remove(host)
        except (OSError, collector.pywintypes.error) as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        self.detach(server)

    def set_interval(self):
        for server in self.servers:
            server.feed.interval = self.interval.currentData()
        self.refresh()

    def refresh(self):
        for server in self.servers:
            server.feed.wake.set()

    def closeEvent(self, event):
        for server in self.servers:
            server.feed.stop()
        event.accept()

def main():
    if sys.argv[1:] == ["--uninstall-cleanup"]:
        try:
            collector.clear_user_data()
        except (OSError, collector.pywintypes.error):
            return 1
        return 0

    # 安装和卸载程序通过此互斥量检测仍在运行的客户端。
    create_mutex = ctypes.windll.kernel32.CreateMutexW
    create_mutex.restype = ctypes.c_void_p
    if not create_mutex(None, False, "GPU-Monitor-Running"):
        raise ctypes.WinError()
    app = QApplication(sys.argv)
    if sys.platform == "win32":
        theme = TitleBarTheme(app)
        app.installEventFilter(theme)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("gpu-monitor.ico"))))
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QWidget {font-family: 'Microsoft YaHei UI'; font-size: 14px; color: #E1E9F5;
                 background: #0F151E;}
        QFrame#sidebar, QFrame#sidebar QLabel, QListWidget {
                 background: #151C26; border: none; outline: none;}
        QPushButton#addServer {background: transparent; border: 1px solid #415466;
                               color: #B5C5D6; font-size: 13px;}
        QPushButton#settings {background: transparent; border: none; text-align: left;
                              color: #91A3B7; padding: 8px 8px;}
        QPushButton#settings:hover, QPushButton#addServer:hover {background: #20363D; color: #E2E8F0;}
        QDialog#settingsDialog {background: #18222F; border: 1px solid #283646; border-radius: 12px;}
        QDialog#settingsDialog QLabel, QDialog#settingsDialog QCheckBox {background: transparent;}
        QPushButton#closeSettings {background: transparent; border: none; padding: 0;
                                   color: #91A3B9; font-size: 23px;}
        QPushButton#closeSettings:hover {color: #E1E9F5;}
        QPushButton#uninstall {background: #392831; border: 1px solid #70414C;
                              color: #FF9A9F; font-weight: bold;}
        QPushButton#uninstall:hover {background: #4A303B;}
        QLabel#title {font-size: 24px; font-weight: bold;}
        QLabel#metric, QLabel#reading {font-size: 17px; font-weight: bold;}
        QLabel#amount {font-size: 34px; font-weight: bold;}
        QLabel#readingLarge {font-size: 26px; font-weight: bold;}
        QFrame#tile, QFrame#tile QLabel {background: #18222F;}
        QFrame#tile {border: 1px solid #283646; border-radius: 10px;}
        QFrame#divider {background: #283646;}
        QProgressBar {background: #304054; border: none; border-radius: 2px;}
        QProgressBar#hostBar::chunk {background: #617D9E;}
        QProgressBar#memoryBar::chunk {background: #81ABFF;}
        QProgressBar::chunk {background: #4ECDC4; border-radius: 2px;}
        QProgressBar[warning="true"]::chunk {background: #F59E0B;}
        QLineEdit, QPlainTextEdit, QSpinBox, QPushButton, QComboBox {background: #1A2330; padding: 6px 12px;
                border: 1px solid #2A3544; border-radius: 6px;}
        QLineEdit:focus, QSpinBox:focus {border-color: #51e3d5;}
        QPushButton:hover, QComboBox:hover {background: #314355;}
        QPushButton:checked {background: #27494e; color: #65e6d9; border-color: #50d9cb;}
        QPushButton#primary {background: #4ECDC4; color: #0b272b; font-weight: bold; border: none;}
        QPushButton#primary:hover {background: #72ede0;}
        QPushButton#remove {color: #ffb6a0;}
        QTableWidget {background: #18222F; alternate-background-color: #18222F;
                      border: 1px solid #283646; border-radius: 9px; selection-background-color: #233440;
                      selection-color: #E2E8F0; outline: 0;}
        QTableWidget::item {padding: 3px 8px; border-bottom: 1px solid #283646;}
        QHeaderView::section {background: #18222F; color: #91A3B9; padding: 7px 6px;
                              border: none;}
        QToolTip {color: #e3edf6; background: #25313e; border: 1px solid #475a6d;}
        QScrollBar:vertical {background: #1a222c; width: 9px;}
        QScrollBar::handle:vertical {background: #52697c; border-radius: 4px; min-height: 28px;}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height: 0;}
    """)
    window = Dashboard()
    window.show()
    if "--check" in sys.argv:
        def check():
            if all(server.last for server in window.servers):
                folder = Path(tempfile.gettempdir()) / "GPU-Monitor"
                folder.mkdir(parents=True, exist_ok=True)
                saved = window.grab().save(str(folder / "monitor-preview.png"))
                app.exit(0 if saved else 1)
        timer = QTimer()
        timer.timeout.connect(check)
        timer.start(200)
        QTimer.singleShot(25000, lambda: app.exit(1))
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
