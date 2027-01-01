import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


def number(value):
    try:
        return float(value.split()[0])
    except (ValueError, IndexError, AttributeError):
        return None


def read_gpu(gpu, index):
    def metric(*paths):
        for path in paths:
            value = number(gpu.findtext(path))
            if value is not None:
                return value
        return None

    return dict(
        uuid=gpu.findtext("uuid"), index=index,
        name=gpu.findtext("product_name"), bus=gpu.findtext("pci/pci_bus_id"),
        persistence=gpu.findtext("persistence_mode"), display=gpu.findtext("display_active"),
        ecc=metric("ecc_errors/volatile/uncorrectable/total"),
        compute=gpu.findtext("compute_mode"), perf=gpu.findtext("performance_state"),
        fan=metric("fan_speed"), temp=metric("temperature/gpu_temp"),
        watts=metric("gpu_power_readings/power_draw", "gpu_power_readings/instant_power_draw",
                     "power_readings/power_draw", "power_readings/instant_power_draw"),
        limit=metric("gpu_power_readings/current_power_limit", "gpu_power_readings/power_limit",
                     "power_readings/power_limit", "power_readings/enforced_power_limit"),
        used=metric("fb_memory_usage/used"), total=metric("fb_memory_usage/total"),
        util=metric("utilization/gpu_util"), bandwidth=metric("utilization/memory_util"),
        clock=metric("clocks/mem_clock"), jobs=[])


def process_metrics(output):
    # pmon 的编码、解码等列随驱动版本变化，按表头定位。
    metrics = {}
    columns = []
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "#":
            if "pid" in fields:
                columns = fields[1:]
            continue
        row = dict(zip(columns, fields))
        if row.get("pid", "").isdigit() and row.get("gpu", "").isdigit():
            metrics[int(row["gpu"]), row["pid"]] = row
    return metrics


def read_jobs(gpus, cards):
    try:
        output = subprocess.check_output(["nvidia-smi", "pmon", "-c", "1", "-s", "um"],
                                         timeout=3, universal_newlines=True)
        metrics = process_metrics(output)
    except (subprocess.SubprocessError, OSError):
        metrics = {}
    merge_jobs(gpus, cards, metrics)

    pids = {job["pid"] for card in cards for job in card["jobs"]}
    if not pids:
        return
    output = subprocess.run(["ps", "-ww", "-p", ",".join(pids), "-o",
                             "pid=,user:64=,pcpu=,pmem=,etime=,args="],
                            stdout=subprocess.PIPE, timeout=3, universal_newlines=True, errors="replace")
    processes = {}
    for line in output.stdout.splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6:
            pid, user, cpu, mem, elapsed, command = parts
            processes[pid] = dict(user=user, cpu=number(cpu), ram=number(mem),
                                  elapsed=elapsed, command=command[:4096])
    for card in cards:
        for job in card["jobs"]:
            job.update(processes.get(job["pid"], {}))


def merge_jobs(gpus, cards, metrics):
    for gpu, card in zip(gpus, cards):
        jobs = {}
        for proc in gpu.findall("processes/process_info"):
            pid = proc.findtext("pid", "")
            if pid.isdigit():
                jobs[pid] = dict(pid=pid, kind=proc.findtext("type"),
                                 memory=number(proc.findtext("used_memory")),
                                 command=proc.findtext("process_name"))
        for (index, pid), row in metrics.items():
            if index != card["index"]:
                continue
            job = jobs.setdefault(pid, dict(pid=pid, kind=row.get("type"),
                                            memory=number(row.get("fb")), command=row.get("command")))
            job.update(sm=number(row.get("sm")), bandwidth=number(row.get("mem")))
        card["jobs"] = list(jobs.values())


def cpu():
    with open("/proc/stat") as stat:
        values = list(map(int, stat.readline().split()[1:9]))
    return sum(values), values[3] + values[4]


def parse_report(output):
    report = ET.fromstring(output)
    gpus = report.findall("gpu")
    cards = [read_gpu(gpu, index) for index, gpu in enumerate(gpus)]
    return report, gpus, cards


def collect():
    start, idle = cpu()
    output = subprocess.check_output(["nvidia-smi", "-q", "-x"], timeout=5)
    report, gpus, cards = parse_report(output)
    process_error = False
    try:
        read_jobs(gpus, cards)
    except (subprocess.SubprocessError, OSError):
        process_error = True
    time.sleep(0.2)
    end, idle_end = cpu()
    with open("/proc/meminfo") as info:
        mem = {line.split(":")[0]: int(line.split()[1]) for line in info
               if line.startswith(("MemTotal:", "MemAvailable:"))}
    disk = os.statvfs(sys.argv[1])
    return dict(driver=report.findtext("driver_version"), cuda=report.findtext("cuda_version"),
                cpu=100 * (1 - (idle_end-idle) / max(1, end-start)),
                ram=mem["MemTotal"]/1048576, available=mem["MemAvailable"]/1048576,
                disk=disk.f_blocks*disk.f_frsize/2**40, free=disk.f_bavail*disk.f_frsize/2**40,
                process_error=process_error, cards=sorted(cards, key=lambda g: g["index"]))


if __name__ == "__main__":
    print(json.dumps(collect()))
