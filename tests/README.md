# 回归测试

纯标准库 `unittest`，不需要 pytest。所有用例都把 `rush` 的配置 / 凭据 / 日志路径隔离到临时目录，不会碰真实的 `config.json`、`cred.dat`、`logs/`。

## 运行

在项目根目录执行：

```bat
python -m unittest discover -s tests -t . -v
```

需要带 `customtkinter`、`Pillow`、`cryptography` 的 Python 3.10+；界面相关用例需要 Windows 桌面环境（无桌面时自动 skip）。

## 用例

| 文件 | 覆盖内容 | 需要图形环境 |
|---|---|---|
| `test_daily_gate.py` | 按日保存闸门：`today_saved_at` / `armed_today` / `mark_target_saved`，`do_wait` 的 unsaved / late / skipDates / 无时段 / 已激活分支 | 否 |
| `test_config_io.py` | `save_config` / `save_last` / `save_password` 原子写、`.bak`、并发读写下无异常无临时残留、损坏配置回退默认值并留 `.bad` + WARN 日志 | 否 |
| `test_book_retry.py` | `book_chain` 遇到「未到/未开放」按服务器时间等待并重试（上限约 3 秒）；其他失败不重试 | 否 |
| `test_crypto.py` | `encrypt_password` AES-CBC 加密后服务端解密可还原密码、随机 IV、非法 salt 报错 | 否 |
| `test_popup_center.py` | 「管理预约时段」「选座 / 可约时段」弹窗客户区居中；`messagebox` 代理与原生提示框居中 | 是（无桌面自动 skip） |
| `test_round1_fixes.py` | 第一轮修复：登录页 salt / execution 属性解析、线程隔离 quiet、计划任务路径状态（ok / stale / missing）、座位调序刷新、倒计时本地 17:56 / 服务器 18:00 口径、时段草稿隔离 | 部分（gui 用例需图形库） |
| `test_ui_polish.py` | 调度时刻读 `config.schedule`（自定义 / 非法回退）、日志学号脱敏、导航 Tab 聚焦与 Enter 切页、未保存提示、计划任务待安装 CTA | 部分（gui 用例需图形库） |

## 手动 GUI 探针

`tests/` 只收核心逻辑回归。会弹出完整界面、依赖状态文案截图比对的历史探针（每日任务卡片状态、取消今日任务等）属于开发期手工验收工具，不随仓库分发。

> 运行 `test_popup_center.py` 时，Tk 销毁窗口可能向 stderr 打印 `invalid command name ... (after script)`，这是 Tk 解释器清理挂起定时器的已知无害提示，不影响用例结果。
