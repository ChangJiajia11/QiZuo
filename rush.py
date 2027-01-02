"""每日自动预约执行器。

按日保存规则：每天 17:56 前在界面点一次「保存目标」，当天的自动任务才会执行，
并在 18:00 提交次日座位；当天没保存（或保存晚于 17:56）则直接跳过，不登录不提交。

用法：
  python rush.py --check        检查登录（17:57 定时任务做的事）
  python rush.py --dry          登录 + 查询目标座位，但不提交
  python rush.py --wait         完整流程：先校验今日已保存目标，再等到 17:57 检查，18:00 提交
  python rush.py --now          立即提交一次（手动测试用，不受按日保存限制）
  python rush.py --status       查看配置与最近结果
  python rush.py --install-task 注册每天 17:56 启动的 Windows 计划任务
  python rush.py --remove-task  删除计划任务
"""
from __future__ import annotations

import argparse
import base64
import copy
import html
import json
import locale
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import secure
from libic import Client, CaptchaError, LibError, LoginError, flatten_rooms

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
CRED_PATH = BASE_DIR / "cred.dat"
LAST_PATH = BASE_DIR / "last_result.json"
LOG_DIR = BASE_DIR / "logs"
TASK_NAME = "QiZuoSeatAuto"

DEFAULTS = {
    "account": {"username": "", "name": "", "accNo": ""},
    "target": {
        "roomId": 6,
        "roomName": "电子阅览室",
        "seatNames": [],  # 首次使用在界面里添加目标座位
        "dateOffset": 1,
        "start": "08:00",
        "end": "21:30",
        "sysKind": 8,
        # 按日保存：savedOn = 最近一次「保存目标」的日期（YYYY-MM-DD），savedAt = 具体时间
        # 只有 savedOn 等于运行当天、且保存时间不晚于当天 17:56，当天的自动任务才会执行
        "savedOn": "",
        "savedAt": "",
    },
    "schedule": {"taskStart": "17:56", "check": "17:57", "book": "18:00"},
}

# 默认调度时刻（仅作缺省回退；实际以 config.schedule 为准，见 schedule()）
TASK_START = DEFAULTS["schedule"]["taskStart"]

QUIET = False  # 进程级默认（CLI --json）；后台线程用 _set_quiet 只影响本线程
_QUIET_LOCAL = threading.local()


def _set_quiet(value):
    _QUIET_LOCAL.quiet = bool(value)


def _is_quiet():
    return getattr(_QUIET_LOCAL, "quiet", QUIET)


_IO_LOCK = threading.RLock()  # 进程内串行化配置读写，跨进程并发由 _retry_io 兜底


def log(message: str, level: str = "INFO"):
    line = "%s [%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), level, message)
    if not _is_quiet():
        print(line, flush=True)
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with open(LOG_DIR / (datetime.now().strftime("%Y-%m-%d") + ".log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def deep_merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _retry_io(fn, times=6, delay=0.03):
    """Windows 上并发读与 os.replace 可能瞬时 PermissionError，短暂重试。"""
    for i in range(times):
        try:
            return fn()
        except PermissionError:
            if i == times - 1:
                raise
            time.sleep(delay)


def _atomic_write(path: Path, text: str):
    """原子写入：同目录临时文件 + os.replace，避免并发写/中断产生半截文件。"""
    with _IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            _retry_io(lambda: os.replace(tmp, path))
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def _backup_file(path: Path, suffix: str = ".bak"):
    """覆盖前保留一份上一版备份，损坏时可回退。"""
    try:
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + suffix))
    except Exception:
        pass


def load_config():
    if CONFIG_PATH.exists():
        err = None
        with _IO_LOCK:
            try:
                data = json.loads(_retry_io(lambda: CONFIG_PATH.read_text(encoding="utf-8")))
                if not isinstance(data, dict):
                    raise ValueError("配置根节点应为对象")
                return deep_merge(DEFAULTS, data)
            except Exception as e:
                err = e
                bad = CONFIG_PATH.with_name(CONFIG_PATH.name + ".bad")
                if not bad.exists():
                    _backup_file(CONFIG_PATH, ".bad")
        log("配置文件读取失败，已回退默认值：%s（原文件保留为 %s）" % (err, bad.name), "WARN")
    return copy.deepcopy(DEFAULTS)


def save_config(cfg):
    text = json.dumps(cfg, ensure_ascii=False, indent=2)
    with _IO_LOCK:
        _backup_file(CONFIG_PATH)
        _atomic_write(CONFIG_PATH, text)


