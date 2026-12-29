import ctypes
import html
from pathlib import Path
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime
from ipaddress import ip_address

from PyQt5.QtCore import Qt, QEvent, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QColor, QIcon
from PyQt5.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QDialog,
    QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
    QMessageBox, QPlainTextEdit, QSpinBox, QStackedWidget, QStyledItemDelegate,
    QTabBar, QTableWidget, QTableWidgetItem, QAbstractItemView)
import paramiko
import collector
from history import LiveCharts


class TitleBarTheme(QObject):
    def eventFilter(self, widget, event):
        if (event.type() == QEvent.Show and isinstance(widget, (Dashboard, QDialog))
                and widget.isWindow()):
            hwnd = ctypes.c_void_p(int(widget.winId()))
            # Windows 11 的标题栏颜色使用 COLORREF (BGR)，旧系统回退到深色模式。
            for attribute, value in ((20, 1), (35, 0x201812), (36, 0xF6EDE3)):
                color = ctypes.c_uint(value)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(color), ctypes.sizeof(color))
        return False


class Feed(QObject):
    ready = pyqtSignal(dict)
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
                if self.client is None:
                    self.client = collector.connect(self.host)
                data = collector.snapshot(self.client, self.host)
                self.ready.emit(data)
                delay = max(1, self.interval - (time.monotonic() - start))
            except Exception as exc:
                if self.client:
                    self.client.close()
                    self.client = None
                if isinstance(exc, paramiko.AuthenticationException):
                    message = "认证失败，请检查连接设置"
                elif isinstance(exc, paramiko.BadHostKeyException):
                    message = "服务器身份已变化，请核对主机密钥"
                elif getattr(exc, "winerror", None) == 5:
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


def memory(mib):
    return value(None if mib is None else mib/1024, " GiB", 1)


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
        painter.fillRect(rect, QColor("#ffb458" if percent >= 90 else "#43d4c9"))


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
        scale = self.viewport().width() / sum(self.widths)
        for col, width in enumerate(self.widths[:-1]):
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
    item.setForeground(QColor("#ffb458" if warning or (percent is not None and percent >= 90)
                              else "#e3edf6"))


