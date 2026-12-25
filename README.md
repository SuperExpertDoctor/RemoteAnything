<p align="center">
  <img src="ico/科技感插画.png" alt="RemoteAnything · 多台设备连接远程服务器" width="100%">
</p>

<p align="center">
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest"><img alt="最新版本" src="https://img.shields.io/github/v/release/SuperExpertDoctor/RemoteAnything?label=Release&amp;color=0C907F"></a>
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.zip"><img alt="下载 Windows x64 快速启动版" src="https://img.shields.io/badge/Windows-x64%20%C2%B7%20ZIP-3163C6"></a>
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.tar.gz"><img alt="下载 Linux x86_64 快速启动版" src="https://img.shields.io/badge/Linux-x86__64%20%C2%B7%20tar.gz-465CA0"></a>
</p>

<p align="center">
  通过 SSH 管理多台 Linux 训练服务器，在同一工作区监视 CPU、GPU 和进程，打开 TensorBoard，使用终端和 SFTP 传输文件。
</p>

<p align="center">
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/">在线手册</a> ·
  <a href="#第一次使用">快速上手</a> ·
  <a href="#工作区">工作区</a> ·
  <a href="#tensorboard-连接">TensorBoard 连接</a> ·
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest">全部下载</a>
</p>

| 系统 | 安装包 | 便携版 |
| --- | --- | --- |
| Windows x64 | [安装程序](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Setup-x64.exe) | [ZIP](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.zip) · [单文件 EXE](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything.exe) |
| Linux x86_64 | [DEB](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-amd64.deb) | [tar.gz](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.tar.gz) · [AppImage](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-x86_64.AppImage) · [单文件程序](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-linux-x86_64) |

Windows 安装版在当前用户下安装，数据位于 %LOCALAPPDATA%\RemoteAnything。DEB 和 AppImage 默认使用 $XDG_DATA_HOME/RemoteAnything，未设置时使用 ~/.local/share/RemoteAnything。AppImage 需要执行权限。便携压缩包和单文件程序在程序旁保存数据。

**便携压缩包。** 解压一次，保留可执行文件旁的 `_runtime` 目录。将应用放在可写目录，升级时先退出应用，使用同一版本的可执行文件和运行库，保留原有 `archive` 和 `logs`。单文件便携版仍可在发行页下载，每次启动时会先解包。

![资源监视面板演示数据](src/screenshots/resource.png)

主窗口顶部将应用图标、菜单和窗口按钮放在同一行。拖动顶栏空白处移动窗口，双击可最大化或还原。拖动窗口边缘和四角可调节大小。右上角的关闭按钮沿用 **设置 → 偏好设置** 中的关闭方式。

Windows 安装包检测当前用户的正式安装记录。旧版本可更新，同版本可修复，已有更高版本时阻止降级。也可启动卸载程序。请先完成传输并从托盘退出客户端。更新保留用户数据。卸载时默认保留本地数据，主动清除预览缓存前请先备份未同步的修改。便携版独立使用。

## 界面语言 · Language

在 **设置 → 界面语言 / Language** 选择简体中文或 English。选择立即生效并会在下次启动时保留。也可在偏好设置里更改后点击「完成」。Linux 桌面如需显示中文，请安装支持中文的字体，例如 Noto Sans CJK SC。

Choose **Settings → 界面语言 / Language → English**. Switching the interface keeps SSH sessions open and leaves server names, paths and terminal output unchanged.

## 第一次使用

![SSH 登录页逐行展示每个连接](src/screenshots/login.png)

1. 打开解压得到的 RemoteAnything 目录。Windows 双击 `RemoteAnything.exe`。Linux 在桌面环境中以普通用户执行以下命令。

   ```bash
   chmod +x RemoteAnything
   ./RemoteAnything
   ```

