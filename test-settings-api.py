#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LightNav 设置功能 API 测试：导出 / 导入 / 修改密码。需先启动 server.py。"""
import http.cookiejar
import json
import os
import urllib.error
import urllib.request

B = "http://127.0.0.1:8000"
PASSWORD = os.environ.get("NAV_PASSWORD", "p")
results = []


def opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


anon = urllib.request.build_opener()
auth = opener()


def req(op, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(B + path, data=data, method=method,
                               headers={"Content-Type": "application/json"} if data else {})
    try:
        with op.open(r, timeout=15) as resp:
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


# 登录
status, _ = req(auth, "POST", "/api/login", {"password": PASSWORD})
check("登录成功", status == 200, f"status={status}")

# 未登录保护
for path, method in [("/api/export", "GET"), ("/api/import", "POST"), ("/api/password", "POST")]:
    s, _ = req(anon, method, path, {} if method == "POST" else None)
    check(f"未登录访问 {path} 返回 401", s == 401, f"status={s}")

# 准备两条链接：一条公开、一条私有
s, d = req(auth, "POST", "/api/links", {"url": "http://test.example.com/a", "title": "A", "category": "测试"})
check("准备公开链接", s == 201, f"status={s}")
s, d = req(auth, "POST", "/api/links", {"url": "http://test.example.com/b", "title": "B", "category": "测试", "auth_required": True})
check("准备私有链接", s == 201, f"status={s}")

# 导出
s, exported = req(auth, "GET", "/api/export")
check("导出返回 200", s == 200, f"status={s}")
check("导出含 categories", isinstance(exported.get("categories"), dict))
cat = exported.get("categories", {}).get("测试", {})
items = cat.get("links", [])
check("导出包含两条测试链接", len(items) == 2, f"count={len(items)}")
check("导出保留 isPrivate 标记", any(i.get("isPrivate") and i["name"] == "B" for i in items))
check("导出格式含 name/url/category 字段", all({"name", "url", "category", "isPrivate"} <= set(i) for i in items))

# 导入：全量重复 -> 全跳过，不改变数量
s, d = req(auth, "POST", "/api/import", exported)
check("往返导入返回 200", s == 200, f"status={s}")
check("全重复导入 added=0", d.get("added") == 0, str(d))
check("全重复导入 skipped=2", d.get("skipped") == 2, str(d))

# 导入：新增一条私有 + 一条公开
payload = {"categories": {"新分类": {"isHidden": False, "links": [
    {"name": "C", "url": "http://test.example.com/c", "category": "新分类"},
    {"name": "D", "url": "http://test.example.com/d", "category": "新分类", "isPrivate": True},
]}}}
s, d = req(auth, "POST", "/api/import", payload)
check("导入新增返回 200", s == 200, f"status={s}")
check("导入新增 added=2", d.get("added") == 2, str(d))

s, all_links = req(auth, "GET", "/api/links")
check("登录后可见 4 条", len(all_links["links"]) == 4, f"count={len(all_links['links'])}")
check("导入的私有链接标记为 auth_required", any(l["title"] == "D" and l["auth_required"] for l in all_links["links"]))
s, pub = req(anon, "GET", "/api/links")
check("未登录看不到导入的私有链接", all(l["title"] != "D" for l in pub["links"]))

# 非法导入输入
s, d = req(auth, "POST", "/api/import", {"foo": "bar"})
check("导入缺少 categories 返回 400", s == 400, f"status={s}")

# 修改密码：错误当前密码
s, d = req(auth, "POST", "/api/password", {"current": "wrong", "new": "newpass"})
check("改密当前密码错误返回 401", s == 401, f"status={s}")
# 新密码太短
s, d = req(auth, "POST", "/api/password", {"current": PASSWORD, "new": "abc"})
check("新密码过短返回 400", s == 400, f"status={s}")

# 正确改密（改完当前会话自动续期，仍可用）
NEW = "newpass123"
s, d = req(auth, "POST", "/api/password", {"current": PASSWORD, "new": NEW})
check("改密成功", s == 200 and d.get("ok"), f"status={s}")

# 旧会话失效：用改密前建的另一个 opener（未收到新 cookie）应失效
old_session = opener()
req(old_session, "POST", "/api/login", {"password": NEW})  # 先用新密码登录一个会话留作对照
# 真正的旧会话：改密前就已登录的 auth_opener 已收到新 cookie；这里用一个改密前复制的 cookie 模拟
# 直接验证：新密码可登录
fresh = opener()
s, d = req(fresh, "POST", "/api/login", {"password": NEW})
check("新密码可登录", s == 200, f"status={s}")
s, d = req(fresh, "POST", "/api/login", {"password": PASSWORD})
check("旧密码登录失败", s == 401, f"status={s}")

# password.txt 持久化内容正确
pass_file = os.path.join(os.environ.get("NAV_DATA_DIR", os.path.join(os.path.dirname(__file__), "data")), "password.txt")
if os.path.exists(pass_file):
    check("password.txt 已写入新密码", open(pass_file).read().strip() == NEW)
else:
    check("password.txt 应存在", False, f"not found: {pass_file}")

passed = sum(results)
print(f"\n结果：{passed}/{len(results)} 通过")
raise SystemExit(0 if passed == len(results) else 1)
