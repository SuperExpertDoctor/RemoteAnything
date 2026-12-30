# RemoteAnything 移动端

Android 使用 Kotlin 和原生 View。HarmonyOS 使用 ArkTS、ArkUI 和 N-API。[iPhone 和 iPad](ios/README.md) 使用 SwiftUI、Swift Charts 和 ActivityKit。三个平台共用同一个 [C++ 核心](shared/metrics.hpp)，计算 CPU 与网络差分、判定 GPU 空闲、平滑与压缩曲线。远程快照用 [probe.py](shared/probe.py)，训练指标复用桌面端的 [events.py](../training/events.py)。默认关闭 AI，启用后仅向用户指定的服务发送规则阈值、数值样本和持续时间。

## 先选使用场景

| 想做的事 | 操作 |
|---|---|
| 看一眼训练趋势 | 打开原生训练页。小窗或锁屏读数优先使用这条路径。 |
| 查看单个模型的多个指标 | **实验库 → 模型评估**，选择运行，按检查点联动表格和趋势。 |
| 对照多种指标 | 打开 **训练 → 综合看板**，选择实验、Tag 和 Step。支持标量、直方图与分布、图片、GIF 回放、文本、WAV 和超参数。[示例日志生成器](../examples/training_log.py) |
| 复查归档或对比实验 | 连接后打开 **综合看板 → 实验库**。未连接时从服务器页打开 **本机实验库 · 离线分析**。 |
| 检查配置差异 | 在文本卡片选 **自动展示 / 表格 / 原文**。同一 Tag 的多组 JSON 配置按字段对齐，支持只看差异、展开字段和放大搜索。 |
| 使用原版 TensorBoard | 打开链接页，选择 **SSH 直连** 或 **tmux 常驻**，启动后访问本机回环地址。切换前先停止服务。 |
| 查找任务 | **任务管理** 按任务归并工作进程，筛选本软件启动、外部任务和历史记录。**进程列表** 显示每个 PID 及其父 PID。无法识别的启动方式显示 `-`。 |
| 磁盘提醒 | 在进程工作区选全部可写盘或指定挂载点，设置阈值、全部选中盘或至少 N 块，以及连续采样次数。进程工作区采样时检查，后台受系统限制。 |
| 管理脚本和端口 | 在 **更多 → 进程管理** 检测目标机上的 tmux、nohup、Bash 与 Python 环境，选择脚本、参数和是否监视。停止、释放端口和额外授权均需确认。 |
| 检查仓库 | 在 **更多 → Git Graph** 打开远端仓库。默认只读，确认解锁后才可暂存、提交、管理分支和同步。移动端终端会预填切换目录的命令，先检查当前会话再发送。 |

### 实验库与数据分析

1. 在 **综合看板** 点一次运行名称，显示该运行的所有 Tag。勾选其他运行可叠加最多 5 条曲线。点分支查看子指标，点叶子聚焦单项。**仅看共有** 可筛出各次运行都有的指标。
2. 点 **归档到本机**。同一条件的多次运行可一起保存，每组最多 32 次。不同条件请分别归档。默认保存已载入的有限标量历史，可附带超参数及最多 120 条近期主机资源样本。样本反映整台主机。归档只包含已读取的数据，长曲线会采样。
3. 如需配置和权重，核对目录后点 **读取清单**。查看筛选后的字段，确认没有敏感信息后再保存。默认仅记权重清单，勾选后才复制文件，分片权重请勾选所需的所有分片。下载期间保持应用在前台。移除归档只影响本机。
4. 在 **实验库** 勾选最多 8 组实验，点 **数据分析**。点 **＋ 新建视图** 创建一组对比图，最多 8 张。每张图可分别选取各实验的原始 Tag。例如在「准确率」图为 A 选 `eval/accuracy`、为 B 选 `test/acc`，再用 **添加指标图** 对齐 A 的 `train/loss` 和 B 的 `fit/loss`。个别实验可选「不参与此图」。
5. 选主指标、参照组和 Step。每次运行取不晚于目标 Step 的最近记录，也可取截至该处最近 5 次观测的均值。范围外的运行跳过，再按有效运行计算均值与样本标准差。至少两次有效运行才显示 ± SD。点图例查看原始 Tag、实际 Step 和运行记录，打开 **超参数 → 仅看差异** 核对设置。
6. **保存视图** 会保留实验、指标映射、对齐条件和笔记。点上方的视图名称切换指标组，或从 **实验库 → 已存视图** 打开。导出 CSV、LaTeX 或 JSON 前请核对预览。JSON 包含逐次运行结果与原始 Tag。已复制的权重可在 **查看详情 → 权重** 中单独导出。

