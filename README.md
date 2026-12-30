<p align="center">
  <img src="ico/科技感插画.png" alt="RemoteAnything · 多台设备连接远程训练服务器" width="100%">
</p>

<p align="center">
  <strong>多台训练服务器，一个 SSH 工作区</strong><br>
  从 Linux 服务器启动训练并跟踪资源，在同一个实验库中归档多台主机的结果，按指标组对比不同方法和随机种子。
</p>

<p align="center">
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest"><img alt="最新发行版" src="https://img.shields.io/github/v/release/SuperExpertDoctor/RemoteAnything?label=Release&amp;color=087F72"></a>
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.zip"><img alt="下载 Windows x64 便携版 ZIP" src="https://img.shields.io/badge/Windows-x64%20%C2%B7%20ZIP-315FD4"></a>
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.tar.gz"><img alt="下载 Linux x86_64 便携版 tar.gz" src="https://img.shields.io/badge/Linux-x86__64%20%C2%B7%20tar.gz-465CA0"></a>
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Android-debug.apk"><img alt="下载 Android 调试版 APK" src="https://img.shields.io/badge/Android-Debug%20APK-087F72"></a>
</p>

<p align="center">
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/"><strong>手册</strong></a> ·
  <a href="#第一次使用">快速上手</a> ·
  <a href="#全局实验中心">实验中心</a> ·
  <a href="#移动端">移动端</a> ·
  <a href="#目录与开发">开发</a> ·
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/en/">English</a>
</p>

## 下载与安装

