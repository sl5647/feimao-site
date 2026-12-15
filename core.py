"""Core services: SQLite storage, SSRF-safe fetching, payload decoding, local-package builder."""
from __future__ import annotations

import base64
import gzip
import hashlib
import random
import string
import io
import ipaddress
import json
import os
import re
import socket
import sqlite3
import ssl
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "app.db"

DEFAULT_UA = "okhttp/4.9.0"
MAX_BYTES = 8 * 1024 * 1024          # single payload cap
MAX_PACKAGE_BYTES = 40 * 1024 * 1024  # whole local package cap
MAX_PACKAGE_FILES = 30


def _self_hosts() -> set[str]:
    hosts = {"xn--z7x900a.net", "hello.xn--z7x900a.net", "feimao-10f3y4c8.maozi.io"}
    try:
        base = (settings().get("public_base") or "").strip()
    except Exception:
        base = ""
    if base:
        if "://" not in base:
            base = "http://" + base
        h = urlsplit(base).hostname
        if h:
            hosts.add(_idna_host(h).lower().rstrip("."))
    return hosts


def _internal_fetch(parts):
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or host not in _self_hosts():
        return None
    if parts.port not in (None, 80, 443):
        return None
    port = os.environ.get("PORT", "8777")
    path = parts.path or "/"
    query = ("?" + parts.query) if parts.query else ""
    return f"http://127.0.0.1:{port}{path}{query}", parts.netloc

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS presets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, url TEXT NOT NULL, sort INTEGER DEFAULT 0,
  enabled INTEGER DEFAULT 1, hits INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER, ip TEXT, kind TEXT, target TEXT, status TEXT,
  bytes INTEGER, ms INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS admins (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS invites (
  code TEXT PRIMARY KEY, note TEXT, created_by TEXT, created_at INTEGER,
  used_by INTEGER, used_at INTEGER
);
CREATE TABLE IF NOT EXISTS signups (
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, email TEXT UNIQUE,
  pw_hash TEXT, invite TEXT, code TEXT, expires INTEGER, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  created_at INTEGER, last_login INTEGER, disabled INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT, url TEXT,
  created_at INTEGER, status TEXT, sites INTEGER, lives INTEGER, ms INTEGER, checked_at INTEGER
);
CREATE TABLE IF NOT EXISTS aggregates (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, token TEXT UNIQUE,
  name TEXT, link_ids TEXT, config TEXT, created_at INTEGER, built_at INTEGER
);
CREATE TABLE IF NOT EXISTS agg_cache (
  token TEXT, idx INTEGER, config TEXT, built_at INTEGER, PRIMARY KEY(token, idx)
);
CREATE TABLE IF NOT EXISTS health (
  link_id INTEGER PRIMARY KEY, status TEXT, sites INTEGER, lives INTEGER,
  ms INTEGER, checked_at INTEGER
);
CREATE TABLE IF NOT EXISTS nav_cats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, descr TEXT DEFAULT '', color TEXT DEFAULT '#1677ff',
  icon TEXT DEFAULT '', mode TEXT DEFAULT 'link', sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nav_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cat_id INTEGER NOT NULL, title TEXT NOT NULL, descr TEXT DEFAULT '',
  url TEXT DEFAULT '', tag TEXT DEFAULT '', icon TEXT DEFAULT '',
  hits INTEGER DEFAULT 0, sort INTEGER DEFAULT 0
);
"""

DEFAULT_SETTINGS = {
    "site_name": "肥猫",
    "site_sub": "接口解密工具",
    "hero_title": "TVBox 接口解密",
    "hero_sub": "填入接口地址，解密出可读的配置内容。也可以直接粘贴密文。",
    "footer_text": "仅用于接口调试与配置备份",
    "wechat_name": "浮光小站",
    "wechat_qr": "",
    "logo": "/static/img/avatar.jpg",
    "client_ua": DEFAULT_UA,
    "timeout": "25",
    "allow_package": "1",
    "accent": "#f5a524",
    "secret": "feimao",
    "helper_api": "http://www.y456y.com/helper/api.php",
    "helper_enabled": "1",
    "enc_note": "",
    "dec_hint": "",
    "show_footer": "0",
    "enc_hint": "",
    "image_tag": "feimaomm",
    "stat_face": "92",
    "stat_wealth": "76",
    "stat_moral": "88",
    "stat_body": "70",
    "public_base": "",
    "reg_mode": "invite_email",
    "smtp_host": "",
    "smtp_port": "465",
    "smtp_user": "",
    "smtp_pass": "",
    "smtp_from": "",
    "smtp_ssl": "1",
    "ua_split": "1",
    "ua_json": "",
    "ua_json_hello": "",
    "hero_lines": "我决定每天少刷一小时手机。执行方案：把手机放远一点。结果我走过去拿手机，顺便走了两百步——也算运动了。双赢。\n我的理财计划分三步：第一步，不买；第二步，真不买；第三步，实在想买，先放购物车三天。三天后一看，好多东西已经下架了——省钱又省心。\n今年目标：早睡。执行结果：每天十二点准时躺下，然后刷手机到一点。改进方案：把充电器放客厅。人躺床上，手机在客厅充电——它充它的，我睡我的，各得其所。\n内耗就是脑子里开大会，议题是“你到底行不行”。后来我学会了：会可以开，但得限时。给自己五分钟焦虑，时间一到，散会，干活。",
    "announce": "",
    "notice_enabled": "1",
}


ICON_MAP = (
    ("空壳", "link"), ("接口", "link"), ("线路", "link"), ("api", "link"),
    ("下载", "download"), ("软件", "download"), ("app", "download"), ("应用", "download"),
    ("群", "users-group"), ("交流", "users-group"), ("电报", "users-group"), ("社区", "users-group"),
    ("工具", "terminal"), ("教程", "terminal"), ("软件源", "terminal"),
    ("合作", "external-link"), ("定制", "external-link"), ("联系", "external-link"), ("友链", "external-link"),
    ("直播", "sparkles"), ("影视", "sparkles"), ("推荐", "sparkles"),
)

def auto_icon(name: str, icon: str = "") -> str:
    """没配图标时按名称自动选一个内置图标（static/icons/*.svg）。"""
    if icon:
        return "" if icon[:4] == "http" else icon
    low = (name or "").lower()
    for kw, ico in ICON_MAP:
        if kw.lower() in low:
            return ico
    return "sparkles"


# ------------------------------------------------------------------ 用户
def create_user(username: str, password: str) -> int | None:
    from werkzeug.security import generate_password_hash
    con = connect()
    try:
        cur = con.execute(
            "INSERT INTO users(username,pw_hash,created_at) VALUES(?,?,?)",
            (username, generate_password_hash(password), int(time.time())))
        con.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None
    finally:
        con.close()


# ------------------------------------------------------------------ 邀请码
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


# ------------------------------------------------------------------ 用户自填接口
def ul_list(user_id: int) -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM user_links WHERE user_id=? ORDER BY id", (user_id,))]
    con.close()
    return rows


def ul_add(user_id: int, pairs: list) -> tuple:
    """pairs: [(name 或 None, url)]，返回 (新增数, 重复数)。"""
    con = connect()
    added = skipped = 0
    for nm, u in pairs:
        u = (u or "").strip()
        if not u.lower().startswith("http"):
            continue
        if con.execute("SELECT 1 FROM user_links WHERE user_id=? AND url=?", (user_id, u)).fetchone():
            skipped += 1
            continue
        host = u.split("//", 1)[-1].split("/")[0] or "自定义"
        title = (nm or "").replace("\t", " ").strip()[:40] or host
        con.execute("INSERT INTO user_links(user_id,title,url,created_at) VALUES(?,?,?,?)",
                    (user_id, title, u, int(time.time())))
        added += 1
    con.commit()
    con.close()
    return added, skipped


def ul_delete(user_id: int, uid: int) -> None:
    con = connect()
    con.execute("DELETE FROM user_links WHERE id=? AND user_id=?", (uid, user_id))
    con.commit()
    con.close()


def ul_get(user_id: int, uid: int) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM user_links WHERE id=? AND user_id=?", (uid, user_id)).fetchone()
    con.close()
    return dict(row) if row else None


def ul_save_health(uid: int, status: str, sites: int, lives: int, ms: int) -> None:
    con = connect()
    con.execute("UPDATE user_links SET status=?, sites=?, lives=?, ms=?, checked_at=? WHERE id=?",
                (status, sites, lives, ms, int(time.time()), uid))
    con.commit()
    con.close()


def ul_test(user_id: int, uid: int, cfg: dict) -> dict:
    row = ul_get(user_id, uid)
    if not row:
        return {"id": uid, "status": "fail", "error": "不存在"}
    fast = dict(cfg)
    fast["timeout"] = min(int(cfg.get("timeout") or 25), 12)
    t0 = time.time()
    try:
        data = parse_target(row["url"], None, fast)
        ms = int((time.time() - t0) * 1000)
        sites = data["meta"].get("sites", 0)
        lives = data["meta"].get("lives", 0)
        ul_save_health(uid, "ok", sites, lives, ms)
        return {"id": uid, "title": row["title"], "status": "ok", "sites": sites, "lives": lives, "ms": ms}
    except Exception as e:  # noqa: BLE001
        ms = int((time.time() - t0) * 1000)
        ul_save_health(uid, "fail", 0, 0, ms)
        return {"id": uid, "title": row["title"], "status": "fail", "sites": 0, "lives": 0, "ms": ms,
                "error": "失败"}


def invite_gen(n: int = 10) -> str:
    import secrets
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def invite_create(count: int = 1, note: str = "", by: str = "admin") -> list:
    con = connect()
    out = []
    for _ in range(max(1, min(count, 50))):
        for _try in range(5):
            code = invite_gen()
            try:
                con.execute("INSERT INTO invites(code,note,created_by,created_at) VALUES(?,?,?,?)",
                            (code, note, by, int(time.time())))
                out.append(code)
                break
            except sqlite3.IntegrityError:
                continue
    con.commit()
    con.close()
    return out


def invite_list() -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT i.*, u.username used_name FROM invites i LEFT JOIN users u ON u.id=i.used_by "
        "ORDER BY i.created_at DESC, i.code")]
    con.close()
    return rows


def invite_get(code: str) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM invites WHERE code=?", (code.strip().upper(),)).fetchone()
    con.close()
    return dict(row) if row else None


def invite_use(code: str, user_id: int) -> None:
    con = connect()
    con.execute("UPDATE invites SET used_by=?, used_at=? WHERE code=? AND used_by IS NULL",
                (user_id, int(time.time()), code.strip().upper()))
    con.commit()
    con.close()


def invite_delete(code: str) -> None:
    con = connect()
    con.execute("DELETE FROM invites WHERE code=?", (code,))
    con.commit()
    con.close()


def invite_stats() -> dict:
    con = connect()
    total = con.execute("SELECT COUNT(*) c FROM invites").fetchone()["c"]
    used = con.execute("SELECT COUNT(*) c FROM invites WHERE used_by IS NOT NULL").fetchone()["c"]
    con.close()
    return {"total": total, "used": used, "free": total - used}


# ------------------------------------------------------------------ 待验证注册
def signup_start(username: str, email: str, pw_hash: str, invite: str, code: str, ttl: int = 900) -> None:
    con = connect()
    con.execute("DELETE FROM signups WHERE email=?", (email,))
    con.execute("INSERT INTO signups(username,email,pw_hash,invite,code,expires,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (username, email, pw_hash, invite, code, int(time.time()) + ttl, int(time.time())))
    con.commit()
    con.close()


def signup_get(email: str) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM signups WHERE email=?", (email,)).fetchone()
    con.close()
    return dict(row) if row else None


def signup_delete(email: str) -> None:
    con = connect()
    con.execute("DELETE FROM signups WHERE email=?", (email,))
    con.commit()
    con.close()


def email_ready(cfg: dict) -> bool:
    return bool((cfg.get("smtp_host") or "").strip() and (cfg.get("smtp_user") or "").strip())


def send_mail(cfg: dict, to: str, subject: str, body: str) -> None:
    """用配置的 SMTP 发信；失败抛 RuntimeError。"""
    import smtplib
    from email.mime.text import MIMEText
    from email.header import Header
    from email.utils import formataddr

    host = (cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 465)
    user = (cfg.get("smtp_user") or "").strip()
    pwd = cfg.get("smtp_pass") or ""
    sender = (cfg.get("smtp_from") or "").strip() or user
    use_ssl = str(cfg.get("smtp_ssl") or "1") == "1"
    if not host or not user:
        raise RuntimeError("邮件服务未配置，请联系管理员")

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header(cfg.get("site_name") or "站点", "utf-8")), sender))
    msg["To"] = to
    try:
        if use_ssl:
            srv = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            srv = smtplib.SMTP(host, port, timeout=20)
            srv.starttls()
        with srv:
            srv.login(user, pwd)
            srv.sendmail(sender, [to], msg.as_string())
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"发送失败：{e.__class__.__name__} {e}") from e


def verify_user(username: str, password: str) -> dict | None:
    from werkzeug.security import check_password_hash
    con = connect()
    row = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row and not row["disabled"] and check_password_hash(row["pw_hash"], password):
        con.execute("UPDATE users SET last_login=? WHERE id=?", (int(time.time()), row["id"]))
        con.commit()
        con.close()
        return {"id": row["id"], "username": row["username"]}
    con.close()
    return None


def get_user(uid: int) -> dict | None:
    con = connect()
    row = con.execute("SELECT id,username,created_at,last_login FROM users WHERE id=?", (uid,)).fetchone()
    con.close()
    return dict(row) if row else None


# ------------------------------------------------------------------ 聚合接口
def agg_new_token() -> str:
    import secrets
    return secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12]


def agg_create(user_id: int, name: str, link_ids: list, extra_urls: list | None = None) -> str:
    token = agg_new_token()
    con = connect()
    con.execute(
        "INSERT INTO aggregates(user_id,token,name,link_ids,extra_urls,created_at) VALUES(?,?,?,?,?,?)",
        (user_id, token, name, ",".join(str(i) for i in link_ids),
         "\n".join(extra_urls or []), int(time.time())))
    con.commit()
    con.close()
    return token


def agg_list(user_id: int) -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT id,token,name,link_ids,extra_urls,built_at FROM aggregates WHERE user_id=? ORDER BY id DESC",
        (user_id,))]
    con.close()
    return rows


def agg_delete(user_id: int, agg_id: int) -> None:
    con = connect()
    con.execute("DELETE FROM aggregates WHERE id=? AND user_id=?", (agg_id, user_id))
    con.commit()
    con.close()


def agg_links(link_ids: list) -> list:
    if not link_ids:
        return []
    con = connect()
    ph = ",".join("?" * len(link_ids))
    rows = con.execute(f"SELECT id,title,url,tag FROM nav_links WHERE id IN ({ph})", link_ids).fetchall()
    con.close()
    order = {int(i): n for n, i in enumerate(link_ids)}
    return sorted([dict(r) for r in rows], key=lambda r: order.get(r["id"], 999))


def agg_items(row: dict) -> list:
    """把一条聚合记录拆成 [{name,url}]，顺序与创建时一致。"""
    ids = [int(x) for x in (row.get("link_ids") or "").split(",") if x.isdigit()]
    links = agg_links(ids)
    items = [{"name": l["title"], "url": l["url"]} for l in links if (l["url"] or "").startswith("http")]
    for line in (row.get("extra_urls") or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        nm, u = (line.split("\t", 1) if "\t" in line else ("", line))
        u = u.strip()
        if not u.startswith("http"):
            continue
        host = u.split("//", 1)[-1].split("/")[0] or "自定义"
        items.append({"name": (nm.strip() or host), "url": u})
    return items


def ascii_base(base: str) -> str:
    """把中文域名转成 punycode，保证壳子能正常请求。"""
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(base)
        host = parts.hostname or ""
        if host and not host.isascii():
            netloc = host.encode("idna").decode()
            if parts.port:
                netloc += ":%d" % parts.port
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:  # noqa: BLE001
        pass
    return base


def agg_depot(token: str, base: str, items: list) -> dict:
    """影視TV Depot 格式：顶层 urls 列表，App 登记后加载第一项。"""
    return {"urls": [{"name": it["name"], "url": ascii_base(it["url"])}
                     for it in items if it["url"].startswith("http")]}


def agg_cache_get(token: str, idx: int) -> str | None:
    con = connect()
    row = con.execute("SELECT config FROM agg_cache WHERE token=? AND idx=?", (token, idx)).fetchone()
    con.close()
    return row["config"] if row else None


def agg_cache_put(token: str, idx: int, text: str) -> None:
    con = connect()
    con.execute("INSERT OR REPLACE INTO agg_cache(token,idx,config,built_at) VALUES(?,?,?,?)",
                (token, idx, text, int(time.time())))
    con.commit()
    con.close()


def agg_cache_drop(token: str) -> None:
    con = connect()
    con.execute("DELETE FROM agg_cache WHERE token=?", (token,))
    con.commit()
    con.close()


def agg_item_config(url: str, cfg: dict) -> dict:
    """取单条线路的配置（已解密）。"""
    return parse_target(url, None, cfg)


def health_map() -> dict:
    con = connect()
    rows = {r["link_id"]: dict(r) for r in con.execute("SELECT * FROM health")}
    con.close()
    return rows


def health_save(link_id: int, status: str, sites: int, lives: int, ms: int) -> None:
    con = connect()
    con.execute("INSERT OR REPLACE INTO health(link_id,status,sites,lives,ms,checked_at) VALUES(?,?,?,?,?,?)",
                (link_id, status, sites, lives, ms, int(time.time())))
    con.commit()
    con.close()


def health_refresh(links: list, cfg: dict, timeout: int = 25) -> list:
    """并发测速，结果写回 health 表。"""
    from concurrent.futures import ThreadPoolExecutor

    fast = dict(cfg)
    fast["timeout"] = min(int(cfg.get("timeout") or 25), 12)

    def one(l):
        t0 = time.time()
        try:
            data = parse_target(l["url"], None, fast)
            return (l, "ok", data["meta"].get("sites", 0), data["meta"].get("lives", 0),
                    int((time.time() - t0) * 1000), "")
        except Exception as e:  # noqa: BLE001
            return (l, "fail", 0, 0, int((time.time() - t0) * 1000),
                    "%s" % e.__class__.__name__)

    out = []
    if not links:
        return out
    with ThreadPoolExecutor(max_workers=max(1, min(6, len(links)))) as pool:
        results = list(pool.map(one, links))
    for l, status, sites, lives, ms, err in results:
        health_save(l["id"], status, sites, lives, ms)
        row = {"id": l["id"], "title": l["title"], "status": status,
               "sites": sites, "lives": lives, "ms": ms}
        if err:
            row["error"] = err
        out.append(row)
    return out


def ul_list(user_id: int) -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM user_links WHERE user_id=? ORDER BY id", (user_id,))]
    con.close()
    return rows


def ul_add(user_id: int, pairs: list) -> tuple:
    """pairs: [(name 或 None, url)]，返回 (新增数, 重复数)。"""
    con = connect()
    added = skipped = 0
    for nm, u in pairs:
        u = (u or "").strip()
        if not u.lower().startswith("http"):
            continue
        if con.execute("SELECT 1 FROM user_links WHERE user_id=? AND url=?", (user_id, u)).fetchone():
            skipped += 1
            continue
        host = u.split("//", 1)[-1].split("/")[0] or "自定义"
        title = (nm or "").replace("\t", " ").strip()[:40] or host
        con.execute("INSERT INTO user_links(user_id,title,url,created_at) VALUES(?,?,?,?)",
                    (user_id, title, u, int(time.time())))
        added += 1
    con.commit()
    con.close()
    return added, skipped


def ul_delete(user_id: int, uid: int) -> None:
    con = connect()
    con.execute("DELETE FROM user_links WHERE id=? AND user_id=?", (uid, user_id))
    con.commit()
    con.close()


def ul_get(user_id: int, uid: int) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM user_links WHERE id=? AND user_id=?", (uid, user_id)).fetchone()
    con.close()
    return dict(row) if row else None


def ul_save_health(uid: int, status: str, sites: int, lives: int, ms: int) -> None:
    con = connect()
    con.execute("UPDATE user_links SET status=?, sites=?, lives=?, ms=?, checked_at=? WHERE id=?",
                (status, sites, lives, ms, int(time.time()), uid))
    con.commit()
    con.close()


def ul_test(user_id: int, uid: int, cfg: dict) -> dict:
    row = ul_get(user_id, uid)
    if not row:
        return {"id": uid, "status": "fail", "error": "不存在"}
    fast = dict(cfg)
    fast["timeout"] = min(int(cfg.get("timeout") or 25), 12)
    t0 = time.time()
    try:
        data = parse_target(row["url"], None, fast)
        ms = int((time.time() - t0) * 1000)
        sites = data["meta"].get("sites", 0)
        lives = data["meta"].get("lives", 0)
        ul_save_health(uid, "ok", sites, lives, ms)
        return {"id": uid, "title": row["title"], "status": "ok", "sites": sites, "lives": lives, "ms": ms}
    except Exception as e:  # noqa: BLE001
        ms = int((time.time() - t0) * 1000)
        ul_save_health(uid, "fail", 0, 0, ms)
        return {"id": uid, "title": row["title"], "status": "fail", "sites": 0, "lives": 0, "ms": ms,
                "error": "失败"}


def invite_gen(n: int = 10) -> str:
    import secrets
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def invite_create(count: int = 1, note: str = "", by: str = "admin") -> list:
    con = connect()
    out = []
    for _ in range(max(1, min(count, 50))):
        for _try in range(5):
            code = invite_gen()
            try:
                con.execute("INSERT INTO invites(code,note,created_by,created_at) VALUES(?,?,?,?)",
                            (code, note, by, int(time.time())))
                out.append(code)
                break
            except sqlite3.IntegrityError:
                continue
    con.commit()
    con.close()
    return out


def invite_list() -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT i.*, u.username used_name FROM invites i LEFT JOIN users u ON u.id=i.used_by "
        "ORDER BY i.created_at DESC, i.code")]
    con.close()
    return rows


def invite_get(code: str) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM invites WHERE code=?", (code.strip().upper(),)).fetchone()
    con.close()
    return dict(row) if row else None


def invite_use(code: str, user_id: int) -> None:
    con = connect()
    con.execute("UPDATE invites SET used_by=?, used_at=? WHERE code=? AND used_by IS NULL",
                (user_id, int(time.time()), code.strip().upper()))
    con.commit()
    con.close()


def invite_delete(code: str) -> None:
    con = connect()
    con.execute("DELETE FROM invites WHERE code=?", (code,))
    con.commit()
    con.close()


def invite_stats() -> dict:
    con = connect()
    total = con.execute("SELECT COUNT(*) c FROM invites").fetchone()["c"]
    used = con.execute("SELECT COUNT(*) c FROM invites WHERE used_by IS NOT NULL").fetchone()["c"]
    con.close()
    return {"total": total, "used": used, "free": total - used}


# ------------------------------------------------------------------ 待验证注册
def signup_start(username: str, email: str, pw_hash: str, invite: str, code: str, ttl: int = 900) -> None:
    con = connect()
    con.execute("DELETE FROM signups WHERE email=?", (email,))
    con.execute("INSERT INTO signups(username,email,pw_hash,invite,code,expires,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (username, email, pw_hash, invite, code, int(time.time()) + ttl, int(time.time())))
    con.commit()
    con.close()


def signup_get(email: str) -> dict | None:
    con = connect()
    row = con.execute("SELECT * FROM signups WHERE email=?", (email,)).fetchone()
    con.close()
    return dict(row) if row else None


def signup_delete(email: str) -> None:
    con = connect()
    con.execute("DELETE FROM signups WHERE email=?", (email,))
    con.commit()
    con.close()


def email_ready(cfg: dict) -> bool:
    return bool((cfg.get("smtp_host") or "").strip() and (cfg.get("smtp_user") or "").strip())


def send_mail(cfg: dict, to: str, subject: str, body: str) -> None:
    """用配置的 SMTP 发信；失败抛 RuntimeError。"""
    import smtplib
    from email.mime.text import MIMEText
    from email.header import Header
    from email.utils import formataddr

    host = (cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 465)
    user = (cfg.get("smtp_user") or "").strip()
    pwd = cfg.get("smtp_pass") or ""
    sender = (cfg.get("smtp_from") or "").strip() or user
    use_ssl = str(cfg.get("smtp_ssl") or "1") == "1"
    if not host or not user:
        raise RuntimeError("邮件服务未配置，请联系管理员")

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header(cfg.get("site_name") or "站点", "utf-8")), sender))
    msg["To"] = to
    try:
        if use_ssl:
            srv = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            srv = smtplib.SMTP(host, port, timeout=20)
            srv.starttls()
        with srv:
            srv.login(user, pwd)
            srv.sendmail(sender, [to], msg.as_string())
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"发送失败：{e.__class__.__name__} {e}") from e


def verify_user(username: str, password: str) -> dict | None:
    from werkzeug.security import check_password_hash
    con = connect()
    row = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if row and not row["disabled"] and check_password_hash(row["pw_hash"], password):
        con.execute("UPDATE users SET last_login=? WHERE id=?", (int(time.time()), row["id"]))
        con.commit()
        con.close()
        return {"id": row["id"], "username": row["username"]}
    con.close()
    return None


def get_user(uid: int) -> dict | None:
    con = connect()
    row = con.execute("SELECT id,username,created_at,last_login FROM users WHERE id=?", (uid,)).fetchone()
    con.close()
    return dict(row) if row else None


# ------------------------------------------------------------------ 聚合接口
def agg_new_token() -> str:
    import secrets
    return secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12]


def agg_create(user_id: int, name: str, link_ids: list, extra_urls: list | None = None) -> str:
    token = agg_new_token()
    con = connect()
    con.execute(
        "INSERT INTO aggregates(user_id,token,name,link_ids,extra_urls,created_at) VALUES(?,?,?,?,?,?)",
        (user_id, token, name, ",".join(str(i) for i in link_ids),
         "\n".join(extra_urls or []), int(time.time())))
    con.commit()
    con.close()
    return token


def agg_list(user_id: int) -> list:
    con = connect()
    rows = [dict(r) for r in con.execute(
        "SELECT id,token,name,link_ids,extra_urls,built_at FROM aggregates WHERE user_id=? ORDER BY id DESC",
        (user_id,))]
    con.close()
    return rows


def agg_delete(user_id: int, agg_id: int) -> None:
    con = connect()
    con.execute("DELETE FROM aggregates WHERE id=? AND user_id=?", (agg_id, user_id))
    con.commit()
    con.close()


def agg_links(link_ids: list) -> list:
    if not link_ids:
        return []
    con = connect()
    ph = ",".join("?" * len(link_ids))
    rows = con.execute(f"SELECT id,title,url,tag FROM nav_links WHERE id IN ({ph})", link_ids).fetchall()
    con.close()
    order = {int(i): n for n, i in enumerate(link_ids)}
    return sorted([dict(r) for r in rows], key=lambda r: order.get(r["id"], 999))


def agg_items(row: dict) -> list:
    """把一条聚合记录拆成 [{name,url}]，顺序与创建时一致。"""
    ids = [int(x) for x in (row.get("link_ids") or "").split(",") if x.isdigit()]
    links = agg_links(ids)
    items = [{"name": l["title"], "url": l["url"]} for l in links if (l["url"] or "").startswith("http")]
    for line in (row.get("extra_urls") or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        nm, u = (line.split("\t", 1) if "\t" in line else ("", line))
        u = u.strip()
        if not u.startswith("http"):
            continue
        host = u.split("//", 1)[-1].split("/")[0] or "自定义"
        items.append({"name": (nm.strip() or host), "url": u})
    return items


def ascii_base(base: str) -> str:
    """把中文域名转成 punycode，保证壳子能正常请求。"""
    from urllib.parse import urlsplit, urlunsplit
    try:
        parts = urlsplit(base)
        host = parts.hostname or ""
        if host and not host.isascii():
            netloc = host.encode("idna").decode()
            if parts.port:
                netloc += ":%d" % parts.port
            return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:  # noqa: BLE001
        pass
    return base


def agg_depot(token: str, base: str, items: list) -> dict:
    """影視TV Depot 格式：顶层 urls 列表，App 登记后加载第一项。"""
    return {"urls": [{"name": it["name"], "url": ascii_base(it["url"])}
                     for it in items if it["url"].startswith("http")]}


def agg_cache_get(token: str, idx: int) -> str | None:
    con = connect()
    row = con.execute("SELECT config FROM agg_cache WHERE token=? AND idx=?", (token, idx)).fetchone()
    con.close()
    return row["config"] if row else None


def agg_cache_put(token: str, idx: int, text: str) -> None:
    con = connect()
    con.execute("INSERT OR REPLACE INTO agg_cache(token,idx,config,built_at) VALUES(?,?,?,?)",
                (token, idx, text, int(time.time())))
    con.commit()
    con.close()


def agg_cache_drop(token: str) -> None:
    con = connect()
    con.execute("DELETE FROM agg_cache WHERE token=?", (token,))
    con.commit()
    con.close()


def agg_item_config(url: str, cfg: dict) -> dict:
    """取单条线路的配置（已解密）。"""
    return parse_target(url, None, cfg)


def health_map() -> dict:
    con = connect()
    rows = {r["link_id"]: dict(r) for r in con.execute("SELECT * FROM health")}
    con.close()
    return rows


def health_save(link_id: int, status: str, sites: int, lives: int, ms: int) -> None:
    con = connect()
    con.execute("INSERT OR REPLACE INTO health(link_id,status,sites,lives,ms,checked_at) VALUES(?,?,?,?,?,?)",
                (link_id, status, sites, lives, ms, int(time.time())))
    con.commit()
    con.close()


def health_refresh(links: list, cfg: dict, timeout: int = 25) -> list:
    out = []
    for l in links:
        t0 = time.time()
        try:
            data = parse_target(l["url"], None, cfg)
            ms = int((time.time() - t0) * 1000)
            m = data["meta"]
            health_save(l["id"], "ok", m.get("sites", 0), m.get("lives", 0), ms)
            out.append({"id": l["id"], "title": l["title"], "status": "ok",
                        "sites": m.get("sites", 0), "lives": m.get("lives", 0), "ms": ms})
        except Exception as e:  # noqa: BLE001
            ms = int((time.time() - t0) * 1000)
            health_save(l["id"], "fail", 0, 0, ms)
            out.append({"id": l["id"], "title": l["title"], "status": "fail",
                        "sites": 0, "lives": 0, "ms": ms, "error": f"{e.__class__.__name__}: {e}"[:80]})
    return out



def seed_nav(con) -> None:
    """导航站初始数据（首次建库写入，之后不再覆盖）。"""
    if con.execute("SELECT COUNT(*) FROM nav_cats").fetchone()[0]:
        return
    for ci, cat in enumerate(NAV_SEED):
        cur = con.execute(
            "INSERT INTO nav_cats(name,descr,color,icon,mode,sort) VALUES(?,?,?,?,?,?)",
            (cat["name"], cat.get("desc", ""), cat.get("color", "#1677ff"),
             cat.get("icon", ""), cat.get("mode", "link"), ci))
        cat_id = cur.lastrowid
        for li, link in enumerate(cat.get("links", [])):
            con.execute(
                "INSERT INTO nav_links(cat_id,title,descr,url,tag,sort) VALUES(?,?,?,?,?,?)",
                (cat_id, link["title"], link.get("desc", ""), link.get("url", ""),
                 link.get("tag", ""), li))
    con.commit()


def nav_data() -> list:
    con = connect()
    cats = [dict(r) for r in con.execute(
        "SELECT id,name,descr,color,icon,mode FROM nav_cats ORDER BY sort,id")]
    for c in cats:
        c["ico"] = auto_icon(c["name"], c.get("icon", ""))
        c["links"] = [dict(r) for r in con.execute(
            "SELECT id,title,descr,url,tag,icon,hits,sort FROM nav_links WHERE cat_id=? ORDER BY sort,id",
            (c["id"],))]
    con.close()
    return cats


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db(seed_admin: tuple[str, str] | None = None) -> None:
    con = connect()
    con.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    if seed_admin and not con.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
        from werkzeug.security import generate_password_hash
        con.execute("INSERT INTO admins(username,pw_hash,created_at) VALUES(?,?,?)",
                    (seed_admin[0], generate_password_hash(seed_admin[1]), int(time.time())))
    for table, col, decl in (("nav_cats", "mode", "TEXT DEFAULT 'link'"),
                             ("nav_links", "icon", "TEXT DEFAULT ''"),
                             ("nav_links", "hits", "INTEGER DEFAULT 0"),
                             ("nav_links", "sort", "INTEGER DEFAULT 0"),
                             ("aggregates", "extra_urls", "TEXT")):
        try:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass
    if not con.execute("SELECT 1 FROM settings WHERE key='nav_tool_link_migrated'").fetchone():
        con.execute("UPDATE nav_links SET url='/tool', descr='本站接口解密与下载工具' "
                    "WHERE url LIKE '%y456y.com/helper%'")
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('nav_tool_link_migrated','1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='nav_mode_migrated'").fetchone():
        con.execute("UPDATE nav_cats SET mode='copy' WHERE name LIKE '%空壳%'")
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('nav_mode_migrated','1')")
    seed_nav(con)
    if not con.execute("SELECT 1 FROM presets LIMIT 1").fetchone():
        for i, (name, url) in enumerate(SEED_PRESETS):
            con.execute("INSERT INTO presets(name,url,sort,enabled) VALUES(?,?,?,1)",
                        (name, url, i))
    con.commit()
    con.close()


NAV_SEED = [
    {
        "name": "空壳接口",
        "desc": "复制下方地址到空壳软件配置中即可使用",
        "color": "#088c1e",
        "icon": "",
        "links": [
            {"title": "摸鱼主用一", "desc": "摸鱼主用接口地址", "url": "http://www.y456y.com", "tag": "主用"},
            {"title": "摸鱼主用二", "desc": "摸鱼主用接口地址", "url": "http://fish.y456y.com", "tag": "主用"},
            {"title": "摸鱼备用一", "desc": "摸鱼备用接口地址", "url": "http://\u6211\u4e0d\u662f.\u6478\u9c7c\u513f.top", "tag": "备用"},
            {"title": "摸鱼备用二", "desc": "摸鱼备用接口地址", "url": "http://\u6211\u4e0d\u662f.\u5c0f\u4e0d\u70b9.com", "tag": "小不点"},
            {"title": "摸鱼备用三", "desc": "", "url": "http://\u6211\u4e0d\u662f.\u6478\u9c7c\u513f.cc", "tag": "凯速"},
            {"title": "小虎斑接口", "desc": "小虎斑主用接口", "url": "http://hb.\u5c0f\u864e\u6591.site:25252/\u4ec5\u4f9b\u6d4b\u8bd5/", "tag": "小虎斑"},
        ],
    },
    {
        "name": "软件下载",
        "desc": "配套推荐软件下载地址",
        "color": "#5684f0",
        "icon": "",
        "links": [
            {"title": "潇洒资源（夸克）", "desc": "空壳软件推荐", "url": "https://pan.quark.cn/s/969cc97687d3", "tag": "潇洒"},
            {"title": "奇奇资源", "desc": "Box资源下载链接", "url": "http://a.qiqiv.cn/tvbox.php", "tag": "奇奇"},
            {"title": "WebHomeTV", "desc": "基于FongMi二次开发，增强了 WebHome 自定义首页、App Native SDK、网盘链接检测 和 Nostr推荐首页", "url": "https://github.com/fish2018/webhtv/releases", "tag": "fish2018"},
            {"title": "peekpili", "desc": "多平台空壳软件", "url": "https://github.com/ingriddaleusag-dotcom/PickTV/releases", "tag": "懒羊羊"},
            {"title": "FongMi/TV", "desc": "CatVod Android TV + 手机壳", "url": "https://github.com/FongMi/TV", "tag": "蜂蜜影视"},
            {"title": "TVBoxOS", "desc": "TVBoxOS 系安卓壳，很多后续变体从它衍生或参考。现在仍可访问源码。", "url": "https://github.com/q215613905/TVBoxOS", "tag": "白壳"},
        ],
    },
    {
        "name": "交流群组",
        "desc": "摸鱼分享交流群，来交个朋友吧",
        "color": "#041a86",
        "icon": "",
        "links": [
            {"title": "摸鱼是门艺术 我是米开朗基摸", "desc": "摸鱼分享交流群，来交个朋友吧", "url": "https://t.me/moyuer666", "tag": "电报"},
        ],
    },
    {
        "name": "相关工具",
        "desc": "壳子相关工具推荐",
        "color": "#d49711",
        "icon": "",
        "links": [
            {"title": "接口解密工具", "desc": "摸鱼接口解密、本地包下载工具", "url": "http://www.y456y.com/helper", "tag": "解密"},
            {"title": "应用广场", "desc": "收集适配APP，分享广场", "url": "https://app.moyu666666.top", "tag": "Fish"},
        ],
    },
    {
        "name": "合作定制",
        "desc": "定制网站，合作洽谈",
        "color": "#1f8da8",
        "icon": "",
        "links": [
            {"title": "东方AI导航", "desc": "朋友的项目，在线使用免费网站公益AI导航", "url": "https://flowus.cn/dongfang/share/3fd6305e-5531-43de-956e-01e82b65e976", "tag": "东方"},
            {"title": "搞机朱师傅", "desc": "专业刷机，玩盒子，玩各类小主机", "url": "https://www.zhushifu.cn", "tag": "朱师傅"},
        ],
    },
]


SEED_PRESETS = [
    ("摸鱼线路", "http://www.y456y.com"),
    ("小虎斑", "http://hb.小虎斑.site:25252/仅供测试/"),
    ("潇洒", "https://9877.kstore.space/sun.json"),
    ("饭太硬", "http://www.饭太硬.net/tv"),
]


def settings() -> dict:
    con = connect()
    rows = con.execute("SELECT key,value FROM settings").fetchall()
    con.close()
    out = dict(DEFAULT_SETTINGS)
    out.update({r["key"]: r["value"] for r in rows})
    return out


def save_settings(items: dict) -> None:
    con = connect()
    for k, v in items.items():
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v)))
    con.commit()
    con.close()


def log(kind: str, ip: str, target: str, status: str, nbytes: int = 0,
        ms: int = 0, note: str = "") -> None:
    con = connect()
    con.execute("INSERT INTO logs(ts,ip,kind,target,status,bytes,ms,note) VALUES(?,?,?,?,?,?,?,?)",
                (int(time.time()), ip, kind, target[:500], status, nbytes, ms, note[:500]))
    con.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 800)")
    con.commit()
    con.close()


# --------------------------------------------------------------------------- SSRF guard
_PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16",
    "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
)]


class FetchError(Exception):
    pass


def _idna_host(host: str) -> str:
    try:
        host.encode("ascii")
        return host
    except UnicodeEncodeError:
        return host.encode("idna").decode("ascii")


def normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise FetchError("地址为空")
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        raise FetchError("只支持 http / https 地址")
    if not parts.hostname:
        raise FetchError("地址里没有主机名")
    host = _idna_host(parts.hostname)
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    if parts.username or parts.password:
        raise FetchError("地址里不允许带账号密码")
    path = quote(parts.path, safe="/%")
    query = quote(parts.query, safe="=&%?+")
    return parts._replace(netloc=netloc, path=path, query=query).geturl()


def pretty_url(url: str) -> str:
    """把 xn-- 域名还原成中文，用于展示（保存和请求仍用 punycode）。"""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if "xn--" in host:
            host = host.encode("ascii").decode("idna")
        netloc = host if parts.port is None else f"{host}:{parts.port}"
        return parts._replace(netloc=netloc).geturl()
    except Exception:
        return url


def assert_public(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise FetchError(f"域名解析失败：{host}") from e
    for info in infos:
        ip = info[4][0]
        try:
            addr = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            raise FetchError("地址解析异常")
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if any(addr in net for net in _PRIVATE_NETS) or addr.is_private or addr.is_loopback:
            raise FetchError("不允许访问内网或保留 IP 地址")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_CTX = ssl.create_default_context()
_CTX_LAX = ssl._create_unverified_context()  # noqa: SLF001  (some interfaces ship expired certs)
_OPENER = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=_CTX))
_OPENER_LAX = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=_CTX_LAX))
_ATTEMPTS = ((_OPENER, True), (_OPENER_LAX, False))


def http_get(url: str, ua: str, timeout: int, limit: int = MAX_BYTES) -> tuple[bytes, str, str]:
    """GET with manual redirects; every hop is SSRF-checked. Returns (body, content_type, final_url)."""
    current = normalize_url(url)
    for _ in range(6):
        parts = urlsplit(current)
        internal = _internal_fetch(parts)
        headers = {
            "User-Agent": ua,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        attempts = _ATTEMPTS
        if internal:
            request_url, host_header = internal
            headers["Host"] = host_header
            attempts = ((urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({})), True),)
        else:
            assert_public(parts.hostname)
            request_url = current
        req = urllib.request.Request(request_url, headers=headers)
        for opener, verify in attempts:
            try:
                resp = opener.open(req, timeout=timeout)
                break
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location") or ""
                    if not loc:
                        raise FetchError("跳转缺少目的地址") from e
                    current = urljoin(current, loc)
                    resp = None
                    break
                raise FetchError(f"目标返回 HTTP {e.code}") from e
            except ssl.SSLError as e:
                if not verify:
                    raise FetchError(f"TLS 握手失败：{getattr(e, 'reason', e)}") from e
                continue  # retry once without certificate verification
            except urllib.error.URLError as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, ssl.SSLError) and verify:
                    continue  # 证书链不完整 / 过期，降级重试一次
                raise FetchError(f"网络请求失败：{reason}") from e
            except (TimeoutError, socket.timeout) as e:
                raise FetchError("请求超时") from e
        if resp is None:  # redirected
            continue

        ctype = resp.headers.get("Content-Type", "")
        buf = bytearray()
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > limit:
                    raise FetchError(f"内容超过 {limit // 1048576} MB 限制")
        finally:
            resp.close()
        body = bytes(buf)
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        if "gzip" in enc and body[:2] == b"\x1f\x8b":
            try:
                body = gzip.decompress(body)
            except Exception:  # noqa: BLE001
                pass
        return body, ctype, current
    raise FetchError("跳转次数过多")


# --------------------------------------------------------------------------- decoding
def _try_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def _looks_b64(text: str) -> bool:
    t = re.sub(r"\s+", "", text)
    return bool(t) and re.fullmatch(r"[A-Za-z0-9+/=_-]{8,}", t) is not None


def _b64decode(text: str) -> bytes | None:
    t = re.sub(r"[^A-Za-z0-9+/=_-]", "", text)
    t = t.rstrip("=")
    t += "=" * (-len(t) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return decoder(t)
        except Exception:
            continue
    return None


def _image_tail(raw: bytes) -> tuple[bytes, str]:
    """配置经常被塞在图片尾部：PNG 的 IEND 之后 / JPEG 的 EOI 之后。"""
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        i = raw.rfind(b"IEND")
        if i > 0:
            return raw[i + 8:], "png"
    elif raw[:2] == b"\xff\xd8":
        i = raw.rfind(b"\xff\xd9")
        if i > 0:
            return raw[i + 2:], "jpeg"
    elif raw[:6] in (b"GIF87a", b"GIF89a"):
        i = raw.rfind(b"\x3b")
        if i > 0:
            return raw[i + 1:], "gif"
    return b"", ""


def _strip_prefix(raw: bytes) -> bytes:
    """去掉图片尾部载荷前的那串标记（形如 'ZZK2eELQEi**'）。"""
    head = raw[:64]
    if b"**" in head:
        return raw.split(b"**", 1)[1]
    return raw


def _decode_any(raw: bytes, depth: int = 0) -> tuple[dict | None, str]:
    if not raw or depth > 3:
        return None, ""

    # 0. $#key#$ + Base64(AES) 这种自定义格式
    if raw[:2] == b"$#":
        obj = decrypt_tagged(raw.decode("latin-1"), "")
        if obj:
            return obj, "tag-aes"

    # 1. 纯 JSON（容错：去掉 // 行注释、忽略尾部多余字节）
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        cleaned = text.strip().lstrip("\ufeff")
        for candidate in (cleaned, re.sub(r"(?m)^\s*//.*$", "", cleaned)):
            try:
                obj = json.JSONDecoder().raw_decode(candidate)
                if isinstance(obj[0], dict):
                    return obj[0], "plain-json"
            except Exception:
                continue

    # 2. gzip
    if raw[:2] == b"\x1f\x8b":
        try:
            obj, _ = _decode_any(gzip.decompress(raw), depth + 1)
            if obj:
                return obj, "gzip"
        except Exception:
            pass

    text = raw.decode("utf-8", "replace").strip()

    # 3. data URI
    m = re.match(r"^data:application/json;(?:charset=[\w-]+;)?base64,(.+)$", text, re.S)
    if m:
        blob = _b64decode(m.group(1))
        if blob:
            obj, _ = _decode_any(blob, depth + 1)
            if obj:
                return obj, "data-uri"

    # 3.5 十六进制包一层（原站加密输出就是 hex）
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        try:
            blob = bytes.fromhex(text)
        except ValueError:
            blob = b""
        if blob:
            obj, inner = _decode_any(blob, depth + 1)
            if obj:
                return obj, ("hex-" + inner) if inner else "hex"

    # 4. Base64（可能再套 gzip）
    if _looks_b64(text):
        blob = _b64decode(text)
        if blob:
            obj, inner = _decode_any(blob, depth + 1)
            if obj:
                return obj, ("base64-" + inner) if inner else "base64"

    # 5. HTML 里夹着的 JSON
    if "<" in text[:400] and "{" in text:
        i, j = text.find("{"), text.rfind("}")
        if 0 <= i < j:
            obj, _ = _decode_any(text[i:j + 1].encode("utf-8"), depth + 1)
            if obj:
                return obj, "embedded-json"

    return None, ""