class Server(QWidget):
    def __init__(self, dashboard, host, client=None, data=None):
        super().__init__()
        self.feed = Feed(host, client)
        self.feed.interval = dashboard.interval.currentData()
        self.last = ""
        self.cards = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(10)
        head = QHBoxLayout()
        self.status = label("正在连接…")
        self.status.setWordWrap(True)
        head.addWidget(self.status, 1)
        self.versions = label("", "color: #a3b6c9;")
        head.addWidget(self.versions)
        edit = QPushButton("连接设置")
        edit.clicked.connect(lambda: dashboard.configure(self))
        head.addWidget(edit)
        remove = QPushButton("删除")
        remove.clicked.connect(lambda: dashboard.remove(self))
        head.addWidget(remove)
        layout.addLayout(head)

        summary = QHBoxLayout()
        self.system = []
        for title in ("CPU", "内存", "可用磁盘"):
            tile = QFrame()
            tile.setObjectName("tile")
            content = QVBoxLayout(tile)
            content.setContentsMargins(14, 8, 14, 8)
            content.setSpacing(3)
            content.addWidget(label(title, "color: #a3b6c9;"))
            amount = label("—")
            amount.setObjectName("metric")
            content.addWidget(amount)
            self.system.append(amount)
            summary.addWidget(tile, 1)
        layout.addLayout(summary)

        self.gpus = MetricsTable(
            ["GPU / 型号", "利用率", "显存占用", "显存带宽", "温度", "风扇", "性能", "功耗 / 上限"],
            [243, 92, 195, 100, 75, 65, 60, 170])
        self.gpus.setItemDelegate(LoadBars(self.gpus))
        self.gpus.currentCellChanged.connect(self.select_gpu)
        layout.addWidget(self.gpus)
        self.details = label("", "color: #b3c4d4;")
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.charts = LiveCharts()
        layout.addWidget(self.charts)
        self.process_title = label("GPU 进程")
        self.process_title.setObjectName("metric")
        layout.addWidget(self.process_title)
        self.processes = MetricsTable(
            ["GPU", "PID", "类型", "用户", "显存", "SM %", "带宽 %", "CPU %", "内存 %", "运行时间", "命令"],
            [58, 78, 56, 99, 98, 71, 74, 78, 75, 104, 209])
        self.processes.cellDoubleClicked.connect(self.show_command)
        layout.addWidget(self.processes, 1)

        self.feed.ready.connect(self.show_data)
        self.feed.failed.connect(self.error)
        if data:
            self.show_data(data)
        threading.Thread(target=self.feed.run, daemon=True).start()

    def error(self, message):
        self.status.setStyleSheet("color: #ffb458;")
        self.status.setText(message + ("   ·   上次更新 " + self.last if self.last else ""))

    def show_data(self, data):
        self.last = datetime.now().strftime("%H:%M:%S")
        self.status.setStyleSheet("color: #4ae1c7;")
        self.status.setText(f"● 已连接    {self.feed.host.user} @ {self.feed.host.endpoint}    ·    {self.last}")
        self.versions.setText(f"驱动  {data['driver'] or '—'}     CUDA  {data['cuda'] or '—'}")
        used = data["ram"] - data["available"]
        values = (f"{data['cpu']:.1f}%", f"{used:.1f} GiB  ·  {used/data['ram']:.0%}",
                  f"{data['free']:.2f} TiB")
        for item, text in zip(self.system, values):
            item.setText(text)
        self.system[1].setToolTip(f"总内存 {data['ram']:.1f} GiB")
        self.system[2].setToolTip(f"总容量 {data['disk']:.2f} TiB")
        self.cards = data["cards"]
        self.charts.record(data, self.feed.interval)
        self.update_gpus()
        self.update_processes(data["process_error"])

    def fit_rows(self):
        line = self.gpus.fontMetrics().height()
        row_height = line + 22
        self.gpus.verticalHeader().setDefaultSectionSize(row_height)
        self.processes.verticalHeader().setDefaultSectionSize(line + 14)
        header = self.gpus.horizontalHeader().sizeHint().height()
        # 为工具栏、主机卡片、曲线和进程表留出空间。
        available = self.window().height() - 640
        visible_rows = max(1, min(4, len(self.cards), available // row_height))
        self.gpus.setFixedHeight(header + 2 + row_height * visible_rows)

    def update_gpus(self):
        self.gpus.blockSignals(True)
        self.gpus.setRowCount(len(self.cards))
        self.fit_rows()
        selected = 0
        for row, card in enumerate(self.cards):
            if card["uuid"] == self.charts.gpu:
                selected = row
            used, total = card["used"], card["total"]
            percent = 100 * used / total if total and used is not None else None
            cell(self.gpus, row, 0, f"{card['index']}    {card['name'] or '—'}")
            cell(self.gpus, row, 1, value(card["util"], "%"), card["util"])
            cell(self.gpus, row, 2, f"{value(used, ' MiB')} / {memory(total)}", percent)
            cell(self.gpus, row, 3, value(card["bandwidth"], "%"), card["bandwidth"])
            cell(self.gpus, row, 4, value(card["temp"], " °C"), warning=(card["temp"] or 0) >= 80)
            cell(self.gpus, row, 5, value(card["fan"], "%"))
            cell(self.gpus, row, 6, card["perf"] or "—")
            power = 100 * card["watts"] / card["limit"] if card["limit"] and card["watts"] is not None else None
            cell(self.gpus, row, 7, f"{value(card['watts'], ' W')} / {value(card['limit'], ' W')}", power)
        self.gpus.blockSignals(False)
        if self.cards:
            self.gpus.selectRow(selected)
        self.select_gpu(selected)

    def select_gpu(self, row):
        if not 0 <= row < len(self.cards):
            self.details.setText("未检测到 GPU")
            self.charts.gpu = None
            return
        card = self.cards[row]
        self.charts.gpu = card["uuid"]
        self.details.setText(
            f"GPU {card['index']}     PCI  {card['bus'] or '—'}     持久模式  {card['persistence'] or '—'}"
            f"     显示活动  {card['display'] or '—'}     ECC  {value(card['ecc'], '')}"
            f"     计算模式  {card['compute'] or '—'}     显存时钟  {value(card['clock'], ' MHz')}")
        self.charts.update()

    def update_processes(self, error):
        jobs = [(card["index"], job) for card in self.cards for job in card["jobs"]]
        self.process_title.setText(f"GPU 进程    {len(jobs)}" + ("    ·    部分信息不可用" if error else ""))
        self.processes.setRowCount(len(jobs))
        for row, (index, job) in enumerate(jobs):
            fields = (str(index), job["pid"], job.get("kind") or "—", job.get("user") or "—",
                      value(job["memory"], " MiB"), value(job.get("sm"), ""),
                      value(job.get("bandwidth"), ""), value(job.get("cpu"), "", 1),
                      value(job.get("ram"), "", 1), job.get("elapsed") or "—", job.get("command") or "—")
            for col, text in enumerate(fields):
                cell(self.processes, row, col, text)
            self.processes.item(row, 10).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)

    def show_command(self, row, col):
        dialog = QDialog(self)
        dialog.setWindowTitle("进程命令")
        dialog.resize(720, 250)
        layout = QVBoxLayout(dialog)
        command = QPlainTextEdit(self.processes.item(row, 10).text())
        command.setReadOnly(True)
        layout.addWidget(command)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        dialog.exec_()
        dialog.deleteLater()


class Dashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GPU 监控")
        self.setMinimumSize(1060, 680)
        self.resize(1240, 860)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        title = label("GPU 监控")
        title.setObjectName("title")
        top.addWidget(title)
        top.addStretch()
        top.addWidget(label("刷新间隔", "color: #a3b6c9;"))
        self.interval = QComboBox()
        for seconds in (2, 5, 10, 30, 60):
            self.interval.addItem(f"{seconds} 秒", seconds)
        self.interval.setCurrentIndex(1)
        self.interval.currentIndexChanged.connect(self.set_interval)
        top.addWidget(self.interval)
        refresh = QPushButton("立即刷新")
        refresh.clicked.connect(self.refresh)
        top.addWidget(refresh)
        add = QPushButton("＋ 添加服务器")
        add.setObjectName("primary")
        add.clicked.connect(lambda: self.configure())
        top.addWidget(add)
        layout.addLayout(top)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setUsesScrollButtons(True)
        layout.addWidget(self.tabs)
        self.stack = QStackedWidget()
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)
        layout.addWidget(self.stack, 1)
        self.empty = label("点击「添加服务器」开始监控", "color: #9eafc1;")
        self.empty.setObjectName("metric")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.servers = []
        self.text_size = 0
        self.resize_timer = QTimer(self)
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self.update_scale)
        for host in collector.hosts():
            self.add_server(Server(self, host))
        self.update_visibility()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_timer.start(0)

    def update_scale(self):
        growth = min((self.width() - 1240) / 140, (self.height() - 860) / 80)
        size = max(15, min(21, 16 + round(growth)))
        if size != self.text_size:
            self.set_text_size(size)
        for server in self.servers:
            server.fit_rows()

    def set_text_size(self, size):
        self.text_size = size
        self.setStyleSheet(f"""
            QWidget {{font-size: {size}px;}}
            QLabel#title {{font-size: {size + 10}px; font-weight: bold;}}
            QLabel#metric {{font-size: {size + 3}px; font-weight: bold;}}
        """)
        for server in self.servers:
            server.charts.updateGeometry()

    def update_visibility(self):
        self.empty.setVisible(not self.servers)
        self.tabs.setVisible(bool(self.servers))
        self.stack.setVisible(bool(self.servers))

    def add_server(self, server, index=None):
        host = server.feed.host
        if index is None:
            index = len(self.servers)
        self.servers.insert(index, server)
        self.stack.insertWidget(index, server)
        server.fit_rows()
        self.tabs.insertTab(index, f"{host.name}   ·   {host.user}".replace("&", "&&"))
        self.tabs.setTabToolTip(index, html.escape(host.endpoint))
        self.update_visibility()

    def detach(self, server):
        index = self.servers.index(server)
        server.feed.stop()
        self.servers.remove(server)
        self.stack.removeWidget(server)
        self.tabs.removeTab(index)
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
            self.tabs.setCurrentIndex(index)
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
        QWidget {font-family: 'Microsoft YaHei UI'; font-size: 16px; color: #e3edf6;
                 background: #121820;}
        QFrame#tile, QFrame#tile QLabel {background: #1b232d;}
        QFrame#tile {border: 1px solid #303d4a; border-radius: 8px;}
        QTabBar::tab {padding: 8px 18px; color: #a3b6c9; border-bottom: 2px solid #34414e;}
        QTabBar::tab:selected {color: #51e3d5; border-color: #51e3d5; background: #1b2b35;}
        QTabBar::tab:hover {background: #22313e;}
        QLineEdit, QPlainTextEdit, QSpinBox, QPushButton, QComboBox {background: #202c38; padding: 6px 12px;
                border: 1px solid #3a4b5c; border-radius: 6px;}
        QLineEdit:focus, QSpinBox:focus {border-color: #51e3d5;}
        QPushButton:hover, QComboBox:hover {background: #314355;}
        QPushButton#primary {background: #50d9cb; color: #0b272b; font-weight: bold; border: none;}
        QPushButton#primary:hover {background: #72ede0;}
        QPushButton#remove {color: #ffb6a0;}
        QTableWidget {background: #1a222c; alternate-background-color: #1e2833;
                      border: 1px solid #303d4a; selection-background-color: #244353;
                      selection-color: #ffffff; outline: 0;}
        QTableWidget::item {padding: 3px 8px;}
        QHeaderView::section {background: #25313e; color: #b2c5d7; padding: 7px 6px;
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
