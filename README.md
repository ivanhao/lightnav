# LightNav（Python 单文件版）

一个轻量本地网址导航页：自定义添加网站、显示图标、点击跳转，数据保存在本地 SQLite。
改写自 [luis330/PrivLink](https://github.com/luis330/PrivLink) 的核心设计，精简掉插件等多余功能，保留并重写了导入 / 导出。

## 为什么是 Python

- **零第三方依赖**：只用标准库 `sqlite3` / `http.server` / `urllib` / `hmac`，不需要 pip、不需要 venv。
- **单文件**：`server.py` 一个文件就是后端；`public/` 是纯静态前端。
- **好打包**：在能联网的机器上 `pip install pyinstaller` 后执行 `pyinstaller -F -n lightnav server.py`，产物在 `dist/`，把 `public/` 放同级即可；或 `python -m nuitka --onefile server.py`。

## 运行

在本机终端执行（前台驻留即可，不要后台化以免被终端会话回收）：
```bash
cd lightnav
python3 server.py
# 打开 http://localhost:8000
```
或 `bash start.sh`。

**密码**：
- 方式一（推荐）：`NAV_PASSWORD=你的密码 python3 server.py`，或用 systemd 服务时写进 `Environment=NAV_PASSWORD=...`。
- 方式二：不设置则首次启动自动生成随机密码，打印在控制台并写入 `data/password.txt`，之后从该文件读取。
- 会话用 HMAC 签名 Cookie（HttpOnly，7 天有效），密钥存 `data/secret.key`；连续 8 次密码错误会限流 5 分钟。

## 功能

- **开锁式认证（非强制）**：打开页面无需密码即可看到公开链接；点顶栏「🔓 登录」后，带「需要认证」的私有链接和管理功能才出现。私有链接的 API 同样受保护，未登录请求直接不返回。
- **添加 / 编辑 / 删除网站**：名称、网址、图标、分类，以及「🔒 需要认证后才能看到」勾选（卡片带 🔒 标记）。
- **分类**：表单里是「已有分类下拉选 + ➕ 新分类手填」，不用每次敲字。
- **后台抓取不卡前台**：保存时立即落库（标题缺省用域名、图标先留空），标题/图标在后台线程抓取并回填；页面每 5 秒静默刷新，用户无感知。
- 关键词搜索、深浅主题；点击卡片新标签页跳转；✏️ 编辑；右键菜单删除。
- **设置菜单**（顶栏 ⚙️，与主题按钮并列，登录后可用）：📥 导入链接（文件或粘贴 JSON，按网址去重）、📤 导出链接（下载 `nav_export_YYYY-MM-DD.json`）、🔑 修改密码。
- 导入 / 导出格式兼容 `nav_export_*.json`：`isPrivate` 对应「需要认证」，可跨实例往返。
- 改密写入 `data/password.txt`（优先级高于环境变量，页面改密即时持久生效），并轮换会话密钥使其它设备失效；`--password` 重装会清除该文件。
- 数据全在 `data/nav.db` + `data/icons/`，备份迁移只拷 `data/`（含密码文件与会话密钥）。

## 安全

- URL / 图标校验、防 XSS；元数据抓取拒绝内网 / 回环 / 云元数据地址（防 SSRF）。
- 图标下载限 512KB，仅常见图片格式，SVG 过滤活动内容。
- 未登录访问增删改 API 返回 401；私有链接未登录时 API 直接不返回。

## systemd 常驻（可选，Linux）

编辑 `lightnav.service` 设置密码与服务目录后：
```bash
sudo cp lightnav.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lightnav
```

## 测试

```bash
# 终端 1：python3 server.py
# 终端 2：
python3 test-api.py         # 21 项（认证 / 私有可见性 / 后台不阻塞 / CRUD）
python3 test-settings-api.py # 26 项（导入 / 导出 / 修改密码）
node test-ui.js             # 19 项 Playwright 基础交互测试
node test-settings-ui.js    # 24 项 Playwright 设置菜单测试
```
两个 UI 测试会自动使用独立端口和数据目录，不会污染正在运行的实例。
浏览器测试需先 `npm i -D playwright && npx playwright install chromium`；若 playwright 装在别处，用 `PLAYWRIGHT_PATH=/path/to/playwright node test-ui.js` 指定。