def _encrypted_kind(raw: bytes) -> str:
    """识别常见的自定义加密壳，给出更准确的提示。"""
    head = raw[:96]
    m = re.match(rb"^([0-9a-f]+)", head)
    if m:
        hexs = m.group(1).decode()
        for L in range(8, len(hexs) - 3, 2):
            try:
                txt = bytes.fromhex(hexs[:L])
            except ValueError:
                continue
            if txt.startswith(b"$#") and txt.endswith(b"#$"):
                return "tag-key"
    if head[:8] == b"\x89PNG\r\n\x1a\n" or head[:2] == b"\xff\xd8":
        return "image-no-payload"
    return ""


def decode_payload(raw: bytes) -> tuple[dict, str]:
    """配置可能被包在图片里、Base64 里、gzip 里，或者加了自定义加密壳。"""
    tail, kind = _image_tail(raw)
    if kind:
        body = _strip_prefix(tail)
        obj, inner = _decode_any(body)
        if obj:
            return obj, f"{kind}+{inner}" if inner else kind
        if body:
            raise FetchError(f"图片尾部有 {len(body)} 字节数据，但认不出格式")
        raise FetchError("这看起来是张普通图片，里面没有配置")

    obj, inner = _decode_any(_strip_prefix(raw))
    if obj:
        return obj, inner

    text2 = raw.decode("utf-8", "replace").strip()
    if text2.startswith("$#") or re.fullmatch(r"[0-9a-fA-F]{32,}", text2):
        obj = decrypt_tagged(text2, "")
        if obj:
            return obj, "tag-aes"

    enc = _encrypted_kind(raw)
    if enc == "tag-key":
        raise FetchError("这个接口用了 $#key#$ 自定义加密，当前版本还解不了")
    if enc == "image-no-payload":
        raise FetchError("返回的是图片，但尾部没有配置数据")

    raise FetchError("拿到内容了，但认不出是配置 JSON（可能不是接口地址）")