2. 分别输入主机名或 IP、用户名和 SSH 端口（默认 22）。服务器名称选填，默认使用 `IP-User-Port`。选择 **密码登录**、**密钥登录（文件路径）** 或 **密钥登录（粘贴密钥）**。下方的 SSH 登录密码、密钥路径、密钥内容三个输入框会同时显示，仅选中的方式可填写。粘贴完整的 OpenSSH 或 PEM 私钥，加密私钥的解锁口令会单独询问。切换登录方式后请重新填写敏感信息。首次连接请与管理员提供的主机指纹核对。
3. 点击 **连接服务器**。新地址会询问是否存档，默认选「是」。密码库默认开启，保存连接配置并成功登录后才记住密码或密钥凭据。选「否」只在本次会话使用，选「取消」返回输入页。旧存档需要再成功登录一次。
4. 点击服务器名称、地址、用户名、端口或密钥路径输入框，输入第 4 个字符时开始匹配已存档的连接。可用鼠标或方向键和回车选择候选，自动填入连接参数。密码与私钥正文不参与匹配，不显示在候选中。相同主机、用户名和 SSH 端口的活动连接会直接打开。不同域名别名或域名与 IP 之间不会自动合并。
5. 登录入口的 **我的服务器** 逐行列出每个连接。例如 **IP：192.0.2.10　User：train　Port：22**。点击这行信息可填入配置或切回已有连接。点顶部 **＋** 可再次打开登录入口。
6. 点击连接右侧的开关可在登录页直接连接。在线时点击开关会断开 SSH 并留在原页，重连中可点击取消重连。点击地址行可进入已连接的工作区。正在连接时开关显示蓝色。SSH 登录成功后开关打开，整行变为绿色，同时生成对应标签页。取消或连接失败后开关恢复关闭，悬停可查看失败原因。通过开关连接时可以留在入口页继续操作其他连接。
7. 点击列表中的服务器名称、管理页明细表中的名称，或当前标签页的名称即可重命名。清空名称并确认会恢复默认值，如 **192.0.2.10-train-22**。旧版自动名称会在读取时转换。改名不改变连接、实验和日志的归属。临时连接的名称随会话有效，需要保留时请保存配置。

### 服务器管理与标签页

![横向服务器树与连接明细](src/screenshots/manager.png)

点击标签栏最左侧的 **服务器管理** 图标。上半区从左向右按 **服务器 → IP 或主机名 → 用户 → Port** 展开，下半区列出所有连接和在线状态。拖动中间的分隔线可以调整上下区域的高度。

- 勾选 IP 或用户可以选中其下的所有端口。也可以直接在树或下方明细表里逐个勾选端口。点击 **连接所选**，按提示提供各自的凭据。取消某个凭据提示只跳过该连接。
- 每个 SSH 连接对应一个标签页。拖动标签可以排序。切换标签保留各自的面板、曲线时间范围、终端和传输任务。悬停标签可查看连接信息。点击标签上的 **×** 仅收起工作区，SSH、任务和终端继续运行。双击服务器管理页中的 IP 可再次打开工作区。**连接明细 → 操作** 每行只有一个开关按钮，离线时点击 **连接**，成功后原位变为 **断开**。连接失败或断开后自动恢复为 **连接**。
- 点击 **全部监视** 可以汇总查看多台服务器的资源、TensorBoard、进程和 GPU 资源雷达。

### 连接与重连

同一系统用户只运行一个 RemoteAnything 实例。再次启动会唤回已有窗口，包括隐藏到托盘的工作区。至少一台服务器成功连接时，窗口与托盘图标右下角显示红点，Windows 任务栏同时请求显示在线角标。全部离线时红点消失，单独处于连接中或重连中不亮。

窗口可拖动缩放或最大化。采样设置、监视规则、Conda 环境和实验目录随连接配置保存。临时连接可点击 **保存配置** 转为本地存档。

SSH 意外断线时自动重连。SSH 会话每 15 秒保活，程序每 0.25 秒检查传输状态，每 12 秒探测一次 SSH 通道。连续两次探测无响应会启动恢复。已登录的连接意外中断后，依次等待 3、6、12、24、48 秒后重试，默认连续 5 次失败后停止并提示。增加次数后，等待间隔封顶 48 秒。认证失败、指纹不符或手动断开会停止重试。初次登录失败请检查配置后手动重试。

