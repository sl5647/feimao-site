"""浮光 · TVBox 接口工具箱 — Flask app (public tool + admin backend)."""
from __future__ import annotations

import base64
import datetime
import hashlib
import io
import json
import os
import secrets
import re
import sqlite3
import threading
import time
from functools import wraps
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, jsonify, redirect, render_template, request, send_file, abort,
                   session, url_for)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import check_password_hash, generate_password_hash

import core

ROOT = Path(__file__).resolve().parent
BASE64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
SECRET_FILE = ROOT / "data" / "secret.key"
SECRET_FILE.parent.mkdir(exist_ok=True)
if not SECRET_FILE.exists():
    SECRET_FILE.write_text(secrets.token_hex(32), encoding="utf-8")

app = Flask(__name__)


@app.context_processor
def _inject_current_year():
    try:
        bgm_ver = str(int((ROOT / "static" / "media" / "bgm.mp3").stat().st_mtime))
    except OSError:
        bgm_ver = "1"
    return {"current_year": datetime.datetime.now().year, "bgm_ver": bgm_ver}
app.secret_key = SECRET_FILE.read_text(encoding="utf-8").strip()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                  MAX_CONTENT_LENGTH=4 * 1024 * 1024)

DEFAULT_ADMIN = (os.environ.get("ADMIN_USER", "admin"),
                 os.environ.get("ADMIN_PASSWORD", "fuguang2026"))
core.init_db(DEFAULT_ADMIN)


def _asset_version() -> str:
    newest = 0
    for p in (ROOT / "static").rglob("*"):
        if p.is_file():
            newest = max(newest, int(p.stat().st_mtime))
    return str(newest)


app.jinja_env.globals["asset_version"] = _asset_version()


# ---------------------------------------------------------------- edge cache

CACHEABLE_PATHS = ("/tool", "/tv")


class _NoVarySession(SecureCookieSessionInterface):
    """无 Cookie 的匿名请求不进缓存键，去掉 Vary: Cookie 才能让 CDN 缓存。"""

    def save_session(self, app, session, response):
        super().save_session(app, session, response)
        if not request.headers.get("Cookie"):
            response.vary.discard("Cookie")


app.session_interface = _NoVarySession()


@app.after_request
def _cache_headers(resp):
    """匿名访客的首页交给 EdgeOne 缓存 60 秒；登录态与后台一律不缓存。"""
    if request.args.get("clear_cache") == "1":
        resp.headers["Clear-Site-Data"] = '"cache", "storage"'
        resp.headers["Cache-Control"] = "no-store"
        return resp
    try:
        path = request.path
        anon = not request.headers.get("Cookie")
        logged_in = bool(session.get("uid") or session.get("admin"))
    except Exception:
        return resp
    if resp.headers.pop("X-Fg-NoStore", None):
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if resp.headers.pop("X-Fg-Cacheable", None):
        resp.headers["Cache-Control"] = "public, max-age=60"
        return resp
    if resp.status_code != 200 or path.startswith(("/admin", "/api", "/static")):
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if path in CACHEABLE_PATHS and anon and not logged_in:
        resp.headers["Cache-Control"] = "public, max-age=60"
    else:
        resp.headers["Cache-Control"] = "no-store"
    return resp

# ------------------------------------------------------------------ rate limit
_BUCKETS: dict[str, deque] = defaultdict(deque)


def rate_limit(key: str, limit: int, window: int = 60) -> bool:
    now = time.time()
    q = _BUCKETS[key]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def client_ip() -> str:
    if os.environ.get("TRUST_PROXY") == "1":
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[0].strip()
    return request.remote_addr or "-"


def want_json() -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def user_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("uid"):
            if want_json():
                return jsonify(ok=False, error="请先登录"), 401
            return redirect(url_for("user_login", next=request.path))
        return fn(*a, **kw)
    return wrapper


def admin_required(fn):

    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("admin"):
            if want_json():
                return jsonify(ok=False, error="登录已过期"), 401
            return redirect(url_for("admin_login"))
        return fn(*a, **kw)
    return wrapper


STAT_TIERS = {
    "颜值": [(0, 25, "泯然众人"), (26, 50, "眉目清秀"), (51, 75, "明眸皓齿"), (76, 100, "惊为天人")],
    "人品": [(0, 25, "有待观察"), (26, 50, "老实本分"), (51, 75, "与人为善"), (76, 100, "德高望重")],
    "财富": [(0, 25, "清贫度日"), (26, 50, "温饱无忧"), (51, 75, "家道殷实"), (76, 100, "富甲一方")],
    "身材": [(0, 25, "略显单薄"), (26, 50, "匀称得体"), (51, 75, "亭亭玉立"), (76, 100, "身姿绰约")],
}


def stat_tier(name: str, value: str) -> str:
    try:
        n = max(0, min(100, int(float(value))))
    except (TypeError, ValueError):
        n = 0
    for lo, hi, label in STAT_TIERS.get(name, []):
        if lo <= n <= hi:
            return label
    return ""



# ------------------------------------------------------------------ 用户系统
@app.get("/register")
def user_register_page():
    if session.get("uid"):
        return redirect(url_for("tools_home"))
    return render_template("auth.html", cfg=core.settings(), mode="register", next="")


@app.post("/register")
def user_register():
    ip = client_ip()
    if not rate_limit("reg:" + ip, 5, 300):
        return jsonify(ok=False, error="注册太频繁，稍后再试"), 429
    cfg = core.settings()
    mode = cfg.get("reg_mode") or "invite_email"
    body = request.form if request.form else (request.get_json(silent=True) or {})
    username = (body.get("username") or "").strip()
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    invite = (body.get("invite") or "").strip().upper()

    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", username):
        return jsonify(ok=False, error="用户名 3-20 位，字母数字下划线"), 400
    if len(password) < 6:
        return jsonify(ok=False, error="密码至少 6 位"), 400
    if not invite:
        return jsonify(ok=False, error="请填写邀请码"), 400
    inv = core.invite_get(invite)
    if not inv:
        return jsonify(ok=False, error="邀请码不存在"), 400
    if inv.get("used_by"):
        return jsonify(ok=False, error="邀请码已被使用"), 400
    if mode == "open" or mode == "invite":
        if not core.create_user(username, password):
            return jsonify(ok=False, error="用户名已被占用"), 400
        con = core.connect()
        uid = con.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()["id"]
        con.close()
        core.invite_use(invite, uid)
        session["uid"] = uid
        session["uname"] = username
        return jsonify(ok=True, redirect=url_for("tools_home"))

    # 邮箱验证模式
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", email):
        return jsonify(ok=False, error="邮箱格式不对"), 400
    con = core.connect()
    if con.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        con.close()
        return jsonify(ok=False, error="用户名已被占用"), 400
    con.close()
    if not core.email_ready(cfg):
        return jsonify(ok=False, error="邮件服务未配置，请联系站长"), 503
    code = "".join(str(__import__("random").randint(0, 9)) for _ in range(6))
    from werkzeug.security import generate_password_hash
    core.signup_start(username, email, generate_password_hash(password), invite, code)
    site = cfg.get("site_name") or "站点"
    body_txt = (f"{site} 注册验证码：{code}\n\n15 分钟内有效。\n"
                f"如果不是你本人操作，忽略这封邮件即可。")
    try:
        core.send_mail(cfg, email, f"{site} 注册验证码", body_txt)
    except RuntimeError as e:
        return jsonify(ok=False, error=str(e)), 502
    return jsonify(ok=True, step="code", email=email)


