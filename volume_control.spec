import sys
import os

sys.setrecursionlimit(5000)

block_cipher = None
# Mihomo 内核作为二进制打入包内，其他电脑无需联网下载
_binaries = []
_mihomo_bin = os.path.join(os.path.abspath('.'), 'bin', 'mihomo.exe')
if os.path.isfile(_mihomo_bin):
    _binaries.append((_mihomo_bin, 'bin'))
# 资源文件（不含 mihomo.exe，避免重复打包）
_datas = [('app.ico', '.')]
_bin_dir = os.path.join(os.path.abspath('.'), 'bin')
if os.path.isdir(_bin_dir):
    for name in os.listdir(_bin_dir):
        if name.lower().endswith('.exe'):
            continue
        src = os.path.join('bin', name)
        if os.path.isfile(src):
            _datas.append((src, 'bin'))
_geodata_dir = os.path.join(os.path.abspath('.'), 'bin', 'geodata')
if os.path.isdir(_geodata_dir):
    for name in os.listdir(_geodata_dir):
        src = os.path.join('bin', 'geodata', name)
        if os.path.isfile(src):
            _datas.append((src, 'bin/geodata'))
# 精确声明 pycaw 相关隐式导入，避免 collect_submodules 带入可选模块。
pycaw_hidden_imports = [
    'pycaw',
    'pycaw.pycaw',
    'pycaw.api.policyconfig',
    'pycaw.utils',
    'comtypes',
    'comtypes.client',
    'yaml',
    'certifi',
    'proxy_config',
    'proxy_config_loader',
    'proxy_manager',
    'system_proxy',
    'proxy_panel',
]
# 显式排除与本项目无关的大型模块与可选功能，减小发布体积。
excluded_modules = [
    'numpy',
    'pandas',
    'scipy',
    'matplotlib',
    'sklearn',
    'jupyter',
    'IPython',
    'pythonnet',
    'webview',
    'tkinter',
    'pycaw.magic',
    'pycaw.callbacks',
]

a = Analysis(
    ['main.py'],
    pathex=[os.path.abspath('.')],
    binaries=_binaries,
    datas=_datas,
    hiddenimports=pycaw_hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
    optimize=1,
)

# 在 Analysis 阶段对二进制和数据做白名单外裁剪，去掉未使用的 Qt 组件。
trim_fragments = [
    'pyside6\\qt6pdf.dll',
    'pyside6\\qt6qml.dll',
    'pyside6\\qt6qmlmeta.dll',
    'pyside6\\qt6qmlmodels.dll',
    'pyside6\\qt6qmlworkerscript.dll',
    'pyside6\\qt6quick.dll',
    'pyside6\\qt6virtualkeyboard.dll',
    'pyside6\\plugins\\platforminputcontexts\\qtvirtualkeyboardplugin.dll',
    'pyside6\\plugins\\imageformats\\qpdf.dll',
    'pyside6\\plugins\\networkinformation\\qnetworklistmanager.dll',
    # 保留 TLS 相关库，确保 HTTPS 订阅/下载 Mihomo 可用
]

# 翻译文件体积较大，这里只保留英文和简体中文，功能无影响。
translation_keep_suffix = ('qt_zh_cn.qm', 'qtbase_zh_cn.qm', 'qt_en.qm', 'qtbase_en.qm')

def _entry_to_text(entry):
    # TOC entry 结构会因类型不同而变化，统一转成小写文本后按片段匹配。
    parts = []
    if isinstance(entry, tuple):
        for item in entry:
            if isinstance(item, str):
                parts.append(item.lower())
    elif isinstance(entry, str):
        parts.append(entry.lower())
    return " | ".join(parts)

def _should_trim(entry):
    entry_text = _entry_to_text(entry)
    for fragment in trim_fragments:
        if fragment in entry_text:
            return True
    if 'pyside6\\translations\\' in entry_text:
        for keep_name in translation_keep_suffix:
            if keep_name in entry_text:
                return False
        return True
    return False

a.binaries = [entry for entry in a.binaries if not _should_trim(entry)]
a.datas = [entry for entry in a.datas if not _should_trim(entry)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    exclude_binaries=False,
    name='VolumeControl',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['mihomo.exe'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='app.ico',
)