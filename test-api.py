#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LightNav API 自测（标准库 urllib，含密码认证）。需先启动 server.py。"""
import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import os

B = "http://127.0.0.1:8000"
PASSWORD = os.environ.get("NAV_PASSWORD") or (
    Path(__file__).resolve().parent / "data" / "password.txt"
).read_text().strip()
results = []

# 匿名 opener（无 cookie）
anon = urllib.request.build_opener()
# 登录 opener（带 cookie）
jar = http.cookiejar.CookieJar()
auth_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def req(opener, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, data=data, method=method,
                               headers={"Content-Type": "application/json"} if data else {})
    try:
        with opener.open(r, timeout=15) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw) if raw else {}
        except Exception:
            return e.code, {}


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + ((" — " + detail) if detail else ""))


# --- 认证 ---
status, data = req(anon, "GET", "/api/links")
check("未登录可读公开链接", status == 200 and data["authed"] is False)

status, data = req(anon, "GET", "/api/auth/status")
check("未登录状态为 false", status == 200 and data["authed"] is False)

status, data = req(anon, "POST", "/api/login", {"password": "wrong-pass"})
check("错误密码返回 401", status == 401, f"status={status}")

status, data = req(auth_opener, "POST", "/api/login", {"password": PASSWORD})
check("正确密码登录成功", status == 200 and data.get("ok"), f"status={status}")

status, data = req(auth_opener, "GET", "/api/auth/status")
check("登录后状态为 true", status == 200 and data["authed"] is True)

# --- 增删改 ---
status, data = req(auth_opener, "GET", "/api/links")
check("初始列表为空", status == 200 and not data["links"])

t0 = time.time()
status, data = req(auth_opener, "POST", "/api/links",
                   {"url": "http://localhost:9999/a", "title": "本地站点", "category": "工具"})
elapsed = time.time() - t0
check("添加（标题留空走后台抓取）立即返回不阻塞", status == 201 and elapsed < 2, f"status={status} 耗时={elapsed:.2f}s")
id1 = data.get("id")

status, data = req(auth_opener, "POST", "/api/links",
                   {"url": "http://127.0.0.1:8080/b", "title": "MDN", "category": "学习",
                    "icon": "data:image/svg+xml;base64,PHN2Zy8+", "auth_required": True})
check("添加需要认证的链接", status == 201, f"status={status}")
id2 = data.get("id")

status, data = req(auth_opener, "GET", "/api/links")
check("登录后可见全部 2 条", len(data["links"]) == 2, f"count={len(data['links'])}")
check("私有链接 auth_required=True", any(l["id"] == id2 and l["auth_required"] for l in data["links"]))

status, data = req(anon, "GET", "/api/links")
check("未登录看不到私有链接", len(data["links"]) == 1 and data["links"][0]["id"] == id1,
      f"count={len(data['links'])}")

status, data = req(anon, "POST", "/api/links", {"url": "http://localhost:9999/x", "title": "X"})
check("未登录添加返回 401", status == 401, f"status={status}")

status, data = req(anon, "DELETE", f"/api/links/{id1}")
check("未登录删除返回 401", status == 401, f"status={status}")

status, data = req(auth_opener, "POST", "/api/links", {"url": "http://localhost:9999/a", "title": "重复"})
check("重复 URL 返回 409", status == 409, f"status={status}")

status, data = req(auth_opener, "POST", "/api/links", {"url": "not a url!!"})
check("无效 URL 返回 400", status == 400, f"status={status}")

status, data = req(auth_opener, "PUT", f"/api/links/{id1}",
                   {"url": "http://localhost:9999/a2", "title": "改名了", "category": "工具", "auth_required": False})
check("编辑成功", status == 200, f"status={status}")

status, data = req(auth_opener, "GET", "/api/links")
check("编辑结果落库", any(l["title"] == "改名了" for l in data["links"]))

status, data = req(auth_opener, "DELETE", f"/api/links/{id2}")
check("删除成功", status == 200, f"status={status}")

status, data = req(auth_opener, "GET", "/api/links")
check("删除后剩 1 条", len(data["links"]) == 1, f"count={len(data['links'])}")

status, data = req(auth_opener, "DELETE", "/api/links/999999")
check("删除不存在返回 404", status == 404, f"status={status}")

status, data = req(auth_opener, "POST", "/api/logout", {})
check("登出成功", status == 200 and data.get("ok"))

passed = sum(results)
print(f"\n结果：{passed}/{len(results)} 通过")
raise SystemExit(0 if passed == len(results) else 1)
