# GPU Monitor

[![许可证 GPL v3](https://img.shields.io/badge/license-GPL--3.0--only-blue.svg)](LICENSE)

GPU Monitor 是一款 Windows 桌面工具，可以监控本机和远程 Linux 服务器的 NVIDIA GPU、主机资源和进程。在左下角「设置」中开启「监控本地 GPU」后，客户端直接调用 Windows 的 `nvidia-smi`。

客户端使用 Python、PyQt5 和 Paramiko。每次刷新时，客户端通过 SSH 将采集脚本传给远端 `python3` 执行，读取 `nvidia-smi`、`ps` 和 `/proc` 的数据。服务器无需安装额外的监控服务或 `nvitop`。

## 功能

- **多连接管理** 每个连接独立刷新和重连。默认每 5 秒更新，可选 1、2、5 或 10 秒，也可以点击「立即刷新」。
- **GPU 状态** 卡片显示当前利用率、剩余显存及最近 120 秒有效采样的平均利用率和显存峰值。点击「GPU 详情」查看驱动、CUDA、显存带宽、风扇、性能状态等参数。
- **主机概览** 显示 CPU、内存和磁盘可用空间。新增连接默认查看登录用户主目录所在的文件系统。
- **实时曲线** 悬停查看采样时间和值，橙色虚线标记采样中断后恢复的位置。最近 120 秒的采样仅保存在内存中，关闭程序后清空。
- **进程列表** 按 GPU 查看 PID、用户、显存、SM 利用率、显存带宽、CPU、内存和运行时间。双击进程行可查看命令。

## 安装和运行

### 环境要求

- **Windows 客户端** 从源码运行或打包需要 Python 和 PowerShell。项目已在 Windows 11、Python 3.14.9 下验证。
- **Linux 服务器** 需要可用的 SSH 密码登录账号、Python 3、`ps` 和 NVIDIA 驱动。登录账号应能运行 `nvidia-smi` 并读取 `/proc` 中的主机信息。

### 从源码启动

下载或克隆本项目，在项目根目录打开 PowerShell。首次运行时创建虚拟环境并安装 [依赖](requirements.txt)。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\run.ps1
```

再次启动时，先激活虚拟环境，再运行 `.\run.ps1`。启动脚本会自动定位 Qt 平台插件。

### 添加服务器

1. 点击「添加服务器」，输入 IPv4 或 IPv6 地址、SSH 端口、用户名和密码。端口默认是 `22`，服务器名称可留空。
2. 点击「连接并保存」。首次连接时，将窗口中的 SSH 主机指纹与管理员提供的指纹核对一致后再确认。
3. 首次采集成功后，程序会在本机保存连接配置和主机公钥，密码存入 Windows 凭据管理器。之后可通过左侧服务器列表切换连接。

同一地址和端口可以添加多个账号。编辑已有连接时，密码留空会使用该账号已保存的密码。删除连接会同时删除该账号在本机保存的凭据。

## 打包 Windows EXE

在项目根目录激活已安装依赖的虚拟环境，运行以下命令。

```powershell
.\.venv\Scripts\Activate.ps1
.\build.ps1
```

脚本使用 [GPU-Monitor.spec](GPU-Monitor.spec) 和 PyInstaller 生成目录式发布包。打包完成后，双击 `dist\dev\GPU-Monitor\GPU-Monitor.exe` 即可运行。

**复制时请保留整个 `dist\dev\GPU-Monitor\` 目录。** 其中的 `_internal\` 包含 Qt 插件、Python 运行库和远程采集脚本。使用打包版的 Windows 电脑无需另装 Python。

重新打包前，请先关闭旧程序。若 PyInstaller 提示清空输出目录，请先确认其中只有可重新生成的发布文件。

### 安装包与卸载

如需在 Windows 的「已安装的应用」中管理 GPU Monitor，请安装 [Inno Setup 6](https://jrsoftware.org/isdl.php)，在已激活的虚拟环境中运行以下命令。

```powershell
.\build.ps1 -Installer
```

运行 `dist\GPU-Monitor-Setup-x64.exe`，默认安装到当前用户的 `%LOCALAPPDATA%\Programs\GPU-Monitor`。安装时会在当前用户的桌面和开始菜单创建 GPU Monitor 快捷方式。卸载前先关闭所有 GPU Monitor 窗口，再从「设置 → 应用 → 已安装的应用」选择 GPU Monitor，或运行安装目录下的 `unins000.exe`。

确认卸载后，程序先删除当前 Windows 用户的 GPU Monitor 连接配置和全部关联的 SSH 凭据，包括旧账号留下的凭据。若清理失败，卸载会停止，可排查后重试。卸载仅影响本机数据，旧版历史记录和手动保存的截图仍保留。

**安装版和便携版共用本机连接配置。** 卸载安装版后，便携版也需要重新添加服务器。仅删除便携版目录时，Windows 会保留连接和凭据。

左下角「设置」中的「卸载软件」会识别当前运行的版本。安装版确认后关闭主窗口并启动卸载程序，仍需在卸载程序中确认。便携版打开所在文件夹，关闭程序后可手动删除该文件夹。

### 为安装包签名

使用本地代码签名证书时，先安装 [Windows SDK](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)，将 `signtool.exe` 所在目录加入 PATH。证书及其私钥须能通过当前用户的 Windows 个人证书库访问。用下面的命令查看证书指纹。

```powershell
Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Select-Object Subject, Thumbprint, NotAfter
```

将下面的占位符换成证书指纹和签发机构提供的 RFC 3161 时间戳地址。脚本会先签名主程序，再由 Inno Setup 签名安装包和卸载程序，最后验证安装包签名。

```powershell
.\build.ps1 -Installer -SigningThumbprint '<证书指纹>' -TimestampUrl '<时间戳地址>'
signtool verify /pa /tw /v .\dist\GPU-Monitor-Setup-x64.exe
```

不传签名参数时仍生成普通安装包。使用 [SignPath Foundation](https://signpath.org/apply) 免费服务时，按其要求配置可验证的自动构建和签名审批流程。

## 发布 Windows 版

在打包完成后运行以下命令，生成 `dist\GPU-Monitor-windows-x64.zip` 并输出 SHA-256 校验值。脚本使用现有构建产物，修改源码后请先重新打包。

```powershell
.\release.ps1
```

用户下载 ZIP 后，完整解压到一个新目录，双击 `bin\GPU-Monitor.exe`。运行库随程序保存在同级的 `bin\_internal\` 中。

在 GitHub 上发布时，先推送对应版本的源码，再到仓库的 **Releases** 页面创建新版本。选择版本标签（例如 `v0.1.0`），填写更新说明，上传生成的 ZIP 作为附件，确认后发布。GitHub 自动生成的源码压缩包只包含仓库中的文件。详见 [GitHub 发布指南](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)。

发布 ZIP 时，请同时提供对应版本的源码和构建脚本。ZIP 根目录包含项目许可证 `LICENSE`。

## 常见问题

- **连接失败** 检查 SSH 地址、端口和密码，并确认登录后可以执行 `python3 --version` 和 `nvidia-smi`。断线后，界面会保留最近一次采样并显示最后更新时间。
- **部分指标显示「—」** 驱动或账号权限可能限制部分指标。进程的 SM 利用率和显存带宽依赖 `nvidia-smi pmon`，进程 CPU 百分比来自 `ps`，表示进程启动以来的平均值。
- **SSH 主机指纹变化** 程序会停止连接。请先联系服务器管理员核实主机密钥变更。

## 许可证

GPU Monitor 采用 [GNU 通用公共许可证第 3 版](LICENSE)（`GPL-3.0-only`）。你可以使用、研究、修改和再分发本项目。分发修改版时，请保留许可声明、标明修改内容，并按 GPL v3 提供相应源码。

项目依赖的第三方组件遵循各自的许可证。
