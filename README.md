# RemoteAnything

从 Windows 或 Linux 桌面连接一台或多台 Linux 训练服务器。在同一个 SSH 工作区查看 CPU、GPU 和进程曲线，打开 TensorBoard，使用终端和 SFTP 传输文件。

[下载最新版本](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest) · [Windows x64](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything.exe) · [Linux x86_64](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-linux-x86_64)

![资源监视面板演示数据](src/screenshots/resource.png)

## 第一次使用

1. 将可执行文件放在当前用户可以写入的目录。Windows 双击 `RemoteAnything.exe`。Linux 在桌面环境中以普通用户执行以下命令。

   ```bash
   chmod +x RemoteAnything-linux-x86_64
   ./RemoteAnything-linux-x86_64
   ```

2. 输入主机名或 IP、SSH 端口（默认 22）和用户名。选择密码、SSH Agent、本机私钥文件或粘贴私钥。加密私钥的解锁口令在连接时输入。首次连接请与管理员提供的主机指纹核对。
3. 点击 **连接服务器**。新地址会询问是否存档。选「是」保存配置，选「否」仅本次使用，选「取消」返回输入页。提示出现在认证之前，因此登录失败时也可保留已选择保存的配置。
4. 再次输入显示名称、地址或用户名的一部分即可选择匹配的存档，自动填入连接参数。相同主机和 SSH 端口的活动连接会直接打开。不同域名别名或域名与 IP 之间不会自动合并。
5. 用 **添加或切换服务器** 继续连接其他服务器。点击 **全部服务器** 同时查看多台服务器的资源、任务或进程。使用终端和文件传输前选择一台服务器。

## 五个工作区

| 侧栏 | 用法 |
| --- | --- |
| 资源监视 | 查看 CPU 利用率、系统内存、各 GPU 利用率和显存。按时间范围浏览，使用 PCHIP 保形三次插值绘制曲线，悬停查看采样值。 |
| TensorBoard | 每台服务器可以添加多个日志目录，分别指定 Conda 环境和远端路径。选择 Run 和 Tag 查看标量，点击 **软件内打开** 查看完整界面。 |
| 进程监视 | 查看 NVIDIA 驱动报告的进程名称、PID、GPU 序号及显存。每个进程显示显存和主机常驻内存（RSS）曲线。多卡进程按卡列出，勿将重复的 RSS 相加。驱动或权限无法提供的数据会留空。 |
| 终端 | 左侧显示远端目录，右侧是交互式 Bash。执行 `cd` 后，下次显示提示符时同步目录。进入嵌套 Shell 或自定义提示符时同步可能暂停。 |
| 文件传输助手 | 左侧本机、右侧服务器。选择文件或目录后上传或下载，支持多选、进度和取消。遇到同名目标会停止，已完成的文件保留。仅传输普通文件及目录，不复制符号链接或设备。 |

![进程监视面板演示数据](src/screenshots/process.png)

## TensorBoard 连接

服务器需要 Bash、Python 3、允许 TCP 转发的 SSH 服务，以及安装了 TensorBoard 的 Conda 环境。可手动填写远端 Conda 程序路径，例如 `~/miniconda3/bin/conda`。资源及进程采集使用 Linux 的 `/proc`，NVIDIA 指标需要 `nvidia-smi`，文件访问需要 SFTP 子系统。

- **启动新实例** 时填写环境名和日志目录，如 `train` 和 `~/runs/exp01`。远端和本地端口可以分别留空，启动时自动分配。TensorBoard 及本地转发均监听回环地址。
- **仅转发** 用于已有实例。远端端口留空时尝试读取当前用户的 TensorBoard 实例信息。找到多个时请指定端口，未发现时尝试 6006。
- 启动成功后，点击 **连接教程** 查看本次实际端口、本地地址及手动连接命令。不要在已有隧道运行时重复占用相同端口。停止仅转发任务不会关闭原有实例。

## 存档和日志

- **存档中心** 可保存临时连接、删除 SSH 配置和关联任务设置。删除在线配置后，当前会话作为临时连接保留。**保存记录** 会将当前视图的监控数据保存为快照，可单独查看和移除。
- SSH 配置可能包含地址、用户名、私钥文件路径、Conda 和日志路径。密码、私钥口令、粘贴的私钥正文不写入配置。主机指纹和会话日志独立保存，删除 SSH 存档不会清除这两项。请妥善保护本地数据目录。
- 在 **会话日志** 中设置单个日志文件的容量，默认 1024 KiB，可设 64 至 4096 KiB。达到上限时保留近期内容。手动保存的快照和远端 TensorBoard 事件文件不参与清理。
- **主题** 可切换云白、深夜和薄荷。偏好保存在本机。

## 目录与开发

| 路径 | 内容 |
| --- | --- |
| `src/` | Python 源码、图标、终端静态资源和界面示例 |
| `archive/profiles/` | 本地服务器配置、已确认指纹、界面和日志偏好 |
| `archive/records/` | 手动保存的压缩监控快照 |
| `logs/session.log` | 限定容量的会话日志 |
| `tests/` | 自动化测试，构建默认使用忽略目录 `tests/work/` |

可执行文件以自身所在目录为数据根目录。源码运行时使用项目根目录。本地数据和可执行文件均不纳入 Git，发行文件在 Releases 中单独提供。

在项目根目录用独立 Python 环境运行以下命令。Windows 构建使用 Python 3.14，Linux 构建使用 Ubuntu 22.04 x86_64。Linux 需要可用的图形桌面及 Qt 对应系统库，使用 X11 时请检查 `libxcb-cursor0` 等依赖。

```sh
python -m pip install -r src/requirements.txt
python src/app.py
```

测试和打包分别执行以下命令。请在各目标系统上原生构建，生成的单文件程序位于 `tests/work/build/dist/`。

```sh
python -c "import sys, unittest; sys.path.insert(0,'src'); unittest.main(module=None, argv=['tests','discover','-s','tests'])"
python -m pip install pyinstaller==6.22.3
python src/build.py
```

界面使用 [Qt for Python](https://www.qt.io/qt-for-python) 和 Qt WebEngine，SSH 使用 [Paramiko](https://www.paramiko.org/)，打包使用 [PyInstaller](https://pyinstaller.org/)。终端使用本地 [xterm.js](https://github.com/xtermjs/xterm.js) 和 Fit 插件，许可文本见 [xterm-LICENSE](src/assets/xterm-LICENSE) 和 [fit-LICENSE](src/assets/fit-LICENSE)。