def save_last(data: dict):
    data = dict(data)
    data.setdefault("time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _atomic_write(LAST_PATH, json.dumps(data, ensure_ascii=False, indent=2))


def read_last():
    if LAST_PATH.exists():
        with _IO_LOCK:
            try:
                return json.loads(_retry_io(lambda: LAST_PATH.read_text(encoding="utf-8")))
            except Exception:
                return None
    return None


def has_password():
    return CRED_PATH.exists() and CRED_PATH.stat().st_size > 0


def save_password(password: str):
    _atomic_write(CRED_PATH, secure.protect(password))


def load_password():
    if not has_password():
        raise LoginError("尚未保存密码，请先在「自动预约」页面填写账号密码")
    return secure.unprotect(CRED_PATH.read_text(encoding="utf-8"))


def target_date(cfg):
    offset = int(cfg["target"].get("dateOffset", 1))
    return (datetime.now() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _hm(value, fallback):
    try:
        h, m = str(value).split(":")[:2]
        return int(h), int(m)
    except Exception:
        h, m = fallback.split(":")
        return int(h), int(m)


def _clock(value, fallback):
    """规范成 HH:MM；非法值回退 fallback。"""
    h, m = _hm(value, fallback)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        h, m = _hm(fallback, "00:00")
    return "%02d:%02d" % (h, m)


def schedule(cfg=None):
    """调度时刻（taskStart / check / book）的唯一来源：config.schedule，缺省回退默认值。"""
    cfg = cfg if cfg is not None else load_config()
    sc = cfg.get("schedule") or {}
    d = DEFAULTS["schedule"]
    return {
        "taskStart": _clock(sc.get("taskStart"), d["taskStart"]),
        "check": _clock(sc.get("check"), d["check"]),
        "book": _clock(sc.get("book"), d["book"]),
    }


# ---------- 按日保存：当天保存过目标，才触发当天的自动预约 ----------
def today_str(now=None):
    return (now or datetime.now()).strftime("%Y-%m-%d")


def task_start_dt(day=None, cfg=None):
    """当天计划任务启动时刻：读 config.schedule.taskStart（默认 17:56）。"""
    h, m = _hm(schedule(cfg)["taskStart"], "17:56")
    day = day or datetime.now().date()
    return datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)


def mark_target_saved(cfg, now=None):
    """记录「今天保存过目标」：savedOn 用于按日判定，savedAt 用于展示和校验保存时间。"""
    now = now or datetime.now()
    cfg["target"]["savedOn"] = now.strftime("%Y-%m-%d")
    cfg["target"]["savedAt"] = now.strftime("%Y-%m-%d %H:%M:%S")
    return cfg


def today_saved_at(cfg, now=None):
    """返回今天保存目标的时间；今天没保存过（savedOn 不是今天）返回 None。

    判定只看 savedOn 是否等于运行当天：字段缺失、为空、是过去/未来日期都算「未设置」。
    """
    now = now or datetime.now()
    t = cfg.get("target") or {}
    if str(t.get("savedOn") or "").strip() != now.strftime("%Y-%m-%d"):
        return None
    raw = str(t.get("savedAt") or "").strip()
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except Exception:
        # 只有日期没有时间（例如手工改配置）时，按当天 00:00 视为已保存
        return datetime.combine(now.date(), datetime.min.time())


def armed_today(cfg, now=None):
    """今天是否已保存目标、且保存时间不晚于当天 17:56（计划任务启动时刻）。"""
    now = now or datetime.now()
    saved_at = today_saved_at(cfg, now)
    if saved_at is None:
        return False
    return saved_at <= task_start_dt(now.date(), cfg)


def target_window(cfg):
    date = target_date(cfg)
    sh, sm = _hm(cfg["target"].get("start"), "08:00")
    eh, em = _hm(cfg["target"].get("end"), "21:30")
    start_dt = datetime.strptime(date, "%Y-%m-%d").replace(hour=sh, minute=sm)
    end_dt = datetime.strptime(date, "%Y-%m-%d").replace(hour=eh, minute=em)
    return date, start_dt, end_dt


def target_slots(cfg):
    raw = cfg["target"].get("timeSlots")
    out = []
    seen = set()
    for item in (raw or []):
        if isinstance(item, str):
            parts = item.replace("–", "-").split("-")
            if len(parts) != 2:
                continue
            start, end = parts[0].strip(), parts[1].strip()
        elif isinstance(item, dict):
            start = str(item.get("start") or "").strip()
            end = str(item.get("end") or "").strip()
        else:
            continue
        if not start or not end or end <= start:
            continue
        key = (start, end)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    if raw is None and not out:
        out = [(cfg["target"].get("start", "08:00"), cfg["target"].get("end", "21:30"))]
    return out


def make_client():
    return Client()


def do_login(cfg):
    username = (cfg["account"].get("username") or "").strip()
    if not username:
        raise LoginError("尚未填写学号/账号")
    password = load_password()
    client = make_client()
    user = client.login(username, password)
    name = user.get("logonName") or user.get("userName") or user.get("name") or ""
    acc = user.get("accNo") or user.get("accno") or ""
    if name and cfg["account"].get("name") != name:
        cfg["account"]["name"] = name
        save_config(cfg)
    if acc and str(cfg["account"].get("accNo")) != str(acc):
        cfg["account"]["accNo"] = acc
        save_config(cfg)
    log("登录成功：%s（accNo=%s）" % (name or username, acc or "-"))
    return client, user


def resolve_chain(client, cfg):
    date, start_dt, end_dt = target_window(cfg)
    room_id = int(cfg["target"]["roomId"])
    seats = client.get_seats(room_id, date)
    day_start = start_dt.replace(hour=8, minute=0, second=0, microsecond=0)
    day_end = start_dt.replace(hour=21, minute=30, second=0, microsecond=0)
    slots = target_slots(cfg)
    base = datetime.strptime(date, "%Y-%m-%d")
    slot_ranges = []
    for s, e in slots:
        sh, sm = _hm(s, "08:00")
        eh, em = _hm(e, "21:30")
        slot_ranges.append((base.replace(hour=sh, minute=sm), base.replace(hour=eh, minute=em)))
    by_name = {}
    for s in seats:
        name = str(s.get("devName") or "").strip().upper()
        if name:
            by_name[name] = s
    chain = []
    for raw in cfg["target"].get("seatNames") or []:
        name = str(raw).strip().upper()
        if not name:
            continue
        seat = by_name.get(name)
        if not seat:
            cands = [s for s in seats if str(s.get("devName") or "").strip().upper().endswith(name)]
            if cands:
                seat = cands[0]
                log("座位 %s 按后缀匹配到 %s" % (name, seat.get("devName")), "WARN")
        if not seat:
            chain.append({"name": name, "devId": None, "free": False, "reason": "未找到座位",
                          "segments": [], "slots": []})
            log("座位 %s 不在房间 %s 的列表中" % (name, room_id), "WARN")
            continue
        slot_status = []
        for (s, e), (sdt, edt) in zip(slots, slot_ranges):
            busy = client.seat_busy(seat, sdt.timestamp(), edt.timestamp())
            slot_status.append({"start": s, "end": e, "free": not busy})
        free_any = any(x["free"] for x in slot_status)
        segs = client.free_segments(seat, day_start.timestamp(), day_end.timestamp())
        seg_text = ["%s–%s" % (datetime.fromtimestamp(b).strftime("%H:%M"),
                               datetime.fromtimestamp(e).strftime("%H:%M")) for b, e in segs]
        chain.append({
            "name": name,
            "devId": seat.get("devId"),
            "free": free_any,
            "reason": "" if free_any else "所选时段均被预约",
            "segments": seg_text,
            "slots": slot_status,
        })
    return date, chain, seats


def do_check(cfg, quiet=False):
    _set_quiet(quiet)
    started = time.time()
    try:
        client, user = do_login(cfg)
        date = target_date(cfg)
        save_last({
            "type": "check",
            "status": "ok",
            "message": "账号登录正常",
            "user": cfg["account"].get("name") or cfg["account"].get("username"),
            "accNo": cfg["account"].get("accNo"),
            "targetDate": date,
            "elapsed": round(time.time() - started, 2),
        })
        return {"ok": True, "message": "账号登录正常", "user": user,
                "targetDate": date, "elapsed": round(time.time() - started, 2)}
    except Exception as e:
        save_last({
            "type": "check",
            "status": "failed",
            "message": str(e),
            "elapsed": round(time.time() - started, 2),
        })
        log("登录检查失败：%s" % e, "ERROR")
        return {"ok": False, "message": str(e), "elapsed": round(time.time() - started, 2)}


def do_dry(cfg, quiet=False):
    _set_quiet(quiet)
    if not target_slots(cfg):
        msg = "还没有设置预约时段"
        save_last({"type": "dry", "status": "failed", "message": msg})
        log(msg, "ERROR")
        return {"ok": False, "message": msg}
    started = time.time()
    try:
        client, user = do_login(cfg)
        date, chain, seats = resolve_chain(client, cfg)
        slots = target_slots(cfg)
        plans = []
        for s, e in slots:
            seat = ""
            for c in chain:
                st = next((x for x in c.get("slots", [])
                           if x["start"] == s and x["end"] == e), None)
                if st and st["free"] and c.get("devId") is not None:
                    seat = c["name"]
                    break
            plans.append({"slot": "%s–%s" % (s, e), "seat": seat, "ok": bool(seat)})
        ok_count = sum(1 for p in plans if p["ok"])
        msg = "；".join("%s → %s" % (p["slot"], p["seat"] or "无可用") for p in plans)
        save_last({
            "type": "dry",
            "status": "ok" if ok_count == len(plans) else "warn",
            "message": msg,
            "targetDate": date,
            "plans": plans,
            "chain": chain,
            "totalSeats": len(seats),
            "elapsed": round(time.time() - started, 2),
        })
        log("试运行：%s（房间共 %d 个座位）" % (msg, len(seats)))
        return {"ok": True, "message": msg, "date": date, "plans": plans, "chain": chain,
                "totalSeats": len(seats), "elapsed": round(time.time() - started, 2)}
    except Exception as e:
        save_last({"type": "dry", "status": "failed", "message": str(e),
                   "elapsed": round(time.time() - started, 2)})
        log("试运行失败：%s" % e, "ERROR")
        return {"ok": False, "message": str(e), "elapsed": round(time.time() - started, 2)}


def _is_success(j):
    msg = str(j.get("message") or "")
    if j.get("code") == 0:
        return True, msg or "预约成功"
    if "已有预约" in msg or "已经预约" in msg or "当前时段有预约" in msg:
        return True, msg
    return False, msg or ("预约失败（code=%s）" % j.get("code"))


def book_chain(client, cfg, date, chain, quiet=False):
    _set_quiet(quiet)
    acc_no = cfg["account"].get("accNo") or cfg["account"].get("username")
    sys_kind = int(cfg["target"].get("sysKind", 8))
    slots = target_slots(cfg)
    results = []
    tried = []
    # 预约通道开放时刻（默认今天 18:00），用于「未到/未开放」时按服务器时间等待
    bh, bm = _hm(cfg["schedule"].get("book"), "18:00")
    open_ts = datetime.combine(datetime.now().date(), datetime.min.time()).replace(
        hour=bh, minute=bm).timestamp()
    for slot_start, slot_end in slots:
        slot_label = "%s–%s" % (slot_start, slot_end)
        booked = None
        for item in chain:
            if item.get("devId") is None:
                continue
            st = next((x for x in item.get("slots", [])
                       if x["start"] == slot_start and x["end"] == slot_end), None)
            if not st or not st["free"]:
                continue
            t0 = time.time()
            j = None
            early_tries = 0
            session_tries = 0
            # 会话失效最多重登 3 次；「未到/未开放」按服务器时间等到整点，最多约 3 秒/10 次
            # （原 options.retry/leadMs 从未生效，已删除，避免假配置）
            while True:
                try:
                    if getattr(client, "_fast", None) is not None:
                        try:
                            j = client.book_fast(item["devId"], date, slot_start, slot_end,
                                                 acc_no, sys_kind=sys_kind)
                        except Exception as fe:
                            log("快速提交失败，改用普通提交：%s" % fe, "WARN")
                            j = client.book(item["devId"], date, slot_start, slot_end,
                                            acc_no, sys_kind=sys_kind)
                    else:
                        j = client.book(item["devId"], date, slot_start, slot_end,
                                        acc_no, sys_kind=sys_kind)
                except Exception as e:
                    log("提交 %s %s 异常：%s" % (item["name"], slot_label, e), "ERROR")
                    tried.append({"seat": item["name"], "slot": slot_label,
                                  "ok": False, "message": str(e)})
                    j = None
                    break
                ok, msg = _is_success(j)
                if ok:
                    break
                if j.get("code") == 300 or "未登录" in msg:
                    session_tries += 1
                    if session_tries > 3:
                        break
                    log("会话失效，重新登录后重试", "WARN")
                    try:
                        client.login(cfg["account"]["username"], load_password())
                        continue
                    except Exception as e:
                        log("重新登录失败：%s" % e, "ERROR")
                        break
                if "未到" in msg or "未开始" in msg or "未开放" in msg:
                    early_tries += 1
                    elapsed = time.time() - t0
                    if elapsed >= 3.0 or early_tries >= 10:
                        break
                    try:
                        delta = open_ts - client.now()
                        wait_s = max(0.10, min(0.5, delta + 0.05))
                    except Exception:
                        wait_s = 0.3
                    time.sleep(min(wait_s, 3.0 - elapsed))
                    continue
                break
            if j is None:
                continue
            ok, msg = _is_success(j)
            cost = int((time.time() - t0) * 1000)
            tried.append({"seat": item["name"], "slot": slot_label,
                          "ok": ok, "message": msg, "ms": cost})
            if ok:
                booked = {"slot": slot_label, "seat": item["name"], "devId": item["devId"],
                          "ok": True, "message": msg, "ms": cost}
                log("预约成功：%s %s %s（%dms）%s" % (
                    item["name"], date, slot_label, cost, msg), "OK")
                break
            log("预约 %s %s 失败：%s" % (item["name"], slot_label, msg), "WARN")
            if "验证码" in msg:
                results.append({"slot": slot_label, "seat": item["name"], "ok": False,
                                "message": "预约需要验证码：" + msg})
                return {"ok": False, "results": results, "date": date, "tried": tried,
                        "message": "预约需要验证码"}
        if booked:
            results.append(booked)
        else:
            results.append({"slot": slot_label, "seat": "", "ok": False,
                            "message": "该时段所有目标座位均不可用"})
            log("时段 %s 无可用目标座位" % slot_label, "WARN")

    success = sum(1 for r in results if r.get("ok"))
    ok_all = bool(results) and success == len(results)
    return {
        "ok": ok_all,
        "results": results,
        "date": date,
        "tried": tried,
        "message": "%d/%d 个时段成功" % (success, len(results)),
    }


def do_book_now(cfg, quiet=False):
    _set_quiet(quiet)
    if not target_slots(cfg):
        msg = "还没有设置预约时段"
        save_last({"type": "book", "status": "failed", "message": msg})
        log(msg, "ERROR")
        return {"ok": False, "message": msg}
    started = time.time()
    try:
        client, _user = do_login(cfg)
        date, chain, seats = resolve_chain(client, cfg)
        free = [c for c in chain if c["free"]]
        if not free:
            raise LibError("目标座位在 %s 的所选时段均不可用" % date)
        res = book_chain(client, cfg, date, chain, quiet=True)
        res["elapsed"] = round(time.time() - started, 2)
        res["type"] = "book"
        res["status"] = "success" if res.get("ok") else "failed"
        save_last(res)
        return res
    except Exception as e:
        save_last({"type": "book", "status": "failed", "message": str(e),
                   "elapsed": round(time.time() - started, 2)})
        log("预约失败：%s" % e, "ERROR")
        return {"ok": False, "message": str(e), "elapsed": round(time.time() - started, 2)}


def _sleep_until_local(dt: datetime):
    while True:
        delta = (dt - datetime.now()).total_seconds()
        if delta <= 0.05:
            return
        time.sleep(min(0.5, max(0.02, delta - 0.02)))


def _wait_server(client, target_dt: datetime, lead_ms: int = -30):
    target = target_dt.timestamp() - lead_ms / 1000.0
    while True:
        delta = target - client.now()
        if delta <= 0:
            return
        time.sleep(min(0.35, max(0.015, delta / 2)))


def _fatal_login(msg):
    for kw in ("用户名密码有误", "非常用账号", "验证码", "动态码", "锁定", "账号已被锁定"):
        if kw in msg:
            return True
    return False


def do_wait(cfg, quiet=False):
    _set_quiet(quiet)
    now = datetime.now()
    today = now.date()
    today_s = now.strftime("%Y-%m-%d")
    date = target_date(cfg)

    # 按日保存闸门：当天必须重新保存过目标（且保存时间不晚于当天 17:56）才触发预约。
    # 未设置（savedOn 不是今天）或保存太晚（savedAt 晚于 17:56）→ 当天直接跳过：
    # 不登录、不查座位、不提交，只写一条 skipped 结果和日志。
    sc = schedule(cfg)
    ts = sc["taskStart"]
    saved_at = today_saved_at(cfg, now)
    if saved_at is None:
        msg = "今日（%s）任务未激活：尚未保存目标，跳过今晚自动预约（每天 %s 前需点「保存并激活」激活当天）" % (today_s, ts)
        save_last({
            "type": "wait", "status": "skipped", "reason": "unsaved", "message": msg,
            "targetDate": date, "savedOn": str(cfg["target"].get("savedOn") or ""),
        })
        log(msg, "WARN")
        return {"ok": True, "skipped": True, "reason": "unsaved", "message": msg}
    if saved_at > task_start_dt(today, cfg):
        msg = "今日（%s）任务未激活：目标保存于 %s，晚于 %s 激活截止，跳过今晚自动预约（请明天 %s 前重新保存）" % (
            today_s, saved_at.strftime("%H:%M"), ts, ts)
        save_last({
            "type": "wait", "status": "skipped", "reason": "late", "message": msg,
            "targetDate": date, "savedOn": today_s,
            "savedAt": saved_at.strftime("%Y-%m-%d %H:%M:%S"),
        })
        log(msg, "WARN")
        return {"ok": True, "skipped": True, "reason": "late", "message": msg}

    if date in (cfg["target"].get("skipDates") or []):
        msg = "%s 已设为不需要预约，跳过" % date
        save_last({"type": "wait", "status": "skipped", "message": msg})
        log(msg, "INFO")
        return {"ok": True, "skipped": True, "message": msg}
    if not target_slots(cfg):
        msg = "没有设置预约时段，任务不执行"
        save_last({"type": "wait", "status": "skipped", "message": msg})
        log(msg, "WARN")
        return {"ok": True, "skipped": True, "message": msg}

    ch, cm = _hm(sc["check"], "17:57")
    bh, bm = _hm(sc["book"], "18:00")
    check_dt = datetime.combine(today, datetime.min.time()).replace(hour=ch, minute=cm)
    book_dt = datetime.combine(today, datetime.min.time()).replace(hour=bh, minute=bm)

    if now >= book_dt:
        msg = "今天的预约时间（%s）已过" % book_dt.strftime("%H:%M")
        save_last({"type": "wait", "status": "skipped", "message": msg})
        log(msg, "WARN")
        return {"ok": True, "skipped": True, "message": msg}

    log("自动预约启动（今日任务已激活，保存于 %s），检查时间 %s，提交时间 %s" % (
        saved_at.strftime("%H:%M"), check_dt.strftime("%H:%M"), book_dt.strftime("%H:%M")))
    if now < check_dt:
        _sleep_until_local(check_dt)

    # 17:57 检查登录，失败则每 15 秒重试，直到 18:00 前 20 秒
    deadline = book_dt - timedelta(seconds=20)
    client = None
    while True:
        try:
            client, _ = do_login(cfg)
            break
        except CaptchaError as e:
            save_last({"type": "check", "status": "failed", "message": str(e)})
            log("登录需要验证码，自动流程中止：%s" % e, "ERROR")
            return {"ok": False, "message": str(e)}
        except LoginError as e:
            if _fatal_login(str(e)):
                # 密码错误/账号问题，重试无意义且可能触发风控
                save_last({"type": "check", "status": "failed", "message": str(e)})
                log("登录失败（不重试）：%s" % e, "ERROR")
                return {"ok": False, "message": str(e)}
            log("登录失败（将重试）：%s" % e, "WARN")
            if datetime.now() >= deadline:
                save_last({"type": "check", "status": "failed", "message": str(e)})
                return {"ok": False, "message": str(e)}
            time.sleep(15)
        except Exception as e:
            log("登录检查失败：%s" % e, "WARN")
            if datetime.now() >= deadline:
                save_last({"type": "check", "status": "failed", "message": str(e)})
                return {"ok": False, "message": str(e)}
            time.sleep(15)

    # 精确校准（Date 头整秒跳变），误差约几十毫秒
    try:
        client.server_offset_precise()
    except Exception:
        client.server_offset()
    log("服务器时间偏移 %+.3f 秒（精确校准）" % client.offset)

    def prewarm():
        # 按服务器时间提前 8 秒建立好 TLS 连接
        seconds_left = book_dt.timestamp() - client.now()
        prewarm_at = datetime.now() + timedelta(seconds=max(0, seconds_left - 8))
        if datetime.now() < prewarm_at:
            _sleep_until_local(prewarm_at)
        try:
            client.prepare_fast()
            log("连接已预热，18:00 将直接提交")
        except Exception as e:
            log("预热失败：%s，尝试重新登录" % e, "WARN")
            try:
                client.login(cfg["account"]["username"], load_password())
                client.prepare_fast()
                log("重新登录并预热成功")
            except Exception as e2:
                log("预热仍失败，将使用普通提交：%s" % e2, "WARN")

    date, chain, _seats = None, [], []
    try:
        date, chain, _seats = resolve_chain(client, cfg)
    except Exception as e:
        log("17:57 读取座位失败：%s，18:00 后重试" % e, "WARN")
        chain = []

    resolved = [c for c in chain if c["devId"] is not None]
    free = [c for c in resolved if c["free"]]

    if not free:
        # 放座前列表为空、或目标座位暂全不可用（18:00 放座前系统可能短暂标满，
        # 也可能有人退座）：不提前放弃，等 18:00 后实时重查再判失败。
        log("17:57 预查暂无可用目标座位，改为 18:00 放座后实时查询", "WARN")
        prewarm()
        _wait_server(client, book_dt, -30)
        try:
            date, chain, _seats = resolve_chain(client, cfg)
        except LoginError:
            client.login(cfg["account"]["username"], load_password())
            date, chain, _seats = resolve_chain(client, cfg)
        free = [c for c in chain if c["free"] and c["devId"] is not None]
        if not free:
            msg = "18:00 后仍未查到可用目标座位（%s）" % date
            save_last({"type": "book", "status": "failed", "message": msg})
            log(msg, "ERROR")
            return {"ok": False, "message": msg}
    else:
        slot_text = "、".join("%s–%s" % s for s in target_slots(cfg))
        log("目标 %s，时段 %s，首选 %s，备用 %d 个" % (
            date, slot_text, free[0]["name"], len(free) - 1))
        prewarm()
        _wait_server(client, book_dt, -30)

    res = book_chain(client, cfg, date, chain, quiet=True)
    res["type"] = "book"
    res["status"] = "success" if res.get("ok") else "failed"
    res["offset"] = round(client.offset, 2)
    save_last(res)
    if not res.get("ok"):
        log("最终失败：%s" % res.get("message"), "ERROR")
    return res


# ---------- 计划任务 ----------
def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              encoding=(locale.getpreferredencoding(False) or "utf-8"),
                              errors="replace", timeout=30,
                              creationflags=(0x08000000 if os.name == "nt" else 0))
    except (PermissionError, FileNotFoundError, OSError) as e:
        from types import SimpleNamespace
        return SimpleNamespace(returncode=-1, stdout="", stderr=str(e))