@app.post("/register/verify")
def user_register_verify():
    ip = client_ip()
    if not rate_limit("regv:" + ip, 10, 300):
        return jsonify(ok=False, error="尝试太频繁，稍后再试"), 429
    body = request.get_json(silent=True) or request.form
    email = (body.get("email") or "").strip().lower()
    code = (body.get("code") or "").strip()
    su = core.signup_get(email)
    if not su:
        return jsonify(ok=False, error="请先提交注册信息"), 400
    if su["expires"] < int(time.time()):
        return jsonify(ok=False, error="验证码已过期，请重新获取"), 400
    if code != su["code"]:
        return jsonify(ok=False, error="验证码不对"), 400
    inv = core.invite_get(su["invite"])
    if not inv or inv.get("used_by"):
        return jsonify(ok=False, error="邀请码已失效"), 400
    con = core.connect()
    try:
        cur = con.execute("INSERT INTO users(username,pw_hash,created_at) VALUES(?,?,?)",
                          (su["username"], su["pw_hash"], int(time.time())))
        con.commit()
        uid = cur.lastrowid
    except sqlite3.IntegrityError:
        con.close()
        return jsonify(ok=False, error="用户名已被占用"), 400
    con.close()
    core.invite_use(su["invite"], uid)
    core.signup_delete(email)
    session["uid"] = uid
    session["uname"] = su["username"]
    return jsonify(ok=True, redirect=url_for("tools_home"))


@app.post("/register/resend")
def user_register_resend():
    ip = client_ip()
    if not rate_limit("regr:" + ip, 3, 300):
        return jsonify(ok=False, error="发送太频繁，稍后再试"), 429
    cfg = core.settings()
    body = request.get_json(silent=True) or request.form
    email = (body.get("email") or "").strip().lower()
    su = core.signup_get(email)
    if not su:
        return jsonify(ok=False, error="请先提交注册信息"), 400
    code = "".join(str(__import__("random").randint(0, 9)) for _ in range(6))
    con = core.connect()
    con.execute("UPDATE signups SET code=?, expires=? WHERE email=?",
                (code, int(time.time()) + 900, email))
    con.commit()
    con.close()
    site = cfg.get("site_name") or "站点"
    try:
        core.send_mail(cfg, email, f"{site} 注册验证码",
                       f"{site} 注册验证码：{code}\n\n15 分钟内有效。")
    except RuntimeError as e:
        return jsonify(ok=False, error=str(e)), 502
    return jsonify(ok=True)


@app.get("/login")
def user_login():
    if session.get("uid"):
        return redirect(url_for("tools_home"))
    return render_template("auth.html", cfg=core.settings(), mode="login",
                           next=request.args.get("next") or "")


@app.post("/login")
def user_login_post():
    ip = client_ip()
    if not rate_limit("ulogin:" + ip, 10, 300):
        return jsonify(ok=False, error="尝试次数过多，稍后再试"), 429
    body = request.form if request.form else (request.get_json(silent=True) or {})
    user = core.verify_user((body.get("username") or "").strip(), body.get("password") or "")
    if not user:
        return jsonify(ok=False, error="账号或密码不对"), 400
    session["uid"] = user["id"]
    session["uname"] = user["username"]
    nxt = body.get("next") or url_for("tools_home")
    if not nxt.startswith("/"):
        nxt = url_for("tools_home")
    return jsonify(ok=True, redirect=nxt)


@app.post("/logout")
def user_logout():
    session.pop("uid", None)
    session.pop("uname", None)
    return jsonify(ok=True, redirect=url_for("home"))


# ------------------------------------------------------------------ 工具台
@app.get("/tools")
@user_required
def tools_home():
    return redirect(url_for("tools_aggregate"))


@app.get("/tools/aggregate")
@user_required
def tools_aggregate():
    con = core.connect()
    links = [dict(r) for r in con.execute(
        "SELECT l.id,l.title,l.url,l.tag,l.hits FROM nav_links l JOIN nav_cats c ON c.id=l.cat_id "
        "WHERE c.mode='copy' ORDER BY l.cat_id, l.sort, l.id")]
    con.close()
    aggs = core.agg_list(session["uid"])
    cfg = core.settings()
    base = (cfg.get("public_base") or "").strip().rstrip("/") or request.host_url.rstrip("/")
    return render_template("aggregate.html", cfg=cfg, links=links, health=core.health_map(),
                           mine=core.ul_list(session["uid"]),
                           aggs=aggs, uname=session.get("uname"), base=base)


@app.post("/tools/links/add")
@user_required
def tools_links_add():
    body = request.get_json(force=True, silent=True) or {}
    raw = body.get("urls") or ""
    lines = raw if isinstance(raw, list) else re.split(r"[\r\n]+", str(raw))
    gname = (body.get("name") or "").replace("\t", " ").strip()[:40]

    parsed, invalid = [], 0
    for line in lines:
        line = str(line).strip().strip('"').strip("'").strip()
        if not line:
            continue
        nm, url = None, line
        for sep in ("\t", ",", "，", "|", " "):
            if sep in line:
                left, right = line.rsplit(sep, 1)
                if right.strip().lower().startswith("http"):
                    nm, url = left.strip()[:40], right.strip()
                    break
        if not url.lower().startswith("http"):
            invalid += 1
            continue
        parsed.append([nm, url])

    if not parsed:
        return jsonify(ok=False, error="没有识别到有效地址（要 http:// 或 https:// 开头）"), 400
    if len(parsed) > 20:
        return jsonify(ok=False, error="一次最多 20 条"), 400
    con = core.connect()
    total = con.execute("SELECT COUNT(*) c FROM user_links WHERE user_id=?", (session["uid"],)).fetchone()["c"]
    con.close()
    if total >= 200:
        return jsonify(ok=False, error="自填接口已达上限 200 条，请先删除一些"), 400

    # 全局名称：单条直接用它；多条则自动编号，已单独命名的保持不动
    if gname:
        unnamed = [p for p in parsed if not p[0]]
        if len(parsed) == 1 and unnamed:
            unnamed[0][0] = gname
        elif unnamed:
            for i, p in enumerate(unnamed, 1):
                p[0] = gname if len(unnamed) == 1 else ("%s %d" % (gname, i))

    added, skipped = core.ul_add(session["uid"], [(p[0], p[1]) for p in parsed])
    return jsonify(ok=True, added=added, skipped=skipped, invalid=invalid)