**v1.15.0**　[模型评估](#模型评估) · [指标统计](#自定义多维统计表) · [全局实验库](#全局实验中心) · [多组指标对比](#一组指标一个视图) · [文本表格](#文本指标与配置对比) · [异常复核与成员管理](#共享服务器与异常复核) · [内置综合看板](#训练看板与实验对比) · [进程管理](#进程管理) · [Git 工作区](#git-graph) · [生成示例日志](src/examples/training_log.py)

| 平台 | 下载与使用 |
| --- | --- |
| **Windows x64** | [便携版 ZIP][win-zip] · [安装程序][win-setup] · [单文件 EXE][win-exe] |
| **Linux x86_64** | [便携版 tar.gz][linux-tar] · [DEB][linux-deb] · [AppImage][linux-appimage] · [单文件程序][linux-bin] |
| **Android 9+** | [调试版 APK][android-apk] · [校验值][android-sha] · [安装说明](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html#install) |
| **iPhone / iPad** | [ARM64 未签名 IPA][ios-ipa] · [通用模拟器 ZIP][ios-sim] · [Xcode 签名说明](src/mobile/ios/README.md) · iOS 17 / iPadOS 17 起 |
| **HarmonyOS 手机 / 平板** | [DevEco 26 工程][harmony-project] · [未签名 APP（ZIP）][harmony-app] · [未签名 HAP][harmony-hap] · [校验值][harmony-check] · [构建与签名](src/mobile/README.md#构建-harmonyos) |

IPA、APP 和 HAP 需要完成对应平台的签名。Android 提供调试签名包。[Android 和 iOS 校验值][mobile-check]

[全部下载](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest) · [校验值][desktop-sha] · [安装与升级](https://superexpertdoctor.github.io/RemoteAnything.github.io/install.html)

<details>
<summary><b>安装版与便携版怎么选？</b>　启动方式、数据目录和升级注意事项</summary>

| 版本 | 如何启动 | 本地数据位置 |
| --- | --- | --- |
| 便携压缩包 | 完整解压，保留程序旁的 `_runtime`，适合经常打开 | 解压目录 |
| 单文件便携版 | 直接运行，每次启动先解包 | 程序所在目录 |
| Windows 安装版 | 为当前用户安装，从开始菜单启动 | `%LOCALAPPDATA%\RemoteAnything` |
| Linux DEB / AppImage | DEB 安装后从应用菜单启动，AppImage 需执行权限 | `$XDG_DATA_HOME/RemoteAnything`，未设置时为 `~/.local/share/RemoteAnything` |

便携版请放在可写目录。升级前先从托盘退出客户端，保留 `archive` 和 `logs`，使用同一版本的可执行文件与运行库。

Windows 安装包检测当前用户的正式安装记录。旧版本可更新，同版本可修复，已有更高版本时阻止降级。也可启动卸载程序。请先完成传输并从托盘退出客户端。更新保留用户数据。卸载时默认保留本地数据，主动清除预览缓存前请先备份未同步的修改。便携版独立使用。

</details>

## 界面预览

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="#网络状态与网速"><strong>资源监视</strong></a> · 负载与网速<br>
      <a href="src/screenshots/resource.png"><img src="src/screenshots/resource.png" width="100%" alt="资源监视的 SSH 状态、网络曲线、存储和 CPU 指标"></a>
    </td>
    <td width="50%" valign="top">
      <a href="#训练看板与实验对比"><strong>训练看板</strong></a> · 实验对比<br>
      <a href="src/screenshots/studio.png"><img src="src/screenshots/studio.png" width="100%" alt="同一 Step 下的实验回报、回放、梯度分布和热图"></a>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="#训练监控与异常事件"><strong>训练监控</strong></a> · 运行、资源与日志<br>
      <a href="src/screenshots/run-monitor.png"><img src="src/screenshots/run-monitor.png" width="100%" alt="训练监控中的指标、进程资源、训练日志和健康检查"></a>
    </td>
    <td width="50%" valign="top">
      <a href="#git-graph"><strong>Git Graph</strong></a> · 提交图与工作区<br>
      <a href="src/screenshots/git-graph.png"><img src="src/screenshots/git-graph.png" width="100%" alt="Git Graph 的提交历史、分支和文件差异"></a>
    </td>
  </tr>
</table>

<p align="center"><sub>桌面截图使用演示数据。点击图片查看原图。</sub></p>

## 全局实验中心

在窗口顶部点击 **服务器管理** 旁的 **实验中心**。可以不连 SSH，直接导入本机训练目录。实验库汇总不同主机和本地导入，切换服务器仍保留选择。点击左侧铅笔可以重命名实验中心。

![全局实验库汇总两台训练服务器与本地导入。图中均为演示数据。](src/screenshots/experiment-library.png)

| 要做的事 | 操作 |
| --- | --- |
| 查找实验 | 按名称、目录、标签或 SSH 地址搜索，按项目、来源、归档状态筛选。核对运行数、标量数、事件文件、权重、本地占用和归档时间。 |
| 保存数据 | 点击 **从服务器归档** 或 **导入目录**。可选增量更新和独立快照。权重默认只保存清单，复制模型时请核对分片。 |
| 回放训练 | 在 **训练监控** 选择已归档的运行，沿时间轴核对当时的指标、资源样本和已保存的日志。缺失的历史留空。 |
| 复查结果 | 多选行，点击 **开始分析**。使用 **原始 Tag** 和 **逐运行明细** CSV 检查每次运行的来源及实际采样步数。 |

### 训练监控与异常事件

在 **实验中心 → 训练监控** 先选实验，再选一次运行（Run）。即使训练还没有写入 TensorBoard 标量，也可以单独查看进程资源和训练日志。

1. 在 **监控配置** 中选择本次运行的进程。程序仅在能确认唯一写入者时自动关联。分布式任务可手动勾选多个 PID。显示的是所选进程的 RSS、CPU 和逐卡显存，CPU 以单核 100% 计算。
2. 选取可读的远端文本日志和可选参数文件。滚动到旧行会暂停跟随，回到最新可继续。没有指定参数文件时使用已有的 TensorBoard HParams。变更时保留版本。
3. 在 **异常事件** 查看逐卡超限、进程退出、非有限数值或停止更新的证据。复核不会结束训练。一次 SSH 中断也不会被当作进程退出。整台机器的配额和处置规则仍由服务器工作区管理。
4. 需要离线复盘时点击 **保存归档**。默认不保存日志原文。若要保留，先开启 **归档时保存已读日志片段**，再在归档时确认范围并检查是否含敏感信息。旧归档没有的采样不能补录。

![一次运行的 GPU 4 显存事件、当时的参数版本和日志片段，图中为演示数据](src/screenshots/run-incidents.png)

[训练监控与数据来源](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#monitor) · [复核一次异常](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#incidents)

### 模型评估

想知道同一模型为什么更常到达正确位置，最终得分却没有提高，可以打开 **实验中心 → 模型评估**。先选一个实验和一次运行，再按检查点把任务结果、决策和效率放在同一页。点击实验库行末的 **… → 模型评估** 也能进入。

![模型评估示例。Step 7 处有 46 个任务到达指定位置，其中 21 个成功。下方两组表格联动选中第 7 步，最佳验证标记仍在第 5 步。](src/screenshots/model-evaluation.png)

1. 在来源中选 **示例数据 · 购物任务**，或从归档、当前 TensorBoard 标量和本地表格开始。可以直接[下载示例 CSV](src/examples/model-evaluation.csv)，也可以从 Excel 复制包含表头的数据后选择 **导入 → 粘贴表格**。
2. 点 **组装指标**，选择多个 Tag，自定义分组、列名、顺序。选择 **新建比率** 设置分子、分母，并确认使用同一批任务。**顶部摘要** 可固定三项读数或添加多条成功率拆解路径。
3. 选择 Step 后，摘要、各组表格和趋势图同步定位。点击列名或读数，可核对原始计数与来源。示例中 Step 7 的成功率为 `21 / 100 = 21%`，到达后的成功率为 `21 / 46 ≈ 45.65%`。切换成按下单拆解，分母变成 35，结果为 60%。
4. **报告模板** 只保存字段、公式和布局。导出 CSV、Excel（含数据口径工作表）或 PDF 时使用当前运行的数据。归档从原始索引读取，在线来源只包含看板保留的点。缺失读数及零分母显示为 `—`，不会用上一步代填。

需要多模型对比时使用 **数据分析**。需要按任务、模型或超参数计算均值、方差时使用 **指标统计**。[查看字段格式、示例和移动端说明](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#evaluation)。

### 一组指标一个视图

在 **数据分析 → 配置指标组** 中，每行生成一张图，每列选择一个实验的原始 Tag。例如成功率图可同时比较 A 的 `eval/success_rate` 和 B 的 `test/success`，下一行再比较两者的损失。指标单位和定义需一致。选择 **不参与此图** 只影响当前单元格。

| [配置指标映射](src/screenshots/experiment-mapping.png) | [查看多图对比](src/screenshots/experiment-analysis.png) |
| --- | --- |
| ![按实验为每张图挑选原始 Tag](src/screenshots/experiment-mapping.png) | ![同一组内的成功率、策略损失、评估回报和覆盖率](src/screenshots/experiment-analysis.png) |

**保存视图** 后可以新建或另存其他指标组。每组独立选择实验、运行、参照组、横轴和对齐步数。先按运行取值，再计算有效运行的均值与样本标准差。可导出 CSV 和 LaTeX。[查看完整示例与统计口径](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#analysis)。

### 自定义多维统计表

从 **实验中心 → 指标统计** 选择本机的 TensorBoard 归档，或导入含 `run_id`、`tag`、`step`、`value` 的 CSV / TSV 长表。拖动或点选字段，自由安排多级行列、分层和筛选。可以编辑运行维度，补齐缺少的任务名、模型或超参数。

![以 Benchmark、Env 和 Task 为行，模型与学习率为列，按 Seed 分层。示例均为模拟数据。](src/screenshots/statistics.png)

1. **选曲线**　勾选一个或多个 Tag。各指标可以分别设置统计区间、单位、精度和最优方向。需要比较前后区间时，复制同一个指标再修改 Step 范围。
2. **核对数值**　每格对应某次运行的一条标量曲线。点击单元格可追溯到原始采样点。多条曲线同时匹配时，选择其中一条或将 Seed 加入分层。缺失值显示为 `—`，只有一个有效点时样本方差留空。
3. **交付结果**　保存可复用的制表方案，复制到 Excel，或导出包含分组表、数值矩阵和统计明细的 XLSX。需要逐点复算时，选择 **原始曲线 CSV**。还可以导出论文表格 PDF。手机和平板在本机归档上制表，支持 CSV 导出。

[图解与统计口径](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#statistics) · [下载可复算示例（模拟 CSV、JSON 方案、XLSX、PDF）](https://superexpertdoctor.github.io/RemoteAnything.github.io/assets/statistics-example.zip)

## 第一次使用

准备好一台 Linux 服务器的 SSH 登录信息。资源采集需要远端 `python3` 和可读的 `/proc`，NVIDIA GPU 指标需要 `nvidia-smi`。其他功能可按需查看[服务器要求](https://superexpertdoctor.github.io/RemoteAnything.github.io/install.html#server)。

1. **启动桌面客户端。** 解压便携版，Windows 双击 `RemoteAnything.exe`，Linux 在解压目录运行 `./RemoteAnything`。缺少执行权限时，先运行 `chmod +x RemoteAnything`。
2. **连接服务器。** 分别填写地址、用户名、端口，例如 `192.0.2.10`、`train`、`22`。选择密码、密钥文件或粘贴密钥，点击 **连接服务器**，按提示选择是否存档。首次登录请先向管理员核对 SSH 主机指纹。
3. **查看实时负载。** 点已连接的地址或顶部标签进入 **资源监视**，查看网络、CPU、显存和磁盘空间。要找空闲显卡，打开 **GPU 资源雷达**。
4. **打开训练曲线。** 在 **TensorBoard → 添加日志目录** 中选择远端路径，例如 `/data/GeoOPSD/tf-logs`。点 **扫描并预览**，保存任务并点 **启动**。等服务显示 **运行中**，点 **打开内置看板**。

> **切换服务器时点击地址或标签。** 点击已开启的绿色开关会断开 SSH。关闭工作区标签只收起页面，正在运行的任务和连接会保留。

<details>
<summary><b>登录与存档</b>　私钥、自动填写和服务器重命名</summary>

![SSH 登录页逐行展示每个连接](src/screenshots/login.png)

- 分别输入主机名或 IP、用户名和 SSH 端口（默认 22）。服务器名称选填，默认使用 `IP-User-Port`。选择 **密码登录**、**密钥登录（文件路径）** 或 **密钥登录（粘贴密钥）**。下方的 SSH 登录密码、密钥路径、密钥内容三个输入框会同时显示，仅选中的方式可填写。粘贴完整的 OpenSSH 或 PEM 私钥，加密私钥的解锁口令会单独询问。切换登录方式后请重新填写敏感信息。首次连接请与管理员提供的主机指纹核对。
- 点击 **连接服务器**。新地址会询问是否存档，默认选「是」。密码库默认开启，保存连接配置并成功登录后才记住密码或密钥凭据。选「否」只在本次会话使用，选「取消」返回输入页。旧存档需要再成功登录一次。
- 点击服务器名称、地址、用户名、端口或密钥路径输入框，输入第 4 个字符时开始匹配已存档的连接。可用鼠标或方向键和回车选择候选，自动填入连接参数。密码与私钥正文不参与匹配，不显示在候选中。相同主机、用户名和 SSH 端口的活动连接会直接打开。不同域名别名或域名与 IP 之间不会自动合并。
- 登录入口的 **我的服务器** 逐行列出每个连接。例如 **IP：192.0.2.10　User：train　Port：22**。点击这行信息可填入配置或切回已有连接。点顶部 **＋** 可再次打开登录入口。
- 点击连接右侧的开关可在登录页直接连接。在线时点击开关会断开 SSH 并留在原页，重连中可点击取消重连。点击地址行可进入已连接的工作区。正在连接时开关显示蓝色。SSH 登录成功后开关打开，整行变为绿色，同时生成对应标签页。取消或连接失败后开关恢复关闭，失败事件可在通知中心查看。通过开关连接时可以留在入口页继续操作其他连接。
- 在 **服务器管理 → 连接明细** 中点击名称即可重命名，右键单击该行可管理连接。编辑参数或移除连接前请先断开。清空名称并确认会恢复默认值，如 **192.0.2.10-train-22**。旧版自动名称会在读取时转换。改名不改变连接、实验和日志的归属。临时连接的名称随会话有效，需要保留时请保存配置。

</details>

<details>
<summary><b>服务器管理与标签页</b>　批量连接、排序和多机监视</summary>

![横向服务器树与连接明细](src/screenshots/manager.png)

点击标签栏最左侧的 **服务器管理** 图标。上半区从左向右按 **服务器 → IP 或主机名 → 用户 → Port** 展开，下半区列出所有连接和在线状态。拖动中间的分隔线可以调整上下区域的高度。

- 勾选 IP 或用户可以选中其下的所有端口。也可以直接在树或下方明细表里逐个勾选端口。点击 **连接所选**，按提示提供各自的凭据。取消某个凭据提示只跳过该连接。
- 每个 SSH 连接对应一个标签页。拖动标签可以排序。切换标签保留各自的面板、曲线时间范围、终端和传输任务。在服务器管理中查看完整的账号、主机和端口。点击标签上的 **×** 仅收起工作区，SSH、任务和终端继续运行。双击服务器管理页中的 IP 可再次打开工作区。**连接明细 → 操作** 每行只有一个开关按钮，离线时点击 **连接**，成功后原位变为 **断开**。连接失败或断开后自动恢复为 **连接**。
- 点击 **全部监视** 可以汇总查看多台服务器的资源、进程和 GPU 资源雷达。每台服务器分别管理自己的 TensorBoard 实例。

</details>

<details>
<summary><b>连接与重连</b>　探测间隔、恢复策略和任务保留范围</summary>

同一系统用户只运行一个 RemoteAnything 实例。再次启动会唤回已有窗口，包括隐藏到托盘的工作区。至少一台服务器成功连接时，窗口与托盘图标显示红点，Windows 任务栏同时请求显示在线角标。全部离线时红点消失，单独处于连接中或重连中不亮。

窗口可拖动缩放或最大化。采样设置、监视规则、Conda 环境和实验目录随连接配置保存。临时连接可点击 **保存配置** 转为本地存档。

SSH 意外断线时自动重连。SSH 会话每 15 秒保活，程序每 0.25 秒检查传输状态，每 12 秒探测一次 SSH 通道。连续两次探测无响应会启动恢复。已登录的连接意外中断后，依次等待 3、6、12、24、48 秒后重试，默认连续 5 次失败后停止并提示。增加次数后，等待间隔封顶 48 秒。认证失败、指纹不符或手动断开会停止重试。初次登录失败请检查配置后手动重试。

对已存档的连接，重启后直接点击 **连接** 或 **连接所选** 即可使用已记住的凭据。选中存档后自动填入已保存的密码、密钥路径、私钥和解锁口令。敏感字段以掩码显示。更换连接目标会清除自动填入的凭据。输入新值并成功登录后会更新。重连后重新采集资源并尝试恢复已启动的 TensorBoard 任务。自动分配的端口可能变化，固定端口若被占用请检查原实例。交互终端会新建会话，未完成的传输需要重新发起，程序不会重放命令。

</details>

## 工作区

每台服务器使用一个标签页。需要同时查看多台机器时，进入 **服务器管理 → 全部监视**。 点击页面标题旁的 **?** 或按 **F1**，可直达当前功能的[操作文档](https://superexpertdoctor.github.io/RemoteAnything.github.io/)。

| 桌面侧栏 | 常用操作 |
| --- | --- |
| [资源监视](#网络状态与网速) | 查看 SSH 连接状态、收发速率、CPU、内存、GPU 和各挂载盘空间 |
| [TensorBoard](#训练看板与实验对比) | 用内置看板比较实验，或通过 SSH 转发在浏览器中打开原版 TensorBoard |
| [科研工具](#科研工具) | 核对 Conda 环境、管理模型权重、预览数据和图像 |
| [用户与异常](#共享服务器与异常复核) | 按目录查看成员用量，试算规则，查看异常证据与处置记录 |
| [进程管理](#进程管理) | 管理训练队列、检查分布式训练、监视进程和显存、启停脚本、核对并释放端口 |
| [终端](#远端文件与开发工具) | 在交互式 Bash 旁浏览当前目录，选择 VS Code 或 PyCharm 访问远端项目 |
| [文件传输助手](#远端文件与开发工具) | 双向传输文件和目录，支持进度、暂停与继续 |
| [Git Graph](#git-graph) | 默认只读。授权后暂存、提交、管理分支和标签、同步远端或打开仓库终端 |
| [GPU 资源雷达](https://superexpertdoctor.github.io/RemoteAnything.github.io/resources.html#radar) | 按型号、可用显存和空闲条件筛选显卡 |
| [Prompt Template](#prompt-template) | 用连接和实验参数生成 SSH 与 TensorBoard 操作提示词 |

### 网络状态与网速

在 **资源监视** 的网络区，发送速率上方的状态标签显示当前 SSH 会话的连接情况。服务器能否访问 GitHub 等外部站点需要单独检查。

| 桌面端显示 | 如何理解 |
| --- | --- |
| **SSH 已连接** · 12 ms | 已连接到服务器。毫秒数为最近一次 SSH 探测耗时。 |
| **采样中** | 首次采样或计数器重置后，需要再采一次才能算出速率。 |
| **采样延迟** 或 **速率不可用** | SSH 仍在线，但暂时缺少有效的网卡数据。 |
| **探测超时** 或 **重连中** | 客户端正在重试探测或恢复连接。 |

**发送速率为零时，SSH 仍可能在线。** 接收和发送曲线统计服务器所有非回环网卡的合计速率，包含虚拟网卡和其他程序的流量。两条曲线分别自动调整单位，拖动中间的分隔线可以调整宽度。

<details>
<summary><b>图表读法与监视流量</b>　实测值、存储空间和流量估算</summary>

- 资源曲线通过 PCHIP 保形三次插值连接采样点。鼠标悬停时可在图表上方查看实测值。
- 存储按文件系统去重，显示根目录、主目录所在盘和挂载的本地数据盘（最多 128 个文件系统）。按比例显示已用、普通用户可用和系统预留空间。超过四行时可在图内滚动。未挂载的物理磁盘和一般网络共享不在列表内。
- **基础监视流量** 与采样间隔、GPU 数量、进程数和目录监视规则有关。每台服务器复用 SSH 采集通道，仅在新建采集通道时发送完整采集脚本。单机测试在 3 秒采样间隔、1 张 GPU、1 个 GPU 进程、5 个文件系统、未配置进程监视规则的情况下，稳定运行 63.4 秒共收发约 31.3 KiB，折算约 1.73 MiB/小时。这里统计 SSH 加密后的 TCP 负载，未计连接建立、网络协议头、重传、TensorBoard、交互终端和文件传输。实际用量随环境变化。

</details>

## 训练看板与实验对比

在当前服务器的 **TensorBoard** 页面添加日志目录，例如 `/data/GeoOPSD/tf-logs`。选择 Conda 环境和启动方式，保存任务并点击 **启动**。也可在保存前勾选 **保存后启动 TensorBoard 并建立端口映射**。

![两个运行中的 TensorBoard 实例与启动方式](src/screenshots/board.png)

服务就绪后，可在详情中选择两个入口。

| 操作 | 效果 |
| --- | --- |
| **打开内置看板** | 按 Step 对齐不同类型的记录。单独选择标量时也可以按相对时间对比。 |
| **打开 TensorBoard** | 通过 SSH 隧道打开原版 TensorBoard。在 **设置 → 训练可视化 → TensorBoard 打开方式** 中选软件内浏览器、系统默认浏览器、Google Chrome 或 Microsoft Edge。 |

左侧标签用于切换已打开的看板，最右侧的 **实例管理** 可随时返回任务列表。关闭标签会保留远端服务和转发。要结束服务，请在实例管理中点 **停止**。仅转发已有服务的任务只提供原版 TensorBoard 入口。

1. 勾选同一服务器上的多个运行中目录，点击 **对比选中实验**。顶部下拉框用于切换已就绪的日志目录。切换到另一台服务器后，它有自己的一组标签。
2. 单击 **实验** 下的运行名称，查看该运行在当前类型中的所有指标。勾选框可叠加多个运行，用 **全选指标**、共有指标和 **恢复筛选** 调整范围。在左侧 **显示指标** 中点击 `collect → rollout`，即可并排查看 `env_return`、`total_return` 等子指标。点箭头只展开或收起，点叶子名称只看一项，点复选框自由组合。大分支每页最多显示 16 张图。
3. 点击单图右上角打开对比，拖动读取最近的实测值，Shift 框选，双击还原。右键调整样式、导出图像（PNG、SVG、PDF）、原始标量（CSV、XLSX）或 LaTeX 统计表。

<details>
<summary><b>从代码到图表</b>　生成一组可以在两个界面中打开的实验</summary>

在已安装 PyTorch、TensorBoard、NumPy 和 Pillow 的环境中，从仓库根目录执行以下命令。脚本会写入三个演示实验，检测到同名目录时退出。

```sh
python src/examples/training_log.py ./demo/tf-logs
```

在 **添加日志目录** 中填入脚本输出的完整路径。选中两个实验后，将底部 Step 拖到 `14850`。内置看板按各自的记录频率取值，曲线显示 `14800`，回放与图像显示 `12000`。点 **同步对比** 可同时播放两组轨迹，点 **超参数 → 对比** 可更换对照指标并导出 CSV。

| 同步回放 | 超参数与对照指标 |
| --- | --- |
| [![双实验回放与回报曲线](src/screenshots/replay.png)](src/screenshots/replay.png) | [![超参数表与平行坐标](src/screenshots/hparams.png)](src/screenshots/hparams.png) |

原版 TensorBoard 在 Images 显示动图，在 HParams 显示实验参数。可查看[各类写入示例和两种界面的实测截图](https://superexpertdoctor.github.io/RemoteAnything.github.io/tensorboard.html#logging)。当前回放支持写入事件文件的 GIF，音频预览支持 WAV。

</details>

<details>
<summary><b>对比与导出</b>　筛选实验、统计范围、缓存和指标提醒</summary>

点击 **筛选** 可单独收起实验和指标栏。搜索指标后，可折叠 `train`、`val` 等分组，勾选时列表保持在当前位置。点击左上角 **收起侧边栏**，主导航保留图标，图表自动占用腾出的宽度。重启后仍保留两处折叠设置。

![单指标对比，演示数据](src/screenshots/compare.png)

统计采用本地保留区间的原始点。均值和标准差取最近 100 个有效点，最佳值、最佳 Step 和达标时间不使用平滑值。单源保留最多 5 万个点，每条序列最多 2 万个点。所有看板合计按 15 万点分配内存，优先保留当前可见的实验和对比曲线。最多同时对比 8 个目录，每张图最多叠加 8 条曲线。实例列表不读取曲线数据，已启用的后台提醒仍按设定采样。首次历史回放不触发目标提醒。

- **日志设置** 可选择远端 Python 3 解析或本机 SFTP 解析。SFTP 可能产生较大流量，自动模式会先询问。偏好设置中可以限制缓存、调节刷新周期和开启省流量模式。清空指标缓存不会删除远端日志。
- **消息通知** 按类别开关。可设置夜间静音和严重事件例外。在具体指标上设置阈值、无更新、异常值和最佳值提醒。停止进程、清理权重等操作需单独确认。

</details>

### 文本指标与配置对比

打开 `config/train/text_summary` 可对照 [示例日志](src/examples/training_log.py) 中三组实验的学习率、批大小和随机种子。点卡片右上角的放大按钮，在表格中搜索字段或值，勾选 **仅看差异** 查看与首组实验不同的字段。

[![使用示例事件文件对照三个实验的配置](src/screenshots/text-summary.png)](https://superexpertdoctor.github.io/RemoteAnything.github.io/tensorboard.html#text)

| 展示方式 | 如何使用 |
| --- | --- |
| **自动展示**（默认） | JSON 对象按字段展开，对象数组按记录显示。规整的矩阵、文本张量、Markdown 表格和简单键值配置也能转成表格。 |
| **表格** | 适合核对配置和评估明细。结构不一致、JSON 键名重复或记录被截断时，显示原因并保留原文。 |
| **原文** | 直接查看所选实验、当前 Step 对应的文本。桌面放大视图可复制原文、导出筛选后的 CSV。 |

内置看板只做本地展示，不改写远端事件文件，也不调用 AI。每条文本先读取最多 8 KiB，符合条件的长文本可按需读取完整记录，最大 256 KiB。移动端在 **训练 → 综合看板** 使用同样的展示方式，宽表可横向滚动。

### TensorBoard 连接

在远端为实验准备好已安装 TensorBoard 的 Conda 环境，并确认服务器允许 SSH TCP 转发。远端和本地端口都可留给程序自动分配，也可独立指定。

**切换模式**　在 **实例管理 → 启动方式** 下拉框里选择 **tmux 后台常驻** 或 **SSH 直连**。小窗口可点击实验名，在详情中选模式。停止的任务直接保存配置。运行中的托管服务会请求确认，确认旧进程停止后才按新模式启动。仅转发的外部服务保留原进程。

例如，日志目录 `/projects/GeoOPSD/tf-logs` 的默认任务名是 **GeoOPSD**。假设远端 `6006` 转发到本地 `16006`，启动成功后就能在本地浏览器打开 `http://127.0.0.1:16006/`。自动分配时，以任务卡片显示的实际地址为准。

<details>
<summary><b>启动与转发</b>　Conda 路径、端口检测及转发现有服务</summary>

**日志目录关联进程**　启动时弹窗默认关闭。客户端遇到唯一、可核实且与指定端口匹配的同目录服务时只建立转发。存在多个服务、端口不匹配或监听未确认时会暂停，点实验名在详情中选择或重新检测。停止转发会保留原服务。

桌面在 **设置 → 训练可视化** 可打开 **启动时弹出关联进程窗口**，也可以从 **实例管理 → … → 关联进程管理** 手动检查。移动端在链接页调整启动弹窗，在 **综合看板 → 关联进程** 查看服务和写入进程。

- 点某行 **复用** 可转发该服务。复用前会核对 PID、启动时间、目录和监听端口。仅需访问网页时不用勾选进程。
- **训练与日志写入进程** 显示当前 SSH 用户以可写方式打开该目录或子目录中事件文件的进程。文件修改时间只表示文件最近更新的时间。采样时已关闭文件的程序、无权读取的进程可能不在列表中。无法确认的启动方式显示为 `-`。
- 勾选后点 **结束所选进程**，按 PID 核对并确认。中断写入任务可能丢失未保存的训练进度。客户端先请求正常退出，刷新后仍在运行的目标可重新勾选并单独确认 **强制结束**。若检测到身份或目录关联变化，客户端会跳过该进程。不会删除事件文件。

点击实验名称可展开完整路径、托管会话和本地链接。**最近使用** 从已存任务中查找上次打开的目录。移除任务不会删除服务器上的事件文件。

- **tmux 后台常驻** 为每个目录建立独立会话。断开 SSH 或退出客户端会保留后台服务。下次连接时检查实际目录、进程和监听端口，选择 **恢复连接** 可复用服务。运行中若确认原会话已消失，客户端会尝试重新启动，限制短时间内反复重启。
- **SSH 直连** 适合没有 tmux 的服务器。TensorBoard 随 SSH 会话结束。复用已有外部实例时仅做转发，停止转发保留原进程。

手动命名的任务保留原名，旧版“默认实验”会自动采用日志目录的父目录名。实例列表会显示环境名或环境路径。只有在线时才能添加任务。每个任务可单独填写 Conda 程序路径，例如 `~/miniconda3/bin/conda`，留空时自动查找。

- **启动新实例** 时填写环境名和日志目录，如 `train` 和 `~/runs/exp01`。新建或编辑任务时，远端、本地端口可分别勾选自动选择，也可以手动填写 1 到 65535 的端口。自动模式优先复用上次可用端口，固定端口冲突会提示。TensorBoard 及本地转发均监听回环地址。
- **端口检测** 表格仅端口号可编辑。点击右下角的 **开始检测**，查看 PID、进程名和工作目录。权限不足时可能无法显示完整信息。双击有效目录可跳转到文件传输助手。运行中更改本地映射会先测试新隧道，更改托管实例的远端端口需要确认重启。
- **释放端口** 会停止对应任务或结束占用端口的进程，可能丢失未保存的数据。请核对主机、PID 和目录。仅对自己有权管理的进程操作。
- **仅转发** 用于已有实例。远端端口留空时尝试读取当前用户的 TensorBoard 实例信息。找到多个时请指定端口，未发现时尝试 6006。
- 启动成功后，点击行末 **… → 连接教程** 查看本次实际端口、本地地址及手动连接命令。不要在已有隧道运行时重复占用相同端口。停止仅转发任务不会关闭原有实例。

</details>

### 科研工具

连接服务器后，从左侧 **科研工具** 检查当前服务器的环境、权重和数据。实验记录与任务调度有各自的入口。

- **实验中心 → 实验库 → 实验记录** 汇总本机已有的实验快照。选择在线服务器后可继续编辑记录。
- **科研工具 → Conda 环境** 用于对比依赖和导出环境。
- **进程管理** 中的 **训练队列** 和 **分布式训练** 用于按 GPU 条件依次启动任务、核对各个 Rank。确认启用队列后，切换页面或服务器标签不影响调度。断开 SSH 或退出客户端会停止后续调度，已经启动的远端进程继续运行。重连不会自动重放队列。
- **权重管理** 和 **数据与图像** 用于下载检查点、预览文件和对比图片。也可在终端或文件传输助手中右键点击远端文件，选择 **科研文件预览**。

详见[科研工具指南](https://superexpertdoctor.github.io/RemoteAnything.github.io/research.html)。

## 监视规则与告警

**磁盘空间**　在 **设置 → 资源告警** 中选择全局默认或指定服务器，查看各挂载点的占用条和可用空间。支持全部可写盘或手动勾选。默认当同一服务器上所有受监测可写磁盘的可用空间连续 3 次低于 5 GiB 时提醒。可以改为至少 N 块，阈值设为 0 时只计算剩余 0 B 的磁盘。同一文件系统重复挂载只计一次，缺失数据不会被当作满盘。恢复后再次达到条件才会重新提醒。

**可用 GPU** 包括采样正常的忙碌显卡。**空闲 GPU** 还要同时满足利用率与显存条件，默认上限为 **5%** 和 **1 GiB**。修改阈值后，雷达会立即重新统计。

<details>
<summary><b>GPU 资源雷达</b>　筛选、实时统计和空闲事件</summary>

![GPU 资源雷达演示数据](src/screenshots/radar.png)

在雷达中按型号、最低可用显存和占用状态筛选。空间足够时，单击显卡可以查看利用率和显存趋势，双击可查看对应的服务器。

- 单服务器页头显示连接状态与**可用 GPU** 数，统计具有正常采样值的卡，包含忙碌的卡。离线或无有效数据时显示 —。雷达单独统计筛选结果中的空闲卡，修改阈值立即更新，筛选不计入采样。
- **GPU 资源雷达** 默认将利用率不高于 5% 且已用显存不超过 1 GiB 的 GPU 判定为空闲。开启 **记录 GPU 空闲事件** 后，对所有在线服务器应用型号、可用显存及空闲阈值，连续两次符合才写入日志，持续空闲不会重复记录。只在程序运行期间监视。

</details>

<details>
<summary><b>进程监视</b>　GPU 编号、显存、内存与存活规则</summary>

![进程监视面板演示数据](src/screenshots/process.png)

每台服务器按 PID 展示 NVIDIA 驱动报告的进程。GPU 编号列显示卡号，例如 `1/2` 对应显存 `444 / 462`，单位为 MiB。内存使用列为进程的常驻内存（RSS），多卡进程只显示一次。无法获取的值用「—」标识。

- **进程监视** 支持按 PID 或进程名筛选，双击某行即可监视该 PID。刷新时保留搜索和正在输入的监视条件。GPU 编号和显存用量不代表 GPU 利用率。点击 **添加监视**，按当前 SSH 用户的 PID、进程名、脚本名片段或工作目录及子目录匹配，后者以进程当前工作目录为准。活动判断结合 Linux 进程状态、CPU 时间和读写计数变化，低活动不代表程序异常。
- 双击 GPU 进程表的一行可按 PID 添加监视。下方的 GPU 显存与 CPU 内存（RSS）曲线默认留空。选择监视对象后可切换时间范围和显示的进程。多卡进程的显存按进程汇总。每台服务器最多保留 64 条进程历史序列，采样总数有上限。
- 规则在首次匹配到进程后生效，通过 PID 和启动时间跟踪。连续两次完整采样确认原进程退出后写入服务器日志。终端断线、采集不完整和进程离开匹配目录都不会单独判定进程退出。重新连接后从新样本开始监视，断线期间的退出可能无法检测。每台最多 16 条规则，匹配超过 256 项时请缩小范围。

进程列表与端口管理位于同一工作区。服务器离线时无法发送启动、结束或释放端口请求。

</details>

<details>
<summary><b>通知中心</b>　连接状态、操作失败、Git 活动、已读与清理</summary>

- 在 **设置 → 偏好设置 → SSH 连接管理** 配置中断告警（默认 30 秒）、恢复通知和最大重连次数（1 至 100）。每台服务器从检测到意外断开时独立计时，每次中断只提醒一次。提前恢复不触发超时告警。若重试提前耗尽，立即提示失败。主动断开不告警。
- 点击左下角 **设置** 旁的铃铛打开 **通知中心**。开启 Git 监视后会显示提交、推送提醒和待确认的网络请求。SSH 通知包括连接成功、连接失败、异常断开和重连成功。每张 SSH 卡片列出服务器名称、用户名@IP、连接状态及事件发生时的本机时间。点击卡片可消除该条未读红点，点 **×** 关闭窗口，或选择 **全部标记已读**。小扫帚经确认可清空全部已读和未读通知，保留会话日志。前台提示出现在主窗口右下角，5 秒后自动收起。鼠标悬停可暂停，点击 × 可提前关闭，消息仍保留在通知中心。最小化到任务栏或系统托盘后，提醒通过系统通知发送，点击系统通知可返回通知中心。当前会话仅保留最近 100 条，退出后清空。文件覆盖、显示凭据和停止进程等操作仍需手动确认。

![通知中心与清扫按钮](src/screenshots/notifications.png)

</details>

## 进程管理

![任务管理按作业汇总 GPU、内存和运行时长，图中为演示数据](src/screenshots/task-manager.png)

| 想做什么 | 打开哪个页面 |
| --- | --- |
| 查看一个训练任务及其工作进程，读日志或重启脚本 | **任务管理**，可按本软件启动、外部发现或历史记录筛选 |
| 查找具体 PID 和父进程 | **进程列表**，可切换到进程树 |
| 跟踪指定进程的存活和资源变化 | **进程监视** |
| 检查端口归属或释放端口 | **端口管理** |

桌面端为每台服务器保留最多 64 条启动记录。重连后核对服务器启动标识、用户、PID、进程启动时间和任务标记，核验通过才启用托管操作。启动参数不会写入记录，跨会话重启时需重新填写。外部任务只有在存在可靠依据时才显示启动方式，无法确认的显示 `-`。

1. **启动脚本** 会向当前服务器查询 tmux、nohup、Bash、Python 解释器和包管理器。为 `.py` 选择解释器或输入绝对路径，为 `.sh` 使用 Bash。工作目录留空时使用脚本所在目录。含空格的参数用引号包裹。
2. 选择可用的后台方式，按需勾选 **启动成功后自动监视此 PID**。在 **任务管理** 查看状态。可只读进入已核验的 tmux 会话，或在 **运行日志** 查看窗格内容。新版通过 nohup 启动的任务在远端用户目录保留最近两段输出，每段最多 256 KiB，单次读取最多 32 KiB。需要完整日志时请由脚本另行保存。
3. 在 **进程列表** 核对 PID、用户和工作目录，优先使用 **结束进程**。**强制结束** 可能丢失中间结果。释放端口也会结束监听进程，确认前请核对目标。遇到受支持的提权操作时，可提供一次性 sudo 授权或取消。
4. 面板显示操作结果。失败消息可在通知中心查看，缩至托盘时按通知设置发送系统消息。[完整操作指南](https://superexpertdoctor.github.io/RemoteAnything.github.io/processes.html#launch)

| 选择脚本与运行环境 | 可复制、可滚动的详情 |
| --- | --- |
| ![远端脚本启动配置](src/screenshots/launcher.png) | ![进程身份与自动换行的工作目录](src/screenshots/process-detail.png) |

## 共享服务器与异常复核

取一个常见场景。课题组共用 SSH 账号 `train`，希望知道每位成员开了哪些任务、是否超额使用 GPU、什么时候释放。以下截图使用演示数据。

| [成员与目录](https://superexpertdoctor.github.io/RemoteAnything.github.io/processes.html#members) | [异常事件](https://superexpertdoctor.github.io/RemoteAnything.github.io/processes.html#policies) |
| --- | --- |
| ![已登记成员、目录空间、GPU、内存和在运行的进程](src/screenshots/team-usage.png) | ![触发时的内存走势、规则阈值和可选的 AI 复核建议](src/screenshots/incident-review.png) |

1. 在 **用户管理** 登记 `/data/team/lin`。名称留空时显示 `lin`。目录归属用于统计，修改登记不会改变远端账号或文件权限。
2. 在 **进程管理 → 任务管理** 展开主进程与工作进程，查看启动来源、运行时长以及任务合计的显存与内存。整卡利用率可能包含别人的任务。
3. 在 **设置 → 采样与存储** 中选本机硬盘或分别浏览采样库和日志目录。可选择复制旧数据，校验通过后切换，原文件保留。启用持续记录后可在 **进程历史** 按启动时间或运行区间查看近 24 小时、7 天、30 天或自定义时间段，导出 XLSX、CSV 或 JSON。仅记录客户端在线且有权读取的样本，退出时间按最后存活与首次消失之间的区间理解。
4. 在 **管理规则** 选择任务、进程或成员，添加条件，设置持续时间和冷却时间。可先试算，再启用。触发后打开 **异常事件**，核对实测值、阈值和规则版本。窗口打开时可点应用内提醒，最小化至任务栏或系统托盘后接收系统通知。打开通知只更新已读状态，事件可另行记录复核意见并处置。
5. 在 **处置记录** 追溯处理结果。只有本客户端启动并明确授权的任务，才允许已授权规则在宽限期后请求正常退出。可在倒计时结束前取消。采样中断或目标身份变化会阻止自动处置。

### 可选 AI 审核

**默认关闭。** 人工复核、采样、规则和通知可独立使用。客户端校验模型返回的结构化结果，拒绝把模型输出作为命令执行。

1. 桌面打开 [设置 → AI 管理](https://superexpertdoctor.github.io/RemoteAnything.github.io/settings.html#ai)，手机打开 [进程管理 → 齿轮 → AI 管理](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html#review)。各平台统一使用兼容 Chat Completions 的 HTTPS URL 和 API Key，旧版桌面 CLI 配置需要重新设置。
2. 填写服务根地址（如 `https://api.example.com/v1`）或完整的 `/chat/completions` 地址。模型留空时会尝试从 `/models` 获取，服务不支持时手动填写。点击 **测试连接** 核对网络、凭据与实际模型响应。测试与正式请求都可能产生费用。
3. 测试通过后主动打开 **启用 AI 管理**。桌面可选择系统凭据库或仅本次会话，移动端密钥仅在本次工作区使用。移动端还需点 **应用**。分析前会重新校验超过 5 分钟的连接测试结果。
4. 在桌面选择审核模式，按规则授权。**弹出 AI 分析结果** 默认关闭。分析发送数值证据、阈值与持续时间，桌面的分析偏好和规则草案描述也会发送给所选服务。请勿填写口令、私钥或个人信息。

| 桌面审核模式 | 事件如何处理 |
| --- | --- |
| 人工审核 | 每次由你决定，点击「分析事件」才请求模型。 |
| AI 辅助审核 | 自动复核低风险事件，风险上升、证据不足、请求退出和需要人工确认的规则交给你处理。 |
| 完全自主运行 | 自动复核低、中风险事件。持续高风险时，仅对启动时明确授权、匹配已授权规则的受管任务，在宽限期和身份复验通过后请求正常退出。 |

切换模式会撤销待执行的自动处置。请先使用人工审核核实规则与数值，再按需授权。

## 远端文件与开发工具

终端左侧显示远端目录，右侧是交互式 Bash。执行 `cd` 后，下次出现提示符时会同步目录。进入嵌套 Shell 或自定义提示符时，同步可能暂停。浏览目录和传输文件需要远端开启 SFTP。

<details>
<summary><b>文件传输助手</b>　上传、下载、同名处理和远端文件预览</summary>

![上传方向和已选文件信息](src/screenshots/files.png)

在左侧选中本地文件或目录，按 **→** 上传。要下载，请在右侧选中远端文件或目录，按 **←**。再点同一个箭头可取消方向选择。确认目标目录后点击 **开始传输**，底栏会显示文件数、进度、速率和剩余时间。可以暂停、继续或取消。传输和暂停期间方向锁定。重名时可覆盖目标、跳过或取消，源文件保持原样。

传输时先写临时文件，传完再提交。远端覆盖需要 SFTP 服务器支持原子替换。暂停仅在当前连接内生效，取消后保留之前传完的文件。只传输普通文件及目录，跳过符号链接与设备。

双击远端普通文件可通过 SFTP 下载临时副本。右键可选 **打开方式**，陌生后缀需选择本地查看器。只在确认后同步本地修改。原文件有变化或不支持原子替换时保留本地副本。**偏好设置 → 文件与缓存** 可查看目录和清理已关闭的预览。默认上限 512 MiB，超过 50 MiB 先询问，保留 24 小时。未同步的修改不会被自动清理。

</details>

<details>
<summary><b>远程开发</b>　路径自动补全、VS Code 和 PyCharm</summary>

在 Git Graph 路径栏、目录选择器、终端和文件传输助手的远端地址栏中，输入 `/home/train/` 或 `~/` 即可看到[子目录建议](src/screenshots/path-completion.png)。继续输入名称前缀可以缩小范围。按 **Tab** 补全第一项，或用上下键选中后按回车，也可以直接单击候选项。按 **Esc** 收起建议。补全需要当前账号能通过 SFTP 读取对应的目录。

在终端左下角选择 VS Code 或 PyCharm，点 **访问远端目录** 打开左侧当前路径。在 **偏好设置 → 远程开发** 可为两个编辑器分别选择本地程序。留空时自动读取环境变量，VS Code 依次检查 `VSCODE_PATH`、`VSCODE_HOME`，PyCharm 检查 `PYCHARM_PATH`、`PYCHARM_HOME`，再按 `PATH` 的顺序查找。手动填写的路径优先，清空即可恢复自动检测。VS Code 需要 Remote - SSH 和 OpenSSH。自定义端口或密钥文件会先询问是否追加独立的 SSH 配置。PyCharm 需要 JetBrains Gateway 和远端开发环境，可指定远端 IDE 目录。IDE 会独立认证。右键终端可复制、粘贴、清屏、切换目录和在退出后重开。

</details>

### Git Graph

通过当前 SSH 连接读取远端仓库。选择 **浏览** 或手动输入路径，点 **打开仓库** 查看历史。日常刷新只读服务器上已有的 Git 数据，不会自动拉取或推送。

![Git Graph 底部工作区显示已暂存和未暂存的文件以及行级差异](src/screenshots/git-stage.png)

- **只读** 默认开启。确认仓库可信后关闭开关，下方可切到工作区、分支与标签或终端。授权限定当前仓库和连接，重新锁定时关闭专用终端。SSH 用户的 shell 本身可以访问其有权限的其他目录。
- **工作区** 可按文件暂存、取消暂存、提交、储藏和恢复。**分支与标签** 可切分支、合并、管理标签、抓取、快进拉取和推送。写入前会校验仓库状态，若有新变化，刷新后重新确认。
- **终端** 从当前仓库根目录打开独立 Bash。输入 `git statu` 或部分路径后按 Tab 补全。高级操作可以在此执行。[只读范围与冲突处理](https://superexpertdoctor.github.io/RemoteAnything.github.io/git-graph.html#write)

<details>
<summary><b>浏览与比较</b>　仓库定位、跨页搜索、分支历史和文件差异</summary>

1. 连接服务器后，在侧栏选择 **Git Graph**。远端需能执行 `python3` 和 `git`，目录浏览还需启用 SFTP。
2. 手动输入仓库路径，或点击 **浏览** 进入[远端目录选择器](src/screenshots/git-browser.png)。单击选中子目录，双击进入，未选中时使用当前目录。点击 **确定** 只会回填路径。
3. 点击 **打开仓库**。路径不存在、目录不可读或没有 Git 仓库时会单独提示。如果选中的是仓库子目录，可确认打开它所属的上级仓库。也可在终端或文件传输助手的远端目录上右键选择 **使用 Git Graph 打开**。
4. 通过下拉列表筛选分支。输入关键词定位本页匹配项，按回车或点击上下箭头可跨页查找。每页最多 200 条提交，可用左右箭头翻页，滚动到底部后再向下滚动可进入下一页。
5. 单击提交查看变更文件，选择文件查看增删行和行号。合并提交可切换父提交。拖动分隔线调整区域大小，点击详情右侧箭头可收起或展开。

**刷新** 默认重读服务器已有的 Git 数据。远程跟踪分支反映服务器当前记录，客户端不执行 `fetch`、`pull`、`push` 或切换工作区分支。每个服务器存档最多记住 10 个仓库根目录。临时连接仅在会话中保留路径。文件详情和差异按需加载，内存缓存最近 8 项。二进制文件仅显示状态，大型差异按 192 KiB、4000 行、每行 2048 字符的上限截断显示。

</details>

<details>
<summary><b>监视提醒</b>　提交、推送与 GitHub 网络辅助</summary>

点击 **监视提醒** 选择分支、事件类型和检查间隔。默认 30 秒，首次检查仅记录起点。切换标签后继续，SSH 断线时暂停，重连后从上次成功检查处继续，退出软件后结束。设置中的 **Git 监视** 可停止已有任务或配置默认值。

![选择本地分支和提交、推送事件](src/screenshots/git-watch.png)

“本地提交”指 SSH 服务器上的工作副本。监视读取最近 256 条引用日志，依据 `update by push` 辨认推送成功。没有相关记录、直接推送到 URL 或短时间提交过多时可能漏报。监视不会自动拉取 GitHub 更新。

对于支持的 github.com 来源，点击 **检测 GitHub** 可从服务器读取公开分支并比较提交。网络不可达时经确认可用本机查询同一仓库，不发送 SSH 凭据，不代理终端命令。授权在切换仓库、断开 SSH、恢复直连或手动撤销后失效。启用后刷新会重试服务器直连，详见[网络辅助说明](https://superexpertdoctor.github.io/RemoteAnything.github.io/git-graph.html#network)。

</details>

### Prompt Template

选择服务器和模板，使用已存实验、运行中的端口映射或自定义参数生成 SSH 登录或 TensorBoard 可视化提示词。[查看演示界面](src/screenshots/prompt.png)。

> **复制前请检查凭据。** Prompt Template 只生成文本。密码、口令和私钥默认隐藏。选中 **包含登录凭据** 并确认后可复制完整提示词，密钥文件还可选择 **包含私钥正文**。复制、切换页面或 60 秒后，界面会重新遮盖敏感字段。完整提示词可能授予接收者服务器访问权限，请留意剪贴板历史和聊天记录。

## 移动端

在 **综合看板** 中归档已经读取的指标后，可从 **本机实验库 · 离线分析** 选择不同主机的实验。每个视图支持 8 组实验与 8 张图，可按实验指定 Tag。手机使用紧凑列表，平板横屏显示统计表。移动端只保存设备上的有限数据，卸载前请先导出。[查看容量与导出说明](src/mobile/README.md#实验库与数据分析)。

<p align="center">
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/apple.html"><img src="https://superexpertdoctor.github.io/RemoteAnything.github.io/assets/apple-iphone.webp" alt="iPhone 模拟器中的资源监视、训练对比和深色模式，使用演示数据" width="78%"></a><br>
  <sub>iPhone 模拟器演示 · 资源监视、训练看板和深色模式</sub>
</p>

- **Android** 支持多实验曲线对比、SSH 终端、SFTP 和画中画。发行页提供调试签名 APK，尚未完成真机验证。不同构建的调试签名可能不同，升级前请保留连接资料。
- **HarmonyOS** 的[独立工程][harmony-project]支持手机和平板，包含 ARM64 发行包和支持 x86_64 模拟器的调试包。解压后在 DevEco Studio 打开 `DevEcoProject`。预览器可以检查 SSH 登录表单和小窗布局。连接真实服务器前，请按[调试签名说明](src/mobile/README.md#构建-harmonyos)配置设备。
- **iPhone 与 iPad** 支持 SSH、GPU 资源雷达、内置看板、TensorBoard 端口转发、终端和 SFTP。可将指标固定到锁屏实时活动。在支持的机型上可查看灵动岛读数，iPad 可用 Apple Pencil 标注并分享曲线。发行页提供模拟器构建和未签名 IPA。真机需签名主应用和实时活动扩展。

三个移动端都可通过 **训练 → 综合看板** 对齐多种指标。**更多** 中可启动脚本、监视进程和检查 Git 变动。原版 TensorBoard 链接支持 SSH 直连和 tmux，停止当前服务后再切换。

![移动端综合看板、同步回放和超参数对比，使用演示日志和模拟触屏](src/screenshots/mobile-training.png)

移动系统可能暂停后台采样、提醒和转发，查看锁屏或小窗时请核对最近采样时间。

[Android 与鸿蒙手册](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html) · [iPhone 与 iPad 手册](https://superexpertdoctor.github.io/RemoteAnything.github.io/apple.html) · [移动端工程](src/mobile/README.md) · [苹果端构建说明](src/mobile/ios/README.md)

## 存档和日志

**设置 → 偏好设置 → 存储管理** 可查看统一数据根目录。选择独立空目录后，下次启动会复制、校验并保留旧目录。默认以 `archive/` 保存配置与记录、`logs/` 保存会话日志、`samples/` 保存资源采样、`tensorboard/` 保存实验归档，另有 `cache/` 和 `exports/`。归档上限默认 100 GiB，达到上限后暂停新增写入。原始事件和选存日志可能包含敏感文本，分享前请检查内容。

从左下角齿轮或顶部 **设置** 打开偏好设置，管理服务器存档、登录凭据、日志容量和窗口行为。

[远程开发](src/screenshots/settings-editor.png) · [日志管理](src/screenshots/settings-logs.png) · [存档表格](src/screenshots/settings-archives.png) · [格式化配置](src/screenshots/settings-confirm.png)

<details>
<summary><b>存档与凭据</b>　密码库、保存范围和忘记凭据</summary>

在 **设置 → 偏好设置** 中，可直接切换日志来源、查看用量和调整容量上限。存档管理的表格支持搜索、勾选与批量清理，清理时只处理已选中的记录。新增 SSH 存档时默认只保存连接参数，勾选 **保存后立即连接** 可在成功登录后按密码库设置保存凭据。临时连接可单独保存，监控快照可在下拉框中切换查看。

- 打开左下角齿轮，或使用顶部 **设置** 菜单。**存档管理** 可保存临时连接、删除 SSH 配置和关联任务设置。删除在线配置后，当前会话作为临时连接保留。已有的历史监控快照可查看和移除。
- SSH 配置可能包含地址、用户名、私钥文件路径、Conda 和日志路径。凭据按服务器地址、端口、用户名和认证方式区分。服务器改名后仍可直接连接。密码、私钥口令、粘贴的私钥正文不写入配置或日志。使用密钥文件时只记住路径和口令，需保留原文件。主机指纹和会话日志独立保存，删除 SSH 存档不会清除这两项。请妥善保护本地数据目录。
- 在 **设置 → 偏好设置** 中关闭 **允许密码库保存并自动使用 SSH 密码、私钥和口令**，可以保留非敏感的服务器连接参数，但停止读取和写入已保存的登录凭据。当前 SSH 会话及自动重连不受影响。重新开启可继续使用原凭据，彻底移除请在存档管理中选择忘记凭据。
- Windows 使用当前用户的 [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 保护凭据，密文位于 `archive/profiles/credentials`。Linux 使用桌面 [Secret Service](https://secretstorage.readthedocs.io/en/latest/) 密钥环，需安装并解锁兼容的服务。凭据库不可用时会提示手动登录，不会改用明文保存。
- 在 **设置 → 存档管理** 的行末菜单点击 **忘记凭据** 可保留服务器配置，删除存档会同时移除对应凭据。当前在线会话仍可继续使用，断开后需重新输入。能使用当前已解锁系统账户的人也可能通过软件登录这些服务器，共用账户时建议选择临时连接。

</details>

<details>
<summary><b>日志与清理</b>　单个连接的容量上限、格式化配置与存档清理</summary>

在 **设置 → 日志管理** 中选择服务器连接，单独指定容量。每个主机、用户名、SSH 端口组合共用一个文件，汇总 SSH、TensorBoard、告警、终端和文件传输事件，不记录终端输入或输出正文。默认每个文件 1 MiB，允许设置 64 KiB 至 1 GiB，可选常用容量或按 KiB 输入。按时间顺序向文件末尾追加，达到上限时移除最早的完整记录。旧版混合日志保留在“应用事件与旧版日志”中。手动保存的快照和远端 TensorBoard 事件文件不参与清理。

以下操作会先弹窗说明范围，默认取消，确认清理后不可复原。

- **常规设置 → 格式化配置** 恢复语言、主题、窗口布局、启动与关闭方式、SSH 连接策略、编辑器路径、GPU 雷达和缓存偏好。密码库恢复为默认允许保存。保留 SSH 存档、登录凭据、主机指纹、监控快照、日志及其容量设置，当前连接保持在线。
- **日志管理 → 清空日志缓存** 清空本地应用日志、全部服务器会话日志和待写入缓存，保留容量设置和远端训练日志。此后的新事件继续记录。
- **存档管理 → 格式化存档信息** 删除 SSH 存档、关联凭据、任务配置和监控快照。当前连接转为临时会话。主机指纹、原始密钥文件、偏好设置和远端文件均保留。

</details>

<details>
<summary><b>窗口与托盘</b>　调整布局、关闭窗口和开机自启</summary>

主窗口顶部将应用图标、菜单和窗口按钮放在同一行。拖动顶栏空白处移动窗口，双击可最大化或还原。拖动窗口边缘和四角可调节大小。右上角的关闭按钮沿用 **设置 → 偏好设置** 中的关闭方式。

- 在 **设置 → 偏好设置 → 关闭主窗口时** 选择每次询问、最小化到系统托盘或直接退出。默认点击窗口右上角的 × 时只提供「最小化到系统托盘」和「直接退出」两个操作。可勾选「记住我的选择」。按 Esc 或关闭弹窗会取消操作。要最小化到任务栏，请使用标题栏的减号。选择托盘后，SSH、监视、端口转发和文件传输在后台继续。单击托盘图标恢复窗口，右键可打开主界面、查看在线数量、打开设置或退出程序。Windows 可能把图标放入通知区域的折叠菜单。系统托盘不可用时回退到任务栏。
- 打包版本支持 **开机自动启动并最小化到系统托盘**，默认关闭。启用后随当前用户登录启动。移动便携版前请先关闭此选项，在新位置重新启用。
- 在 **视图 → 悬浮小窗** 或按 **Ctrl+Shift+M**，查看当前服务器的 CPU、内存、GPU 或已选训练标量。小窗复用当前连接，点击 **主窗口** 恢复原窗口大小。

</details>

<details>
<summary><b>长时间运行</b>　缓存、图表历史和文件传输上限</summary>

会话日志在后台追加，达到容量上限后按完整行滚动，保留最近的记录。磁盘写入失败会延迟重试，已离线会话的失败缓存最多保留 16 份、合计 8 MiB，反复失败的内容可能被丢弃。请在日志管理中检查写入错误。

资源历史保留约 1 小时，每条曲线最多 3900 个采样点。进程表仅保存本次采样，每台服务器最多处理 1024 条 GPU 进程数据。终端保留 4000 行滚动历史，输入、输出和界面事件采用有界队列。

进程存活监视每台最多保留 12 万个采样点，多台服务器按合计 24 万点分配。历史超出预算时优先保留近期数据。自动重连期间保留进程和实验历史。主动断开、取消重连或重试结束后释放该会话的内存缓存。保存的监视规则、实验配置和服务器上的日志不受影响。如果开启了本地指标缓存，打开离线看板时可以重新读取已保存的数据。

多媒体预览按需加载。桌面版每次最多并行读取两项，预览缓存上限 52 MiB。看板不可见时暂停读取，闲置时释放缓存。此容量仅指预览数据，进程总内存还包括 Qt、浏览器、标量和解码期间的临时数据。

单个目录列表最多 2 万项，每次传输最多 5 万项。单个手动快照的未压缩内容最多 32 MiB，快照保留至手动移除。大量服务器、网页和手动快照仍会占用内存或磁盘。

</details>

### 桌面显示与动态壁纸

在 **设置 → 常规设置** 打开 GPU 渲染，重启客户端后查看窗口合成状态。如果当前显卡或驱动不适合，可切回兼容模式。动态壁纸可使用本机 GIF、WebP 动画或静态 PNG、JPEG 等图片，支持调整强度与移除。

### 界面语言 · Language

在 **设置 → 界面语言 / Language** 选择简体中文或 English。选择立即生效并会在下次启动时保留。也可在偏好设置里更改后点击「完成」。Linux 桌面如需显示中文，请安装支持中文的字体，例如 Noto Sans CJK SC。

Choose **Settings → 界面语言 / Language → English**. Switching the interface keeps SSH sessions open and leaves server names, paths and terminal output unchanged.

<details>
<summary><b>外观与字体</b>　中文、英文和在线状态角标</summary>

在 **设置 → 偏好设置 → 外观与语言** 独立选择 Windows 或 Linux 本机安装的中文、英文字体。混排预览即时生效，下次启动自动恢复。字体缺失时回退到系统字体，终端和代码差异保留等宽排版。

![外观、字体与在线红点预览](src/screenshots/appearance.png)

点击示例图标可选左上、左下、右上或右下，默认右下。Windows 原生任务栏角标位于右下，其他位置使用合成图标，实际显示还受固定和分组方式影响。

</details>

## 目录与开发

桌面端使用 Python、Qt 和 Paramiko，移动端共用 C++ 指标处理代码，各平台提供原生界面。

| 路径 | 内容 |
| --- | --- |
| `src/` | Python 源码、图标、终端静态资源和界面示例 |
| `src/mobile/` | 共享 C++ 核心、Linux 采样脚本和各移动平台工程 |
| `archive/profiles/` | 本地服务器配置、已确认指纹、界面和日志偏好 |
| `archive/records/` | 旧版本保存的监控快照 |
| `logs/server-*.log` | 各个 SSH 连接的独立限额日志 |
| `logs/session.log` | 应用级事件和旧版混合日志 |
| `tests/` | 自动化测试，构建默认使用忽略目录 `tests/work/` |

源码运行时使用项目根目录，便携版以程序所在目录为数据根目录。安装版与 AppImage 的存储位置见[下载与安装](#下载与安装)。本地数据和可执行文件不纳入 Git，发行文件在 [Releases](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest) 中单独提供。

在项目根目录用独立 Python 环境运行以下命令。Windows 构建使用 Python 3.14，Linux 构建使用 Ubuntu 22.04 x86_64。Linux 需要可用的图形桌面及 Qt 对应系统库，使用 X11 时请检查 `libxcb-cursor0` 等依赖。

```sh
python -m pip install -r src/requirements.txt
python src/app.py
```

<details>
<summary><b>桌面测试与打包</b>　单元测试、可执行文件、安装包和工作流</summary>

测试和打包分别执行以下命令。请在各目标系统上原生构建，构建目录 `tests/work/build/dist/` 中包含快速启动目录 `fast/`、对应的压缩包和单文件便携程序。

```sh
python -c "import sys, unittest; sys.path.insert(0,'src'); unittest.main(module=None, argv=['tests','discover','-s','tests'])"
python -m pip install pyinstaller==6.22.3
python src/build.py
# 同时生成安装包。Windows 需要 Inno Setup 6，Linux 需要 dpkg-deb 和 squashfs-tools。
python src/build.py --installers
```

界面使用 [Qt for Python](https://www.qt.io/qt-for-python) 和 Qt WebEngine，SSH 使用 [Paramiko](https://www.paramiko.org/)，打包使用 [PyInstaller](https://pyinstaller.org/)。终端使用本地 [xterm.js](https://github.com/xtermjs/xterm.js) 和 Fit 插件，许可文本见 [xterm-LICENSE](src/assets/xterm-LICENSE) 和 [fit-LICENSE](src/assets/fit-LICENSE)。

在 GitHub Actions 手动运行 [Desktop packages](.github/workflows/desktop.yml)，可使用 Windows 和 Ubuntu 运行器测试并构建。版本号留空只生成构建产物，填写新版本号可创建待检查的发布草稿。

</details>

<p align="center">
  <a href="#下载与安装">下载</a> ·
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/">使用手册</a> ·
  <a href="https://superexpertdoctor.github.io/RemoteAnything.github.io/help.html">常见问题</a> ·
  <a href="https://github.com/SuperExpertDoctor/RemoteAnything/issues">反馈问题</a>
</p>

[win-zip]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.zip
[win-setup]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Setup-x64.exe
[win-exe]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything.exe
[linux-tar]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Portable-x64.tar.gz
[linux-deb]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-amd64.deb
[linux-appimage]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-x86_64.AppImage
[linux-bin]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-linux-x86_64
[ios-ipa]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-iOS-arm64-unsigned.ipa
[ios-sim]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-iOS-Simulator-universal.zip
[harmony-app]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/RemoteAnything-HarmonyOS-DevEco26-arm64-unsigned-APP.zip
[harmony-project]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/RemoteAnything-HarmonyOS-DevEco26-project.zip
[harmony-hap]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/RemoteAnything-HarmonyOS-DevEco26-arm64-unsigned.hap
[harmony-check]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/SHA256SUMS-HarmonyOS-DevEco26.txt
[mobile-check]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/SHA256SUMS-mobile.txt
[android-apk]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Android-debug.apk
[android-sha]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/RemoteAnything-Android-debug.apk.sha256
[desktop-sha]: https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest/download/SHA256SUMS.txt
