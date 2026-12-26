# RemoteAnything 移动端

Android 使用 Kotlin 和原生 View。HarmonyOS 使用 ArkTS、ArkUI 和 N-API。两端通过 JNI 或 N-API 调用同一个 [C++ 核心](shared/metrics.hpp)，计算 CPU 与网络差分、判定 GPU 空闲、平滑与压缩曲线。远程快照用 [probe.py](shared/probe.py)，训练指标复用桌面端的 [events.py](../training/events.py)。应用不启动示例服务器，不向第三方发送服务器数据。

## 使用

1. 添加 SSH 主机。支持密码、选择私钥文件或粘贴 OpenSSH / PEM 文本。私钥有口令时一并填写。首次连接先通过独立渠道向管理员核对 SHA256 主机指纹。指纹不符会拒绝连接。仅保存连接资料与指纹，Android 还会保存日志路径和提醒偏好。密码和私钥不写入应用持久化存储。粘贴操作受手机剪贴板和输入法自身策略影响。
2. 资源页每约 5 秒读取远程 Linux 的 CPU、内存、网络、常用挂载点及 NVIDIA GPU 指标。首个差分样本显示破折号。服务器需能在非交互 SSH 环境执行 Python 3，GPU 另需可用的 nvidia-smi。连续两次满足条件才发送空闲提醒。系统通知默认关闭，需主动开启。
3. 训练页输入服务器上的日志目录或单个事件文件。内置看板以约 10 秒为周期读取新增标量，不启动 TensorBoard。已被替换、截断或重启的记录按读取器返回的游标重新合并。图表仅保留内存中的有限历史，关闭应用会清空缓存。Android 最多 128 条序列且总计不超过 8 万点。HarmonyOS 最多 40 条序列，每条最多 2000 点。
4. 查看完整 TensorBoard 时切换到链接页，启动远程服务并等待服务就绪。SSH 将服务器回环端口转发到手机的 127.0.0.1。浏览器和本机其他应用都可能访问此端口，使用后请停止服务。服务器需要可执行的 tensorboard 或可执行的 conda 及已安装 TensorBoard 的环境。链接模式请指定目录。端口冲突时先检查远端监听进程。
5. 终端使用 SSH PTY 和逐行输入，支持常见控制键。它只展示文本，不支持完整 VT 仿真或全屏编辑器。SFTP 使用系统文件选择器，不要求全盘存储权限。传输中断后请检查残留文件。

| 功能 | Android | HarmonyOS |
|---|---|---|
| 多台服务器、资源监测 | 跨主机 GPU 雷达、阈值设置、单卡曲线 | 可切换服务器，GPU 默认上限 5% 与 1024 MiB |
| 训练看板 | 同指标最多 5 组曲线对比，滑动取值、双指缩放、平滑与极值 | 按实验和指标切换单图 |
| TensorBoard | 可选远程端口和本机端口，浏览器打开 | 远程 6006，本机自动分配，浏览器打开 |
| 小窗 | 资源和训练页点“小窗”进入系统画中画，保留数值、趋势和缓存时间 | 系统自由窗口变窄时自动精简显示，依赖设备的窗口能力 |
| 文件 | 浏览目录、上传下载，长按路径用于看板 | 输入完整远程路径，选择本地文件上传或保存下载 |
| 消息与工具 | 连接、空闲、传输通知。进程、端口、Conda、只读 Git 提交图 | 连接、空闲、传输通知，终端快捷键 |
| 编辑 | 原生输入框的长按、鼠标和系统选择菜单 | 原生输入框与系统选择菜单 |

Android 在应用可见或画中画期间轮询。后台进程可能被系统暂停或回收，两端均不保证锁屏或退出应用后持续告警，不会自动重放登录凭据。没有集成桌面 IDE。Android 主机管理入口在服务器卡片长按菜单，重置指纹前应确认主机更换原因。

## 构建 Android

从仓库根目录执行以下命令。需要 JDK 17、Gradle 8.11.1、Android 平台 35、NDK 28.2.13676358 和 CMake 3.22.1。最低 Android API 28。依赖从 Google 和 Maven Central 获取。可直接用 Android Studio 打开 android 目录。若 Windows 的原生编译器无法处理中文路径，可在英文路径下检出后构建。

```sh
gradle -p src/mobile/android :app:assembleDebug
```

[Android client 工作流](../../.github/workflows/mobile.yml) 仅由手动触发。生成的调试 APK 包含 arm64-v8a、armeabi-v7a、x86_64，使用 CI 调试签名。不同构建的调试签名可能不同，安装前请保留服务器资料。正式分发需要自己的签名与设备验证。

## 构建 HarmonyOS

1. 在仓库根目录运行 `python src/mobile/harmony/prepare.py`。该脚本复制共享探针和事件读取器，下载 [libssh2-oh 0.1.1](https://github.com/DreamistW/libssh2-oh) 并核对 OHPM 发布物的 SHA-512。只解出 ARM64 静态库、头文件、构建目标和许可证。更新共享脚本或重新检出后需重新运行。
2. 在 DevEco Studio 打开 `src/mobile/harmony`，同步工程并安装目标 SDK 26.0.0、对应 Native SDK。兼容版本声明为 6.1.0 API 23。使用自己的开发者证书和真机配置签名，再构建 entry。
3. 上游原生库只提供 arm64-v8a，原模块标注 2in1。手机工程直接链接其原生库，手机上的系统加密组件和运行兼容性仍需实测。

## 验证范围

```sh
cd src/mobile
g++ -std=c++17 -Wall -Wextra -Werror shared/test.cpp -o /tmp/ra-mobile-core
/tmp/ra-mobile-core
python3 shared/test_probe.py
```

共享核心已在 MSVC 和 Linux g++ 运行测试，主机探针已在 Linux 运行。Android Kotlin 代码已通过本地 JVM 编译检查，JSch 已对本机临时 SSH 服务验证拒绝错误指纹、密码认证和命令收发。鸿蒙桥接层已通过 Linux Node N-API 与系统 libssh2 的本地 SSH 回环测试，包括主机信任、命令、PTY、SFTP 收发与同名保护、SSH 端口转发。在已运行 prepare.py 的 Linux 环境中安装 g++、Node 开发头文件、libssh2.so.1 与 Paramiko 5 后，可在 src/mobile 运行 `python3 harmony/tests/loopback.py` 复测。未在鸿蒙 SDK 编译 ArkTS 或生成签名 HAP，未完成两端真机界面、权限、后台策略和不同私钥格式的兼容测试。