对已存档的连接，重启后直接点击 **连接** 或 **连接所选** 即可使用已记住的凭据。选中存档后自动填入已保存的密码、密钥路径、私钥和解锁口令。敏感字段以掩码显示。更换连接目标会清除自动填入的凭据。输入新值并成功登录后会更新。重连后重新采集资源并尝试恢复已启动的 TensorBoard 任务。自动分配的端口可能变化，固定端口若被占用请检查原实例。交互终端会新建会话，未完成的传输需要重新发起，程序不会重放命令。

## 工作区

| 侧栏 | 用法 |
| --- | --- |
| 资源监视 | 查看 CPU 利用率、系统内存、各 GPU 利用率和显存，以及 SSH 探测耗时、服务器收发速率曲线、各挂载盘的已用和可用空间柱状图。按时间范围浏览，使用 PCHIP 保形三次插值绘制曲线，悬停查看采样值。 |
| TensorBoard | 每台服务器可添加多个日志目录，分别指定 Conda 环境和远端路径。就绪后点击 **在本地浏览器打开**，通过当前 SSH 隧道访问。保持服务器连接和任务运行。应用不再轮询 Run 和 Tag。 |
| 进程监视 | 每台服务器按 PID 展示 NVIDIA 驱动报告的进程。GPU 使用列显示卡号，例如 `1/2` 对应显存 `444 MiB/462 MiB`。内存使用列为进程的常驻内存（RSS），多卡进程只显示一次。无法获取的值用「—」标识。 |
| 任务管理 | 在「端口管理」中检测或释放本地和远端 TCP 端口。在「进程管理」中按名称、PID 或目录筛选当前远端用户的进程，可选中后加入监视或确认结束。 |
| 终端 | 左侧显示远端目录，右侧是交互式 Bash。执行 `cd` 后，下次显示提示符时同步目录。进入嵌套 Shell 或自定义提示符时同步可能暂停。 |
| 文件传输助手 | 选中文件或目录，点击中间的 → 上传或 ← 下载，再点击「开始传输」。支持暂停、继续、取消，以及文件数、进度、速率和剩余时间显示。遇到重名可覆盖目标文件、跳过或取消，源文件保持原样。 |
| GPU 资源雷达 | 按型号、最低可用显存和占用状态筛选，双击查看服务器。可配置空闲阈值并开启通知。 |
| Prompt Template | 根据当前连接生成 SSH 访问或 TensorBoard 本地可视化提示词，可选择已存实验、正在运行的映射或自定义参数。 |

![进程监视面板演示数据](src/screenshots/process.png)

传输时先写临时文件，传完再提交。远端覆盖需要 SFTP 服务器支持原子替换。暂停仅在当前连接内生效，取消后保留之前传完的文件。只传输普通文件及目录，跳过符号链接与设备。

## 远端文件与开发工具

双击远端普通文件可通过 SFTP 下载临时副本。右键可选 **打开方式**，陌生后缀需选择本地查看器。只在确认后同步本地修改。原文件有变化或不支持原子替换时保留本地副本。**偏好设置 → 文件与缓存** 可查看目录和清理已关闭的预览。默认上限 512 MiB，超过 50 MiB 先询问，保留 24 小时。未同步的修改不会被自动清理。

在终端左下角选择 VS Code 或 PyCharm，点 **访问远端目录** 打开左侧当前路径。前往 **偏好设置 → 远程开发** 重新检测 PATH。VS Code 需要 Remote - SSH 和 OpenSSH。自定义端口或密钥文件会先询问是否追加独立的 SSH 配置。PyCharm 需要 JetBrains Gateway 和远端开发环境，可指定远端 IDE 目录。IDE 会独立认证。右键终端可复制、粘贴、清屏、切换目录和在退出后重开。

## Prompt Template

选择服务器和模板后即可预览和复制，软件不会主动联系 AI 服务。默认隐藏密码、口令和私钥。选中 **包含登录凭据** 并确认后可复制完整提示词，密钥文件还可选择 **包含私钥正文**。复制、切换页面或 60 秒后会重新遮盖。**完整提示词可能授予接收者服务器访问权限**。只在可信环境使用，注意系统剪贴板历史和聊天记录。

![提示词页面，使用演示数据](src/screenshots/prompt.png)

