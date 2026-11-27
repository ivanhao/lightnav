'use strict';

let links = [];
let activeCategory = '全部';
let editingId = null;
let keyword = '';
let authed = false;

const $ = id => document.getElementById(id);

async function api(path, options) {
  const res = await fetch(path, options);
  let data;
  try { data = await res.json(); } catch { data = {}; }
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

async function load() {
  try {
    const data = await api('/api/links');
    links = data.links || [];
    setAuthed(!!data.authed);
    render();
  } catch (e) {
    $('list').innerHTML = `<div class="empty"><h2>加载失败</h2><p>${e.message}</p></div>`;
  }
}

function setAuthed(value) {
  authed = value;
  $('logoutBtn').style.display = authed ? '' : 'none';
  $('loginBtn').style.display = authed ? 'none' : '';
  $('addBtn').style.display = authed ? '' : 'none';
  if (authed) $('loginOverlay').classList.remove('show');
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function safeIcon(url) {
  if (!url) return '';
  try {
    const u = new URL(url, location.href);
    if (u.protocol === 'https:' || u.protocol === 'http:' || (u.protocol === 'data:' && /^data:image\/(png|jpeg|gif|webp|svg\+xml);/i.test(url))) return u.href;
  } catch {}
  return '';
}

function render() {
  const filtered = links.filter(l =>
    (activeCategory === '全部' || l.category === activeCategory) &&
    (!keyword || (l.title + ' ' + l.url).toLowerCase().includes(keyword))
  );

  const cats = ['全部', ...new Set(links.map(l => l.category || '未分类'))];
  if (!cats.includes(activeCategory)) activeCategory = '全部';
  $('filters').innerHTML = cats.map(c =>
    `<button class="chip ${c === activeCategory ? 'active' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`
  ).join('');
  document.querySelectorAll('.chip').forEach(btn => btn.onclick = () => {
    activeCategory = btn.dataset.cat; render();
  });

  const groups = new Map();
  for (const l of filtered) {
    const key = l.category || '未分类';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(l);
  }
  if (!filtered.length) {
    $('list').innerHTML = `<div class="empty"><h2>${links.length ? '没有匹配的网站' : '还没有网站'}</h2><p>${links.length ? '换个关键词或分类试试' : (authed ? '点击右上角「添加网站」开始' : '输入密码登录后可查看全部')}</p></div>`;
    return;
  }
  $('list').innerHTML = [...groups.entries()].map(([cat, items]) => `
    <section class="section">
      <div class="section-title">📁 ${esc(cat)} <span style="font-weight:400">(${items.length})</span></div>
      <div class="grid">
        ${items.map(l => {
          const icon = safeIcon(l.icon);
          const letter = (l.title || l.url).trim().charAt(0).toUpperCase();
          return `<a class="card" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer" title="${esc(l.url)}">
            ${authed ? `<button class="edit" data-id="${l.id}" title="编辑">✏️</button>` : ''}
            ${l.auth_required ? '<span class="lock" title="需认证可见">🔒</span>' : ''}
            ${icon ? `<img src="${esc(icon)}" alt="" onerror="this.style.display='none';this.nextElementSibling.style.display='grid'">` : ''}
            <span class="fallback" style="${icon ? 'display:none' : ''}">${esc(letter)}</span>
            <span class="name-wrap"><span class="name">${esc(l.title)}</span></span>
          </a>`;
        }).join('')}
      </div>
    </section>`).join('');

  document.querySelectorAll('.edit').forEach(btn => btn.onclick = e => {
    e.preventDefault(); e.stopPropagation(); openModal(links.find(l => l.id === Number(btn.dataset.id)));
  });
}

// 分类下拉：已有分类 + 「➕ 新分类…」，选新增时显示输入框
function fillCategories(current) {
  const select = $('f-category-select');
  const cats = [...new Set(links.map(l => l.category || '未分类'))];
  if (current && !cats.includes(current)) cats.unshift(current);
  select.innerHTML = ''
    + cats.map(c => `<option value="${esc(c)}" ${c === (current || '未分类') ? 'selected' : ''}>${esc(c)}</option>`).join('')
    + `<option value="__new__">➕ 新分类…</option>`;
  const isNew = !current;
  $('f-category').style.display = isNew ? '' : 'none';
  if (isNew) $('f-category').value = '';
}

$('f-category-select').onchange = e => {
  const isNew = e.target.value === '__new__';
  $('f-category').style.display = isNew ? '' : 'none';
  if (isNew) $('f-category').focus();
};

function openModal(link) {
  if (!authed) return;
  editingId = link ? link.id : null;
  $('modalTitle').textContent = link ? '编辑网站' : '添加网站';
  $('msg').textContent = '';
  $('f-url').value = link ? link.url : '';
  $('f-title').value = link ? link.title : '';
  $('f-icon').value = link ? link.icon : '';
  $('f-auth').checked = link ? !!link.auth_required : false;
  fillCategories(link ? link.category : null);
  $('overlay').classList.add('show');
  setTimeout(() => $('f-url').focus(), 50);
}

function closeModal() { $('overlay').classList.remove('show'); editingId = null; }

$('addBtn').onclick = () => openModal(null);
$('cancelBtn').onclick = closeModal;
$('overlay').onclick = e => { if (e.target === $('overlay')) closeModal(); };
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  closeModal();
  $('loginOverlay').classList.remove('show');
});

