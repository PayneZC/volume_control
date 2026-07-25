"""打包前确保 Mihomo 内核与 GeoIP/GeoSite 数据库已就绪（内置进 exe）。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"
GEODATA_DIR = BIN_DIR / "geodata"
MIHOMO_TARGET = BIN_DIR / "mihomo.exe"
MIHOMO_MIN_SIZE = 5 * 1024 * 1024

MIHOMO_ZIP_URLS = [
    "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.12/mihomo-windows-amd64-v1.19.12.zip",
    "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.11/mihomo-windows-amd64-v1.19.11.zip",
]
GITHUB_API = "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"

# Mihomo 规则依赖的 Geo 数据（避免其他电脑启动时从 GitHub 下载失败）
GEODATA_FILES = {
    "geoip.metadb": "https://github.com/MetaCubeX/meta-rules-dat/releases/download/latest/geoip.metadb",
    "geosite.dat": "https://github.com/MetaCubeX/meta-rules-dat/releases/download/latest/geosite.dat",
}
GEODATA_MIN_SIZE = 64 * 1024


def _download(url: str, dest: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "VolumeControl-Build/1.0"})
    with urllib.request.urlopen(request, timeout=180) as response:
        dest.write_bytes(response.read())


def _extract_mihomo(zip_path: Path, target: Path) -> None:
    extract_dir = BIN_DIR / "_mihomo_extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
        exe_path = None
        for root, _, files in os.walk(extract_dir):
            for filename in files:
                if filename.lower().endswith(".exe"):
                    exe_path = Path(root) / filename
                    break
            if exe_path:
                break
        if exe_path is None:
            raise RuntimeError("压缩包内未找到 mihomo.exe")
        if target.exists():
            target.unlink()
        shutil.move(str(exe_path), str(target))
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
        zip_path.unlink(missing_ok=True)


def _try_local_proxy_cache(filename: str) -> Path | None:
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "VolumeControl" / "proxy" / filename
    if local.is_file() and local.stat().st_size >= GEODATA_MIN_SIZE:
        return local
    return None


def ensure_mihomo() -> bool:
    if MIHOMO_TARGET.is_file() and MIHOMO_TARGET.stat().st_size >= MIHOMO_MIN_SIZE:
        print(f"mihomo.exe already exists ({MIHOMO_TARGET.stat().st_size} bytes)")
        return True

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    cached = _try_local_proxy_cache("mihomo.exe")
    if cached and cached.stat().st_size >= MIHOMO_MIN_SIZE:
        shutil.copy2(cached, MIHOMO_TARGET)
        print(f"Copied mihomo from local cache -> {MIHOMO_TARGET}")
        return True

    zip_path = BIN_DIR / "mihomo-download.zip"
    for url in MIHOMO_ZIP_URLS:
        try:
            print(f"Downloading mihomo: {url}")
            _download(url, zip_path)
            _extract_mihomo(zip_path, MIHOMO_TARGET)
            print(f"mihomo ready -> {MIHOMO_TARGET}")
            return True
        except Exception as exc:
            print(f"mihomo download failed: {exc}")

    try:
        request = urllib.request.Request(GITHUB_API, headers={"User-Agent": "VolumeControl-Build/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response:
            release = json.loads(response.read().decode("utf-8"))
        for asset in release.get("assets", []):
            name = asset.get("name", "").lower()
            if "windows" in name and "amd64" in name and name.endswith(".zip"):
                url = asset.get("browser_download_url")
                if url:
                    print(f"Downloading mihomo: {url}")
                    _download(url, zip_path)
                    _extract_mihomo(zip_path, MIHOMO_TARGET)
                    print(f"mihomo ready -> {MIHOMO_TARGET}")
                    return True
    except Exception as exc:
        print(f"mihomo github api failed: {exc}")

    return False


def ensure_geodata() -> bool:
    GEODATA_DIR.mkdir(parents=True, exist_ok=True)
    ok = True
    for filename, url in GEODATA_FILES.items():
        target = GEODATA_DIR / filename
        if target.is_file() and target.stat().st_size >= GEODATA_MIN_SIZE:
            print(f"{filename} already exists ({target.stat().st_size} bytes)")
            continue

        cached = _try_local_proxy_cache(filename)
        if cached is not None:
            shutil.copy2(cached, target)
            print(f"Copied {filename} from local cache -> {target}")
            continue

        try:
            print(f"Downloading {filename}: {url}")
            _download(url, target)
            print(f"{filename} ready -> {target}")
        except Exception as exc:
            print(f"ERROR: failed to prepare {filename}: {exc}")
            ok = False
    return ok


def main() -> int:
    mihomo_ok = ensure_mihomo()
    geodata_ok = ensure_geodata()
    if not mihomo_ok:
        print("ERROR: mihomo.exe missing")
        return 1
    if not (GEODATA_DIR / "geoip.metadb").is_file():
        print("ERROR: geoip.metadb missing (required for GEOIP rules)")
        return 1
    if not geodata_ok:
        print("WARNING: geosite.dat missing, GEOSITE rules may fail on first run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