def _task_command():
    """计划任务要执行的程序与参数：(execute, arguments)。"""
    if getattr(sys, "frozen", False):
        return sys.executable, "--wait"
    py = sys.executable
    pyw = str(Path(py).with_name("pythonw.exe"))
    if not os.path.exists(pyw):
        pyw = py
    return pyw, '"%s" --wait' % (BASE_DIR / "rush.py")


def _norm_path(text):
    return str(text or "").strip().strip('"').replace("/", "\\").lower()


def _task_action():
    """读计划任务实际记录的 (execute, arguments)；任务不存在返回 None，读不到路径返回 ("", "")。"""
    # PowerShell 输出编码随控制台代码页变化（中文路径会被 Python 按 UTF-8 解成乱码），
    # 这里让 PowerShell 直接输出 UTF-8 的 Base64（纯 ASCII），Python 侧再解码。
    ps = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               "$t = Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue; "
               "if ($t) { $a = $t.Actions[0]; "
               "$s = [string]$a.Execute + [char]10 + [string]$a.Arguments; "
               "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($s)) }"
               % TASK_NAME])
    raw = (ps.stdout or "").strip()
    if ps.returncode == 0 and raw:
        try:
            text = base64.b64decode(raw.splitlines()[-1]).decode("utf-8", "replace")
        except Exception:
            text = ""
        if text:
            parts = text.split("\n", 1)
            return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")
    r = _run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"])
    if r.returncode != 0:
        return None
    for ln in (r.stdout or "").splitlines():
        for label in ("Task To Run:", "要运行的任务:"):
            if label in ln:
                cmd = ln.split(label, 1)[1].strip()
                m = re.match(r'\s*"([^"]+)"\s*(.*)$', cmd) or re.match(r"\s*(\S+)\s*(.*)$", cmd)
                if m:
                    return m.group(1), m.group(2)
                return cmd, ""
    return "", ""