# ------------------------------------------------------------------ 加密
def _pkcs7_pad(data: bytes, block: int = 16) -> bytes:
    n = block - len(data) % block
    return data + bytes([n]) * n


def _aes_cbc(key: bytes, iv: bytes, data: bytes, encrypt: bool) -> bytes:
    """同时兼容 pycryptodome 和 cryptography，哪个装了用哪个。"""
    try:
        from Crypto.Cipher import AES  # type: ignore
        if encrypt:
            return AES.new(key, AES.MODE_CBC, iv).encrypt(_pkcs7_pad(data))
        out = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
        pad = out[-1] if out else 0
        return out[:-pad] if 0 < pad <= 16 else out
    except ImportError:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        c = Cipher(algorithms.AES(key), modes.CBC(iv))
        if encrypt:
            op = c.encryptor()
            return op.update(_pkcs7_pad(data)) + op.finalize()
        op = c.decryptor()
        out = op.update(data) + op.finalize()
        pad = out[-1] if out else 0
        return out[:-pad] if 0 < pad <= 16 else out


def aes_key(secret: str) -> bytes:
    return hashlib.md5(secret.encode("utf-8")).digest()


def compress_json(text: str) -> str:
    """压缩：去掉所有空白，保留字段顺序。"""
    obj = json.loads(text)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _rand_tag(n: int = 13) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(random.choice(alphabet) for _ in range(n))


