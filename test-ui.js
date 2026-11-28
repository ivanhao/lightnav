'use strict';
// Playwright 是可选的开发依赖：npm i -D playwright 后即可运行；未安装时给出清晰提示。
let chromium;
try { ({ chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright')); }
catch { console.error('需要先安装：npm i -D playwright && npx playwright install chromium'); process.exit(2); }
const { spawn } = require('node:child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');
const net = require('net');

const ROOT = __dirname;
// 始终使用独立数据目录：不污染生产库，也保证“初始为空”等断言稳定成立。
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'lightnav-ui-'));
const PASSWORD = 'test-password';

function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port;
      s.close(() => resolve(p));
    });
  });
}

(async () => {
  const PORT = process.env.NAV_TEST_PORT ? Number(process.env.NAV_TEST_PORT) : await freePort();
  const env = { ...process.env, NAV_PORT: String(PORT), NAV_DATA_DIR: DATA, NAV_PASSWORD: PASSWORD };
  const srv = spawn('python3', ['server.py'], { cwd: ROOT, stdio: 'ignore', env });
  // 等服务就绪后再跑，避免固定 sleep 在慢机器或端口冲突时误判
  for (let i = 0; i < 40; i++) {
    try { await fetch(`http://127.0.0.1:${PORT}/api/links`); break; }
    catch { await new Promise(r => setTimeout(r, 250)); }
  }
  const password = PASSWORD;
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1100, height: 800 } });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const results = [];
  const check = (n, ok, d) => { results.push(ok); console.log(`${ok ? 'PASS' : 'FAIL'}  ${n}${d ? ' — ' + d : ''}`); };

  try {
    await page.goto(`http://127.0.0.1:${PORT}/`, { waitUntil: 'networkidle' });

    // 未登录：页面直接可见，无遮挡，能看到公开链接
    check('未登录页面可见（无全屏遮罩）', await page.locator('main').isVisible() && !(await page.locator('#loginOverlay').isVisible()));
    check('未登录显示登录按钮', await page.locator('#loginBtn').isVisible());
    check('未登录隐藏添加按钮', !(await page.locator('#addBtn').isVisible()));

    // 点登录：弹出小窗口，不遮挡已渲染的公开列表
    await page.click('#loginBtn');
    check('点击登录弹出登录窗', await page.locator('#loginOverlay').isVisible());
    await page.fill('#loginPwd', 'wrong-password');
    await page.click('#loginForm button[type=submit]');
    await page.waitForTimeout(300);
    check('错误密码内联提示', (await page.textContent('#loginMsg')).includes('密码错误'));
    check('错误密码时登录窗仍开着', await page.locator('#loginOverlay').isVisible());

    await page.fill('#loginPwd', password);
    await page.click('#loginForm button[type=submit]');
    await page.waitForFunction(() => document.getElementById('loginBtn').style.display === 'none', null, { timeout: 5000 });
    check('登录成功：登录按钮消失', true);
    check('登录成功：登录窗关闭', !(await page.locator('#loginOverlay').isVisible()));
    check('登录成功：添加按钮出现', await page.locator('#addBtn').isVisible());

    // 添加公开链接：手填新分类，标题留空走后台抓取（本地地址抓取失败回退域名）
    await page.click('#addBtn');
    await page.fill('#f-url', 'http://localhost:9999/github');
    await page.selectOption('#f-category-select', '__new__');
    check('选“新分类”显示输入框', await page.locator('#f-category').isVisible());
    await page.fill('#f-category', '我的新分类');
    await page.click('#form button[type=submit]');
    await page.waitForFunction(() => document.querySelectorAll('.card').length === 1, null, { timeout: 5000 });
    check('手填新分类添加成功', (await page.textContent('#filters')).includes('我的新分类'));

    // 添加需要认证的链接
    await page.click('#addBtn');
    await page.fill('#f-url', 'http://localhost:9999/private');
    await page.fill('#f-title', '私密站点');
    await page.selectOption('#f-category-select', '我的新分类');
    await page.check('#f-auth');
    await page.click('#form button[type=submit]');
    await page.waitForFunction(() => document.querySelectorAll('.card').length === 2, null, { timeout: 5000 });
    check('认证链接添加后有🔒标记', await page.locator('.card .lock').count() === 1);

    // 编辑
    await page.locator('.card').first().locator('.edit').click({ force: true });
    await page.fill('#f-title', '改名后的站点');
    await page.click('#form button[type=submit]');
    await page.waitForFunction(() => [...document.querySelectorAll('.card .name')].some(n => n.textContent === '改名后的站点'), null, { timeout: 5000 });
    check('编辑生效', true);

    // 主题
    await page.click('#themeBtn');
    check('主题切换 dark', await page.evaluate(() => document.documentElement.dataset.theme) === 'dark');

    // 登出：私有链接消失，公开链接仍在，页面不遮挡
    await page.click('#logoutBtn');
    await page.waitForFunction(() => document.querySelectorAll('.card').length === 1, null, { timeout: 5000 });
    check('登出后私有链接消失、公开链接保留', await page.locator('.card').count() === 1);
    check('登出后无全屏遮挡', !(await page.locator('#loginOverlay').isVisible()));
    check('登出后登录按钮复现', await page.locator('#loginBtn').isVisible());
    const publicApi = await page.evaluate(() => fetch('/api/links').then(r => r.json()));
    check('登出后 API 仅返回公开链接', publicApi.links.length === 1 && !publicApi.links[0].auth_required,
          `count=${publicApi.links.length}`);

    check('无 JS 运行错误', errors.length === 0, errors.join('; '));
  } catch (e) {
    console.error('测试异常:', e.message);
    results.push(false);
  } finally {
    await browser.close();
    srv.kill();
    fs.rmSync(DATA, { recursive: true, force: true });
  }
  const passed = results.filter(Boolean).length;
  console.log(`\n结果：${passed}/${results.length} 通过`);
  process.exit(passed === results.length ? 0 : 1);
})();