本机实验库保存在应用私有目录，最多 32 组实验、24 个视图。指标与配置每组最多 1 MiB，单个权重最多 512 MiB，合计最多 1 GiB 和 192 个数据文件。中断后可从 **实验库 → 存储** 清理未引用文件。卸载或清除应用数据前请先导出所需结果。

应用在前台时使用应用内提醒。后台系统通知需手动开启并授权，默认隐藏消息详情。系统暂停采样或回收应用后无法持续发送新提醒。

### 模型评估

从实验行点 **评估**，也可以在离线实验库直接点 **模型评估**。每次选择一个实验和一次运行。用 **示例数据 · 购物任务** 体验联动，或用 **粘贴** 导入 Excel 表格、CSV、TSV、JSON 记录或 JSONL。`eval_set` 区分评估集，`step_label` 保留检查点名称。粘贴的数据在离开此页时清除。

- 手机默认按 **本步** 纵向列出读数，平板默认显示 **表格**。每组可以切换 **本步 / 表格 / 趋势**。轻点读数或列名追溯来源，缺失读数和零分母显示为 `—`。
- 在 **组装指标** 中添加组、选择 Tag、修改列名与顺序，或设置分子分母。**顶部摘要** 最多固定三项读数，支持同一批任务内的成功率拆解。
- 通过 **模板** 复用布局。数据来自看板快照、已归档的点或本次粘贴，抽样归档会明确标出。**导出** 提供含原始计数的 CSV 和横向 PDF，单次交换上限为 1 MiB。[示例与字段说明](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#evaluation)

### 指标统计

在实验中心选中本机归档，打开 **指标统计**。将 Benchmark、Env、Task 放在行上，模型和学习率放在列上，按 Seed 分层。选择 Tag 后进入 **曲线统计**，设置统计量和 Step 区间。也可以比较多个指标，或为同一个 Tag 设置多个区间。

点按数值检查运行、采样点和计算范围。若一格匹配多次运行，请添加区分字段或明确选择曲线。手机可左右滑动查看表格。保存的方案只记录配置，重新打开时需要原始归档。导出可选数值矩阵、统计明细或原始曲线 CSV。若归档只保留部分采样，结果只代表本机保存的点。需要完整曲线时请用桌面端读取完整归档。

[查看制表与复算示例](https://superexpertdoctor.github.io/RemoteAnything.github.io/experiments.html#statistics)

### 训练监控与回放

进入综合看板，打开 **训练监控**，选择运行。在监控配置中选进程、远程文本日志和可选的超参数配置文件。手机按指标、资源、日志和健康切换，横屏平板可并排查看。这些数据独立更新，等待首个标量期间也能检查资源和日志。

- 保持监控页在前台以读取新样本。页面隐藏或系统暂停应用时不会补造缺失记录。这里只读分析，不触发停止训练。
- 实时日志只读文件尾部和新增内容。普通文本不要求 JSON。可以暂停滚动查看旧行。配置变更和异常会保留相应记录，复核与恢复分开显示。
- 需要离线查看时归档本次运行。保存日志片段需要明确选择，先检查可能存在的敏感数据。归档只包含已采集的有限历史，主机资源与绑定的进程资源分别展示。

### 移动端进程管理

打开 **更多 → 进程管理**，从概览切换任务、成员、历史、复核和记录。手机可横滑标签，平板可并排查看事件与证据。

- **成员** 按服务器工作目录登记。未填名称时取最后一级目录名。共享账号下的目录可以辅助归属判断，目录空间按较长周期刷新。
- **齿轮 → 采样与存储** 可开启本机摘要。仅在该工作区可见且会话有效时采样。按 UTC 日汇总，最多 340 条，可选 1、7、30、90 天，默认 30 天。单次最多分析 1,000 个进程，摘要优先记录 GPU 与内存占用靠前的 260 个进程。导出前请检查成员和任务名称。
- **管理规则** 支持多个条件、持续时间和冷却。采样缺失时中断计时。异常可查看阈值、实测值和处置过程。移动端最多保留最近 50 条异常和 80 条操作，达到容量限制后先淘汰历史摘要。
- **AI 管理** 默认关闭。输入兼容 Chat Completions 的 HTTPS 地址与 API Key 后点 **测试连接**。留空自动发现模型，失败可手动输入。测试通过后打开开关并点 **应用**。分析结果弹窗默认关闭。手机直接调用服务，密钥仅供本次工作区使用。测试和分析可能产生费用。开启自动分析还需要对规则单独授权。AI 仅提供复核建议，无法执行服务器命令。关闭 AI 不影响本地规则。
- [操作指南和界面示例](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html#review)

原生界面负责连接、授权、通知和窗口生命周期。综合看板、进程管理和 Git Graph 使用应用包内的 [本地页面](shared/workbench.html)。凭据由原生层处理。页面禁止加载外部脚本，修改脚本后需同步更新内联脚本的 CSP 摘要并运行 `tests/test_mobile_workbench.py`。综合看板把媒体按需载入内存，最多缓存 10 项、8 MiB。退到后台会暂停新请求，返回前台再刷新。

## iPhone 与 iPad

[从源码构建](ios/README.md) · [在线手册与截图](https://superexpertdoctor.github.io/RemoteAnything.github.io/apple.html)

在 Mac 上安装 Xcode、XcodeGen 和 CMake，进入 `src/mobile/ios`，执行 `bash Native/prepare.sh` 和 `xcodegen generate`。打开生成的工程，选择 RemoteAnything 方案。支持 iOS 17 与 iPadOS 17 及以上版本，安装到个人设备需要 Apple 开发签名。凭据可选保存在本机钥匙串。可在服务器列表选择本地演示。

## Android 与 HarmonyOS 使用说明

1. 添加 SSH 主机。支持密码、选择私钥文件或粘贴 OpenSSH / PEM 文本。私钥有口令时一并填写。首次连接先通过独立渠道向管理员核对 SHA256 主机指纹。指纹不符会拒绝连接。仅保存连接资料与指纹，Android 还会保存日志路径和提醒偏好。密码和私钥不写入应用持久化存储。粘贴操作受手机剪贴板和输入法自身策略影响。
2. 资源页每约 5 秒读取远程 Linux 的 CPU、内存、网络、常用挂载点及 NVIDIA GPU 指标。网络区在上传速率上方标明 SSH 连接和采样状态。首个差分样本显示破折号，采样失败或 15 秒未收到新数据时隐藏旧速率，零流量仍可正常在线。服务器需能在非交互 SSH 环境执行 Python 3，GPU 另需可用的 nvidia-smi。连续两次满足条件才发送空闲提醒。系统通知默认关闭，需主动开启。
3. 训练页输入服务器上的日志目录或单个事件文件。指标区按 `/` 分层。点 `collect` 再点 `rollout` 查看其子指标，点叶子名称只看一项。使用上一级返回父分支。内置看板以约 10 秒为周期读取新增标量，不启动 TensorBoard。已被替换、截断或重启的记录按读取器返回的游标重新合并。图表仅保留内存中的有限历史，关闭应用会清空缓存。Android 每台服务器最多 128 条序列、8 万个指标点和 720 份资源快照。多台服务器同时监视时，每次成功同步会按在线数据源分配额度，训练指标合计按 16 万点、资源快照合计按 2160 份计算。断开 SSH 后释放采样数据，保留目录，重连后重新同步。HarmonyOS 最多 40 条序列，每条最多 2000 点。
4. 在 TensorBoard 链接页填写远端目录、环境和端口。直连模式随会话结束，tmux 模式断开后保留已验证的后台服务。回到同一服务器、目录和模式可重新建立隧道。主动点停止会结束当前托管实例。服务只转发到手机回环地址，使用完毕后请停止。
   - Android 可在指标卡片中展开“原始记录”查看极值，或点“设为小窗”选择画中画指标。长列表按每次 3 个指标展开。
   - 启动时弹窗默认关闭。唯一已核实、端口匹配的同目录外部服务自动复用，多个匹配时请先选择。**停止转发** 保留该远端服务。可在 **综合看板 → 关联进程** 独立检查和选择进程，结束写入进程需要二次确认。手机上的其他应用也可能访问转发的回环端口。
5. 终端使用 SSH PTY 和逐行输入。上方滚动查看历史，输入框固定在底部。Android 的常用命令按钮会立即发送命令，下一排为 Esc、Tab、Ctrl+C 和方向键。Android 每个终端分批显示输出，待显示缓冲上限为 32,768 个字符。缓冲满时暂停读取，显示历史最多保留 65,536 个字符。上滑阅读时暂停跟随，点“最新”回到底部。可用高度较小时自动收起部分快捷键。它只展示文本，不支持完整 VT 仿真或全屏编辑器。SFTP 使用系统文件选择器，不要求全盘存储权限。传输中断后请检查残留文件。

| 功能 | Android | HarmonyOS |
|---|---|---|
| 多台服务器、资源监测 | 跨主机 GPU 雷达、阈值设置、单卡曲线 | 可切换服务器，GPU 默认上限 5% 与 1024 MiB |
| 训练看板 | 同指标最多 5 组曲线对比，滑动取值、双指缩放、平滑与极值 | 按 Tag 分组，同指标最多叠加 5 组曲线，可单选运行 |
| TensorBoard | 直连或 tmux，远端与本机端口支持自动或手动选择 | 直连或 tmux，远端与本机端口支持自动或手动选择 |
| 小窗 | 资源和训练页点“小窗”进入系统画中画，保留数值、趋势和缓存时间 | 系统自由窗口变窄时自动精简显示，依赖设备的窗口能力 |
| 文件 | 浏览目录、上传下载，长按路径用于看板 | 输入完整远程路径，选择本地文件上传或保存下载 |
| 消息与工具 | 连接、任务、传输提醒，Conda 与终端快捷键 | 连接、任务、传输提醒与终端快捷键 |
| 编辑 | 原生输入框的长按、鼠标和系统选择菜单 | 原生输入框与系统选择菜单 |

Android 在应用可见或画中画期间轮询。后台进程可能被系统暂停或回收，两端均不保证锁屏或退出应用后持续告警，不会自动重放登录凭据。没有集成桌面 IDE。Android 主机管理入口在服务器卡片长按菜单，重置指纹前应确认主机更换原因。

## 构建 Android

从仓库根目录执行以下命令。需要 JDK 17、Gradle 8.11.1、Android 平台 35、NDK 28.2.13676358 和 CMake 3.22.1。最低 Android API 28。依赖从 Google 和 Maven Central 获取。可直接用 Android Studio 打开 android 目录。若 Windows 的原生编译器无法处理中文路径，可在英文路径下检出后构建。

```sh
gradle -p src/mobile/android :app:assembleDebug
```

[Android client 工作流](../../.github/workflows/mobile.yml) 仅由手动触发。生成的调试 APK 包含 arm64-v8a、armeabi-v7a、x86_64，使用 CI 调试签名。不同构建的调试签名可能不同，安装前请保留服务器资料。正式分发需要自己的签名与设备验证。

## 构建 HarmonyOS

**手机和平板**　RemoteAnything 1.15.0 的鸿蒙包名为 `io.github.superexpertdoctor.remoteanything`。下载[独立工程](https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/RemoteAnything-HarmonyOS-DevEco26-project.zip)并对照[鸿蒙校验清单](https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/SHA256SUMS-HarmonyOS-DevEco26.txt)。公开下载的 APP 和 HAP 均未签名。

1. 解压到短英文路径，用 DevEco Studio 打开 `Harmony-RemoteAything/DevEcoProject`。独立工程已用 DevEco Studio 26.0.1 验证，该工程使用 SDK 26.0.0，最低兼容 HarmonyOS 6.1.0（API 23），目标架构为 ARM64。另提供 [API 18 版工程与未签名包](https://github.com/SuperExpertDoctor/RemoteAnything/releases/download/v1.15.0/Harmony-RemoteAything.zip)。
2. 用 Previewer 打开 `entry/src/main/ets/pages/Index.ets`，可查看密码、密钥文件和粘贴密钥三种 SSH 登录方式。预览器使用模拟存储和原生接口，不连接服务器。调试包和发行包均使用真实接口。
3. 真机调试时，在 **File → Project Structure → Project → Signing Configs** 配置[调试签名](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/ide-signing-auto/)，选择匹配的设备并运行 `entry`。自行分发时，先将 `AppScope/app.json5` 改为自己注册的包名并重新构建。
4. 发布时，DevEco Studio 26.0.0 及以上正式版可通过 **Build → Upload Product** 选择 Release APP 和云管理签名。该操作会上传软件包，提交审核需另行操作。详见[华为发布应用指南](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/ide-publish-app/)。

从主仓库开发时可按以下步骤准备较新 SDK 的工程。

1. 在仓库根目录运行 `python src/mobile/harmony/prepare.py`。该脚本复制共享探针和事件读取器，下载 [libssh2-oh 0.1.1](https://github.com/DreamistW/libssh2-oh) 并核对 OHPM 发布物的 SHA-512。只解出 ARM64 静态库、头文件、构建目标和许可证。更新共享脚本或重新检出后需重新运行。
2. 在 DevEco Studio 打开 `src/mobile/harmony`，同步工程并安装目标 SDK 26.0.0、对应 Native SDK。兼容版本声明为 6.1.0 API 23。使用自己的开发者证书和真机配置签名，再构建 entry。
3. 上游原生库只提供 arm64-v8a，原模块标注 2in1。手机工程直接链接其原生库，手机上的系统加密组件和运行兼容性仍需实测。

### Linux 命令行构建未签名 APP 和 HAP

Linux 构建脚本使用 HarmonyOS 5.1.0 命令行工具、API 18 和 ARM64 Native SDK。使用以下命令单独生成发行文件。脚本在临时副本里切换构建目标，不更改 DevEco Studio 工程签名配置。

```sh
export DEVECO_SDK_HOME=/opt/command-line-tools/sdk
export RA_HAP_OUT="$HOME/RemoteAnything-hap"
bash src/mobile/harmony/build-api18.sh
```

主机需有 Bash、Git、Python 3、Perl、curl、tar、make 和命令行工具所需的 JDK。脚本会验证 libssh2、OpenSSL 源码下载的 SHA-256，交叉编译静态库，打包许可证并检查资源。在 `$RA_HAP_OUT` 查看 `RemoteAnything-HarmonyOS-arm64-unsigned.app` 和 `RemoteAnything-HarmonyOS-arm64-unsigned.hap`。真机安装前请使用自己的开发者证书和设备配置签名。

## 验证范围

```sh
cd src/mobile
g++ -std=c++17 -Wall -Wextra -Werror shared/test.cpp -o /tmp/ra-mobile-core
/tmp/ra-mobile-core
python3 shared/test_probe.py
```

在仓库根目录使用 Kotlin 2.1 和 JDK 17 检查 Android 数据模型。将 `MODEL_CP` 设为 JSch 和 org.json 两个 JAR 组成的类路径。以下命令测试增量合并、历史回退、断开清理和终端缓冲。Windows 的类路径分隔符为 `;`。

```sh
model=src/mobile/android/app/src/main/java/io/remoteanything/mobile
kotlinc -cp "$MODEL_CP" "$model/Model.kt" "$model/Remote.kt" "$model/TerminalBuffer.kt" \
  tests/mobile/MemoryChecks.kt -d /tmp/ra-checks.jar
kotlin -cp "/tmp/ra-checks.jar:$MODEL_CP" io.remoteanything.mobile.MemoryChecksKt
```

共享核心已在 MSVC 和 Linux g++ 运行测试，主机探针已在 Linux 运行。Android Kotlin 代码已通过本地 JVM 编译检查，JSch 已对本机临时 SSH 服务验证拒绝错误指纹、密码认证和命令收发。鸿蒙桥接层已通过 Linux Node N-API 与系统 libssh2 的本地 SSH 回环测试，包括同一服务器新旧会话独立关闭、主机信任、命令、PTY、SFTP 收发与同名保护、SSH 端口转发。在已运行 prepare.py 的 Linux 环境中安装 g++、Node 开发头文件、libssh2.so.1 与 Paramiko 5 后，可在 src/mobile 运行 `python3 harmony/tests/loopback.py` 复测。已用 5.1.0 SDK 编译 ArkTS 和 ARM64 原生模块，生成未签名 APP 和 HAP。真机界面、签名、权限、后台策略和不同私钥格式仍需在设备上验证。