TAG_LEN = 13


def encrypt_config(text: str, secret: str) -> dict:
    """和原站同格式：hex( "$#K1#$" + 密文 + K2 )，K1/K2 为 13 位随机字符。"""
    plain = compress_json(text)
    raw = plain.encode("utf-8")
    k1 = _rand_tag(TAG_LEN)
    k2 = _rand_tag(TAG_LEN)
    key = k1.encode().ljust(16, b"0")[:16]
    iv = k2.encode().ljust(16, b"0")[:16]
    ct = _aes_cbc(key, iv, raw, True)
    blob = f"$#{k1}#$".encode("utf-8") + ct + k2.encode("utf-8")
    return {
        "text": blob.hex(),
        "plain_bytes": len(raw),
        "cipher_bytes": len(ct),
        "key": k1,
    }


def decrypt_tagged(payload: str, secret: str) -> dict | None:
    """解 $#key#$ 容器：key 补 "0" 到 16 位，末尾 13 字符补 "0" 作 IV，AES-128-CBC。"""
    text = payload.strip()
    blob = None
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        try:
            blob = bytes.fromhex(text)
        except ValueError:
            blob = None
    if blob is None:
        blob = text.encode("latin-1", "ignore")

    m = re.match(rb"^\$#([^$#]{1,64})#\$", blob)
    if not m:
        return None
    k1 = m.group(1).decode("latin-1")
    rest = blob[m.end():]
    if len(rest) <= TAG_LEN:
        return None
    tail, ct = rest[-TAG_LEN:], rest[:-TAG_LEN]
    ct = ct[:len(ct) - len(ct) % 16]
    if not ct:
        return None
    key = k1.encode("latin-1").ljust(16, b"0")[:16]
    iv = tail.ljust(16, b"0")[:16]
    try:
        out = _aes_cbc(key, iv, ct, False)
        obj = json.loads(out.decode("utf-8"))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def image_payload(text: str, tag: str = "feimaomm") -> str:
    """图片模式：JSON 压缩 → Base64，前面加 "<tag>**"。"""
    return f"{tag}**" + base64.b64encode(compress_json(text).encode("utf-8")).decode()


