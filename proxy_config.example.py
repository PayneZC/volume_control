"""
代理配置模板（脱敏版）。

使用方法：复制本文件为 proxy_config.py，并填入自己的订阅地址：
    copy proxy_config.example.py proxy_config.py

proxy_config.py 含真实订阅地址，已被 .gitignore 排除，请勿提交到公开仓库。
打包时配置会内嵌进 exe，修改后需重新执行 build.ps1 / build.bat。
"""

# Clash/Mihomo 格式订阅链接；留空则代理功能不可用
SUBSCRIPTION_URL = ""

# 混合代理端口（HTTP/SOCKS 共用）
# 使用 Clash 生态默认 7897，便于系统代理 / 各类客户端对齐；
# 仅在检测端口占用时才自动偏移到空闲端口
MIXED_PORT = 7897

# Mihomo REST API 端口（Clash 生态默认 9097；占用时同样自动偏移）
CONTROLLER_PORT = 9097

# API 密钥；留空表示无鉴权（仅监听 127.0.0.1）
CONTROLLER_SECRET = ""

# 优先使用的节点选择组名称；留空则自动选取第一个 Selector 组
PREFERRED_SELECTOR_GROUP = ""

# 延迟测速 URL（对齐 Clash Verge：Cloudflare generate_204，国内可达性更好）
DELAY_TEST_URL = "http://cp.cloudflare.com/generate_204"

# 延迟测速超时（毫秒）
DELAY_TEST_TIMEOUT_MS = 5000

# Mihomo 可执行文件名（Windows x64）
MIHOMO_EXE_NAME = "mihomo.exe"

# GitHub 发布页（用于自动下载 Mihomo 内核）
MIHOMO_RELEASE_API = "https://api.github.com/repos/MetaCubeX/mihomo/releases/latest"
