import base64
from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
import shlex
import time

import paramiko
from win32ctypes.pywin32 import win32cred, pywintypes
from PyQt5.QtCore import QSettings


CREDENTIAL_PREFIX = "GPU-Monitor/"


@dataclass(frozen=True)
class Host:
    name: str
    address: str
    port: int
    user: str
    key: str = ""
    disk: str = "~"

    @property
    def endpoint(self):
        address = f"[{self.address}]" if ":" in self.address else self.address
        return f"{address}:{self.port}"


def settings():
    return QSettings("GPU-Monitor", "Connections")


def hosts():
    items = json.loads(settings().value("servers", "[]", type=str))
    return [Host(**item) for item in items]


def save_hosts(items):
    config = settings()
    config.setValue("servers", json.dumps([asdict(item) for item in items]))
    config.sync()
    if config.status() != QSettings.NoError:
        raise OSError("无法保存服务器列表")


def configure(name, address, port, user, previous=None):
    matches = [h for h in hosts() if h.address == address and h.port == port]
    if any(h.user == user and h != previous for h in matches):
        raise ValueError("此地址和账号已存在，请编辑已有连接。")
    if previous in matches:
        return replace(previous, name=name, user=user)
    if matches:
        return replace(matches[0], name=name, user=user)
    return Host(name, address, port, user)


def target(host):
    identifier = host.user.encode("utf-8").hex()
    return CREDENTIAL_PREFIX + host.endpoint + "/" + identifier


def save_account(host, previous, value):
    items = hosts()
    if previous:
        items[items.index(previous)] = host
    else:
        items.append(host)
    if value:
        win32cred.CredWrite(dict(TargetName=target(host), UserName=host.user,
            Type=win32cred.CRED_TYPE_GENERIC, Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE,
            CredentialBlob=value), 0)
    save_hosts(items)


def remove(host):
    items = hosts()
    items.remove(host)
    for name in credential_names(host):
        try:
            entry = win32cred.CredRead(name, win32cred.CRED_TYPE_GENERIC, 0)
            if entry and entry["UserName"] == host.user:
                win32cred.CredDelete(name, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                raise
    save_hosts(items)


def credential_names(host):
    # 旧版部分凭据直接使用用户名作为标识，读取时核对账号以避免误用。
    legacy = CREDENTIAL_PREFIX + host.endpoint + "/" + host.user
    return target(host), legacy


def saved_credential_names():
    try:
        entries = win32cred.CredEnumerate(CREDENTIAL_PREFIX + "*", 0)
    except pywintypes.error as exc:
        if exc.winerror == 1168:
            return []
        raise
    return [entry["TargetName"] for entry in entries
            if entry["Type"] == win32cred.CRED_TYPE_GENERIC
            and entry["TargetName"].casefold().startswith(CREDENTIAL_PREFIX.casefold())]


def clear_user_data():
    # 卸载时包括已从服务器列表移除的账号和旧版凭据。
    for name in saved_credential_names():
        try:
            win32cred.CredDelete(name, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                raise
    if saved_credential_names():
        raise OSError("仍有未删除的 GPU Monitor 凭据")
    config = settings()
    config.clear()
    config.sync()
    if config.status() != QSettings.NoError or config.allKeys():
        raise OSError("无法清除 GPU Monitor 连接配置")


def password(host):
    for name in credential_names(host):
        try:
            entry = win32cred.CredRead(name, win32cred.CRED_TYPE_GENERIC, 0)
        except pywintypes.error as exc:
            if exc.winerror != 1168:
                raise
            continue
        if entry and entry["UserName"] == host.user:
            return entry["CredentialBlob"].decode("utf-16-le")
    return None


class UnknownKey(Exception):
    def __init__(self, key):
        self.key = key.get_name() + " " + key.get_base64()
        digest = hashlib.sha256(key.asbytes()).digest()
        self.fingerprint = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


class VerifyKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        raise UnknownKey(key)


def connect(host, secret=None):
    if secret is None:
        secret = password(host)
    if not secret:
        raise ValueError("请在连接设置中输入用户名和密码")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(VerifyKey())
    if host.key:
        kind, raw = host.key.split()
        name = host.address if host.port == 22 else f"[{host.address}]:{host.port}"
        client.get_host_keys().add(name, kind, paramiko.PKey.from_type_string(kind, base64.b64decode(raw)))
    try:
        client.connect(host.address, port=host.port, username=host.user, password=secret, timeout=6,
                       banner_timeout=6, auth_timeout=6, allow_agent=False, look_for_keys=False)
        client.get_transport().set_keepalive(20)
        return client
    except Exception:
        client.close()
        raise


def snapshot(client, host):
    probe = Path(__file__).with_name("probe.py").read_bytes()
    disk = shlex.quote(host.disk) if host.disk.startswith("/") else "~"
    stdin, stdout, stderr = client.exec_command("python3 - " + disk, timeout=10)
    channel = stdout.channel
    try:
        stdin.write(probe)
        stdin.flush()
        channel.shutdown_write()
        deadline = time.monotonic() + 12
        output = bytearray()
        while not channel.exit_status_ready() or channel.recv_ready():
            if time.monotonic() > deadline:
                raise TimeoutError("采集超时")
            if channel.recv_ready():
                output.extend(channel.recv(65536))
            else:
                time.sleep(0.05)
        if channel.recv_exit_status():
            raise RuntimeError(stderr.read().decode("utf-8", "replace").strip()[-150:])
        return json.loads(output)
    finally:
        channel.close()