def embed_in_image(image: bytes, payload: str) -> tuple[bytes, str]:
    """把载荷追加到图片尾部，PNG 在 IEND 之后，JPEG 在 EOI 之后。"""
    blob = payload.encode("utf-8")
    if image[:8] == b"\x89PNG\r\n\x1a\n":
        return image + blob, "png"
    if image[:2] == b"\xff\xd8":
        return image + blob, "jpeg"
    raise FetchError("只支持 PNG / JPEG 图片")


# ------------------------------------------------------------------ 外部解密兜底
def helper_decrypt(url: str, api: str, cfg: dict) -> dict:
    """本地算法解不了时，转给外部解密接口（默认用摸鱼那个）。"""
    payload = json.dumps({"action": "fetch_content", "params": {"url": url},
                          "ts": int(time.time())}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(api, data=payload, headers={
        "Content-Type": "application/json",
        "Origin": "http://www.y456y.com",
        "Referer": "http://www.y456y.com/helper/",
        "User-Agent": cfg.get("client_ua") or DEFAULT_UA,
    })
    try:
        with _OPENER_LAX.open(req, timeout=max(30, int(cfg.get("timeout") or 25) * 3)) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        raise FetchError(f"外部解密接口请求失败：{e.__class__.__name__}") from e
    content = data.get("formattedContent") or ""
    if not content:
        raise FetchError(data.get("message") or "外部解密接口没有返回内容")
    try:
        obj = json.loads(content)
    except json.JSONDecodeError as e:
        raise FetchError("外部解密接口返回的不是 JSON") from e
    if not isinstance(obj, dict):
        raise FetchError("外部解密接口返回的不是配置")
    return obj


def summarize(cfg: dict) -> dict:
    sites = cfg.get("sites") if isinstance(cfg.get("sites"), list) else []
    lives = cfg.get("lives") if isinstance(cfg.get("lives"), list) else []
    parses = cfg.get("parses") if isinstance(cfg.get("parses"), list) else []
    spider = cfg.get("spider") or ""
    return {
        "sites": len(sites),
        "lives": len(lives),
        "parses": len(parses),
        "keys": len(cfg.keys()),
        "spider": spider.split(";")[0] if spider else "",
        "has_ext": sum(1 for s in sites if isinstance(s, dict) and s.get("ext")),
    }


def parse_target(url: str | None, content: str | None, cfg: dict) -> dict:
    started = time.time()
    if url:
        raw, ctype, final = http_get(url, cfg.get("client_ua") or DEFAULT_UA,
                                     int(cfg.get("timeout") or 25))
        try:
            obj, strategy = decode_payload(raw)
        except FetchError as e:
            api = (cfg.get("helper_api") or "").strip()
            if "自定义加密" in str(e) and api and cfg.get("helper_enabled") == "1":
                obj = helper_decrypt(url, api, cfg)
                strategy = "外部接口"
            else:
                raise
        source = {"type": "url", "final": final, "content_type": ctype, "raw_bytes": len(raw)}
    elif content:
        text = content.encode("utf-8")
        obj, strategy = decode_payload(text)
        source = {"type": "content", "raw_bytes": len(text)}
    else:
        raise FetchError("请填写接口地址或粘贴内容")
    return {
        "config": obj,
        "json": json.dumps(obj, ensure_ascii=False, indent=2),
        "strategy": strategy,
        "meta": {**summarize(obj), "ms": int((time.time() - started) * 1000)},
        "source": source,
    }


# --------------------------------------------------------------------------- local package
def _is_json_url(v: str) -> bool:
    try:
        p = urlsplit(v)
    except Exception:
        return False
    return p.scheme in ("http", "https") and p.path.lower().endswith(".json")


def build_package(url: str, cfg: dict) -> tuple[bytes, list[str]]:
    """Reproduce the classic 'local package': config.json + jar + ext configs + logo."""
    parsed = parse_target(url, None, cfg)
    conf = parsed["config"]
    ua = cfg.get("client_ua") or DEFAULT_UA
    timeout = int(cfg.get("timeout") or 25)
    errors: list[str] = []
    files: list[tuple[str, bytes]] = []
    total = 0

    def add(path: str, data: bytes) -> None:
        nonlocal total
        total += len(data)
        if total > MAX_PACKAGE_BYTES:
            raise FetchError("打包内容超过 40 MB 上限")
        if len(files) >= MAX_PACKAGE_FILES:
            raise FetchError("文件数量超过上限")
        files.append((path, data))

    spider = conf.get("spider") or ""
    if spider:
        parts = spider.split(";")
        jar_url = parts[0]
        if jar_url.startswith("http"):
            try:
                blob, _, _ = http_get(jar_url, ua, timeout, limit=25 * 1024 * 1024)
                name = "jar/1.jar"
                add(name, blob)
                conf["spider"] = f"./{name}" + (f";md5;{parts[2]}" if len(parts) > 2 else "")
            except FetchError as e:
                errors.append(f"spider: {e}")
        elif jar_url.startswith("./"):
            errors.append("spider 已经是本地路径，跳过")

    logo = conf.get("logo") or ""
    if logo.startswith("http"):
        try:
            blob, ctype, _ = http_get(logo, ua, timeout, limit=12 * 1024 * 1024)
            ext = ".gif"
            for candidate in (".gif", ".png", ".jpg", ".jpeg", ".webp"):
                if candidate in urlsplit(logo).path.lower():
                    ext = candidate
                    break
            name = f"img/logo{ext}"
            add(name, blob)
            conf["logo"] = f"./{name}"
        except FetchError as e:
            errors.append(f"logo: {e}")

    seen: dict[str, str] = {}
    for site in conf.get("sites") or []:
        if not isinstance(site, dict):
            continue
        ext = site.get("ext")
        if not isinstance(ext, dict):
            continue
        for k, v in list(ext.items()):
            if not isinstance(v, str) or not _is_json_url(v):
                continue
            if v in seen:
                ext[k] = seen[v]
                continue
            try:
                blob, _, _ = http_get(v, ua, timeout, limit=6 * 1024 * 1024)
                name = f"ext/{len(seen) + 1}.json"
                add(name, blob)
                seen[v] = f"./{name}"
                ext[k] = f"./{name}"
            except FetchError as e:
                errors.append(f"{k}: {e}")

    add("config.json", json.dumps(conf, ensure_ascii=False, indent=4).encode("utf-8"))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in files:
            z.writestr(path, data)
    return buf.getvalue(), errors
def auto_icon(name: str, icon: str = "") -> str:
    """没配图标时按名称自动选一个内置图标（static/icons/*.svg）。"""
    if icon:
        return "" if icon[:4] == "http" else icon
    low = (name or "").lower()
    for kw, ico in ICON_MAP:
        if kw.lower() in low:
            return ico
    return "sparkles"


def nav_data() -> list:
    con = connect()
    cats = [dict(r) for r in con.execute(
        "SELECT id,name,descr,color,icon,mode FROM nav_cats ORDER BY sort,id")]
    for c in cats:
        c["ico"] = auto_icon(c["name"], c.get("icon", ""))
        c["links"] = [dict(r) for r in con.execute(
            "SELECT id,title,descr,url,tag,icon,hits,sort FROM nav_links WHERE cat_id=? ORDER BY sort,id",
            (c["id"],))]
    con.close()
    return cats


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db(seed_admin: tuple[str, str] | None = None) -> None:
    con = connect()
    con.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
    if seed_admin and not con.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
        from werkzeug.security import generate_password_hash
        con.execute("INSERT INTO admins(username,pw_hash,created_at) VALUES(?,?,?)",
                    (seed_admin[0], generate_password_hash(seed_admin[1]), int(time.time())))
    for table, col, decl in (("nav_cats", "mode", "TEXT DEFAULT 'link'"),
                             ("nav_links", "icon", "TEXT DEFAULT ''"),
                             ("nav_links", "hits", "INTEGER DEFAULT 0"),
                             ("nav_links", "sort", "INTEGER DEFAULT 0"),
                             ("aggregates", "extra_urls", "TEXT")):
        try:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass
    if not con.execute("SELECT 1 FROM settings WHERE key='nav_tool_link_migrated'").fetchone():
        con.execute("UPDATE nav_links SET url='/tool', descr='本站接口解密与下载工具' "
                    "WHERE url LIKE '%y456y.com/helper%'")
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('nav_tool_link_migrated','1')")
    if not con.execute("SELECT 1 FROM settings WHERE key='nav_mode_migrated'").fetchone():
        con.execute("UPDATE nav_cats SET mode='copy' WHERE name LIKE '%空壳%'")
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('nav_mode_migrated','1')")
    seed_nav(con)
    if not con.execute("SELECT 1 FROM presets LIMIT 1").fetchone():
        for i, (name, url) in enumerate(SEED_PRESETS):
            con.execute("INSERT INTO presets(name,url,sort,enabled) VALUES(?,?,?,1)",
                        (name, url, i))
    con.commit()
    con.close()


NAV_SEED = [
    {
        "name": "空壳接口",
        "desc": "复制下方地址到空壳软件配置中即可使用",
        "color": "#088c1e",
        "icon": "",
        "links": [
            {"title": "摸鱼主用一", "desc": "摸鱼主用接口地址", "url": "http://www.y456y.com", "tag": "主用"},
            {"title": "摸鱼主用二", "desc": "摸鱼主用接口地址", "url": "http://fish.y456y.com", "tag": "主用"},
            {"title": "摸鱼备用一", "desc": "摸鱼备用接口地址", "url": "http://\u6211\u4e0d\u662f.\u6478\u9c7c\u513f.top", "tag": "备用"},
            {"title": "摸鱼备用二", "desc": "摸鱼备用接口地址", "url": "http://\u6211\u4e0d\u662f.\u5c0f\u4e0d\u70b9.com", "tag": "小不点"},
            {"title": "摸鱼备用三", "desc": "", "url": "http://\u6211\u4e0d\u662f.\u6478\u9c7c\u513f.cc", "tag": "凯速"},
            {"title": "小虎斑接口", "desc": "小虎斑主用接口", "url": "http://hb.\u5c0f\u864e\u6591.site:25252/\u4ec5\u4f9b\u6d4b\u8bd5/", "tag": "小虎斑"},
        ],
    },
    {
        "name": "软件下载",
        "desc": "配套推荐软件下载地址",
        "color": "#5684f0",
        "icon": "",
        "links": [
            {"title": "潇洒资源（夸克）", "desc": "空壳软件推荐", "url": "https://pan.quark.cn/s/969cc97687d3", "tag": "潇洒"},
            {"title": "奇奇资源", "desc": "Box资源下载链接", "url": "http://a.qiqiv.cn/tvbox.php", "tag": "奇奇"},
            {"title": "WebHomeTV", "desc": "基于FongMi二次开发，增强了 WebHome 自定义首页、App Native SDK、网盘链接检测 和 Nostr推荐首页", "url": "https://github.com/fish2018/webhtv/releases", "tag": "fish2018"},
            {"title": "peekpili", "desc": "多平台空壳软件", "url": "https://github.com/ingriddaleusag-dotcom/PickTV/releases", "tag": "懒羊羊"},
            {"title": "FongMi/TV", "desc": "CatVod Android TV + 手机壳", "url": "https://github.com/FongMi/TV", "tag": "蜂蜜影视"},
            {"title": "TVBoxOS", "desc": "TVBoxOS 系安卓壳，很多后续变体从它衍生或参考。现在仍可访问源码。", "url": "https://github.com/q215613905/TVBoxOS", "tag": "白壳"},
        ],
    },
    {
        "name": "交流群组",
        "desc": "摸鱼分享交流群，来交个朋友吧",
        "color": "#041a86",
        "icon": "",
        "links": [
            {"title": "摸鱼是门艺术 我是米开朗基摸", "desc": "摸鱼分享交流群，来交个朋友吧", "url": "https://t.me/moyuer666", "tag": "电报"},
        ],
    },
    {
        "name": "相关工具",
        "desc": "壳子相关工具推荐",
        "color": "#d49711",
        "icon": "",
        "links": [
            {"title": "接口解密工具", "desc": "摸鱼接口解密、本地包下载工具", "url": "http://www.y456y.com/helper", "tag": "解密"},
            {"title": "应用广场", "desc": "收集适配APP，分享广场", "url": "https://app.moyu666666.top", "tag": "Fish"},
        ],
    },
    {
        "name": "合作定制",
        "desc": "定制网站，合作洽谈",
        "color": "#1f8da8",
        "icon": "",
        "links": [
            {"title": "东方AI导航", "desc": "朋友的项目，在线使用免费网站公益AI导航", "url": "https://flowus.cn/dongfang/share/3fd6305e-5531-43de-956e-01e82b65e976", "tag": "东方"},
            {"title": "搞机朱师傅", "desc": "专业刷机，玩盒子，玩各类小主机", "url": "https://www.zhushifu.cn", "tag": "朱师傅"},
        ],
    },
]


SEED_PRESETS = [
    ("摸鱼线路", "http://www.y456y.com"),
    ("小虎斑", "http://hb.小虎斑.site:25252/仅供测试/"),
    ("潇洒", "https://9877.kstore.space/sun.json"),
    ("饭太硬", "http://www.饭太硬.net/tv"),
]


def settings() -> dict:
    con = connect()
    rows = con.execute("SELECT key,value FROM settings").fetchall()
    con.close()
    out = dict(DEFAULT_SETTINGS)
    out.update({r["key"]: r["value"] for r in rows})
    return out


def save_settings(items: dict) -> None:
    con = connect()
    for k, v in items.items():
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (k, str(v)))
    con.commit()
    con.close()