## 监视规则与告警

- 在 **设置 → 偏好设置 → SSH 连接管理** 配置中断告警（默认 30 秒）、恢复通知和最大重连次数（1 至 100）。每台服务器从检测到意外断开时独立计时，每次中断只提醒一次。提前恢复不触发超时告警，重试耗尽单独通知。主动断开不告警。
- 点击左下角 **设置** 旁的铃铛打开 **通知中心**。红点表示有未读消息，点开一条会自动标记已读，也可以选择 **全部标记已读**。小扫帚可清空全部已读和未读通知，保留会话日志。前台不弹出计时提示。最小化到托盘后，提醒通过系统通知发送，点击系统通知可返回通知中心。当前会话仅保留最近 100 条，退出后清空。文件覆盖、显示凭据和停止进程等操作仍需手动确认。

![通知中心与清扫按钮](src/screenshots/notifications.png)


- **进程监视** 显示最近采样时间，表格在每次采样后刷新。GPU 编号和显存用量不代表 GPU 利用率。点击 **添加监视**，按当前 SSH 用户的 PID、进程名、脚本名片段或工作目录及子目录匹配，后者以进程当前工作目录为准。活动判断结合 Linux 进程状态、CPU 时间和读写计数变化，低活动不代表程序异常。
- 双击 GPU 进程表的一行可按 PID 添加监视。下方的 GPU 显存与 CPU 内存（RSS）曲线默认留空。选择监视对象后可切换时间范围和显示的进程。多卡进程的显存按进程汇总。每台服务器最多保留 64 条进程历史序列，采样总数有上限。
- 规则在首次匹配到进程后生效，通过 PID 和启动时间跟踪。连续两次完整采样确认原进程退出后发送通知。终端断线、采集不完整和进程离开匹配目录都不会单独触发退出告警。重新连接后从新样本开始监视，断线期间的退出可能无法检测。每台最多 16 条规则，匹配超过 256 项时请缩小范围。
- **GPU 资源雷达** 默认将利用率不高于 5% 且已用显存不超过 1 GiB 的 GPU 判定为空闲。开启通知后，对所有在线服务器应用型号、可用显存及空闲阈值，连续两次符合才提醒，持续空闲不会反复通知。只在程序运行期间监视。
- 网速为服务器所有非回环网卡的合计收发速率，包含虚拟网卡流量。首个采样和计数器重置时显示空值。接收、发送曲线分别按所选时间范围自动调整单位。可拖动中间的分隔线。网速反映服务器的整体活动，包含其他程序的流量。
- 存储按文件系统去重，显示根目录、主目录所在盘和挂载的本地数据盘（最多 128 个文件系统）。按比例显示已用、普通用户可用和系统预留空间。超过四行时可在图内滚动。未挂载的物理磁盘和一般网络共享不在列表内。
- **基础监视流量** 与采样间隔、GPU 数量、进程数和目录监视规则有关。每台服务器复用 SSH 采集通道，仅在新建采集通道时发送完整采集脚本。单机测试在 3 秒采样间隔、1 张 GPU、1 个 GPU 进程、5 个文件系统、未配置进程监视规则的情况下，稳定运行 63.4 秒共收发约 31.3 KiB，折算约 1.73 MiB/小时。这里统计 SSH 加密后的 TCP 负载，未计连接建立、网络协议头、重传、TensorBoard、交互终端和文件传输。实际用量随环境变化。

![GPU 资源雷达演示数据](src/screenshots/radar.png)

## TensorBoard 连接

![TensorBoard 任务信息示例](src/screenshots/board.png)

任务名留空时取日志文件夹的父目录名。例如 `/projects/GeoOPSD/tf-logs` 显示为 **GeoOPSD**。旧版名为“默认实验”的记录也会自动转换，手动命名的任务保持原名。任务卡中的 **TensorBoard 路径** 显示所选的 Conda 环境名或环境路径。进程状态根据实际任务检测结果显示，服务就绪后才显示在线。

SSH 登录成功后，在侧栏选择 **TensorBoard**，再点击 **添加日志目录**。只有在线连接可以添加任务。每个任务可分别指定 Conda 路径，留空自动查找。

