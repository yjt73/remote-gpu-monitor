"""Windows 本机采集，使用与远程探针相同的指标格式。"""

import ctypes
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import time
from xml.etree.ElementTree import ParseError

import probe


def process_path(pid):
    """只查询 GPU 报告中的 PID。进程已退出或无权限时保留驱动信息。"""
    kernel = ctypes.windll.kernel32
    open_process = kernel.OpenProcess
    open_process.restype = ctypes.c_void_p
    handle = open_process(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = ctypes.c_uint32(len(path))
        if kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, path, ctypes.byref(length)):
            return path.value
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    return None


def identify_processes(cards):
    paths = {}
    for card in cards:
        for job in card["jobs"]:
            command = job.get("command") or ""
            incomplete = not command or command == "N/A" or "..." in command or "…" in command
            if incomplete:
                pid = job["pid"]
                if pid not in paths:
                    paths[pid] = process_path(pid)
                if not paths[pid]:
                    continue
                command = job["command"] = paths[pid]
            job["program"] = PureWindowsPath(command).name if command else ""


def cpu_times():
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise ctypes.WinError()
    return kernel.value + user.value, idle.value


def memory():
    # MEMORYSTATUSEX 的前两个 DWORD 是结构长度和内存负载，随后为 7 个 DWORDLONG。
    state = (ctypes.c_uint64 * 8)()
    state[0] = ctypes.sizeof(state)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
        raise ctypes.WinError()
    return state[1] / 2**30, state[2] / 2**30


def collect():
    executable = shutil.which("nvidia-smi.exe")
    if not executable:
        raise RuntimeError("未找到 nvidia-smi，请检查 NVIDIA 驱动和 PATH。")
    start_time = time.monotonic()
    start, idle = cpu_times()
    try:
        result = subprocess.run([executable, "-q", "-x"], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
    except subprocess.TimeoutExpired:
        raise RuntimeError("本机 GPU 采集超时") from None
    if result.returncode:
        message = (result.stderr or result.stdout).decode("utf-8", errors="replace")
        raise RuntimeError("本机 GPU 采集失败 · " + (message.strip() or "请检查 NVIDIA 驱动"))
    # Windows 驱动可能按系统 ANSI 代码页输出本地化的进程名。
    try:
        output = result.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        output = result.stdout.decode("mbcs", errors="replace")
    try:
        report, gpus, cards = probe.parse_report(output)
    except ParseError:
        raise RuntimeError("无法解析本机 nvidia-smi 输出") from None
    if not cards:
        raise RuntimeError("未检测到本机 NVIDIA GPU")
    # Windows 驱动可能不支持 pmon，使用 XML 中可用的进程信息。
    probe.merge_jobs(gpus, cards, {})
    identify_processes(cards)
    time.sleep(max(0, 0.2 - (time.monotonic() - start_time)))
    end, idle_end = cpu_times()
    ram, available = memory()
    disk = shutil.disk_usage(Path.home())
    return dict(driver=report.findtext("driver_version"), cuda=report.findtext("cuda_version"),
                cpu=100 * (1 - (idle_end - idle) / max(1, end - start)),
                ram=ram, available=available, disk=disk.total / 2**40, free=disk.free / 2**40,
                process_error=False, cards=cards)