def log(kind: str, ip: str, target: str, status: str, nbytes: int = 0,
        ms: int = 0, note: str = "") -> None:
    con = connect()
    con.execute("INSERT INTO logs(ts,ip,kind,target,status,bytes,ms,note) VALUES(?,?,?,?,?,?,?,?)",
                (int(time.time()), ip, kind, target[:500], status, nbytes, ms, note[:500]))
    con.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 800)")
    con.commit()
    con.close()


# --------------------------------------------------------------------------- SSRF guard
_PRIVATE_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24", "192.168.0.0/16",
    "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
)]


class FetchError(Exception):
    pass


def _idna_host(host: str) -> str:
    try:
        host.encode("ascii")
        return host
    except UnicodeEncodeError:
        return host.encode("idna").decode("ascii")


def normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise FetchError("地址为空")
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        raise FetchError("只支持 http / https 地址")
    if not parts.hostname:
        raise FetchError("地址里没有主机名")
    host = _idna_host(parts.hostname)
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    if parts.username or parts.password:
        raise FetchError("地址里不允许带账号密码")
    path = quote(parts.path, safe="/%")
    query = quote(parts.query, safe="=&%?+")
    return parts._replace(netloc=netloc, path=path, query=query).geturl()


def pretty_url(url: str) -> str:
    """把 xn-- 域名还原成中文，用于展示（保存和请求仍用 punycode）。"""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if "xn--" in host:
            host = host.encode("ascii").decode("idna")
        netloc = host if parts.port is None else f"{host}:{parts.port}"
        return parts._replace(netloc=netloc).geturl()
    except Exception:
        return url