@app.post("/tools/links/delete")
@user_required
def tools_links_delete():
    body = request.get_json(force=True, silent=True) or {}
    core.ul_delete(session["uid"], int(body.get("id") or 0))
    return jsonify(ok=True)


@app.post("/tools/aggregate")
@user_required
def tools_aggregate_create():
    body = request.get_json(force=True, silent=True) or {}
    ids = [int(x) for x in (body.get("ids") or []) if str(x).isdigit()]
    raw_urls = body.get("urls") or ""
    if isinstance(raw_urls, list):
        extra = [str(u).strip() for u in raw_urls]
    else:
        extra = [u.strip() for u in re.split(r"[\r\n]+", raw_urls)]
    extra = [u for u in extra if u.startswith("http")][:20]
    uids = [int(x) for x in (body.get("uids") or []) if str(x).isdigit()]
    mine_ok = []
    if uids:
        for uid in uids:
            row = core.ul_get(session["uid"], uid)
            if not row:
                return jsonify(ok=False, error="有接口已被删除，请刷新页面后重试"), 400
            if row.get("status") != "ok":
                return jsonify(ok=False, error="有自填接口没有通过测速，请先测速"), 400
            if time.time() - (row.get("checked_at") or 0) > 1800:
                return jsonify(ok=False, error="自填接口状态超过 30 分钟，请重新测速"), 400
            mine_ok.append("%s\t%s" % ((row.get("title") or "").replace("\t", " "), row["url"]))
    extra = extra + mine_ok
    if not ids and not extra:
        return jsonify(ok=False, error="至少选一条线路或填一个地址"), 400

    health = core.health_map()
    bad, stale = [], []
    for lid in ids:
        h = health.get(lid)
        if not h or h.get("status") != "ok":
            bad.append(str(lid))
        elif time.time() - (h.get("checked_at") or 0) > 1800:
            stale.append(str(lid))
    if bad:
        return jsonify(ok=False, error="有 %d 条线路未通过测活，请先测活" % len(bad)), 400
    if stale:
        return jsonify(ok=False, error="线路状态超过 30 分钟，请重新测活"), 400

    cfg_now = core.settings()
    failed = []
    for u in extra:
        pure = u.split("\t")[-1]
        try:
            core.agg_item_config(pure, cfg_now)
        except Exception:  # noqa: BLE001
            failed.append(pure)
    if failed:
        return jsonify(ok=False, error="这些地址测活失败：" + "，".join(failed[:3])), 400

    name = (body.get("name") or "").strip()[:40] or ("聚合 " + time.strftime("%m-%d %H:%M"))
    token = core.agg_create(session["uid"], name, ids, extra)
    cfg = core.settings()
    base = (cfg.get("public_base") or "").strip().rstrip("/") or request.host_url.rstrip("/")
    return jsonify(ok=True, token=token, url=base + "/agg/" + token)


@app.post("/tools/aggregate/delete")
@user_required
def tools_aggregate_delete():
    body = request.get_json(force=True, silent=True) or {}
    uid = int(body.get("id") or 0)
    con = core.connect()
    row = con.execute("SELECT token FROM aggregates WHERE id=? AND user_id=?", (uid, session["uid"])).fetchone()
    con.close()
    if row:
        core.agg_cache_drop(row["token"])
    core.agg_delete(session["uid"], uid)
    return jsonify(ok=True)


@app.get("/agg/<token>")
def agg_serve(token: str):
    """Depot：返回配置清单，App 登记后可选其一加载。"""
    con = core.connect()
    row = con.execute("SELECT * FROM aggregates WHERE token=?", (token,)).fetchone()
    con.close()
    if not row:
        abort(404)
    cfg = core.settings()
    base = (cfg.get("public_base") or "").strip().rstrip("/") or request.host_url.rstrip("/")
    items = core.agg_items(dict(row))
    if not items:
        return jsonify(msg="这个聚合接口没有内容"), 200
    depot = core.agg_depot(token, base, items)
    return app.response_class(json.dumps(depot, ensure_ascii=False, indent=1),
                              mimetype="application/json; charset=utf-8")


@app.get("/tools/check")
@user_required
def tools_check():
    return redirect(url_for("tools_aggregate"))


@app.get("/tools/check_old")
@user_required
def tools_check_old():
    con = core.connect()
    links = [dict(r) for r in con.execute(
        "SELECT l.id,l.title,l.url,l.tag FROM nav_links l JOIN nav_cats c ON c.id=l.cat_id "
        "WHERE c.mode='copy' ORDER BY l.cat_id, l.sort, l.id")]
    con.close()
    return render_template("check.html", cfg=core.settings(), links=links,
                           health=core.health_map(), uname=session.get("uname"))


@app.post("/api/tools/check")
@user_required
def api_tools_check():
    body = request.get_json(force=True, silent=True) or {}
    raw = body.get("urls") or ""
    if isinstance(raw, list):
        urls = [str(u).strip() for u in raw]
    else:
        urls = [u.strip() for u in re.split(r"[\r\n]+", raw)]
    urls = [u for u in urls if u][:15]
    if not urls:
        return jsonify(ok=False, error="请填写至少一个地址"), 400
    cfg = core.settings()
    out = []
    for u in urls:
        t0 = time.time()
        try:
            data = core.parse_target(u, None, cfg)
            out.append({"url": u, "status": "ok", "sites": data["meta"].get("sites", 0),
                        "lives": data["meta"].get("lives", 0), "strategy": data.get("strategy", ""),
                        "ms": int((time.time() - t0) * 1000)})
        except Exception as e:  # noqa: BLE001
            out.append({"url": u, "status": "fail", "error": f"{e.__class__.__name__}: {e}"[:90],
                        "ms": int((time.time() - t0) * 1000)})
    return jsonify(ok=True, rows=out)


