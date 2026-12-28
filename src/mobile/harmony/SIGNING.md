# Harmony-RemoteAything · RemoteAnything @VERSION@

这套交付物适用于 HarmonyOS 手机和平板，面向 ARM64，目标 SDK 为 @SDK@，最低兼容版本为 @MIN_SDK@。包名是 `@BUNDLE@`，版本号为 `@CODE@`。

| 文件 | 用途 |
| --- | --- |
| `DevEcoProject/` | 在 DevEco Studio 中打开此文件夹。内含 ArkTS、C++、本地交互组件、远端只读采样和管理脚本、ARM64 原生静态库及开源许可。 |
| `Harmony-RemoteAything-unsigned.app` | 未签名的应用包，供检查模块和版本。 |
| `Harmony-RemoteAything-unsigned.hap` | 未签名的 entry 模块包，供检查和后续签名。 |
| `SHA256SUMS.txt` | 本次交付文件的校验值，包含上述两个包和工程文件。 |

**这两个包均未签名。** 真机调试需要调试签名。发布时可选择 DevEco Studio 云管理签名或自有发布签名。交付物中不包含开发者账号、私钥、证书、描述文件、服务器信息或任何发布授权。

## 配置、构建与自检

1. 用 DevEco Studio 打开 `DevEcoProject`，安装 HarmonyOS SDK @SDK@ 和对应的 Native SDK 并完成项目同步。建议把工程复制到本机短路径下进行编辑。工程内已包含依赖头文件与 ARM64 库，无需引用原 Git 仓库。
2. 核对 `AppScope/app.json5` 中的包名与应用记录。更新已有应用时，还需核对签名身份和版本号是否符合升级要求。修改包名或版本后务必重新构建。
3. 真机调试或手动签名时，在项目结构的签名配置（Signing Configs）中为 default 产品关联与包名匹配的调试或发布签名。仅在本机配置凭据，切勿把签名信息提交到公开仓库。
4. 选择 release 构建模式，查看 `build/outputs/default/` 中的应用包和 `entry/build/default/outputs/default/` 中的 HAP。文件名包含 `unsigned` 表示本地包尚未签名。
5. 先在已授权的测试设备上验证 SSH 主机指纹、分别使用密码与私钥登录、进程与端口操作、Git 只读切换、训练日志、小窗和系统通知。远程主机需要 Linux 和 Python 3，其他能力取决于远端工具及权限。应用退至后台时会暂停界面刷新和常规采样，回到前台后恢复。

## 发布方式

DevEco Studio 26.0.0 及以上正式版可通过 **Build → Upload Product** 选择当前工程的 Release APP。选择 **AppGallery Connect** 时，IDE 会使用云管理证书和 Profile 对应用重新签名并上传。仅需本地构建时请跳过此步骤。详见[华为发布应用指南](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/ide-publish-app/)。

若采用手动签名，参见[华为官方上传指南](https://developer.huawei.com/consumer/cn/doc/doccenter-submission/agc-help-release-app-upload-pkg-0000002277983368)。登录 HarmonyOS 开发者中心，选定应用，进入应用上架下的软件包管理，上传新生成的已签名 APP。按发布计划选取测试场景或正式上架场景。检查软件包记录中的包名、版本及检测报告，处理未通过项，建议再完成上架自检。

本次提供离线工程与未签名包，未执行市场上传或上架操作。

- [RemoteAnything 操作手册](https://superexpertdoctor.github.io/RemoteAnything.github.io/mobile.html)
- [源代码和其他平台安装包](https://github.com/SuperExpertDoctor/RemoteAnything)
