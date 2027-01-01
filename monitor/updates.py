"""Check the public release feed without accessing monitoring data."""
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen


VERSION = "0.2.2"
REPO = "yjt73/remote-gpu-monitor"
RELEASES = f"https://github.com/{REPO}/releases"


def version_number(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]{1,9}(?:\.[0-9]{1,9}){2}", tag):
        raise ValueError("Invalid release version")
    return tuple(map(int, tag.removeprefix("v").split(".")))


def latest_update():
    request = Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                      headers={"User-Agent": "GPU-Monitor", "Accept": "application/vnd.github+json"})
    try:
        with urlopen(request, timeout=10) as response:
            data = json.loads(response.read(1024 * 1024))
    except HTTPError as error:
        if error.code in (403, 429):
            return "", "GitHub 限制访问，请稍后重试"
        if error.code == 404:
            return "", "未找到正式版本，请稍后重试"
        raise
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        raise ValueError("Invalid release")
    tag = data.get("tag_name")
    return (tag if version_number(tag) > version_number(VERSION) else ""), ""