$('q').oninput = e => { keyword = e.target.value.trim().toLowerCase(); render(); };

$('themeBtn').onclick = () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  localStorage.setItem('lightnav-theme', next);
  $('themeBtn').textContent = next === 'dark' ? '☀️' : '🌙';
};

$('loginBtn').onclick = () => { $('loginMsg').textContent = ''; $('loginOverlay').classList.add('show'); setTimeout(() => $('loginPwd').focus(), 50); };
$('loginCancel').onclick = () => { $('loginOverlay').classList.remove('show'); $('loginPwd').value = ''; };
$('loginOverlay').onclick = e => { if (e.target === $('loginOverlay')) $('loginCancel').onclick(); };

$('loginForm').onsubmit = async e => {
  e.preventDefault();
  const msg = $('loginMsg');
  msg.textContent = '';
  try {
    await api('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: $('loginPwd').value }) });
    $('loginPwd').value = '';
    await load();
  } catch (err) {
    msg.textContent = err.message;
  }
};

$('logoutBtn').onclick = async () => {
  try { await api('/api/logout', { method: 'POST' }); } catch {}
  await load();
};

$('form').onsubmit = async e => {
  e.preventDefault();
  const msg = $('msg');
  msg.textContent = '';
  const selected = $('f-category-select').value;
  const payload = {
    url: $('f-url').value.trim(),
    title: $('f-title').value.trim(),
    category: selected === '__new__' ? ($('f-category').value.trim() || '未分类') : selected,
    icon: $('f-icon').value.trim(),
    auth_required: $('f-auth').checked,
  };
  try {
    if (editingId) await api('/api/links/' + editingId, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    else await api('/api/links', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    closeModal();
    await load();
  } catch (err) {
    msg.textContent = err.message;
  }
};

// 删除：右键菜单（桌面）/ 长按（移动端）卡片时提示
$('list').addEventListener('contextmenu', e => {
  const card = e.target.closest('.card');
  if (!card) return;
  e.preventDefault();
  const id = Number(card.querySelector('.edit')?.dataset.id);
  const link = links.find(l => l.id === id);
  if (link && confirm(`删除「${link.title}」？`)) {
    api('/api/links/' + id, { method: 'DELETE' }).then(load).catch(err => alert(err.message));
  }
});

(function initTheme() {
  const saved = localStorage.getItem('lightnav-theme');
  const theme = saved || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
  $('themeBtn').textContent = theme === 'dark' ? '☀️' : '🌙';
})();

load();

// 后台抓取标题/图标是异步的：每 5 秒静默刷新一次，用户无感知地看到回填结果。
setInterval(() => {
  if (!document.hidden) load();
}, 5000);