def _task_action_fast(task_file=None):
    """快速读取计划任务的实际命令：直接解析系统任务 XML（%SystemRoot%\\System32\\Tasks\\<name>）。

    毫秒级（不启动子进程），失败/文件不存在返回 None，调用方回退到 _task_action()。
    """
    try:
        path = Path(task_file) if task_file else (
            Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "Tasks" / TASK_NAME)
        raw = path.read_bytes()
    except Exception:
        return None
    try:
        text = raw.decode("utf-16") if raw[:2] == b"\xff\xfe" else raw.decode("utf-8", "ignore")
        m = re.search(r"<Exec\b[^>]*>(.*?)</Exec>", text, re.S | re.I)
        if not m:
            return None
        body = m.group(1)
        cm = re.search(r"<Command>(.*?)</Command>", body, re.S | re.I)
        if not cm:
            return None
        am = re.search(r"<Arguments>(.*?)</Arguments>", body, re.S | re.I)
        cmd = html.unescape(cm.group(1).strip())
        args = html.unescape(am.group(1).strip()) if am else ""
        return cmd, args
    except Exception:
        return None


def task_status():
    """计划任务状态："ok" 已安装且路径一致 / "stale" 已安装但指向旧路径 / "missing" 未安装。"""
    action = _task_action_fast()
    if action is None:
        action = _task_action()
    if action is None:
        return "missing"
    execute, arguments = action
    if not execute:
        return "ok"  # 任务存在但读不到路径，不误报失效
    want_exe, want_args = _task_command()
    if _norm_path(execute) != _norm_path(want_exe):
        return "stale"
    if not getattr(sys, "frozen", False) and _norm_path(BASE_DIR / "rush.py") not in _norm_path(arguments):
        return "stale"
    return "ok"


