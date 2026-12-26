"""Shared pytest fixtures for isolated workspaces and CLI tool stubs."""

import json
import os
from pathlib import Path
import shlex
import sys
import pytest

from tests.helpers import PNG_1X1, REPO_ROOT


GALLERY_DL_STUB = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
from urllib.parse import urlsplit

PNG = {PNG_1X1!r}
args = sys.argv[1:]
log_path = os.environ.get("STUB_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"tool": "gallery-dl", "args": args}}) + "\\n")

dest = None
if "-D" in args:
    dest = Path(args[args.index("-D") + 1])
url = args[-1]

rate_limited = set(os.environ.get("STUB_429_URLS", "").split())
fail_urls = set(os.environ.get("STUB_FAIL_URLS", "").split())
if url in rate_limited:
    print("HTTP Error 429: Too Many Requests", file=sys.stderr)
    sys.exit(1)
if url in fail_urls:
    print(f"HTTP Error 404: Not Found for {{url}}", file=sys.stderr)
    sys.exit(1)

ext = Path(urlsplit(url).path).suffix or ".png"
if os.environ.get("STUB_IMGUR_REMOVED") == "1" and "i.imgur.com" in url:
    out = dest / "removed.png"
else:
    out = dest / f"downloaded{{ext}}"
out.write_bytes(PNG)
"""


YT_DLP_STUB = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
log_path = os.environ.get("STUB_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"tool": "yt-dlp", "args": args}}) + "\\n")

rate_limited = set(os.environ.get("STUB_429_URLS", "").split())
fail_urls = set(os.environ.get("STUB_FAIL_URLS", "").split())

if "-J" in args:
    url = args[-1]
    if url in rate_limited:
        print("ERROR: HTTP Error 429: Too Many Requests", file=sys.stderr)
        sys.exit(1)
    if url in fail_urls:
        print(f"ERROR: Unable to download {{url}}", file=sys.stderr)
        sys.exit(1)
    formats = [
        {{"format_id": "v720", "url": url, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 720, "tbr": 1500}},
    ]
    dash_video_only = os.environ.get("STUB_DASH_VIDEO_ONLY") == "1"
    if not (dash_video_only and url.endswith(".mpd")):
        formats.append(
            {{"format_id": "a128", "url": url, "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128}}
        )
    print(json.dumps({{"id": "stub", "title": "stub", "formats": formats}}))
    sys.exit(0)

if "--load-info-json" in args:
    fmt_selector = args[args.index("-f") + 1] if "-f" in args else ""
    out_template = args[args.index("-o") + 1]
    out_path = Path(out_template.replace("%(ext)s", "mp4"))
    out_path.write_bytes(b"FAKE_MP4_DATA:" + fmt_selector.encode("utf-8"))
    sys.exit(0)

print("Unexpected yt-dlp invocation", file=sys.stderr)
sys.exit(2)
"""


FFMPEG_STUB = f"""#!{sys.executable}
import json, os, sys

args = sys.argv[1:]
log_path = os.environ.get("STUB_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"tool": "ffmpeg", "args": args}}) + "\\n")

data = b""
if "-i" in args:
    try:
        with open(args[args.index("-i") + 1], "rb") as f:
            data = f.read()
    except OSError:
        pass
print("Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'input.mp4':", file=sys.stderr)
print("  Duration: 00:00:05.50, start: 0.000000, bitrate: 1200 kb/s", file=sys.stderr)
print("  Stream #0:0[0x1](und): Video: h264 (High), yuv420p, 1280x720 [SAR 1:1 DAR 16:9], 30 fps", file=sys.stderr)
if b"acodec=none" not in data:
    print("  Stream #0:1[0x2](und): Audio: aac (LC), 48000 Hz, stereo, fltp, 128 kb/s", file=sys.stderr)
sys.exit(1)
"""


OSASCRIPT_STUB = f"""#!{sys.executable}
import json, os, sys

args = sys.argv[1:]
script = sys.stdin.read()
log_path = os.environ.get("STUB_LOG")
if log_path:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"tool": "osascript", "args": args, "script": script}}) + "\\n")
if os.environ.get("STUB_OSASCRIPT_FAIL") == "1":
    print("osascript: simulated notification failure", file=sys.stderr)
    sys.exit(1)
"""


def _python_bin_dir(tmp_path):
    """Return a directory containing a python3 executable matching sys.executable."""
    exe = Path(sys.executable)
    candidate = exe.parent / "python3"
    if candidate.exists() and candidate.resolve() == exe.resolve():
        return str(exe.parent)
    shim_dir = tmp_path / "py_bin"
    shim_dir.mkdir(exist_ok=True)
    shim = shim_dir / "python3"
    if not shim.exists():
        shim.write_text(f'#!/bin/sh\nexec {shlex.quote(str(exe))} "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
    return str(shim_dir)


@pytest.fixture
def repo_root():
    return REPO_ROOT


@pytest.fixture
def python_env(tmp_path):
    """Environment whose PATH resolves `python3` to the active pytest interpreter."""
    env = os.environ.copy()
    py_dir = _python_bin_dir(tmp_path)
    existing = env.get("PATH", "")
    env["PATH"] = f"{py_dir}{os.pathsep}{existing}" if existing else py_dir
    return env


@pytest.fixture
def stub_tools(tmp_path):
    """Create executable mock gallery-dl, yt-dlp, and ffmpeg tools and return env helper."""
    bin_dir = tmp_path / "stub_bin"
    bin_dir.mkdir()
    log_file = tmp_path / "stub_calls.jsonl"

    for name, body in (
        ("gallery-dl", GALLERY_DL_STUB),
        ("yt-dlp", YT_DLP_STUB),
        ("ffmpeg", FFMPEG_STUB),
        ("osascript", OSASCRIPT_STUB),
    ):
        script = bin_dir / name
        script.write_text(body, encoding="utf-8")
        script.chmod(0o755)

    python_dir = _python_bin_dir(tmp_path)

    def make_env(**extra):
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join([str(bin_dir), python_dir, "/usr/bin", "/bin"])
        env["STUB_LOG"] = str(log_file)
        env.update(extra)
        return env

    def read_calls():
        if not log_file.is_file():
            return []
        return [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line]

    return {"bin_dir": bin_dir, "log_file": log_file, "env": make_env, "calls": read_calls}


@pytest.fixture
def workspace(tmp_path):
    """Isolated state, inbox, queue, mapping, backup, and organized media root."""
    state = tmp_path / "state"
    media_home = tmp_path / "gdrive" / "Reddit Saved Media"
    inbox = media_home / "Captures"
    queue = media_home / "Media Queue"
    mapping = media_home / "organize.toml"
    backup = media_home / "Backup"
    organized_root = tmp_path / "gdrive" / "Media"

    for folder in (state, inbox, queue, organized_root):
        folder.mkdir(parents=True, exist_ok=True)

    return {
        "tmp": tmp_path,
        "state": state,
        "media_home": media_home,
        "inbox": inbox,
        "queue": queue,
        "mapping": mapping,
        "backup": backup,
        "root": organized_root,
    }
