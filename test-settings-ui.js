'use strict';
// 设置菜单 UI 测试：与主题按钮并列、导入/导出/改密码交互。独立端口与数据目录，不碰生产库。
let chromium;
try { ({ chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright')); }
catch { console.error('需要先安装：npm i -D playwright && npx playwright install chromium'); process.exit(2); }
const { spawn } = require('node:child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');
const net = require('net');

const ROOT = __dirname;
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'lightnav-ui-settings-'));

// 取一个当前空闲端口，避免连续跑多个套件时固定端口尚未释放导致服务起不来。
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
  const PORT = await freePort();
  const env = { ...process.env, NAV_PORT: String(PORT), NAV_DATA_DIR: DATA, NAV_PASSWORD: 'p' };
  const srv = spawn('python3', ['server.py'], { cwd: ROOT, stdio: 'ignore', env });
  // 轮询等服务真正就绪，而不是固定 sleep（慢机器上更稳）
  for (let i = 0; i < 40; i++) {
    try { await fetch(`http://127.0.0.1:${PORT}/api/links`); break; }
    catch { await new Promise(r => setTimeout(r, 250)); }
  }
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1100, height: 900 }, acceptDownloads: true });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const results = [];
  const check = (n, ok, d) => { results.push(ok); console.log(`${ok ? 'PASS' : 'FAIL'}  ${n}${d ? ' — ' + d : ''}`); };
  const base = `http://127.0.0.1:${PORT}`;

  try {
    await page.goto(base + '/', { waitUntil: 'networkidle' });

    // 菜单与主题按钮并列：都在 topbar 里，设置按钮紧邻主题按钮
    check('设置按钮存在且在顶栏', await page.locator('.topbar #settingsBtn').isVisible());
    const order = await page.evaluate(() => {
      const bar = document.querySelector('.topbar');
      const kids = [...bar.children].map(el => el.id || el.className);
      return kids.indexOf('themeBtn') < kids.indexOf(kids.find(k => k.includes('menu-wrap')) ? kids.find(k => k.includes('menu-wrap')) : 'menu-wrap');
    });
    check('设置按钮紧邻主题按钮之后', order || await page.evaluate(() =>
      document.querySelector('#themeBtn').nextElementSibling.contains(document.querySelector('#settingsBtn'))));

    // 未登录：菜单项禁用
    await page.click('#settingsBtn');
    check('点击设置弹出菜单', await page.locator('#settingsMenu').isVisible());
    check('未登录导入项禁用', await page.locator('#menuImport').isDisabled());
    check('未登录导出项禁用', await page.locator('#menuExport').isDisabled());
    check('未登录改密项禁用', await page.locator('#menuPassword').isDisabled());
    // 点击外部关闭菜单
    await page.click('main');
    check('点击外部关闭菜单', !(await page.locator('#settingsMenu').isVisible()));

    // 登录
    await page.click('#loginBtn');
    await page.fill('#loginPwd', 'p');
    await page.click('#loginForm button[type=submit]');
    await page.waitForFunction(() => document.getElementById('loginBtn').style.display === 'none', null, { timeout: 5000 });
    check('登录成功', true);

    // 登录后菜单项可用
    await page.click('#settingsBtn');
    check('登录后导入项可用', await page.locator('#menuImport').isEnabled());
    check('登录后导出项可用', await page.locator('#menuExport').isEnabled());
    check('登录后改密项可用', await page.locator('#menuPassword').isEnabled());

    // 导出：触发下载，内容含 categories
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.click('#menuExport'),
    ]);
    const dlPath = await download.path();
    const exported = JSON.parse(fs.readFileSync(dlPath, 'utf8'));
    check('导出文件名含 nav_export', /^nav_export_\d{4}-\d{2}-\d{2}\.json$/.test(download.suggestedFilename()),
          download.suggestedFilename());
    check('导出内容含 categories', typeof exported.categories === 'object');

    // 导入：粘贴一段 JSON，新增两条
    await page.click('#settingsBtn');
    await page.click('#menuImport');
    check('导入弹窗打开', await page.locator('#importOverlay').isVisible());
    await page.click('#importCancel');
    check('取消关闭导入弹窗', !(await page.locator('#importOverlay').isVisible()));

    await page.click('#settingsBtn');
    await page.click('#menuImport');
    await page.fill('#importText', JSON.stringify({ categories: { 'UI测试': { isHidden: false, links: [
      { name: '公开站', url: 'http://ui.example.com/pub', category: 'UI测试' },
      { name: '私密站', url: 'http://ui.example.com/priv', category: 'UI测试', isPrivate: true },
    ] } } }));
    await page.click('#importForm button[type=submit]');
    await page.waitForFunction(() => document.querySelectorAll('.card').length === 2, null, { timeout: 5000 });
    check('导入后显示 2 条链接', await page.locator('.card').count() === 2);
    check('导入的私有链接有🔒标记', await page.locator('.card .lock').count() === 1);

    // 改密：两次不一致提示
    await page.click('#settingsBtn');
    await page.click('#menuPassword');
    check('改密弹窗打开', await page.locator('#passwordOverlay').isVisible());
    await page.fill('#pwdCurrent', 'p');
    await page.fill('#pwdNew', 'newpass123');
    await page.fill('#pwdConfirm', 'mismatch');
    await page.click('#passwordForm button[type=submit]');
    check('两次密码不一致有提示', (await page.textContent('#passwordMsg')).includes('不一致'));
    // 正确改密
    await page.fill('#pwdConfirm', 'newpass123');
    page.once('dialog', d => d.accept());
    await page.click('#passwordForm button[type=submit]');
    await page.waitForFunction(() => !document.getElementById('passwordOverlay').classList.contains('show'), null, { timeout: 5000 });
    check('改密成功弹窗关闭', !(await page.locator('#passwordOverlay').isVisible()));
    // 新密码可登录（当前会话仍有效，因为签发新 cookie）
    check('改密后仍为登录态', await page.locator('#addBtn').isVisible());

    // 退出后用新密码登录
    await page.click('#logoutBtn');
    await page.waitForFunction(() => document.getElementById('loginBtn').style.display !== 'none', null, { timeout: 5000 });
    await page.click('#loginBtn');
    await page.fill('#loginPwd', 'p');
    await page.click('#loginForm button[type=submit]');
    await page.waitForTimeout(400);
    check('旧密码登录失败', await page.locator('#loginOverlay').isVisible());
    await page.fill('#loginPwd', 'newpass123');
    await page.click('#loginForm button[type=submit]');
    await page.waitForFunction(() => document.getElementById('loginBtn').style.display === 'none', null, { timeout: 5000 });
    check('新密码登录成功', true);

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
