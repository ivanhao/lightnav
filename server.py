#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LightNav —— 轻量本地网址导航页（Python 单文件版，零第三方依赖）

改写自 luis330/PrivLink 的核心设计（本地 SQLite + 自动抓取图标/标题 + 卡片跳转），
精简掉插件市场、导入导出、多部署后端等功能。

只用 Python 标准库：sqlite3 / http.server / urllib / hmac 等。
数据全部保存在 ./data/nav.db，图标在 ./data/icons/。

运行：  python3 server.py
密码：  设置 NAV_PASSWORD 环境变量；或首次启动自动生成并写入 data/password.txt
端口：  NAV_PORT=8000（默认）    数据目录：NAV_DATA_DIR=./data
打包：  pyinstaller -F -n lightnav server.py
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("NAV_DATA_DIR", ROOT / "data"))
ICON_DIR = DATA_DIR / "icons"
DB_PATH = DATA_DIR / "nav.db"
PORT = int(os.environ.get("NAV_PORT", "8000"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
ICON_DIR.mkdir(parents=True, exist_ok=True)


# ---------- 密码与会话 ----------

def _load_secret() -> bytes:
    path = DATA_DIR / "secret.key"
    if path.exists():
        return path.read_bytes().strip()
    key = secrets.token_hex(32).encode()
    path.write_bytes(key)
    os.chmod(path, 0o600)
    return key


SECRET = _load_secret()

_pass_file = DATA_DIR / "password.txt"
_env_password = os.environ.get("NAV_PASSWORD")
# 优先级：web 端修改密码后写入的 password.txt > 环境变量 > 首次自动生成。
# 这样在页面上改密码可以持久生效，即使环境变量里还是旧密码。
# 注意：password.txt 若因属主/权限问题读不到，必须回退到环境变量，
# 不能让服务启动失败（systemd 下会陷入崩溃重启循环）。
PASSWORD = ""
_password_from_file = False
if _pass_file.exists():
    try:
        PASSWORD = _pass_file.read_text(encoding="utf-8").strip()
        _password_from_file = bool(PASSWORD)
    except OSError as e:
        print(f"警告：无法读取 {_pass_file}（{e}），改用环境变量密码", flush=True)
if not PASSWORD and _env_password:
    PASSWORD = _env_password
if not PASSWORD:
    PASSWORD = secrets.token_urlsafe(9)
    try:
        _pass_file.write_text(PASSWORD, encoding="utf-8")
        os.chmod(_pass_file, 0o600)
    except OSError as e:
        print(f"警告：无法写入 {_pass_file}（{e}）；密码只在本次运行有效", flush=True)

SESSION_COOKIE = "lightnav_sid"
SESSION_TTL = 60 * 60 * 24 * 7  # 7 天
_failed_logins: dict[str, tuple[float, int]] = {}
_failed_lock = threading.Lock()


def make_session() -> str:
    exp = str(int(time.time()) + SESSION_TTL)
    sig = hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()
    return exp + "." + sig


def valid_session(token: str) -> bool:
    try:
        exp, sig = token.split(".", 1)
        expect = hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expect) and int(exp) > time.time()
    except Exception:
        return False


def is_authed(handler: BaseHTTPRequestHandler) -> bool:
    try:
        cookies = SimpleCookie()
        cookies.load(handler.headers.get("Cookie", ""))
        morsel = cookies.get(SESSION_COOKIE)
        return bool(morsel and valid_session(morsel.value))
    except Exception:
        return False


def login_allowed(ip: str) -> bool:
    now = time.time()
    with _failed_lock:
        ts, count = _failed_logins.get(ip, (0, 0))
        if now - ts > 300:
            count = 0
        if count >= 8:
            return False
    return True


def note_failed_login(ip: str) -> None:
    now = time.time()
    with _failed_lock:
        ts, count = _failed_logins.get(ip, (0, 0))
        if now - ts > 300:
            count = 0
        _failed_logins[ip] = (now, count + 1)


def clear_failed_login(ip: str) -> None:
    with _failed_lock:
        _failed_logins.pop(ip, None)


# ---------- 数据库 ----------

_db = sqlite3.connect(DATA_DIR / "nav.db", check_same_thread=False)
_db.row_factory = sqlite3.Row
_db_lock = threading.Lock()
with _db_lock:
    _db.execute("""
        CREATE TABLE IF NOT EXISTS links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            url TEXT NOT NULL UNIQUE,
            icon TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '未分类',
            auth_required INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    # 旧库迁移：补 auth_required / updated_at 列
    cols = {row[1] for row in _db.execute("PRAGMA table_info(links)").fetchall()}
    if "auth_required" not in cols:
        _db.execute("ALTER TABLE links ADD COLUMN auth_required INTEGER NOT NULL DEFAULT 0")
    if "updated_at" not in cols:
        # SQLite 的 ALTER TABLE 不支持非常量默认值，先用常量，再用 created_at 回填
        _db.execute("ALTER TABLE links ADD COLUMN updated_at TEXT NOT NULL DEFAULT '1970-01-01'")
        # 旧数据：使 updated_at 与 created_at 一致，不伪造一个不存在的修改时间
        _db.execute("UPDATE links SET updated_at = created_at")
    _db.commit()


def list_links(include_private: bool) -> list[dict]:
    with _db_lock:
        if include_private:
            rows = _db.execute(
                "SELECT id,title,url,icon,category,auth_required,sort_order,created_at,updated_at FROM links ORDER BY sort_order,id"
            ).fetchall()
        else:
            rows = _db.execute(
                "SELECT id,title,url,icon,category,auth_required,sort_order,created_at,updated_at "
                "FROM links WHERE auth_required=0 ORDER BY sort_order,id"
            ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        d["auth_required"] = bool(d["auth_required"])
        result.append(d)
    return result


def find_by_url(url: str) -> bool:
    with _db_lock:
        return _db.execute("SELECT 1 FROM links WHERE url=?", (url,)).fetchone() is not None


def create_link(title: str, url: str, icon: str, category: str, auth_required: bool) -> int:
    with _db_lock:
        maximum = _db.execute("SELECT COALESCE(MAX(sort_order),0) FROM links").fetchone()[0]
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        cur = _db.execute(
            "INSERT INTO links(title,url,icon,category,auth_required,sort_order,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (title, url, icon, category, 1 if auth_required else 0, maximum + 1, now, now),
        )
        _db.commit()
        return cur.lastrowid


def update_link(link_id: int, title: str, url: str, icon: str, category: str, auth_required: bool) -> bool:
    with _db_lock:
        cur = _db.execute(
            "UPDATE links SET title=?,url=?,icon=?,category=?,auth_required=?,updated_at=datetime('now') WHERE id=?",
            (title, url, icon, category, 1 if auth_required else 0, link_id),
        )
        _db.commit()
        return cur.rowcount > 0


def delete_link(link_id: int) -> bool:
    with _db_lock:
        cur = _db.execute("DELETE FROM links WHERE id=?", (link_id,))
        _db.commit()
        return cur.rowcount > 0


# ---------- URL / 图标工具 ----------

def normalize_url(raw) -> str | None:
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value:
        return None
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
        host = parsed.hostname.lower()
        if not re.fullmatch(r"[A-Za-z0-9.\[\]:-]+", host):
            return None
        # 归一化主机名大小写与默认端口，避免同一网址被当作两条重复记录。
        try:
            port = parsed.port
        except ValueError:
            return None
        scheme = parsed.scheme.lower()
        default_port = 443 if scheme == "https" else 80
        netloc = f"[{host}]" if ":" in host else host
        if port and port != default_port:
            netloc += f":{port}"
        return urllib.parse.urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))
    except Exception:
        return None


def is_public_host(hostname: str) -> bool:
    """防 SSRF：拒绝内网 / 回环 / 链路本地 / 云元数据地址。"""
    h = hostname.lower().strip("[]")
    if h in ("localhost", "metadata.google.internal") or h.endswith((".localhost", ".local")):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        return True


def _fetch_bytes(url: str, timeout: float, limit: int):
    if not is_public_host(urllib.parse.urlsplit(url).hostname or ""):
        return None, ""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; LightNav/1.0)",
        "Accept": "text/html,image/*,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(limit + 1)
        if len(data) > limit:
            return None, ""
        return data, resp.headers.get("Content-Type", "").split(";")[0].strip().lower()


def fetch_metadata(url: str) -> tuple[str, str]:
    """返回 (标题, 图标本地路径)；任何失败都返回空。此函数只在后台线程调用。"""
    html_text = ""
    try:
        data, _ = _fetch_bytes(url, 6, 300_000)
        if data:
            html_text = data.decode("utf-8", "ignore")
    except Exception:
        pass

    title = ""
    icon_candidates: list[str] = []
    if html_text:
        link = re.search(r"<link[^>]+rel=['\"][^'\"]*icon[^'\"]*['\"][^>]*>", html_text, re.I)
        if link:
            href = re.search(r"href=['\"]([^'\"]+)['\"]", link.group(0), re.I)
            if href:
                icon_candidates.append(urllib.parse.urljoin(url, html.unescape(href.group(1))))
        og = (re.search(r"<meta[^>]+property=['\"]og:site_name['\"][^>]+content=['\"]([^'\"]+)['\"]", html_text, re.I)
              or re.search(r"<meta[^>]+content=['\"]([^'\"]+)['\"][^>]+property=['\"]og:site_name['\"]", html_text, re.I))
        tag = re.search(r"<title[^>]*>([\s\S]*?)</title>", html_text, re.I)
        raw_title = og.group(1) if og else (tag.group(1) if tag else "")
        title = re.sub(r"<[^>]*>", "", html.unescape(raw_title)).strip()[:80]

    icon_candidates.append(urllib.parse.urljoin(url, "/favicon.ico"))
    icon = ""
    for candidate in icon_candidates[:2]:
        icon = download_icon(candidate)
        if icon:
            break
    return title, icon


def download_icon(url: str) -> str:
    allowed = {
        "image/png": "png", "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico",
        "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg",
    }
    try:
        data, ctype = _fetch_bytes(url, 5, 512 * 1024)
        if not data or ctype not in allowed:
            return ""
        ext = allowed[ctype]
        if ext == "svg" and re.search(r"<script|on\w+\s*=", data.decode("utf-8", "ignore"), re.I):
            return ""
        name = f"{int(time.time()*1000)}-{os.urandom(4).hex()}.{ext}"
        (ICON_DIR / name).write_bytes(data)
        return "/icons/" + name
    except Exception:
        return ""


def enrich_in_background(link_id: int, url: str, given_title: bool, given_icon: bool,
                         orig_title: str, orig_icon: str) -> None:
    """后台抓取标题/图标，只回填用户留空的字段；用户期间改动过则跳过（乐观锁）。"""
    def work():
        try:
            meta_title, meta_icon = fetch_metadata(url)
        except Exception:
            return
        new_title = orig_title if given_title or not meta_title else meta_title[:80]
        new_icon = orig_icon if given_icon or not meta_icon else meta_icon
        if new_title == orig_title and new_icon == orig_icon:
            return
        with _db_lock:
            _db.execute(
                "UPDATE links SET title=?,icon=?,updated_at=datetime('now') WHERE id=? AND title=? AND icon=?",
                (new_title, new_icon, link_id, orig_title, orig_icon),
            )
            _db.commit()

    threading.Thread(target=work, daemon=True, name=f"enrich-{link_id}").start()


# ---------- HTTP 服务 ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "LightNav/1.0"

    def log_message(self, fmt, *args):
        pass

    def client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "unknown"

    def send_json(self, status: int, data, extra: dict | None = None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path):
        if not path.is_file():
            return self.send_error(404, "Not Found")
        types = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
                 ".png": "image/png", ".ico": "image/x-icon", ".jpg": "image/jpeg",
                 ".webp": "image/webp"}
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", types.get(path.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        # 图标含私有站点 favicon，禁止缓存到磁盘以外的中间层
        self.send_header("Cache-Control", "no-store" if path.parent == ICON_DIR else "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length > 100_000:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length).decode("utf-8", "ignore")
        return json.loads(raw) if raw.strip() else {}

    def require_auth(self) -> bool:
        if not is_authed(self):
            self.send_json(401, {"error": "需要先登录"})
            return False
        return True

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/export":
            # 导出全部链接（需登录），格式与 nav_export_*.json 一致，可往返导入
            if not self.require_auth():
                return
            with _db_lock:
                rows = _db.execute(
                    "SELECT title,url,icon,category,auth_required FROM links ORDER BY sort_order,id"
                ).fetchall()
            categories: dict = {}
            for r in rows:
                cat = r["category"] or "未分类"
                categories.setdefault(cat, {"isHidden": False, "links": []})["links"].append({
                    "name": r["title"],
                    "url": r["url"],
                    "tips": r["url"],
                    "icon": r["icon"],
                    "isPrivate": bool(r["auth_required"]),
                    "isDirect": False,
                    "category": cat,
                })
            return self.send_json(200, {"categories": categories})
        if path == "/api/links":
            # 未登录只返回公开链接；登录后可看全部
            return self.send_json(200, {"links": list_links(is_authed(self)),
                                        "authed": is_authed(self)})
        if path == "/api/auth/status":
            return self.send_json(200, {"authed": is_authed(self)})
        if path.startswith("/icons/"):
            name = os.path.basename(path)
            if not re.fullmatch(r"[\w.-]+", name):
                return self.send_error(400, "Bad Request")
            return self.send_file(ICON_DIR / name)
        if path.startswith("/api/"):
            return self.send_json(404, {"error": "API 不存在"})
        target = "index.html" if path == "/" else path.lstrip("/")
        if not re.fullmatch(r"[\w./-]+", target) or ".." in target:
            return self.send_error(400, "Bad Request")
        self.send_file(ROOT / "public" / target)

    def do_POST(self):
        global PASSWORD, SECRET, _password_from_file
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/login":
            ip = self.client_ip()
            if not login_allowed(ip):
                return self.send_json(429, {"error": "尝试次数过多，请稍后再试"})
            try:
                body = self.read_json()
            except Exception:
                return self.send_json(400, {"error": "请求格式错误"})
            supplied = str(body.get("password") or "")
            if not hmac.compare_digest(supplied, PASSWORD):
                note_failed_login(ip)
                return self.send_json(401, {"error": "密码错误"})
            clear_failed_login(ip)
            cookie = f"{SESSION_COOKIE}={make_session()}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
            return self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})

        if path == "/api/logout":
            cookie = f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            return self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})

        if path == "/api/import":
            # 导入其它导航页导出的 JSON：与导出格式一致（{"categories": {...}}）
            if not self.require_auth():
                return
            try:
                body = self.read_json()
            except Exception:
                return self.send_json(400, {"error": "请求格式错误"})
            categories = body.get("categories")
            if not isinstance(categories, dict):
                return self.send_json(400, {"error": "缺少 categories 对象"})
            added = skipped = 0
            for cat, obj in categories.items():
                if not isinstance(obj, dict):
                    continue
                for item in obj.get("links", []):
                    if not isinstance(item, dict):
                        continue
                    try:
                        url = normalize_url(item.get("url"))
                    except Exception:
                        url = ""
                    if not url:
                        continue
                    title = str(item.get("name") or "").strip()[:80] or urllib.parse.urlsplit(url).hostname or url
                    category = (str(item.get("category") or cat).strip()[:40]) or "未分类"
                    icon = str(item.get("icon") or "").strip()
                    auth_required = bool(item.get("isPrivate"))
                    if find_by_url(url):
                        skipped += 1
                        continue
                    create_link(title, url, icon, category, auth_required)
                    added += 1
            return self.send_json(200, {"added": added, "skipped": skipped})

        if path == "/api/password":
            # 修改密码：校验当前密码后写入 password.txt（优先于环境变量），
            # 轮换签名密钥使所有旧会话失效，并为当前操作签发新会话。
            if not self.require_auth():
                return
            try:
                body = self.read_json()
            except Exception:
                return self.send_json(400, {"error": "请求格式错误"})
            current = str(body.get("current") or "")
            new = str(body.get("new") or "")
            if not hmac.compare_digest(current, PASSWORD):
                return self.send_json(401, {"error": "当前密码不正确"})
            if len(new) < 4:
                return self.send_json(400, {"error": "新密码至少 4 位"})
            try:
                _pass_file.write_text(new, encoding="utf-8")
                os.chmod(_pass_file, 0o600)
            except Exception as e:
                return self.send_json(500, {"error": f"保存密码失败：{e}"})
            PASSWORD = new
            _password_from_file = True
            SECRET = secrets.token_hex(32).encode()
            _secret_file = DATA_DIR / "secret.key"
            try:
                _secret_file.write_bytes(SECRET)
                os.chmod(_secret_file, 0o600)
            except Exception as e:
                return self.send_json(500, {"error": f"保存会话密钥失败：{e}"})
            cookie = f"{SESSION_COOKIE}={make_session()}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
            return self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})

        if path == "/api/links":
            if not self.require_auth():
                return
            try:
                body = self.read_json()
                url = normalize_url(body.get("url"))
                if not url:
                    return self.send_json(400, {"error": "请输入有效的网址"})
                title = str(body.get("title") or "").strip()[:80]
                category = (str(body.get("category") or "").strip()[:40]) or "未分类"
                auth_required = bool(body.get("auth_required"))
                icon = str(body.get("icon") or "").strip()
                if find_by_url(url):
                    return self.send_json(409, {"error": "该网址已存在"})

                # 立即落库：用用户填的值，没填标题就用域名；图标先留空。
                final_title = title or urllib.parse.urlsplit(url).hostname or url
                link_id = create_link(final_title, url, icon, category, auth_required)
                # 标题或图标留空时，后台异步抓取并回填，不阻塞前台响应。
                if not title or not icon:
                    enrich_in_background(link_id, url, bool(title), bool(icon), final_title, icon)
                return self.send_json(201, {"id": link_id})
            except ValueError as e:
                return self.send_json(400, {"error": str(e)})
            except Exception as e:
                return self.send_json(500, {"error": str(e)})

        return self.send_json(404, {"error": "API 不存在"})

    def do_PUT(self):
        path = urllib.parse.urlsplit(self.path).path
        m = re.fullmatch(r"/api/links/(\d+)", path)
        if not m:
            return self.send_json(404, {"error": "API 不存在"})
        if not self.require_auth():
            return
        try:
            body = self.read_json()
            url = normalize_url(body.get("url"))
            if not url:
                return self.send_json(400, {"error": "请输入有效的网址"})
            title = (str(body.get("title") or "").strip()[:80]) or urllib.parse.urlsplit(url).hostname or url
            category = (str(body.get("category") or "").strip()[:40]) or "未分类"
            icon = str(body.get("icon") or "").strip()
            auth_required = bool(body.get("auth_required"))
            if not update_link(int(m.group(1)), title, url, icon, category, auth_required):
                return self.send_json(404, {"error": "链接不存在"})
            return self.send_json(200, {"ok": True})
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except Exception as e:
            return self.send_json(500, {"error": str(e)})

    def do_DELETE(self):
        path = urllib.parse.urlsplit(self.path).path
        m = re.fullmatch(r"/api/links/(\d+)", path)
        if not m:
            return self.send_json(404, {"error": "API 不存在"})
        if not self.require_auth():
            return
        if not delete_link(int(m.group(1))):
            return self.send_json(404, {"error": "链接不存在"})
        return self.send_json(200, {"ok": True})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"LightNav 已启动： http://localhost:{PORT}", flush=True)
    if _password_from_file:
        print(f"密码来源：{_pass_file}（可能由页面修改过）", flush=True)
    elif os.environ.get("NAV_PASSWORD"):
        print("密码来源：环境变量 NAV_PASSWORD", flush=True)
    else:
        print(f"访问密码： {PASSWORD}   （也已写入 {DATA_DIR / 'password.txt'}）", flush=True)
    print(f"数据文件： {DB_PATH}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
    finally:
        server.server_close()
        _db.close()


if __name__ == "__main__":
    main()
