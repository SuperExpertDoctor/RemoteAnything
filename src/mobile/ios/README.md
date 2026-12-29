# RemoteAnything for iPhone and iPad

SwiftUI 客户端支持 iOS 17 和 iPadOS 17 及以上系统。可以从服务器列表打开本地演示，也可连接自己的 Linux 服务器。[发行页](https://github.com/SuperExpertDoctor/RemoteAnything/releases/latest) 提供模拟器应用压缩包和 ARM64 未签名 IPA。模拟器应用需匹配 Mac 的架构。真机建议从下方工程构建，使用自己的团队证书为主应用和 `Monitor.appex` 配置标识符和签名。未签名 IPA 无法直接安装。

[图文手册](https://superexpertdoctor.github.io/RemoteAnything.github.io/apple.html) · [macOS 构建检查](https://github.com/SuperExpertDoctor/RemoteAnything/actions/workflows/apple.yml)

## 在 Mac 上运行

安装 Xcode 16 或以上版本、XcodeGen 和 CMake。保留整个仓库目录结构，在仓库根目录执行以下命令。

```sh
cd src/mobile/ios
bash Native/prepare.sh
xcodegen generate
open RemoteAnything.xcodeproj
```

`prepare.sh` 校验上游 OpenSSL 和 libssh2 源码压缩包的 SHA-256，生成静态 XCFramework、头文件与许可证。首次编译耗时较长。需要更新依赖时重新运行脚本。Xcode 工程由 `project.yml` 生成，不要将签名或生成目录加入版本库。

选择 **RemoteAnything** 构建方案和 iPhone 或 iPad 模拟器。点 **查看演示数据** 或在 Run 参数中加入 `-demo`。可追加 `-pane 1` 直接打开训练，0 到 4 分别为资源、训练、终端、文件和更多。演示没有 SSH 权限。真机请为 RemoteAnything 和 Monitor 配置同一个开发团队，将 `APP_ID` 换成自己的唯一标识符。两个目标分别使用该标识符及其 `.monitor` 后缀。

## 操作与限制

网络卡片在上传速度上方显示 SSH 状态。首个样本可验证连接，网速需要两个样本。采样失败或 15 秒未收到新样本时会提示异常或延迟，隐藏过期速率。SSH 在线不代表服务器可访问公网。

- **连接**。首次核对 SSH 主机指纹后认证。支持密码、私钥文件和粘贴密钥。保存凭据是可选项，选择后保存在本机钥匙串，使用时需通过系统身份验证。滑动已断开的服务器可删除记录。快捷指令可切换到已连接的工作区。
- **资源与训练**。前台每轮采样后等待 5 秒，每两轮读一次训练日志。需要远端 Python 3，NVIDIA GPU 监视还需 nvidia-smi。内置看板按 Tag 逐级浏览，点击分支查看其中的所有子指标，点击叶子聚焦单项，支持五组曲线对比和滑动取值。点画笔在当前曲线上标注并分享图片。进入 **综合看板** 查看图片、分布、同步回放、文本、音频和超参数，按 Step 对照曲线。完整 TensorBoard 可选 SSH 直连或 tmux 常驻，两端端口可自动分配或手填，本机转发绑定 127.0.0.1。换模式前先停止服务。
- **锁屏与灵动岛**。点图钉选择一个读数。实时活动显示最近采样时间，超过 35 秒没有刷新时将读数标为过期。进入后台暂停新的采样，回到前台继续。没有独立推送服务，锁屏期间不能保证有新数据、提醒或可用的转发。敏感项目请谨慎选择显示在锁屏的名称。
- **终端和文件**。使用文本 PTY，支持控制键、系统选择菜单和快捷命令，不提供完整的 VT 全屏仿真。SFTP 通过系统文件选择器读写，上传前需确认目标，已有同名文件会拒绝覆盖。中断后请检查远端是否留下部分文件。长按日志目录可直接送入看板。
- **更多**。使用进程管理启动或停止脚本、查看监听端口。Git Graph 默认只读，确认后在此仓库解锁写操作。终端会预填切换目录的命令，确认后发送。原生授权框不会把 sudo 密码传给页面。
- **小屏与后台**。窄窗口使用单列和可滚动的指标选择区。切回前台先确认 SSH 连接和最近采样时间。远端 tmux 后台任务和本机 SSH 隧道的生命周期相互独立。

## 资源与验证

从 **训练 → 综合看板** 归档多次运行，在 **实验库** 勾选实验，进入 **数据分析** 为每张对比图逐一指定各实验的 Tag。已保存的视图、笔记、曲线和权重也可从服务器页的 **本机实验库 · 离线分析** 打开。归档保存在应用私有目录并排除系统备份。参见[多指标视图与存储说明](../README.md#实验库与数据分析)。

在 **更多** 可分别设置前台应用内提醒和后台系统通知。系统通知需授权，默认隐藏详情。系统暂停采样后将无法收到新采样产生的提醒。

- 每个工作区保留最多 360 次主机采样、24,000 个 GPU 读数、128 条标量序列和 80,000 个训练点。最多两路日志抓取及解析并行，等待队列上限 8 个。每张图按选择的实验数和原始曲线限制图元数量。
- 终端显示上限为 64 KiB，待发送输入上限为 16 KiB。通知最多 80 条。SFTP 以 32 KiB 块传输。内存警告会压缩历史并丢弃非活动文件列表。断线后释放该连接的采样、终端和转发。
- Linux 下安装 g++、libssh2 开发包、Paramiko 5 后可用 `python3 Native/bridge_test.py` 验证临时 SSH 服务上的指纹拒绝、登录、PTY、SFTP 和回环转发。测试不会使用存档或真实服务器。
- [Apple client 工作流](../../../.github/workflows/apple.yml) 在 macOS 编译 Swift 模型测试、模拟器应用和 ARM64 未签名 IPA，启动演示并保存截图。使用 `-check-session-lifetimes` 的调试模拟器重复创建和关闭会话，检查模型是否释放。实际 iPhone 与 iPad 的生物识别、设备签名、后台行为和系统通知需在设备上验证。

## 进程采样与异常复核

在 **更多 → 进程管理** 中点齿轮设置规则、采样和可选的 AI 分析。iPhone 使用纵向详情，宽屏 iPad 可并排查看事件与阈值证据。进入后台会暂停本工作区采样并取消进行中的 AI 分析。密钥只用于当前工作区的 HTTPS 请求。[配置和使用说明](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html#review)
