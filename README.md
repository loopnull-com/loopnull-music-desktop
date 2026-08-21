# LoopNull Music Desktop

一个基于 PySide6 / QML 的本地原生桌面音乐播放器，音乐文件保留在用户自己的设备上。

![LoopNull Music Desktop 空曲库界面](assets/readme/loopnull-music-desktop.png)

[中文](#中文) · [English](#english)

## 中文

### 项目简介

LoopNull Music Desktop 是一个面向本地 MP3 音乐的原生桌面播放器，使用 Python、PySide6 和 QML 构建。它不需要浏览器，也不启动本地 Web server；曲库、播放状态和用户偏好都在本机处理。

本仓库不附带音乐、私人曲库或歌曲目录。用户导入的音乐来自自己的设备，并始终留在自己的设备上。

### 功能

- 导入单个或多个 MP3 文件，也可导入文件夹当前层级中的 MP3
- 选择引用原文件，或将副本保存到播放器的本地数据目录
- 读取标题、歌手、专辑、时长、音频参数和内嵌封面等 metadata
- 浏览 Library，并按标题、歌手、专辑、来源和可用性搜索、筛选与排序
- 播放队列、下一首插入、队列重排和清空
- 顺序播放、随机播放和单曲循环
- 播放 / 暂停、上一首 / 下一首、seek、音量与静音控制
- Favorites、Recent 和播放会话等本地状态持久化
- 单实例运行和本地 IPC 激活；可把新打开的 MP3 转交给已运行实例
- Windows 系统托盘及托盘播放控制
- Windows `.mp3` 文件关联的注册、检查与移除

### 技术栈

- Python 3.12
- PySide6 6.11.1
- Qt Quick / QML
- Qt Multimedia
- Mutagen 1.48.1
- SQLite（Python 标准库）

### 从源码运行

当前项目要求 Python 3.12，主要面向 Windows。以下命令使用 PowerShell：

```powershell
git clone https://github.com/loopnull-com/loopnull-music-desktop.git
cd loopnull-music-desktop

py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m native.app
```

安装后也可以使用控制台入口：

```powershell
loopnull-music
```

### 添加自己的音乐

首次启动允许空曲库。在“我的曲库”中打开导入流程，选择 MP3 文件或文件夹，然后选择“引用原文件”或“复制到播放器”。文件夹导入只检查当前层级，不递归扫描子文件夹。

仓库本身不附带任何歌曲。只有用户明确导入或打开的本地文件才会进入当前会话或个人曲库。

### 数据与隐私

- 音乐文件来自用户自己的设备，不会随本仓库分发。
- 源码模式的数据默认保存在仓库下的 `.runtime/native-desktop/user-data/`，该目录已被 Git 忽略。
- 选择“引用原文件”时，播放器记录本地路径；选择“复制到播放器”时，副本保存在本地应用数据目录。
- Favorites、Recent、播放会话、窗口状态和导入记录保存在本地 SQLite / 配置文件中。
- 应用不依赖 LoopNull 的私人曲库、在线服务或本地 Web server。

### 项目结构

```text
native/
├── app.py            # 正式源码入口
├── qml/              # Qt Quick 界面、组件与设计资源
├── controllers/      # QML 命令和状态边界
├── models/           # Qt 列表模型
├── services/         # 导入、曲库、队列、播放和用户状态
├── repositories/     # SQLite persistence
├── core/             # 启动、配置、路径、日志、单实例和 IPC
├── windows/          # Windows 文件关联
└── deploy/           # pyside6-deploy 配置
```

### Windows 构建

仓库保留了 [`native/deploy/pysidedeploy.spec`](native/deploy/pysidedeploy.spec)，用于继续维护 Windows 独立构建配置。当前公开文档只把源码运行作为已验证路径，不承诺可复现的 EXE 或 installer，也不提供未经验证的发布命令。

### License

本项目采用 [MIT License](LICENSE)。依赖项仍分别适用各自的许可证。

## English

### Overview

LoopNull Music Desktop is a native player for local MP3 collections, built with Python, PySide6, and QML. It runs without a browser or a local web server; library data, playback state, and user preferences are handled on the device.

The repository contains no music, private catalog, or song list. Music imported by a user comes from their own device and stays on that device.

### Features

- Import one or more MP3 files, or MP3 files from the selected folder's top level
- Reference files in place or copy them into the player's local data directory
- Read titles, artists, albums, duration, audio properties, and embedded artwork metadata
- Browse the library with title, artist, album, source, and availability search, filters, and sorting
- Playback queue, play-next insertion, custom queue ordering, and queue clearing
- Sequential, shuffle, and repeat-one playback modes
- Play / pause, previous / next, seek, volume, and mute controls
- Local persistence for Favorites, Recent, playback sessions, and other user state
- Single-instance behavior and local IPC activation, including forwarding newly opened MP3 files
- Windows system tray with playback controls
- Register, inspect, and remove the Windows `.mp3` file association

### Technology

- Python 3.12
- PySide6 6.11.1
- Qt Quick / QML
- Qt Multimedia
- Mutagen 1.48.1
- SQLite (Python standard library)

### Run from source

The project currently requires Python 3.12 and primarily targets Windows. Run the following in PowerShell:

```powershell
git clone https://github.com/loopnull-com/loopnull-music-desktop.git
cd loopnull-music-desktop

py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m native.app
```

The installed console entry point is also available:

```powershell
loopnull-music
```

### Add your music

An empty library is valid on first launch. Open the import workflow from **My Library**, choose MP3 files or a folder, then select either **Reference original files** or **Copy into the player**. Folder import checks only the selected folder's top level and does not recurse into subfolders.

No songs ship with the repository. Only local files explicitly imported or opened by the user enter the session or personal library.

### Data and privacy

- Music comes from the user's device and is not distributed with this repository.
- In source mode, local application data defaults to `.runtime/native-desktop/user-data/` inside the checkout; Git ignores this directory.
- Reference mode records the local file path. Managed-copy mode stores a copy in the local application data directory.
- Favorites, Recent, playback sessions, window state, and import records are stored in local SQLite databases and configuration files.
- The app does not depend on LoopNull's private catalog, an online service, or a local web server.

### Project layout

```text
native/
├── app.py            # Source entry point
├── qml/              # Qt Quick UI, components, and design assets
├── controllers/      # QML command and state boundaries
├── models/           # Qt list models
├── services/         # Import, library, queue, playback, and user state
├── repositories/     # SQLite persistence
├── core/             # Startup, config, paths, logging, single instance, and IPC
├── windows/          # Windows file association
└── deploy/           # pyside6-deploy configuration
```

### Windows builds

The repository retains [`native/deploy/pysidedeploy.spec`](native/deploy/pysidedeploy.spec) as a maintainable starting point for Windows standalone packaging. The documented and verified public path is currently source execution; this README does not promise a reproducible EXE or installer and intentionally omits unverified release commands.

### License

This project is licensed under the [MIT License](LICENSE). Dependencies remain subject to their respective licenses.