def assert_public(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise FetchError(f"域名解析失败：{host}") from e
    for info in infos:
        ip = info[4][0]
        try:
            addr = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            raise FetchError("地址解析异常")
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        if any(addr in net for net in _PRIVATE_NETS) or addr.is_private or addr.is_loopback:
            raise FetchError("不允许访问内网或保留 IP 地址")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


_CTX = ssl.create_default_context()
_CTX_LAX = ssl._create_unverified_context()  # noqa: SLF001  (some interfaces ship expired certs)
_OPENER = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=_CTX))
_OPENER_LAX = urllib.request.build_opener(
    _NoRedirect, urllib.request.HTTPSHandler(context=_CTX_LAX))
_ATTEMPTS = ((_OPENER, True), (_OPENER_LAX, False))


def http_get(url: str, ua: str, timeout: int, limit: int = MAX_BYTES) -> tuple[bytes, str, str]:
    """GET with manual redirects; every hop is SSRF-checked. Returns (body, content_type, final_url)."""
    current = normalize_url(url)
    for _ in range(6):
        parts = urlsplit(current)
        internal = _internal_fetch(parts)
        headers = {
            "User-Agent": ua,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        attempts = _ATTEMPTS
        if internal:
            request_url, host_header = internal
            headers["Host"] = host_header
            attempts = ((urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({})), True),)
        else:
            assert_public(parts.hostname)
            request_url = current
        req = urllib.request.Request(request_url, headers=headers)
        for opener, verify in attempts:
            try:
                resp = opener.open(req, timeout=timeout)
                break
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get("Location") or ""
                    if not loc:
                        raise FetchError("跳转缺少目的地址") from e
                    current = urljoin(current, loc)
                    resp = None
                    break
                raise FetchError(f"目标返回 HTTP {e.code}") from e
            except ssl.SSLError as e:
                if not verify:
                    raise FetchError(f"TLS 握手失败：{getattr(e, 'reason', e)}") from e
                continue  # retry once without certificate verification
            except urllib.error.URLError as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, ssl.SSLError) and verify:
                    continue  # 证书链不完整 / 过期，降级重试一次
                raise FetchError(f"网络请求失败：{reason}") from e
            except (TimeoutError, socket.timeout) as e:
                raise FetchError("请求超时") from e
        if resp is None:  # redirected
            continue

        ctype = resp.headers.get("Content-Type", "")
        buf = bytearray()
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > limit:
                    raise FetchError(f"内容超过 {limit // 1048576} MB 限制")
        finally:
            resp.close()
        body = bytes(buf)
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        if "gzip" in enc and body[:2] == b"\x1f\x8b":
            try:
                body = gzip.decompress(body)
            except Exception:  # noqa: BLE001
                pass
        return body, ctype, current
    raise FetchError("跳转次数过多")


