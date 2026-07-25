"""
代理配置加载。

- 打包后：仅使用编译进 exe 的内置 proxy_config，不读取、不释放任何外部配置文件。
- 开发时：从项目目录 proxy_config.py 加载，便于本地调试。
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _load_module_from_file(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("proxy_config_runtime", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载配置文件: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_proxy_config(*, reload_embedded: bool = False) -> ModuleType:
    """加载代理配置。打包版绝不访问 exe 同目录下的外部文件。"""
    if getattr(sys, "frozen", False):
        import proxy_config

        if reload_embedded:
            return importlib.reload(proxy_config)
        return proxy_config

    # 开发环境：读取源码目录配置
    dev_config = Path(__file__).resolve().parent / "proxy_config.py"
    if dev_config.is_file():
        return _load_module_from_file(dev_config)

    import proxy_config

    return proxy_config


# 全局配置模块，供 proxy_manager 使用
cfg = load_proxy_config()