def task_installed():
    return task_status() == "ok"


def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def install_task(cfg=None):
    execute, arguments = _task_command()
    task_start = schedule(cfg)["taskStart"]
    # 优先 PowerShell 注册：允许电池运行、切到电池不停止、错过启动时刻补跑
    # （schtasks /Create 默认「仅交流电源」且不补跑，笔记本拔电/休眠会静默失效）。
    script = (
        "$ErrorActionPreference = 'Stop'; try { "
        "$action = New-ScheduledTaskAction -Execute %s -Argument %s -WorkingDirectory %s; "
        "$trigger = New-ScheduledTaskTrigger -Daily -At %s; "
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable; "
        "Register-ScheduledTask -TaskName %s -Action $action -Trigger $trigger "
        "-Settings $settings -Force | Out-Null; "
        "exit 0 } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }"
        % (_ps_quote(execute), _ps_quote(arguments), _ps_quote(BASE_DIR),
           _ps_quote(task_start), _ps_quote(TASK_NAME))
    )
    r = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    # PowerShell 非终止错误默认仍退出 0，这里再按实际任务状态复核一次，避免误报成功
    if r.returncode == 0 and task_status() == "ok":
        log("注册计划任务成功（允许电池运行、错过补跑）", "INFO")
        return {"ok": True, "message": "计划任务已注册（允许电池运行、错过补跑）"}
    # 回退 schtasks：能注册，但电池/补跑设置不保证
    tr = '"%s" %s' % (execute, arguments)
    r2 = _run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", task_start,
               "/TN", TASK_NAME, "/TR", tr])
    ok = r2.returncode == 0
    out = (r2.stdout or r2.stderr or "").strip()
    if r2.returncode == -1:
        out = "无法调用系统计划任务命令（可能被安全策略拦截）：%s" % out
    if ok:
        out = "计划任务已注册（PowerShell 注册失败已回退 schtasks，电池/补跑设置可能不生效）"
    log("注册计划任务%s：%s" % ("成功" if ok else "失败", out), "INFO" if ok else "ERROR")
    return {"ok": ok, "message": out or ("计划任务已注册" if ok else "注册失败")}