# --------------------------------------------------------------------------- decoding
def _try_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def _looks_b64(text: str) -> bool:
    t = re.sub(r"\s+", "", text)
    return bool(t) and re.fullmatch(r"[A-Za-z0-9+/=_-]{8,}", t) is not None


def _b64decode(text: str) -> bytes | None:
    t = re.sub(r"[^A-Za-z0-9+/=_-]", "", text)
    t = t.rstrip("=")
    t += "=" * (-len(t) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return decoder(t)
        except Exception:
            continue
    return None


def _image_tail(raw: bytes) -> tuple[bytes, str]:
    """配置经常被塞在图片尾部：PNG 的 IEND 之后 / JPEG 的 EOI 之后。"""
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        i = raw.rfind(b"IEND")
        if i > 0:
            return raw[i + 8:], "png"
    elif raw[:2] == b"\xff\xd8":
        i = raw.rfind(b"\xff\xd9")
        if i > 0:
            return raw[i + 2:], "jpeg"
    elif raw[:6] in (b"GIF87a", b"GIF89a"):
        i = raw.rfind(b"\x3b")
        if i > 0:
            return raw[i + 1:], "gif"
    return b"", ""


def _strip_prefix(raw: bytes) -> bytes:
    """去掉图片尾部载荷前的那串标记（形如 'ZZK2eELQEi**'）。"""
    head = raw[:64]
    if b"**" in head:
        return raw.split(b"**", 1)[1]
    return raw


def _decode_any(raw: bytes, depth: int = 0) -> tuple[dict | None, str]:
    if not raw or depth > 3:
        return None, ""

    # 0. $#key#$ + Base64(AES) 这种自定义格式
    if raw[:2] == b"$#":
        obj = decrypt_tagged(raw.decode("latin-1"), "")
        if obj:
            return obj, "tag-aes"

    # 1. 纯 JSON（容错：去掉 // 行注释、忽略尾部多余字节）
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        cleaned = text.strip().lstrip("\ufeff")
        for candidate in (cleaned, re.sub(r"(?m)^\s*//.*$", "", cleaned)):
            try:
                obj = json.JSONDecoder().raw_decode(candidate)
                if isinstance(obj[0], dict):
                    return obj[0], "plain-json"
            except Exception:
                continue

    # 2. gzip
    if raw[:2] == b"\x1f\x8b":
        try:
            obj, _ = _decode_any(gzip.decompress(raw), depth + 1)
            if obj:
                return obj, "gzip"
        except Exception:
            pass

    text = raw.decode("utf-8", "replace").strip()

    # 3. data URI
    m = re.match(r"^data:application/json;(?:charset=[\w-]+;)?base64,(.+)$", text, re.S)
    if m:
        blob = _b64decode(m.group(1))
        if blob:
            obj, _ = _decode_any(blob, depth + 1)
            if obj:
                return obj, "data-uri"

    # 3.5 十六进制包一层（原站加密输出就是 hex）
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        try:
            blob = bytes.fromhex(text)
        except ValueError:
            blob = b""
        if blob:
            obj, inner = _decode_any(blob, depth + 1)
            if obj:
                return obj, ("hex-" + inner) if inner else "hex"

    # 4. Base64（可能再套 gzip）
    if _looks_b64(text):
        blob = _b64decode(text)
        if blob:
            obj, inner = _decode_any(blob, depth + 1)
            if obj:
                return obj, ("base64-" + inner) if inner else "base64"

    # 5. HTML 里夹着的 JSON
    if "<" in text[:400] and "{" in text:
        i, j = text.find("{"), text.rfind("}")
        if 0 <= i < j:
            obj, _ = _decode_any(text[i:j + 1].encode("utf-8"), depth + 1)
            if obj:
                return obj, "embedded-json"

    return None, ""


def _encrypted_kind(raw: bytes) -> str:
    """识别常见的自定义加密壳，给出更准确的提示。"""
    head = raw[:96]
    m = re.match(rb"^([0-9a-f]+)", head)
    if m:
        hexs = m.group(1).decode()
        for L in range(8, len(hexs) - 3, 2):
            try:
                txt = bytes.fromhex(hexs[:L])
            except ValueError:
                continue
            if txt.startswith(b"$#") and txt.endswith(b"#$"):
                return "tag-key"
    if head[:8] == b"\x89PNG\r\n\x1a\n" or head[:2] == b"\xff\xd8":
        return "image-no-payload"
    return ""


def decode_payload(raw: bytes) -> tuple[dict, str]:
    """配置可能被包在图片里、Base64 里、gzip 里，或者加了自定义加密壳。"""
    tail, kind = _image_tail(raw)
    if kind:
        body = _strip_prefix(tail)
        obj, inner = _decode_any(body)
        if obj:
            return obj, f"{kind}+{inner}" if inner else kind
        if body:
            raise FetchError(f"图片尾部有 {len(body)} 字节数据，但认不出格式")
        raise FetchError("这看起来是张普通图片，里面没有配置")

    obj, inner = _decode_any(_strip_prefix(raw))
    if obj:
        return obj, inner

    text2 = raw.decode("utf-8", "replace").strip()
    if text2.startswith("$#") or re.fullmatch(r"[0-9a-fA-F]{32,}", text2):
        obj = decrypt_tagged(text2, "")
        if obj:
            return obj, "tag-aes"

    enc = _encrypted_kind(raw)
    if enc == "tag-key":
        raise FetchError("这个接口用了 $#key#$ 自定义加密，当前版本还解不了")
    if enc == "image-no-payload":
        raise FetchError("返回的是图片，但尾部没有配置数据")

    raise FetchError("拿到内容了，但认不出是配置 JSON（可能不是接口地址）")


# ------------------------------------------------------------------ 加密
def _pkcs7_pad(data: bytes, block: int = 16) -> bytes:
    n = block - len(data) % block
    return data + bytes([n]) * n


def _aes_cbc(key: bytes, iv: bytes, data: bytes, encrypt: bool) -> bytes:
    """同时兼容 pycryptodome 和 cryptography，哪个装了用哪个。"""
    try:
        from Crypto.Cipher import AES  # type: ignore
        if encrypt:
            return AES.new(key, AES.MODE_CBC, iv).encrypt(_pkcs7_pad(data))
        out = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
        pad = out[-1] if out else 0
        return out[:-pad] if 0 < pad <= 16 else out
    except ImportError:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        c = Cipher(algorithms.AES(key), modes.CBC(iv))
        if encrypt:
            op = c.encryptor()
            return op.update(_pkcs7_pad(data)) + op.finalize()
        op = c.decryptor()
        out = op.update(data) + op.finalize()
        pad = out[-1] if out else 0
        return out[:-pad] if 0 < pad <= 16 else out


def aes_key(secret: str) -> bytes:
    return hashlib.md5(secret.encode("utf-8")).digest()


def compress_json(text: str) -> str:
    """压缩：去掉所有空白，保留字段顺序。"""
    obj = json.loads(text)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _rand_tag(n: int = 13) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    return "".join(random.choice(alphabet) for _ in range(n))


TAG_LEN = 13


def encrypt_config(text: str, secret: str) -> dict:
    """和原站同格式：hex( "$#K1#$" + 密文 + K2 )，K1/K2 为 13 位随机字符。"""
    plain = compress_json(text)
    raw = plain.encode("utf-8")
    k1 = _rand_tag(TAG_LEN)
    k2 = _rand_tag(TAG_LEN)
    key = k1.encode().ljust(16, b"0")[:16]
    iv = k2.encode().ljust(16, b"0")[:16]
    ct = _aes_cbc(key, iv, raw, True)
    blob = f"$#{k1}#$".encode("utf-8") + ct + k2.encode("utf-8")
    return {
        "text": blob.hex(),
        "plain_bytes": len(raw),
        "cipher_bytes": len(ct),
        "key": k1,
    }


def decrypt_tagged(payload: str, secret: str) -> dict | None:
    """解 $#key#$ 容器：key 补 "0" 到 16 位，末尾 13 字符补 "0" 作 IV，AES-128-CBC。"""
    text = payload.strip()
    blob = None
    if re.fullmatch(r"[0-9a-fA-F]{32,}", text):
        try:
            blob = bytes.fromhex(text)
        except ValueError:
            blob = None
    if blob is None:
        blob = text.encode("latin-1", "ignore")

    m = re.match(rb"^\$#([^$#]{1,64})#\$", blob)
    if not m:
        return None
    k1 = m.group(1).decode("latin-1")
    rest = blob[m.end():]
    if len(rest) <= TAG_LEN:
        return None
    tail, ct = rest[-TAG_LEN:], rest[:-TAG_LEN]
    ct = ct[:len(ct) - len(ct) % 16]
    if not ct:
        return None
    key = k1.encode("latin-1").ljust(16, b"0")[:16]
    iv = tail.ljust(16, b"0")[:16]
    try:
        out = _aes_cbc(key, iv, ct, False)
        obj = json.loads(out.decode("utf-8"))
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def image_payload(text: str, tag: str = "feimaomm") -> str:
    """图片模式：JSON 压缩 → Base64，前面加 "<tag>**"。"""
    return f"{tag}**" + base64.b64encode(compress_json(text).encode("utf-8")).decode()


def embed_in_image(image: bytes, payload: str) -> tuple[bytes, str]:
    """把载荷追加到图片尾部，PNG 在 IEND 之后，JPEG 在 EOI 之后。"""
    blob = payload.encode("utf-8")
    if image[:8] == b"\x89PNG\r\n\x1a\n":
        return image + blob, "png"
    if image[:2] == b"\xff\xd8":
        return image + blob, "jpeg"
    raise FetchError("只支持 PNG / JPEG 图片")


# ------------------------------------------------------------------ 外部解密兜底
