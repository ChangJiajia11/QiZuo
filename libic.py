"""山东外事职业大学 IC 空间客户端：统一认证登录、座位查询、预约提交。"""
from __future__ import annotations

import base64
import email.utils
import http.client
import json
import os
import re
import secrets
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.cookiejar import CookieJar

BASE = "https://library-ic.sdws.edu.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
SYS_KIND_SEAT = 8

# 复刻学校 encrypt.js 的随机串字符集（与前端完全一致）
_RND_CHARS = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"


class LibError(Exception):
    pass


class LoginError(LibError):
    pass


class CaptchaError(LoginError):
    pass


def _rnd(n: int) -> str:
    return "".join(secrets.choice(_RND_CHARS) for _ in range(n))


def encrypt_password(password: str, salt: str) -> str:
    """复刻学校 encrypt.js：AES-128-CBC，明文=64位随机串+密码，iv=随机16位，PKCS7。

    改用 cryptography 本地实现，不再依赖用户机器上的 Node.js。
    注：服务端以 salt 作 iv 解密，只有首块 16 字节受影响；密码位于第 65 字节之后，
    因此随机 iv 不影响校验 —— 与学校前端行为一致。
    """
    key = salt.encode("utf-8")
    if len(key) != 16:
        raise LibError("登录页加密盐长度异常（%d 字节，应为 16）" % len(key))
    # 延迟导入 cryptography：仅登录加密时才加载（减少启动时的导入与磁盘读取）
    from cryptography.hazmat.primitives import padding as _padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    padder = _padding.PKCS7(128).padder()
    body = padder.update((_rnd(64) + password).encode("utf-8")) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(_rnd(16).encode("utf-8"))).encryptor()
    return base64.b64encode(enc.update(body) + enc.finalize()).decode("ascii")


def _parse_ts(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e12 else v
    s = str(value).strip()
    if not s:
        return None
    if s.isdigit():
        return _parse_ts(int(s))
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).timestamp()
        except ValueError:
            pass
    return None


