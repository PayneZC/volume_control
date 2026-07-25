# VolumeControl 音量控制悬浮条

一款 Windows 桌面悬浮工具，基于 **PySide6** 开发。以 iOS 玻璃拟态风格的侧边悬浮条为核心，集音量控制、输出设备切换、时间查看、快捷工具启动与 Mihomo 代理管理于一体。

## 功能特性

### 悬浮条主体
- 屏幕右缘停靠的毛玻璃悬浮条，无边框、置顶、可上下拖拽
- 自动隐藏：鼠标离开后收起为屏幕右缘的细提示条，悬停提示条即重新展开
- 支持托盘菜单调节透明度、开关自动隐藏

### 音量控制
- 音量滑块、加/减步进按钮、静音切换（基于 pycaw）
- 实时百分比显示，静音状态红色高亮
- 一键切换音频输出设备

### 时间与快捷工具
- 顶部时间/日期芯片：时分 + 月日星期，悬停查看完整日期
- 「工具」按钮向左弹出玻璃风格磁贴面板，内置计算器、闹钟时钟、记事本、截图、任务管理器、系统设置
- 支持添加自定义快捷方式（本地程序自动提取 exe 图标，也支持 `ms-settings:` 等系统 URI），右键磁贴可删除

### 代理管理（可选）
- 集成 [Mihomo](https://github.com/MetaCubeX/mihomo) 内核，支持 Clash 格式订阅
- 悬浮条实时显示连接状态、当前节点与延迟色标
- 代理面板支持模式切换（规则/全局/直连）、节点测速与一键切换、系统代理开关

### 其他
- 系统托盘常驻，单实例运行（二次启动自动唤醒已有窗口）
- 一键打包为单文件绿色 exe

## 项目结构

```
volume_control/
├─ main.py                    # 程序入口：单实例锁、系统托盘、窗口装配
├─ dock_widget.py             # 悬浮条主体：UI、自动隐藏、时间芯片、快捷工具面板
├─ volume_manager.py          # 系统音量/静音/输出设备管理（pycaw）
├─ proxy_manager.py           # Mihomo 进程与订阅、节点、测速管理
├─ proxy_panel.py             # 代理控制面板 UI
├─ proxy_config_loader.py     # 代理配置加载（开发读源码 / 打包用内嵌）
├─ proxy_config.example.py    # 代理配置模板（复制为 proxy_config.py 使用）
├─ system_proxy.py            # Windows 系统代理读写
├─ create_icon.py             # 生成应用图标 app.ico
├─ scripts/
│  └─ ensure_mihomo.py        # 打包前自动下载 Mihomo 内核与 Geo 数据
├─ bin/                       # Mihomo 内核与 geodata（脚本自动填充，不入库）
├─ volume_control.spec        # PyInstaller 打包配置
├─ build.bat / build.ps1      # 一键打包脚本
└─ requirements.txt           # Python 依赖
```

## 快速开始（开发运行）

环境要求：Windows 10/11，Python 3.10+

```bat
:: 1. 安装依赖
pip install -r requirements.txt

:: 2. 配置代理订阅（可选，不需要代理功能可跳过）
copy proxy_config.example.py proxy_config.py
:: 编辑 proxy_config.py，填入自己的 SUBSCRIPTION_URL

:: 3. 运行
python main.py
```

## 构建打包

```bat
build.bat
```

或使用 PowerShell：

```powershell
.\build.ps1
```

脚本会自动完成：依赖检查 → 生成图标 → 下载 Mihomo 内核与 Geo 数据（`scripts/ensure_mihomo.py`，仅首次需要联网）→ PyInstaller 单文件打包。

产物：

- `dist\VolumeControl.exe` — 单文件绿色版
- `dist\VolumeControl_Win64_Portable.zip` — 可分发压缩包

> 注意：打包时 `proxy_config.py` 会内嵌进 exe，修改配置后需重新打包。

## 配置与数据

| 位置 | 说明 |
|------|------|
| `proxy_config.py` | 代理订阅地址等敏感配置，**已被 .gitignore 排除，请勿提交** |
| `%LOCALAPPDATA%\VolumeControl\custom_tools.json` | 自定义快捷工具列表 |
| `%LOCALAPPDATA%\VolumeControl\proxy\` | Mihomo 运行时配置、订阅缓存与日志 |

## 使用提示

- **展开/收起**：鼠标悬停屏幕右缘的细提示条展开工具条；鼠标离开约 0.3 秒后自动收起
- **移动位置**：拖拽滑块右侧的手柄可上下移动悬浮条
- **托盘菜单**：右键托盘图标可显示/隐藏面板、切换输出设备、调节透明度、控制代理

## 许可

本项目仅供学习交流使用。Mihomo 内核版权归 [MetaCubeX](https://github.com/MetaCubeX/mihomo) 所有。