def remove_task():
    r = _run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME])
    if r.returncode != 0:
        script = (
            "$ErrorActionPreference = 'Stop'; try { "
            "Unregister-ScheduledTask -TaskName %s -Confirm:$false -ErrorAction Stop; exit 0 } "
            "catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }" % _ps_quote(TASK_NAME)
        )
        r = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    ok = r.returncode == 0
    out = (r.stdout or r.stderr or "").strip()
    if ok and task_status() != "missing":
        ok = False
        out = out or "命令返回成功，但计划任务仍然存在"
    log("删除计划任务%s：%s" % ("成功" if ok else "失败", out), "INFO" if ok else "ERROR")
    return {"ok": ok, "message": out or ("计划任务已删除" if ok else "删除失败")}


def status():
    cfg = load_config()
    tstat = task_status()
    return {
        "config": cfg,
        "hasPassword": has_password(),
        "taskInstalled": tstat == "ok",
        "taskStatus": tstat,
        "last": read_last(),
        "now": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "targetDate": target_date(cfg),
        "savedToday": armed_today(cfg),
        "savedOn": str(cfg["target"].get("savedOn") or ""),
        "savedAt": str(cfg["target"].get("savedAt") or ""),
        "taskStart": schedule(cfg)["taskStart"],
        "python": sys.executable,
    }