@app.post("/api/tools/check_items")
@user_required
def api_tools_check_items():
    body = request.get_json(force=True, silent=True) or {}
    items = [str(x) for x in (body.get("items") or [])][:40]
    nav_ids, mine_ids = [], []
    for it in items:
        kind, _, sid = it.partition(":")
        if not sid.isdigit():
            continue
        (nav_ids if kind == "n" else mine_ids).append(int(sid))
    cfg = core.settings()
    rows = []
    if nav_ids:
        con = core.connect()
        ph = ",".join("?" * len(nav_ids))
        links = [dict(r) for r in con.execute(
            f"SELECT id,title,url FROM nav_links WHERE id IN ({ph})", nav_ids)]
        con.close()
        for r in core.health_refresh(links, cfg):
            rows.append({"key": "n:%d" % r["id"], "title": r["title"], "status": r["status"],
                         "sites": r.get("sites", 0), "ms": r.get("ms", 0),
                         "error": r.get("error", "")})
    for uid in mine_ids:
        r = core.ul_test(session["uid"], uid, cfg)
        rows.append({"key": "u:%d" % uid, "title": r.get("title", ""), "status": r["status"],
                     "sites": r.get("sites", 0), "ms": r.get("ms", 0), "error": r.get("error", "")})
    return jsonify(ok=True, rows=rows)


@app.post("/api/tools/check_ids")
@user_required
def api_tools_check_ids():
    body = request.get_json(force=True, silent=True) or {}
    ids = [int(x) for x in (body.get("ids") or []) if str(x).isdigit()][:40]
    if not ids:
        return jsonify(ok=False, error="没有要测的线路"), 400
    con = core.connect()
    ph = ",".join("?" * len(ids))
    links = [dict(r) for r in con.execute(
        f"SELECT id,title,url FROM nav_links WHERE id IN ({ph})", ids)]
    con.close()
    rows = core.health_refresh(links, core.settings())
    return jsonify(ok=True, rows=rows)


@app.post("/api/health/refresh")
@user_required
def api_health_refresh():
    con = core.connect()
    links = [dict(r) for r in con.execute(
        "SELECT l.id,l.title,l.url FROM nav_links l JOIN nav_cats c ON c.id=l.cat_id "
        "WHERE c.mode='copy'")]
    con.close()
    rows = core.health_refresh(links, core.settings())
    return jsonify(ok=True, rows=rows)


# ------------------------------------------------------------------ public pages
_health_lock = threading.Lock()
_health_last = [0.0]


def _maybe_refresh_health(cfg) -> None:
    """首页访问时按需后台刷新线路状态（30 分钟一次）。"""
    now = time.time()
    with _health_lock:
        if now - _health_last[0] < 1800:
            return
        _health_last[0] = now

    def work():
        try:
            con = core.connect()
            links = [dict(r) for r in con.execute(
                "SELECT l.id,l.title,l.url FROM nav_links l JOIN nav_cats c ON c.id=l.cat_id "
                "WHERE c.mode='copy'")]
            con.close()
            core.health_refresh(links, cfg)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=work, daemon=True).start()


TVBOX_UA = ("okhttp", "tvbox", "dart", "okhttp/")


def ua_split_payload(cfg, hello: bool = False):
    """TVBox/okhttp UA 时返回 JSON；主站用 ua_json，hello 子域用 ua_json_hello。"""
    raw = (cfg.get("ua_json_hello" if hello else "ua_json") or "").strip()
    if not raw and hello:
        raw = (cfg.get("ua_json") or "").strip()
    if raw.startswith("http"):
        try:
            data = core.parse_target(raw, None, cfg)
            return app.response_class(data["json"], mimetype="application/json; charset=utf-8")
        except core.FetchError as e:
            return jsonify(ok=False, error=str(e)), 502
    if raw:
        return app.response_class(raw, mimetype="application/json; charset=utf-8")
    cats = core.nav_data()
    payload = {
        "name": cfg.get("site_name", ""),
        "sub": cfg.get("site_sub", ""),
        "total": sum(len(c["links"]) for c in cats),
        "groups": [
            {
                "name": c["name"],
                "desc": c["descr"],
                "mode": c["mode"],
                "items": [
                    {"title": l["title"], "desc": l["descr"],
                     "url": l["url"], "tag": l["tag"], "icon": l["icon"]}
                    for l in c["links"]
                ],
            }
            for c in cats
        ],
    }
    return app.response_class(json.dumps(payload, ensure_ascii=False, indent=2),
                              mimetype="application/json; charset=utf-8")


@app.get("/.well-known/acme-challenge/<name>")
def acme_challenge(name):
    """给 Let's Encrypt HTTP 验证用：读 /opt/fuguang/acmeweb 下的文件。"""
    import os as _os
    base = "/opt/fuguang/acmeweb/.well-known/acme-challenge"
    safe = _os.path.basename(name)
    target = _os.path.join(base, safe)
    if not _os.path.isfile(target):
        return "", 404
    with open(target, "rb") as fh:
        return app.response_class(fh.read(), mimetype="text/plain")


@app.get("/")
def home():
    cfg = core.settings()
    ua = (request.headers.get("User-Agent") or "").lower()
    is_tv = any(k in ua for k in TVBOX_UA)
    host = (request.host or "").split(":")[0].lower()
    is_hello = host.startswith("hello.")
    if is_hello:
        if not is_tv:
            base = (cfg.get("public_base") or "http://xn--z7x900a.net").rstrip("/") + "/"
            resp = redirect(base, 302)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        resp = ua_split_payload(cfg, hello=True)
        resp.headers["X-Fg-NoStore"] = "1"
        return resp
    if cfg.get("ua_split") == "1" and is_tv:
        resp = ua_split_payload(cfg)
        resp.headers["X-Fg-NoStore"] = "1"
        return resp
    cats = core.nav_data()
    total = sum(len(c["links"]) for c in cats)
    hero_attrs = []
    for name, key, color in (("颜值", "stat_face", "#ff7eb6"), ("人品", "stat_moral", "#4a94ff"),
                             ("财富", "stat_wealth", "#ffc53d"), ("身材", "stat_body", "#52d6a0")):
        val = cfg.get(key, "0")
        hero_attrs.append({"name": name, "value": val, "color": color,
                           "tier": stat_tier(name, val)})
    hero_lines = [x.strip() for x in (cfg.get("hero_lines") or "").split("\n") if x.strip()]
    flat = []
    for c in cats:
        for l in c["links"]:
            flat.append({"id": l["id"], "title": l["title"], "descr": l["descr"],
                         "url": l["url"], "tag": l["tag"], "icon": l["icon"],
                         "hits": l.get("hits", 0), "mode": c["mode"],
                         "color": c["color"], "ico": c["ico"]})
    flat.sort(key=lambda x: (-int(x["hits"] or 0), x["id"]))
    hot_links = flat[:8]
    health = core.health_map()
    _maybe_refresh_health(cfg)
    _r = render_template("home.html", cfg=cfg, cats=cats, hero_attrs=hero_attrs,
                           hero_lines=hero_lines, hot_links=hot_links, health=health,
                           uname=session.get("uname"),
                           total_links=total, total_cats=len(cats))
    return _r


