#!/usr/bin/env python3
"""Build OS-specific release packages and SHA256SUMS.txt from dist/."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import tarfile
import time
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

MAC_COMMAND = """#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$ROOT_DIR/dist"

if command -v python3 >/dev/null 2>&1; then
  PORT=$(python3 -c '
import socket
for p in range(8766, 8866):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", p)) != 0:
            print(p)
            break
')
  URL="http://127.0.0.1:${PORT}/"
  echo "正在启动「习概备考通」本地离线服务: $URL"
  echo "按 Ctrl+C 或关闭此终端窗口即可停止服务。"
  (sleep 0.6 && open "$URL") &
  exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$DIST_DIR"
else
  echo "未检测到 python3，直接打开离线单文件 dist/index.html ..."
  open "$DIST_DIR/index.html"
fi
"""

MAC_README = """习概备考通 · macOS 离线版使用说明
====================================

1. 双击「启动软件_Mac.command」即可自动打开浏览器开始使用。
2. 如遇 macOS 安全提示“无法验证开发者”：
   请按住 Control 键点击「启动软件_Mac.command」（或右键），选择「打开」，在弹窗中再点一次「打开」即可。
3. 零依赖方式：也可以直接双击 dist/index.html 在任意浏览器（Safari / Chrome / Edge）中离线打开。
"""

WIN_BAT = (
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "setlocal\r\n"
    'set "ROOT_DIR=%~dp0"\r\n'
    'set "DIST_DIR=%ROOT_DIR%dist"\r\n'
    "\r\n"
    "where python >nul 2>nul\r\n"
    "if %errorlevel%==0 (\r\n"
    "  echo 正在启动「习概备考通」本地离线服务 http://127.0.0.1:8766/ ...\r\n"
    '  start "" "http://127.0.0.1:8766/"\r\n'
    '  python -m http.server 8766 --bind 127.0.0.1 --directory "%DIST_DIR%"\r\n'
    "  goto :eof\r\n"
    ")\r\n"
    "\r\n"
    "where py >nul 2>nul\r\n"
    "if %errorlevel%==0 (\r\n"
    "  echo 正在启动「习概备考通」本地离线服务 http://127.0.0.1:8766/ ...\r\n"
    '  start "" "http://127.0.0.1:8766/"\r\n'
    '  py -3 -m http.server 8766 --bind 127.0.0.1 --directory "%DIST_DIR%"\r\n'
    "  goto :eof\r\n"
    ")\r\n"
    "\r\n"
    "echo 未检测到 Python，直接打开离线单文件 dist\\index.html ...\r\n"
    'start "" "%DIST_DIR%\\index.html"\r\n'
)

WIN_README = (
    "习概备考通 · Windows 离线版使用说明\r\n"
    "======================================\r\n\r\n"
    "1. 解压压缩包后，双击「启动软件_Windows.bat」即可自动打开浏览器使用。\r\n"
    "2. 若 Windows Defender SmartScreen 弹出提示，点击「更多信息」->「仍要运行」即可。\r\n"
    "3. 零依赖方式：也可以直接双击 dist\\index.html 用 Edge / Chrome 离线打开。\r\n"
)


def detect_version(explicit: str | None) -> str:
    raw = explicit.strip() if explicit else ""
    if not raw:
        pkg_path = ROOT_DIR / "package.json"
        if pkg_path.is_file():
            raw = str(json.loads(pkg_path.read_text(encoding="utf-8")).get("version", "")).strip()
        elif (ROOT_DIR / "VERSION").is_file():
            raw = (ROOT_DIR / "VERSION").read_text(encoding="utf-8").strip()
    if not raw:
        raise ValueError("Unable to determine release version from --version, package.json, or VERSION")
    return raw.lstrip("v")


def add_zip_bytes(
    zf: zipfile.ZipFile,
    arcname: str,
    data: bytes,
    mode: int,
    now_tt: tuple[int, ...],
) -> None:
    zi = zipfile.ZipInfo(arcname, date_time=now_tt[:6])
    zi.create_system = 3
    zi.external_attr = (0o100000 | mode) << 16
    zf.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED)


def read_lf_bytes(path: Path) -> bytes:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def package_release(
    dist_dir: Path,
    out_dir: Path,
    version: str,
    single_dist_dir: Path | None = None,
) -> None:
    if not (dist_dir / "index.html").is_file():
        raise FileNotFoundError(f"未找到 {dist_dir / 'index.html'}，请先运行 npm run build")
    effective_single_dir = (
        single_dist_dir
        if single_dist_dir is not None and (single_dist_dir / "index.html").is_file()
        else dist_dir
    )

    serve_py = ROOT_DIR / "deploy" / "serve.py"
    telemetry_py = ROOT_DIR / "deploy" / "telemetry_engine.py"
    sync_py = ROOT_DIR / "deploy" / "sync_engine.py"
    telemetry_sql = ROOT_DIR / "deploy" / "telemetry_schema.sql"
    telemetry_env = ROOT_DIR / "deploy" / "telemetry.env.example"
    baota_conf = ROOT_DIR / "deploy" / "baota-proxy.conf"
    install_sh = ROOT_DIR / "deploy" / "install.sh"
    license_file = ROOT_DIR / "LICENSE"
    readme_file = ROOT_DIR / "README.md"

    for required in (serve_py, telemetry_py, sync_py, telemetry_sql, telemetry_env, baota_conf, install_sh, license_file, readme_file):
        if not required.is_file():
            raise FileNotFoundError(f"Missing required release file: {required}")

    ver_clean = detect_version(version)
    ver_tag = f"v{ver_clean}"

    out_dir.mkdir(parents=True, exist_ok=True)
    now_tt = time.localtime()
    mtime_epoch = int(time.time())
    dist_files = sorted(p for p in dist_dir.rglob("*") if p.is_file())
    single_files = sorted(p for p in effective_single_dir.rglob("*") if p.is_file())

    # 1. Linux server package (used by deploy/install.sh)
    linux_server_tgz = out_dir / f"xigai-exam-prep-linux-server-{ver_tag}.tar.gz"
    with tarfile.open(linux_server_tgz, "w:gz") as tf:
        def add_tar(arcname: str, data: bytes, mode: int) -> None:
            ti = tarfile.TarInfo(arcname)
            ti.size = len(data)
            ti.mode = mode
            ti.mtime = mtime_epoch
            tf.addfile(ti, io.BytesIO(data))

        for p in dist_files:
            rel = p.relative_to(dist_dir).as_posix()
            add_tar(f"dist/{rel}", p.read_bytes(), 0o644)

        add_tar("deploy/serve.py", read_lf_bytes(serve_py), 0o755)
        add_tar("deploy/telemetry_engine.py", read_lf_bytes(telemetry_py), 0o755)
        add_tar("deploy/sync_engine.py", read_lf_bytes(sync_py), 0o755)
        add_tar("deploy/telemetry_schema.sql", read_lf_bytes(telemetry_sql), 0o644)
        add_tar("deploy/telemetry.env.example", read_lf_bytes(telemetry_env), 0o644)
        add_tar("deploy/baota-proxy.conf", read_lf_bytes(baota_conf), 0o644)
        add_tar("deploy/install.sh", read_lf_bytes(install_sh), 0o755)
        add_tar("VERSION", f"{ver_tag}\n".encode("utf-8"), 0o644)
        add_tar("LICENSE", read_lf_bytes(license_file), 0o644)
        add_tar("README.md", read_lf_bytes(readme_file), 0o644)

    # 2. Single-file offline HTML
    single_html = out_dir / f"xigai-exam-prep-offline-singlefile-{ver_tag}.html"
    shutil.copy2(effective_single_dir / "index.html", single_html)

    # 3. Windows offline zip
    win_zip = out_dir / f"xigai-exam-prep-windows-{ver_tag}.zip"
    with zipfile.ZipFile(win_zip, "w") as zf:
        add_zip_bytes(
            zf,
            "习概备考通-Windows/启动软件_Windows.bat",
            WIN_BAT.encode("utf-8"),
            0o755,
            now_tt,
        )
        add_zip_bytes(
            zf,
            "习概备考通-Windows/使用说明.txt",
            WIN_README.encode("utf-8"),
            0o644,
            now_tt,
        )
        for p in single_files:
            rel = p.relative_to(effective_single_dir).as_posix()
            add_zip_bytes(zf, f"习概备考通-Windows/dist/{rel}", p.read_bytes(), 0o644, now_tt)

    # 4. macOS offline zip
    mac_zip = out_dir / f"xigai-exam-prep-macos-{ver_tag}.zip"
    with zipfile.ZipFile(mac_zip, "w") as zf:
        add_zip_bytes(
            zf,
            "习概备考通-macOS/启动软件_Mac.command",
            MAC_COMMAND.encode("utf-8"),
            0o755,
            now_tt,
        )
        add_zip_bytes(
            zf,
            "习概备考通-macOS/使用说明.txt",
            MAC_README.encode("utf-8"),
            0o644,
            now_tt,
        )
        for p in single_files:
            rel = p.relative_to(effective_single_dir).as_posix()
            add_zip_bytes(zf, f"习概备考通-macOS/dist/{rel}", p.read_bytes(), 0o644, now_tt)

    artifacts = [linux_server_tgz, single_html, win_zip, mac_zip]
    checksum_lines = [f"{sha256_file(item)}  {item.name}" for item in artifacts]
    checksum_path = out_dir / "SHA256SUMS.txt"
    checksum_path.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8", newline="\n")

    for artifact in [*artifacts, checksum_path]:
        print(f"Generated: {artifact.name} ({artifact.stat().st_size} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Package release artifacts and SHA256SUMS.txt")
    parser.add_argument("--dist-dir", type=Path, default=Path("dist"))
    parser.add_argument("--single-dist-dir", type=Path, default=Path("dist-single"))
    parser.add_argument("--out-dir", type=Path, default=Path("release-artifacts"))
    parser.add_argument("--version", type=str, default=None)
    args = parser.parse_args()
    version = detect_version(args.version)
    package_release(args.dist_dir, args.out_dir, version, args.single_dist_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