服务器需要 Bash、Python 3、允许 TCP 转发的 SSH 服务，以及安装了 TensorBoard 的 Conda 环境。可手动填写远端 Conda 程序路径，例如 `~/miniconda3/bin/conda`。资源及进程采集使用 Linux 的 `/proc`，NVIDIA 指标需要 `nvidia-smi`，文件访问需要 SFTP 子系统。

- **启动新实例** 时填写环境名和日志目录，如 `train` 和 `~/runs/exp01`。新建或编辑任务时，远端、本地端口可分别勾选自动选择，也可以手动填写 1 到 65535 的端口。自动模式优先复用上次可用端口，固定端口冲突会提示。TensorBoard 及本地转发均监听回环地址。
- **端口检测** 表格仅端口号可编辑。点击右下角的 **开始检测**，查看 PID、进程名和工作目录。权限不足时可能无法显示完整信息。双击有效目录可跳转到文件传输助手。运行中更改本地映射会先测试新隧道，更改托管实例的远端端口需要确认重启。
- **释放端口** 会停止对应任务或结束占用端口的进程，可能丢失未保存的数据。请核对主机、PID 和目录。仅对自己有权管理的进程操作。
- **仅转发** 用于已有实例。远端端口留空时尝试读取当前用户的 TensorBoard 实例信息。找到多个时请指定端口，未发现时尝试 6006。
- 启动成功后，点击 **连接教程** 查看本次实际端口、本地地址及手动连接命令。不要在已有隧道运行时重复占用相同端口。停止仅转发任务不会关闭原有实例。

## 存档和日志

在 **设置 → 偏好设置** 中，以下两项操作都会先弹窗说明范围，默认取消，确认清理后不可复原。

- **日志管理 → 清空日志缓存** 清空本地应用日志、全部服务器会话日志和待写入缓存，保留容量设置和远端训练日志。此后的新事件继续记录。
- **存档管理 → 格式化存档信息** 删除 SSH 存档、关联凭据、任务配置和监控快照。当前连接转为临时会话。主机指纹、原始密钥文件、偏好设置和远端文件均保留。