@app.template_filter("timestamp")
def _fmt_ts(v):
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(int(v)))
    except (TypeError, ValueError, OSError):
        return "—"


@app.template_global()
def icon(name: str):
    """内联 static/icons 下的 SVG（继承 currentColor）。"""
    if not name or "/" in name or "." in name:
        return ""
    path = ROOT / "static" / "icons" / f"{name}.svg"
    if not path.exists():
        return ""
    from markupsafe import Markup
    return Markup(path.read_text(encoding="utf-8"))


@app.get("/bgm")
def bgm():
    """背景音乐：优先发送静态 MP3（支持 Range），旧的 b64 作为回退。"""
    static_audio = ROOT / "static" / "media" / "bgm.mp3"
    if static_audio.exists():
        resp = send_file(static_audio, mimetype="audio/mpeg", conditional=True, max_age=0)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    parts = sorted(ROOT.glob("bgm[0-9]*.b64"), key=lambda p: int("".join(c for c in p.stem if c.isdigit()) or 0))
    if not parts:
        abort(404)
    buf = []
    for p in parts:
        buf.append("".join(ch for ch in p.read_text(encoding="utf-8", errors="ignore") if ch in BASE64_ALPHABET))
    raw = "".join(buf)
    try:
        data = base64.b64decode(raw + "=" * (-len(raw) % 4))
    except Exception:
        abort(404)
    resp = app.response_class(data, mimetype="audio/mpeg")
    resp.headers["Cache-Control"] = "public, max-age=604800"
    resp.headers["Accept-Ranges"] = "none"
    return resp