def status_summary(s):
    """把 status() 的结果整理成终端可读的中文摘要（--status 用）。"""
    cfg = s.get("config") or {}
    t = cfg.get("target") or {}
    acc = cfg.get("account") or {}
    tstat = {"ok": "已安装", "stale": "已安装但路径失效（需重新安装）",
             "missing": "未安装"}.get(s.get("taskStatus"), str(s.get("taskStatus")))
    seats = " → ".join(str(x) for x in (t.get("seatNames") or [])) or "-"
    slots = "、".join("%s–%s" % (x.get("start"), x.get("end"))
                     for x in (t.get("timeSlots") or []) if isinstance(x, dict)) or "-"
    lines = [
        "时间      %s" % s.get("now"),
        "账号      %s（%s）" % (acc.get("username") or "未填写",
                              "密码已保存" if s.get("hasPassword") else "密码未保存"),
        "今日任务  %s%s" % ("已激活" if s.get("savedToday") else "未激活",
                         ("（保存于 %s）" % s.get("savedAt")) if s.get("savedOn") else ""),
        "计划任务  %s（每日 %s 启动）" % (tstat, s.get("taskStart")),
        "预约目标  %s · %s" % (s.get("targetDate") or "-", t.get("roomName") or "-"),
        "优先座位  %s" % seats,
        "预约时段  %s" % slots,
    ]
    last = s.get("last") or {}
    if last:
        lines.append("最近结果  [%s] %s %s" % (str(last.get("time") or "")[5:16],
                                           last.get("status") or "", last.get("message") or ""))
    else:
        lines.append("最近结果  尚未运行")
    return "\n".join(lines)