class Client:
    def __init__(self, timeout: int = 25):
        self.timeout = timeout
        self.cj = CookieJar()
        ctx = ssl.create_default_context()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cj),
            urllib.request.HTTPSHandler(context=ctx),
        )
        self.opener.addheaders = [
            ("User-Agent", UA),
            ("Accept-Language", "zh-CN,zh;q=0.9"),
        ]
        self.offset = 0.0
        self.user = None
        self._fast = None

    # ---------- 基础请求 ----------
    def _open(self, req, timeout=None):
        return self.opener.open(req, timeout=timeout or self.timeout)

    def _get(self, url, headers=None):
        req = urllib.request.Request(url, headers=headers or {})
        return self._open(req)

    def get_json(self, path, params=None):
        url = BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        r = self._get(url, {"Accept": "application/json, text/plain, */*"})
        raw = r.read().decode("utf-8-sig", "replace")
        try:
            return json.loads(raw)
        except Exception:
            raise LibError("接口返回非 JSON：%s" % raw[:120])

    def post_json(self, path, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            BASE + path, data=body, method="POST",
            headers={
                "Content-Type": "application/json;charset=UTF-8",
                "Accept": "application/json, text/plain, */*",
                "Origin": BASE,
                "Referer": BASE + "/",
            },
        )
        r = self._open(req)
        raw = r.read().decode("utf-8-sig", "replace")
        try:
            return json.loads(raw)
        except Exception:
            raise LibError("接口返回非 JSON：%s" % raw[:120])

    # ---------- 快速提交（预连接） ----------
    def _cookie_header(self):
        parts = []
        for c in self.cj:
            domain = (c.domain or "").lstrip(".").lower()
            if "library-ic.sdws.edu.cn" in domain:
                parts.append("%s=%s" % (c.name, c.value))
        return "; ".join(parts)

    def close_fast(self):
        if self._fast is not None:
            try:
                self._fast.close()
            except Exception:
                pass
            self._fast = None

    def prepare_fast(self):
        """提前完成 TLS 握手并验证会话，18:00 直接在这条连接上 POST。"""
        self.close_fast()
        ctx = ssl.create_default_context()
        conn = http.client.HTTPSConnection("library-ic.sdws.edu.cn", 443, timeout=15, context=ctx)
        conn.connect()
        headers = {
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Cookie": self._cookie_header(),
        }
        conn.request("GET", "/ic-web/auth/userInfo", headers=headers)
        r = conn.getresponse()
        raw = r.read().decode("utf-8-sig", "replace")
        if r.status != 200:
            conn.close()
            raise LibError("预热连接失败：HTTP %s" % r.status)
        try:
            j = json.loads(raw)
        except Exception:
            conn.close()
            raise LibError("预热连接返回异常")
        if j.get("code") != 0:
            conn.close()
            raise LoginError(j.get("message") or "预热时会话失效")
        self._fast = conn
        return True

    def book_fast(self, dev_id, date, start, end, acc_no,
                  sys_kind: int = SYS_KIND_SEAT, captcha: str = ""):
        payload = {
            "sysKind": sys_kind,
            "appAccNo": acc_no,
            "memberKind": 1,
            "resvMember": [acc_no],
            "resvBeginTime": "%s %s:00" % (date, start),
            "resvEndTime": "%s %s:00" % (date, end),
            "testName": "",
            "captcha": captcha,
            "resvProperty": 0,
            "resvDev": [dev_id],
            "memo": "",
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_err = None
        for attempt in range(2):
            try:
                if self._fast is None:
                    self.prepare_fast()
                headers = {
                    "Content-Type": "application/json;charset=UTF-8",
                    "Accept": "application/json, text/plain, */*",
                    "Origin": BASE,
                    "Referer": BASE + "/",
                    "User-Agent": UA,
                    "Cookie": self._cookie_header(),
                }
                self._fast.request("POST", "/ic-web/reserve", body=body, headers=headers)
                r = self._fast.getresponse()
                raw = r.read().decode("utf-8-sig", "replace")
                return json.loads(raw)
            except Exception as e:
                last_err = e
                self.close_fast()
                if attempt == 0:
                    try:
                        self.prepare_fast()
                    except Exception as e2:
                        last_err = e2
                        break
        raise LibError("快速提交失败：%s" % last_err)

    # ---------- 登录 ----------
    def get_user_info(self):
        j = self.get_json("/ic-web/auth/userInfo")
        return j

    def login(self, username: str, password: str):
        addr = self.get_json("/ic-web/auth/address", {
            "finalAddress": BASE + "/",
            "manager": "false",
            "consoleType": "16",
        })
        if addr.get("code") != 0 or not addr.get("data"):
            raise LoginError("获取统一认证地址失败：%s" % addr.get("message"))

        r = self._get(addr["data"])
        page_url = r.geturl()
        html = r.read().decode("utf-8", "replace")
        salt = self._input_value(html, "pwdEncryptSalt")
        execution = self._input_value(html, "execution")
        if salt is None or execution is None:
            raise LoginError("登录页结构变化，未找到加密参数")

        form = urllib.parse.urlencode({
            "username": username,
            "password": encrypt_password(password, salt),
            "captcha": "",
            "lt": "",
            "_eventId": "submit",
            "cllt": "userNameLogin",
            "dllt": "generalLogin",
            "execution": execution,
            "rmShown": "1",
        }).encode("utf-8")

        req = urllib.request.Request(
            page_url, data=form, method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": page_url,
                "Origin": "https://authserver.sdws.edu.cn",
            },
        )
        try:
            resp = self._open(req)
            text = resp.read().decode("utf-8", "replace")
            status = getattr(resp, "status", 200)
        except urllib.error.HTTPError as e:
            resp = e
            text = e.read().decode("utf-8", "replace")
            status = e.code

        if status >= 400 or "authserver.sdws.edu.cn/authserver/login" in resp.geturl():
            tip = self._extract_error(text)
            if "验证码" in tip or "动态码" in tip:
                raise CaptchaError(
                    "登录需要图形验证码（%s）。请先用浏览器在本机登录一次统一认证，"
                    "让账号成为常用设备后再试。" % (tip or "验证码错误")
                )
            raise LoginError(tip or "登录失败（HTTP %s）" % status)

        info = self.get_user_info()
        if info.get("code") != 0:
            raise LoginError(info.get("message") or "登录后校验失败")
        self.user = info.get("data") or {}
        return self.user

    @staticmethod
    def _input_value(html: str, element_id: str):
        """取 <input id=element_id> 的 value，不依赖属性先后顺序/引号样式。"""
        for tag in re.findall(r"<input\b[^>]*>", html, re.I):
            attrs = {}
            for key, dq, sq in re.findall(r"([\w-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", tag):
                attrs[key.lower()] = dq or sq
            if attrs.get("id") == element_id:
                return attrs.get("value", "")
        return None

    @staticmethod
    def _extract_error(html: str) -> str:
        m = re.search(r'id="showErrorTip"[^>]*>(.*?)</span>', html, re.S)
        if m:
            txt = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            if txt:
                return txt
        for kw in ("该账号非常用账号或用户名密码有误", "用户名密码有误",
                   "图形动态码错误", "验证码错误", "账号已被锁定"):
            if kw in html:
                return kw
        return ""

    # ---------- 时间校准 ----------
    def server_offset(self, samples: int = 3) -> float:
        vals = []
        for _ in range(samples):
            t0 = time.time()
            try:
                r = self._get(BASE + "/ic-web/seatMenu")
                r.read()
                t1 = time.time()
                d = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
                vals.append(d + 0.5 - (t0 + t1) / 2)
            except Exception:
                continue
            time.sleep(0.12)
        if vals:
            vals.sort()
            self.offset = vals[len(vals) // 2]
        return self.offset

    def now(self) -> float:
        return time.time() + self.offset

    def server_offset_precise(self):
        """通过 Date 头的整秒跳变校准，误差约几十毫秒。"""
        last = None
        last_mid = None
        for _ in range(30):
            t0 = time.time()
            try:
                r = self._get(BASE + "/ic-web/seatMenu")
                r.read()
            except Exception:
                time.sleep(0.05)
                continue
            t1 = time.time()
            try:
                d = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
            except Exception:
                continue
            mid = (t0 + t1) / 2
            if last is not None and d > last:
                boundary = (last_mid + mid) / 2
                self.offset = d - boundary
                return self.offset
            last, last_mid = d, mid
            time.sleep(0.03)
        return self.server_offset(samples=3)

    # ---------- 座位 ----------
    def seat_menu(self):
        j = self.get_json("/ic-web/seatMenu")
        if j.get("code") != 0:
            raise LibError(j.get("message") or "获取座位区域失败")
        return j.get("data") or []

    def get_seats(self, room_id, date: str, sys_kind: int = SYS_KIND_SEAT):
        j = self.get_json("/ic-web/reserve", {
            "roomIds": room_id,
            "resvDates": date.replace("-", ""),
            "sysKind": sys_kind,
        })
        if j.get("code") == 300:
            raise LoginError("会话已失效，请重新登录")
        if j.get("code") != 0:
            raise LibError(j.get("message") or "获取座位失败")
        return j.get("data") or []

    @staticmethod
    def resv_infos(seat):
        infos = seat.get("resvInfos")
        if infos is None:
            infos = seat.get("resvInfo")
        return infos or []

    @classmethod
    def seat_busy(cls, seat, start_ts: float, end_ts: float) -> bool:
        for info in cls.resv_infos(seat):
            if isinstance(info, (list, tuple)) and len(info) >= 2:
                b, e = _parse_ts(info[0]), _parse_ts(info[1])
            elif isinstance(info, dict):
                status = info.get("resvStatus") or 0
                if status & 128:
                    continue
                b = _parse_ts(info.get("startTime") or info.get("resvBeginTime"))
                e = _parse_ts(info.get("endTime") or info.get("resvEndTime"))
            else:
                continue
            if b is None or e is None:
                continue
            if b < end_ts and e > start_ts:
                return True
        return False

    @classmethod
    def free_segments(cls, seat, day_start_ts: float, day_end_ts: float, min_minutes: int = 60):
        """返回座位在营业时段内的空闲区间 [(start_ts, end_ts)]，过滤掉不足 min_minutes 的碎片。"""
        intervals = []
        for info in cls.resv_infos(seat):
            if isinstance(info, (list, tuple)) and len(info) >= 2:
                b, e = _parse_ts(info[0]), _parse_ts(info[1])
            elif isinstance(info, dict):
                status = info.get("resvStatus") or 0
                if status & 128:
                    continue
                b = _parse_ts(info.get("startTime") or info.get("resvBeginTime"))
                e = _parse_ts(info.get("endTime") or info.get("resvEndTime"))
            else:
                continue
            if b is None or e is None:
                continue
            b = max(b, day_start_ts)
            e = min(e, day_end_ts)
            if b < e:
                intervals.append((b, e))

        intervals.sort()
        merged = []
        for b, e in intervals:
            if merged and b <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((b, e))

        free = []
        cursor = day_start_ts
        for b, e in merged:
            if b > cursor:
                free.append((cursor, b))
            cursor = max(cursor, e)
        if cursor < day_end_ts:
            free.append((cursor, day_end_ts))
        return [(b, e) for b, e in free if (e - b) >= min_minutes * 60]

    def book(self, dev_id, date: str, start: str, end: str, acc_no,
             sys_kind: int = SYS_KIND_SEAT, captcha: str = ""):
        payload = {
            "sysKind": sys_kind,
            "appAccNo": acc_no,
            "memberKind": 1,
            "resvMember": [acc_no],
            "resvBeginTime": "%s %s:00" % (date, start),
            "resvEndTime": "%s %s:00" % (date, end),
            "testName": "",
            "captcha": captcha,
            "resvProperty": 0,
            "resvDev": [dev_id],
            "memo": "",
        }
        return self.post_json("/ic-web/reserve", payload)


def flatten_rooms(menu):
    out = []
    for floor in menu or []:
        for room in floor.get("children") or []:
            out.append({
                "id": room.get("id"),
                "name": room.get("name"),
                "floor": floor.get("name"),
                "total": room.get("totalCount"),
                "remain": room.get("remainCount"),
            })
    return out