@app.get("/asset/<name>")
def asset(name: str):
    """静态小图：从 <name>.b64 读取输出（PNG）。"""
    if not name or "/" in name or "." in name:
        abort(404)
    path = ROOT / f"{name}.b64"
    if not path.exists():
        abort(404)
    try:
        data = base64.b64decode("".join(ch for ch in path.read_text(encoding="utf-8", errors="ignore")
                                        if ch in BASE64_ALPHABET))
    except Exception:
        abort(404)
    resp = app.response_class(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


@app.get("/bgimg/<name>")
def bgimg(name: str):
    """首页背景图：从 bgimg{n}.b64 读取并输出。"""
    digits = "".join(ch for ch in name if ch.isdigit())
    path = ROOT / f"bgimg{digits}.b64"
    if not digits or not path.exists():
        abort(404)
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        raw = "".join(ch for ch in raw if ch in BASE64_ALPHABET)
        data = base64.b64decode(raw + "=" * (-len(raw) % 4))
    except Exception:
        abort(404)
    resp = app.response_class(data, mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


@app.get("/tool")
def index():
    cfg = core.settings()
    con = core.connect()
    presets = []
    for r in con.execute("SELECT id,name,url,hits FROM presets WHERE enabled=1 ORDER BY sort,id"):
        item = dict(r)
        item["display"] = core.pretty_url(item["url"])
        presets.append(item)
    con.close()
    return render_template("index.html", cfg=cfg, presets=presets)


@app.get("/__v")
def _ver():
    return "c-hello-cached", 200, {"Cache-Control": "no-store"}


@app.get("/tv")
def tv_config():
    """给 TVBox / 空壳用的配置地址（与 UA 无关，可被 CDN 缓存）。"""
    host = (request.host or "").split(":")[0].lower()
    return ua_split_payload(core.settings(), hello=host.startswith("hello."))


@app.post("/api/hit")
def api_hit():
    body = request.get_json(force=True, silent=True) or {}
    nid = int(body.get("id") or 0)
    if not nid:
        return jsonify(ok=False), 400
    con = core.connect()
    con.execute("UPDATE nav_links SET hits=COALESCE(hits,0)+1 WHERE id=?", (nid,))
    con.commit()
    row = con.execute("SELECT hits FROM nav_links WHERE id=?", (nid,)).fetchone()
    con.close()
    return jsonify(ok=True, hits=row["hits"] if row else 0)


@app.post("/api/parse")
def api_parse():
    ip = client_ip()
    if not rate_limit(f"parse:{ip}", 20):
        return jsonify(ok=False, error="请求太频繁，歇一会儿再试"), 429
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    content = (body.get("content") or "").strip()
    cfg = core.settings()
    started = time.time()
    try:
        result = core.parse_target(url or None, content or None, cfg)
    except core.FetchError as e:
        core.log("parse", ip, url or "(pasted)", "error", 0,
                 int((time.time() - started) * 1000), str(e))
        return jsonify(ok=False, error=str(e)), 400
    except Exception as e:  # noqa: BLE001
        core.log("parse", ip, url or "(pasted)", "error", 0, 0, repr(e))
        return jsonify(ok=False, error=f"解析异常：{e.__class__.__name__}"), 500

    core.log("parse", ip, url or "(pasted)", "ok", len(result["json"]),
             result["meta"]["ms"], result["strategy"])
    if url:
        con = core.connect()
        con.execute("UPDATE presets SET hits=hits+1 WHERE url=?", (url,))
        con.commit()
        con.close()
    return jsonify(ok=True, **result)


@app.post("/api/encrypt")
def api_encrypt():
    """JSON 压缩 → AES → Base64；也可以塞进一张图片里。"""
    ip = client_ip()
    if not rate_limit(f"enc:{ip}", 20):
        return jsonify(ok=False, error="请求太频繁"), 429
    body = request.get_json(silent=True) or {}
    content = (body.get("content") or "").strip()
    mode = body.get("mode") or "text"
    image_data = body.get("image") or ""
    if not content:
        return jsonify(ok=False, error="先把配置 JSON 贴进来"), 400

    cfg = core.settings()
    secret = cfg.get("secret") or "feimao"
    started = time.time()
    try:
        result = core.encrypt_config(content, secret)
    except json.JSONDecodeError as e:
        return jsonify(ok=False, error=f"不是合法 JSON：{e}"), 400
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"加密失败：{e.__class__.__name__}"), 500

    out = {"ok": True, "mode": mode, "text": result["text"],
           "plain_bytes": result["plain_bytes"], "cipher_bytes": result["cipher_bytes"]}

    if mode == "image":
        if not image_data.startswith("data:image/"):
            return jsonify(ok=False, error="请先上传一张 PNG 或 JPEG 图片"), 400
        try:
            raw = base64.b64decode(image_data.split(",", 1)[1])
            tag = cfg.get("image_tag") or "feimaomm"
            payload = core.image_payload(content, tag)
            stamped, kind = core.embed_in_image(raw, payload)
            out["text"] = payload
            out["cipher_bytes"] = len(payload)
        except Exception as e:  # noqa: BLE001
            return jsonify(ok=False, error=f"图片处理失败：{e}"), 400
        out["image"] = "data:image/%s;base64,%s" % (
            "jpeg" if kind == "jpeg" else "png", base64.b64encode(stamped).decode())
        out["image_bytes"] = len(stamped)

    core.log("encrypt", ip, mode, "ok", len(result["text"]),
             int((time.time() - started) * 1000), secret[:2] + "***")
    return jsonify(**out)


@app.post("/api/package")
def api_package():
    ip = client_ip()
    if core.settings().get("allow_package") != "1":
        return jsonify(ok=False, error="管理员已关闭本地包导出"), 403
    if not rate_limit(f"pkg:{ip}", 5, 120):
        return jsonify(ok=False, error="打包请求太频繁"), 429
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    if not url:
        return jsonify(ok=False, error="缺少接口地址"), 400
    cfg = core.settings()
    started = time.time()
    try:
        blob, errors = core.build_package(url, cfg)
    except core.FetchError as e:
        core.log("package", ip, url, "error", 0, int((time.time() - started) * 1000), str(e))
        return jsonify(ok=False, error=str(e)), 400
    core.log("package", ip, url, "ok", len(blob), int((time.time() - started) * 1000),
             f"{len(errors)} warnings")
    return send_file(io.BytesIO(blob), mimetype="application/zip", as_attachment=True,
                     download_name=f"local-package-{int(time.time())}.zip")


@app.post("/api/jar")
def api_jar():
    """Extract the spider jar referenced by a config and stream it down."""
    ip = client_ip()
    if not rate_limit(f"jar:{ip}", 6, 120):
        return jsonify(ok=False, error="请求太频繁，稍后再试"), 429
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    content = (body.get("content") or "").strip()
    if not url and not content:
        return jsonify(ok=False, error="缺少接口地址或内容"), 400

    cfg = core.settings()
    started = time.time()
    try:
        parsed = core.parse_target(url or None, content or None, cfg)
    except core.FetchError as e:
        core.log("jar", ip, url or "(pasted)", "error", 0, int((time.time() - started) * 1000), str(e))
        return jsonify(ok=False, error=str(e)), 400

    spider = str(parsed["config"].get("spider") or "").strip()
    jar_url = spider.split(";")[0].strip()
    if not jar_url.lower().startswith(("http://", "https://")):
        core.log("jar", ip, url or "(pasted)", "error", 0, 0, "no spider")
        return jsonify(ok=False, error="这个配置里没有可下载的引擎包"), 400

    try:
        blob, _, _ = core.http_get(jar_url, cfg.get("client_ua") or core.DEFAULT_UA,
                                   int(cfg.get("timeout") or 25), limit=30 * 1024 * 1024)
    except core.FetchError as e:
        core.log("jar", ip, jar_url, "error", 0, int((time.time() - started) * 1000), str(e))
        return jsonify(ok=False, error=f"引擎包下载失败：{e}"), 400

    actual = hashlib.md5(blob).hexdigest()
    expected = spider.split(";")[2].strip().lower() if len(spider.split(";")) > 2 else ""
    match = (not expected) or expected == actual

    path = urlsplit(jar_url).path
    name = path.rsplit("/", 1)[-1] or "spider.jar"
    if not name.lower().endswith(".jar"):
        name = (name.rsplit(".", 1)[0] if "." in name else name) + ".jar"
    name = "".join(ch for ch in name if ch.isalnum() or ch in "._-") or "spider.jar"

    core.log("jar", ip, jar_url, "ok", len(blob), int((time.time() - started) * 1000),
             f"md5 {'ok' if match else 'mismatch'}")
    resp = send_file(io.BytesIO(blob), mimetype="application/java-archive",
                     as_attachment=True, download_name=name)
    resp.headers["X-Jar-Md5"] = actual
    resp.headers["X-Jar-Md5-Expected"] = expected
    resp.headers["X-Jar-Md5-Match"] = "1" if match else "0"
    return resp


# ------------------------------------------------------------------ admin auth
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None
    if request.method == "POST":
        ip = client_ip()
        if not rate_limit(f"login:{ip}", 8, 300):
            error = "尝试次数过多，请 5 分钟后再试"
        else:
            u = (request.form.get("username") or "").strip()
            p = request.form.get("password") or ""
            con = core.connect()
            row = con.execute("SELECT * FROM admins WHERE username=?", (u,)).fetchone()
            con.close()
            if row and check_password_hash(row["pw_hash"], p):
                session.clear()
                session["admin"] = u
                session.permanent = True
                return redirect(url_for("admin_home"))
            error = "账号或密码不对"
    return render_template("admin_login.html", cfg=core.settings(), error=error)


@app.post("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("index"))


# ------------------------------------------------------------------ admin ui
@app.get("/admin")
@admin_required
def admin_home():
    cfg = core.settings()
    con = core.connect()
    presets = []
    for r in con.execute("SELECT * FROM presets ORDER BY sort,id"):
        item = dict(r)
        item["display"] = core.pretty_url(item["url"])
        presets.append(item)
    logs = [dict(r) for r in con.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 60")]
    stats = {
        "presets": con.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"],
        "enabled": con.execute("SELECT COUNT(*) c FROM presets WHERE enabled=1").fetchone()["c"],
        "parses": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='parse'").fetchone()["c"],
        "ok": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='parse' AND status='ok'").fetchone()["c"],
        "packages": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='package'").fetchone()["c"],
        "clicks": con.execute("SELECT COALESCE(SUM(hits),0) c FROM nav_links").fetchone()["c"],
    }
    con.close()
    return render_template("admin.html", cfg=cfg, presets=presets, logs=logs,
                           nav_cats=core.nav_data(), stats=stats, admin=session.get("admin"))


# ------------------------------------------------------------------ admin api
@app.get("/admin/api/overview")
@admin_required
def api_overview():
    con = core.connect()
    stats = {
        "presets": con.execute("SELECT COUNT(*) c FROM presets").fetchone()["c"],
        "parses": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='parse'").fetchone()["c"],
        "ok": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='parse' AND status='ok'").fetchone()["c"],
        "packages": con.execute("SELECT COUNT(*) c FROM logs WHERE kind='package'").fetchone()["c"],
        "clicks": con.execute("SELECT COALESCE(SUM(hits),0) c FROM nav_links").fetchone()["c"],
    }
    top = [dict(r) for r in con.execute(
        "SELECT name,url,hits FROM presets ORDER BY hits DESC LIMIT 8")]
    con.close()
    return jsonify(ok=True, stats=stats, top=top)


@app.post("/admin/api/settings")
@admin_required
def api_settings():
    body = request.get_json(silent=True) or {}
    allowed = {"site_name", "site_sub", "hero_title", "hero_sub", "footer_text",
               "wechat_name", "wechat_qr", "logo", "client_ua", "timeout",
               "allow_package", "accent", "announce", "notice_enabled", "secret", "helper_api", "helper_enabled", "enc_note", "enc_hint", "image_tag", "dec_hint", "show_footer", "public_base", "reg_mode", "smtp_host", "smtp_port", "smtp_user",
               "smtp_pass", "smtp_from", "smtp_ssl", "ua_split", "ua_json", "ua_json_hello", "stat_face", "stat_wealth", "stat_moral", "stat_body", "hero_lines"}
    items = {k: v for k, v in body.items() if k in allowed}
    if "timeout" in items:
        try:
            items["timeout"] = str(max(5, min(120, int(items["timeout"]))))
        except (TypeError, ValueError):
            items.pop("timeout")
    if "client_ua" in items and not str(items["client_ua"]).strip():
        items["client_ua"] = core.DEFAULT_UA
    if "secret" in items:
        sec = str(items["secret"]).strip()
        items["secret"] = sec[:64] if sec else "feimao"
    core.save_settings(items)
    return jsonify(ok=True, settings=core.settings())


@app.post("/admin/api/presets")
@admin_required
def api_presets_create():
    body = request.get_json(silent=True) or {}
    name = (body.get("name") or "").strip()
    url = (body.get("url") or "").strip()
    if not name or not url:
        return jsonify(ok=False, error="名称和地址都要填"), 400
    raw = url if "://" in url else "http://" + url
    try:
        core.normalize_url(raw)
    except core.FetchError as e:
        return jsonify(ok=False, error=str(e)), 400
    con = core.connect()
    cur = con.execute("INSERT INTO presets(name,url,sort,enabled) VALUES(?,?,?,?)",
                      (name, raw, int(body.get("sort") or 0), 1 if body.get("enabled", True) else 0))
    con.commit()
    row = dict(con.execute("SELECT * FROM presets WHERE id=?", (cur.lastrowid,)).fetchone())
    con.close()
    return jsonify(ok=True, preset=row)


@app.put("/admin/api/presets/<int:pid>")
@admin_required
def api_presets_update(pid: int):
    body = request.get_json(silent=True) or {}
    con = core.connect()
    row = con.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone()
    if not row:
        con.close()
        return jsonify(ok=False, error="线路不存在"), 404
    name = (body.get("name") or row["name"]).strip()
    url = (body.get("url") or row["url"]).strip()
    raw = url if "://" in url else "http://" + url
    try:
        core.normalize_url(raw)
    except core.FetchError as e:
        con.close()
        return jsonify(ok=False, error=str(e)), 400
    url = raw
    con.execute("UPDATE presets SET name=?,url=?,sort=?,enabled=? WHERE id=?",
                (name, url, int(body.get("sort", row["sort"])),
                 1 if body.get("enabled", bool(row["enabled"])) else 0, pid))
    con.commit()
    updated = dict(con.execute("SELECT * FROM presets WHERE id=?", (pid,)).fetchone())
    con.close()
    return jsonify(ok=True, preset=updated)


@app.delete("/admin/api/presets/<int:pid>")
@admin_required
def api_presets_delete(pid: int):
    con = core.connect()
    con.execute("DELETE FROM presets WHERE id=?", (pid,))
    con.commit()
    con.close()
    return jsonify(ok=True)


@app.post("/admin/api/nav/cat")
@admin_required
def api_nav_cat():
    body = request.get_json(force=True, silent=True) or {}
    name = (body.get("name") or "").strip()
    if not name:
        return jsonify(ok=False, error="分区名称不能为空"), 400
    con = core.connect()
    if body.get("id"):
        con.execute("UPDATE nav_cats SET name=?,descr=?,color=?,mode=?,sort=? WHERE id=?",
                    (name, body.get("descr") or "", body.get("color") or "#1677ff",
                     "copy" if body.get("mode") == "copy" else "link",
                     int(body.get("sort") or 0), int(body["id"])))
    else:
        cur = con.execute("INSERT INTO nav_cats(name,descr,color,mode,sort) VALUES(?,?,?,?,?)",
                          (name, body.get("descr") or "", body.get("color") or "#1677ff",
                           "copy" if body.get("mode") == "copy" else "link",
                           int(body.get("sort") or 0)))
        body["id"] = cur.lastrowid
    con.commit()
    con.close()
    return jsonify(ok=True, id=body["id"])


@app.post("/admin/api/nav/cat/delete")
@admin_required
def api_nav_cat_delete():
    body = request.get_json(force=True, silent=True) or {}
    cid = int(body.get("id") or 0)
    if not cid:
        return jsonify(ok=False, error="缺少 id"), 400
    con = core.connect()
    con.execute("DELETE FROM nav_links WHERE cat_id=?", (cid,))
    con.execute("DELETE FROM nav_cats WHERE id=?", (cid,))
    con.commit()
    con.close()
    return jsonify(ok=True)


@app.post("/admin/api/nav/link")
@admin_required
def api_nav_link():
    body = request.get_json(force=True, silent=True) or {}
    title = (body.get("title") or "").strip()
    url = (body.get("url") or "").strip()
    cat_id = int(body.get("cat_id") or 0)
    if not title or not cat_id:
        return jsonify(ok=False, error="标题和分区必填"), 400
    con = core.connect()
    if body.get("id"):
        con.execute("UPDATE nav_links SET cat_id=?,title=?,descr=?,url=?,tag=?,icon=?,sort=? WHERE id=?",
                    (cat_id, title, body.get("descr") or "", url, body.get("tag") or "",
                     body.get("icon") or "", int(body.get("sort") or 0), int(body["id"])))
    else:
        raw_sort = body.get("sort")
        if raw_sort in (None, ""):
            row = con.execute("SELECT COALESCE(MAX(sort), -1) + 1 n FROM nav_links WHERE cat_id=?",
                              (cat_id,)).fetchone()
            sort_val = int(row["n"])
        else:
            sort_val = int(raw_sort)
        cur = con.execute("INSERT INTO nav_links(cat_id,title,descr,url,tag,icon,sort) VALUES(?,?,?,?,?,?,?)",
                          (cat_id, title, body.get("descr") or "", url, body.get("tag") or "",
                           body.get("icon") or "", sort_val))
        body["id"] = cur.lastrowid
    con.commit()
    con.close()
    return jsonify(ok=True, id=body["id"])


@app.post("/admin/api/nav/link/delete")
@admin_required
def api_nav_link_delete():
    body = request.get_json(force=True, silent=True) or {}
    lid = int(body.get("id") or 0)
    if not lid:
        return jsonify(ok=False, error="缺少 id"), 400
    con = core.connect()
    con.execute("DELETE FROM nav_links WHERE id=?", (lid,))
    con.commit()
    con.close()
    return jsonify(ok=True)


@app.post("/admin/api/password")
@admin_required
def api_password():
    body = request.get_json(silent=True) or {}
    old, new = body.get("old") or "", body.get("new") or ""
    if len(new) < 8:
        return jsonify(ok=False, error="新密码至少 8 位"), 400
    con = core.connect()
    row = con.execute("SELECT * FROM admins WHERE username=?", (session.get("admin"),)).fetchone()
    if not row or not check_password_hash(row["pw_hash"], old):
        con.close()
        return jsonify(ok=False, error="原密码不对"), 400
    con.execute("UPDATE admins SET pw_hash=? WHERE id=?", (generate_password_hash(new), row["id"]))
    con.commit()
    con.close()
    session.clear()
    return jsonify(ok=True, relogin=True)


@app.get("/admin/api/users")
@admin_required
def admin_api_users():
    con = core.connect()
    rows = [dict(r) for r in con.execute(
        "SELECT u.id,u.username,u.created_at,u.last_login,u.disabled,"
        "(SELECT COUNT(*) FROM aggregates a WHERE a.user_id=u.id) aggs "
        "FROM users u ORDER BY u.id DESC")]
    con.close()
    return jsonify(ok=True, rows=rows)


@app.post("/admin/api/user")
@admin_required
def admin_api_user_save():
    body = request.get_json(force=True, silent=True) or {}
    uid = int(body.get("id") or 0)
    if not uid:
        return jsonify(ok=False), 400
    disabled = 1 if str(body.get("disabled")) in ("1", "true", "True") else 0
    con = core.connect()
    con.execute("UPDATE users SET disabled=? WHERE id=?", (disabled, uid))
    con.commit()
    con.close()
    return jsonify(ok=True)


@app.post("/admin/api/user/delete")
@admin_required
def admin_api_user_delete():
    body = request.get_json(force=True, silent=True) or {}
    uid = int(body.get("id") or 0)
    con = core.connect()
    con.execute("DELETE FROM aggregates WHERE user_id=?", (uid,))
    con.execute("DELETE FROM users WHERE id=?", (uid,))
    con.commit()
    con.close()
    return jsonify(ok=True)


@app.get("/admin/api/invites")
@admin_required
def admin_api_invites():
    return jsonify(ok=True, rows=core.invite_list(), stats=core.invite_stats())


@app.post("/admin/api/invite")
@admin_required
def admin_api_invite_create():
    body = request.get_json(force=True, silent=True) or {}
    count = int(body.get("count") or 1)
    note = (body.get("note") or "").strip()[:40]
    codes = core.invite_create(count, note, session.get("admin") or "admin")
    return jsonify(ok=True, codes=codes)


@app.post("/admin/api/invite/delete")
@admin_required
def admin_api_invite_delete():
    body = request.get_json(force=True, silent=True) or {}
    code = (body.get("code") or "").strip().upper()
    if code:
        core.invite_delete(code)
    return jsonify(ok=True)


@app.get("/admin/api/logs")
@admin_required
def api_logs():
    con = core.connect()
    rows = [dict(r) for r in con.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 200")]
    con.close()
    return jsonify(ok=True, logs=rows)


@app.post("/admin/api/upload")
@admin_required
def api_upload():
    kind = request.args.get("kind", "logo")
    if kind not in ("logo", "qr"):
        return jsonify(ok=False, error="未知类型"), 400
    f = request.files.get("file")
    if not f:
        return jsonify(ok=False, error="没有文件"), 400
    try:
        from PIL import Image
        img = Image.open(f.stream)
        img.load()
    except Exception:
        return jsonify(ok=False, error="不是有效图片"), 400
    img.thumbnail((512, 512))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    out_dir = ROOT / "static" / "uploads"
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{kind}-{int(time.time())}.png"
    img.save(out_dir / name, "PNG", optimize=True)
    path = f"/static/uploads/{name}"
    core.save_settings({"wechat_qr" if kind == "qr" else "logo": path})
    return jsonify(ok=True, path=path)


# ------------------------------------------------------------------ misc
@app.get("/healthz")
def healthz():
    return jsonify(ok=True, ts=int(time.time()))


@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api") or request.path.startswith("/admin/api"):
        return jsonify(ok=False, error="接口不存在"), 404
    return render_template("404.html", cfg=core.settings()), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8777"))
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"\n  浮光工具箱  ->  http://{host}:{port}")
    print(f"  后台入口    ->  http://{host}:{port}/admin   "
          f"({DEFAULT_ADMIN[0]} / {'*' * len(DEFAULT_ADMIN[1])})")
    if DEFAULT_ADMIN[1] == "fuguang2026":
        print("  提示：正在使用默认密码，登录后请到「账号安全」里改掉。")
    print()
    app.run(host=host, port=port, debug=False, threaded=True)