def main():
    global QUIET
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--now", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--install-task", action="store_true")
    ap.add_argument("--remove-task", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    QUIET = args.json
    cfg = load_config()
    mode = ("install" if args.install_task else "remove" if args.remove_task else
            "status" if args.status else "check" if args.check else "dry" if args.dry else
            "book" if (args.now or args.wait) else "none")

    try:
        if args.install_task:
            res = install_task()
        elif args.remove_task:
            res = remove_task()
        elif args.status:
            res = {"ok": True, **status()}
        elif args.check:
            res = do_check(cfg, quiet=args.json)
        elif args.dry:
            res = do_dry(cfg, quiet=args.json)
        elif args.now:
            res = do_book_now(cfg, quiet=args.json)
        elif args.wait:
            res = do_wait(cfg, quiet=args.json)
        else:
            ap.print_help()
            return
    except Exception as e:
        log("执行异常：%s" % e, "ERROR")
        if mode in ("check", "dry", "book"):
            save_last({"type": mode, "status": "failed", "message": str(e)})
        res = {"ok": False, "message": str(e)}

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    elif args.status and isinstance(res, dict):
        print(status_summary(res))
    if isinstance(res, dict) and res.get("ok") is False:
        sys.exit(1)


if __name__ == "__main__":
    main()