- 打开左下角齿轮，或使用顶部 **设置** 菜单。**存档管理** 可保存临时连接、删除 SSH 配置和关联任务设置。删除在线配置后，当前会话作为临时连接保留。已有的历史监控快照可查看和移除。
- SSH 配置可能包含地址、用户名、私钥文件路径、Conda 和日志路径。凭据按服务器地址、端口、用户名和认证方式区分。服务器改名后仍可直接连接。密码、私钥口令、粘贴的私钥正文不写入配置或日志。使用密钥文件时只记住路径和口令，需保留原文件。主机指纹和会话日志独立保存，删除 SSH 存档不会清除这两项。请妥善保护本地数据目录。
- 在 **设置 → 偏好设置** 中关闭 **允许密码库保存并自动使用 SSH 密码、私钥和口令**，可以保留非敏感的服务器连接参数，但停止读取和写入已保存的登录凭据。当前 SSH 会话及自动重连不受影响。重新开启可继续使用原凭据，彻底移除请在存档管理中选择忘记凭据。
- Windows 使用当前用户的 [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 保护凭据，密文位于 `archive/profiles/credentials`。Linux 使用桌面 [Secret Service](https://secretstorage.readthedocs.io/en/latest/) 密钥环，需安装并解锁兼容的服务。凭据库不可用时会提示手动登录，不会改用明文保存。
- 在 **设置 → 存档管理** 点击 **忘记凭据** 可保留服务器配置，删除存档会同时移除对应凭据。当前在线会话仍可继续使用，断开后需重新输入。能使用当前已解锁系统账户的人也可能通过软件登录这些服务器，共用账户时建议选择临时连接。
- 在 **设置 → 日志管理** 中选择服务器连接，单独指定容量。每个主机、用户名、SSH 端口组合共用一个文件，汇总 SSH、TensorBoard、告警、终端和文件传输事件，不记录终端输入或输出正文。默认每个文件 1024 KiB，可设为 64 至 4096 KiB。按时间顺序向文件末尾追加，达到上限时移除最早的完整记录。旧版混合日志保留在“应用事件与旧版日志”中。手动保存的快照和远端 TensorBoard 事件文件不参与清理。
- 在 **设置 → 偏好设置 → 关闭主窗口时** 选择每次询问、最小化到系统托盘或直接退出。默认点击窗口右上角的 × 时只提供「最小化到系统托盘」和「直接退出」两个操作。可勾选「记住我的选择」。按 Esc 或关闭弹窗会取消操作。要最小化到任务栏，请使用标题栏的减号。选择托盘后，SSH、监视、端口转发和文件传输在后台继续。单击托盘图标恢复窗口，右键可打开主界面、查看在线数量、打开设置或退出程序。Windows 可能把图标放入通知区域的折叠菜单。系统托盘不可用时回退到任务栏。
- 打包版本支持 **开机自动启动并最小化到系统托盘**，默认关闭。启用后随当前用户登录启动。移动便携版前请先关闭此选项，在新位置重新启用。
- **视图** 菜单可切换面板、主题和恢复默认布局。拖动登录页左右两栏、工作区侧栏或服务器管理页上下两区之间的分隔线调整布局。资源图、终端和文件传输的左右面板也可拖动。**帮助** 菜单提供操作说明和版本信息。

### 长时间运行

资源历史保留约 1 小时，每条曲线最多 3900 个采样点。进程表仅保存本次采样，每台服务器最多处理 1024 条 GPU 进程数据。终端保留 4000 行滚动历史，输入、输出和界面事件采用有界队列。

单个目录列表最多 2 万项，每次传输最多 5 万项。单个手动快照的未压缩内容最多 32 MiB，快照保留至手动移除。大量服务器、网页和手动快照仍会占用内存或磁盘。

## 目录与开发

| 路径 | 内容 |
| --- | --- |
| `src/` | Python 源码、图标、终端静态资源和界面示例 |
| `archive/profiles/` | 本地服务器配置、已确认指纹、界面和日志偏好 |
| `archive/records/` | 旧版本保存的监控快照 |
| `logs/server-*.log` | 各个 SSH 连接的独立限额日志 |
| `logs/session.log` | 应用级事件和旧版混合日志 |
| `tests/` | 自动化测试，构建默认使用忽略目录 `tests/work/` |

可执行文件以自身所在目录为数据根目录。源码运行时使用项目根目录。本地数据和可执行文件均不纳入 Git，发行文件在 Releases 中单独提供。

在项目根目录用独立 Python 环境运行以下命令。Windows 构建使用 Python 3.14，Linux 构建使用 Ubuntu 22.04 x86_64。Linux 需要可用的图形桌面及 Qt 对应系统库，使用 X11 时请检查 `libxcb-cursor0` 等依赖。

```sh
python -m pip install -r src/requirements.txt
python src/app.py
```

测试和打包分别执行以下命令。请在各目标系统上原生构建，构建目录 `tests/work/build/dist/` 中包含快速启动目录 `fast/`、对应的压缩包和单文件便携程序。

```sh
python -c "import sys, unittest; sys.path.insert(0,'src'); unittest.main(module=None, argv=['tests','discover','-s','tests'])"
python -m pip install pyinstaller==6.22.3
python src/build.py
# 同时生成安装包。Windows 需要 Inno Setup 6，Linux 需要 dpkg-deb 和 squashfs-tools。
python src/build.py --installers
```

界面使用 [Qt for Python](https://www.qt.io/qt-for-python) 和 Qt WebEngine，SSH 使用 [Paramiko](https://www.paramiko.org/)，打包使用 [PyInstaller](https://pyinstaller.org/)。终端使用本地 [xterm.js](https://github.com/xtermjs/xterm.js) 和 Fit 插件，许可文本见 [xterm-LICENSE](src/assets/xterm-LICENSE) 和 [fit-LICENSE](src/assets/fit-LICENSE)。

在 GitHub Actions 中可手动运行 **Desktop packages**，使用 Windows 和 Ubuntu 各自的运行器测试并构建。版本号留空只生成构建产物，填写新版本号（如 `v1.0.1`）可创建待检查的发布草稿。
