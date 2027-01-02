<div align="center">

# 🪑 栖座 QiZuo

### 图书馆座位自动预约助手

**「栖」是鸟儿落脚的地方。栖座，就是图书馆里的栖息之座——帮你把每天的那个位置提前约好。**

[![Platform](https://img.shields.io/badge/平台-Windows%2064位-0078D4?style=flat-square&logo=windows&logoColor=white)](#快速开始)
[![适用学校](https://img.shields.io/badge/适用-山东外事职业大学-1F7A4D?style=flat-square)](#适用范围)
[![Python](https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white)](#从源码运行)
[![License](https://img.shields.io/badge/许可证-MIT-F5A623?style=flat-square)](LICENSE)
[![Tests](https://img.shields.io/badge/回归测试-55项通过-2EA44F?style=flat-square)](#回归测试)

**[⬇️ 下载最新版](../../releases/latest)** · [快速开始](#快速开始) · [功能一览](#功能一览) · [工作原理](#工作原理) · [常见问题](#常见问题)

</div>

---

面向 **山东外事职业大学图书馆 IC 空间**（`library-ic.sdws.edu.cn`）的 Windows 桌面小工具。
每天 17:56 前点一次「保存并激活」，程序会在 17:57 自动检查登录、18:00 准点提交次日座位预约，
支持多时段、多备选座位按优先级依次重试——不用再掐着点守在预约页面前刷新。

![栖座界面截图](docs/screenshot.png)

<div align="center"><sub>界面截图为演示数据，不含真实学号</sub></div>

## 适用范围

| 项目 | 说明 |
|---|---|
| 🏫 适用学校 | **山东外事职业大学**图书馆 IC 空间预约系统 |
| 💻 运行平台 | Windows 64 位，免安装，解压双击 `QiZuo.exe` 即可 |
| ⏰ 预约节奏 | 当天 17:56 前激活 → 17:57 检查登录 → 18:00 提交次日座位 |
| ⚠️ 其他学校 | 登录加密、接口路径、开放时间均按本校系统实现，其他学校需自行修改 `libic.py` |

## 功能一览

### 🎯 预约核心

- **按日保存才触发**：每天必须重新点一次「保存并激活」，当晚任务才会执行；没保存就直接跳过，不会沿用前一天配置乱约
- **多备选座位**：首选 → 备选依次尝试，座位可拖动排序、输入座位号回车添加
- **多时段预约**：只约次日，时段按 10 分钟一档选择，每个时段整段提交 1 次
- **服务器时钟校准**：读取服务器 `Date` 响应头计算偏移，提前 8 秒预热 TLS 连接，18:00 按服务器时间准点提交
- **失败稳妥重试**：登录检查失败每 15 秒重试；密码错误 / 需要验证码立即中止，不硬撞风控

### 🖥️ 图形界面

- **今日状态常驻侧栏**：是否已激活、保存截止倒计时、最近执行结果一目了然
- **三页分区**：「预约目标」「账号与系统」「运行日志」，下拉列表支持滚轮滚动
- **明日执行预览**：实时显示今晚是否会提交、提交哪些座位时段、不提交的原因
- **取消今日任务**：17:56 前反悔可一键清空当天保存记录，今晚按未保存跳过
- **小屏友好**：页面可垂直滚动，1366×768 笔记本也能完整操作；左栏支持 Tab + Enter 切页

### 🔐 账号与安全

- **密码 DPAPI 加密**：用 Windows `CryptProtectData` 加密存入 `cred.dat`，只有当前 Windows 用户能解密，换机换用户读不了
- **登录加密本地实现**：纯 Python 复刻学校前端 AES-128-CBC 加密，**不依赖 Node.js**
- **日志脱敏**：「复制日志」自动把学号打码，方便求助时粘贴
- **数据不出本机**：配置、密码、日志全部只存本地，不上传任何服务器

### ⚙️ 定时任务

- **一键安装 / 移除**：「账号与系统」页按钮管理 Windows 计划任务 `QiZuoSeatAuto`，只需装一次
- **电池也能跑**：注册时允许电池运行、切到电池不停止，错过 17:56 会补跑
- **路径失效提醒**：程序移动位置后徽标提示「路径已失效，需重新安装」，点一次修复即可
- **手动操作不受限**：「测试登录」「试运行」「立即预约」随时可用，不受按日保存限制

## 工作原理

```mermaid
flowchart TD
    A["当天 17:56 前<br/>点「保存并激活」"] --> B{"17:56 计划任务启动<br/>校验今日保存记录"}
    B -->|"未保存 / 保存太晚"| C["直接跳过<br/>不登录、不查询、不提交"]
    B -->|"已保存且不晚于 17:56"| D["17:57 登录并检查<br/>目标座位可用性"]
    D --> E["校准服务器时钟<br/>预热 TLS 连接"]
    E --> F["18:00 准点提交<br/>首选 → 备选依次尝试"]
    F --> G["结果写入 last_result.json<br/>与当日日志"]
```

**判定规则**：读 `config.json → target.savedOn`，只有等于当天日期、且 `savedAt` 不晚于 17:56 才算已激活。
保存记录不顺延——今天保存过，明天仍需重新保存；不想预约某天，当天不点保存即可。

## 快速开始

1. 到 **[Releases](../../releases/latest)** 下载 `QiZuo-win64.zip`，解压到任意文件夹
2. 双击 `QiZuo.exe` 运行（与 `_internal/` 目录放在同一目录，免安装）
> ⚠️ 首次运行若弹出 Windows SmartScreen 提示，点「更多信息」→「仍要运行」即可（程序未做代码签名，源码全部公开在本仓库，可自行核查）。
3. 首次使用填写学号 / 密码 →「保存账号」→「测试登录」确认能登上
4. 选择房间、添加目标座位（按优先级排序）、设置预约时段，点 **「保存并激活」**
5. 在「账号与系统」页点 **「安装 / 修复任务」** 安装每日任务（只需装一次）
6. 之后**每天 17:56 前**打开界面点一次「保存并激活」，当天 18:00 自动预约次日座位

> 💡 建议先点「试运行」验证配置（试运行不会代替保存激活当天）。
> 定时任务运行时电脑需处于开机且已登录状态；彻底停用点「移除任务」即可。

## 时间设置

三个时刻默认为 `17:56 / 17:57 / 18:00`（任务启动 / 登录检查 / 提交），可在 `config.json` 的 `schedule` 里调整：

```json
"schedule": {"taskStart": "17:56", "check": "17:57", "book": "18:00"}
```

改 `taskStart` 后到「账号与系统」页点一次「安装 / 修复任务」更新触发时刻；改完重启程序，界面倒计时自动跟随。

## 命令行用法

```text
QiZuo.exe --status        查看配置、今日是否已激活与最近结果
QiZuo.exe --check         登录检查（不受按日保存限制）
QiZuo.exe --dry           登录 + 查询目标座位，但不提交
QiZuo.exe --now           立即提交一次（手动测试用）
QiZuo.exe --wait          完整流程：校验今日激活 → 17:57 检查 → 18:00 提交
QiZuo.exe --install-task  注册每天 17:56 的 Windows 计划任务
QiZuo.exe --remove-task   删除计划任务
```

## 常见问题

<details>
<summary><b>忘了点「保存并激活」会怎样？</b></summary>

当晚 17:56 任务启动后判定未保存，直接跳过——不登录、不查询、不提交。第二天重新保存即可，不会补约。
</details>

<details>
<summary><b>保存后临时不想约了怎么办？</b></summary>

17:56 前点侧栏「取消今日任务」清空当天记录，今晚按未保存跳过；想恢复再点一次「保存并激活」。
17:56 之后任务已启动，只能到学校预约系统里处理已提交的预约。
</details>

<details>
<summary><b>首选座位被抢了怎么办？</b></summary>

程序会按你排的优先级依次尝试备选座位。建议至少排 3~4 个备选，热门时段成功率更高。
</details>

<details>
<summary><b>密码存在哪里，安全吗？</b></summary>

密码用 Windows DPAPI 加密后存在本机 `cred.dat`，只有你当前 Windows 用户能解密；
配置和日志也只在本机，不上传。把程序拷给别人时不要带 `config.json` 和 `cred.dat`。
</details>

<details>
<summary><b>电脑关机 / 没登录能自动约吗？</b></summary>

不能。17:56 时电脑需开机且已登录 Windows（锁屏可以，关机或未登录不行）。
错过启动时刻但同晚开机的，计划任务会补跑校验。
</details>

<details>
<summary><b>杀毒软件报毒怎么办？</b></summary>

PyInstaller 打包的未签名程序常被误报。可从源码自行打包验证，或把程序目录加入杀软白名单。
</details>

## 从源码运行

```bash
pip install -r requirements.txt
python QiZuo.pyw        # 图形界面
python rush.py --status # 命令行
```

打包目录版（双击 `build_exe.bat` 一键安装依赖、打包并部署）：

```bash
python -m PyInstaller --onedir --windowed --noconfirm \
  --icon app.ico --add-data "app.ico;." \
  --exclude-module numpy --exclude-module PIL._avif QiZuo.pyw
```

## 回归测试

```bash
python -m unittest discover -s tests -t . -v
```

纯标准库 `unittest`，当前 55 项，配置 / 日志隔离到临时目录，不碰真实数据。
覆盖按日保存闸门、配置原子写、预约重试、登录加密、计划任务状态校验等。

## 目录结构

| 文件 | 说明 |
|---|---|
| `QiZuo.pyw` | 入口：无参数进图形界面，带参数进命令行 |
| `gui.py` | CustomTkinter 图形界面（侧栏今日状态 + 三个页面） |
| `rush.py` | 预约流程编排：登录检查、时钟校准、连接预热、准点提交 |
| `libic.py` | IC 空间客户端：统一认证登录、座位查询、预约提交、登录加密 |
| `secure.py` | Windows DPAPI 本地加解密（保存密码） |
| `install_task.bat` / `remove_task.bat` | 双击安装 / 移除每日计划任务 |
| `build_exe.bat` | 一键安装依赖并打包 `QiZuo.exe` |
| `docs/screenshot.png` | 界面截图（演示数据） |
| `tests/` | 回归测试（unittest，隔离临时目录） |

## 本地数据与隐私

以下文件只在本机生成，已在 `.gitignore` 中排除，不会进入仓库：

- `config.json`：账号、目标房间 / 座位 / 时段、时间设置、按日保存记录
- `cred.dat`：DPAPI 加密后的密码
- `last_result.json`：最近一次预约结果
- `logs/`：运行日志（含学号与预约记录）

## 免责声明

本项目仅供个人学习与自用，请遵守学校图书馆座位管理规定，不得用于占座、代抢或任何商业用途。
使用产生的一切后果由使用者自行承担。

## 许可证

[MIT](LICENSE) © 2026 ChangJiajia7

---

<div align="center"><sub>栖座 QiZuo · 为山东外事职业大学图书馆而作 · 愿你每天都有自己的位置 🪑</sub></div>
