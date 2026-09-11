// js/app.js — App shell: sidebar, routing, theme toggle, lazy-loading tools

pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://unpkg.com/pdfjs-dist@3.11.174/build/pdf.worker.min.js';

// Dynamic imports — tools are loaded only when first used
const toolLoaders = {
  edit:    () => import('./tools/edit.js'),
  convert: () => import('./tools/convert.js'),
  advanced:() => import('./tools/advanced.js'),
  special: () => import('./tools/special.js'),
};
const toolMap = {}; // populated lazily

const TOOLS = [
  { id: 'edit', name: 'Chỉnh sửa PDF', icon: '📑', status: 'active', group: 'edit',
    desc: 'Sắp xếp, trộn, tách, xoay, xóa trang' },

  { id: 'convert', name: 'Chuyển đổi định dạng', icon: '🔄', status: 'active', group: 'convert',
    desc: 'PDF↔Office, PDF↔Ảnh, HTML→PDF' },

  { id: 'advanced', name: 'Công cụ nâng cao', icon: '⚙️', status: 'active', group: 'advanced',
    desc: 'Cắt lề, Watermark, Header/Footer, Grayscale, Flatten, Redact, Nén, Số trang, Khóa, Trích xuất ảnh' },

  { id: 'special', name: 'Công cụ chuyên dụng', icon: '🔧', status: 'active', group: 'special',
    desc: 'So sánh PDF, Bates Numbering, Scan to PDF, Sửa PDF lỗi' },
];

const GROUP_LABELS = {
  edit: '📑 Chỉnh sửa PDF',
  convert: '🔄 Chuyển đổi định dạng',
  advanced: '⚙️ Công cụ nâng cao',
  special: '🔧 Công cụ chuyên dụng',
};

function renderSidebar(activeId) {
  const sidebar = document.getElementById('sidebar');
  if (!sidebar) return;
  const groups = {};
  TOOLS.forEach(t => {
    if (!groups[t.group]) groups[t.group] = [];
    groups[t.group].push(t);
  });

  const nav = Object.entries(groups).map(([key, tools]) => `
    <div class="tool-group">
      <div class="tool-group-label">${GROUP_LABELS[key] || key}</div>
      ${tools.map(t => `
        <a href="#${t.id}" class="tool-item ${t.id===activeId?'active':''} ${t.status==='coming-soon'?'coming-soon':''}" data-tool="${t.id}">
          <span class="tool-icon">${t.icon}</span>
          <span class="tool-name">${t.name}</span>
        </a>
      `).join('')}
    </div>
  `).join('');

  sidebar.innerHTML = `
    <div class="sidebar-header" id="sidebar-home-btn" style="cursor:pointer;">
      <h1>Chỉnh Sửa PDF</h1>
      <p class="subtitle">Công cụ văn phòng miễn phí</p>
    </div>
    <nav class="tool-nav">${nav}</nav>
    <div class="sidebar-footer">
      <span style="font-size:0.7rem;color:var(--text-muted);">v6.1 · 25 tools</span>
      <button class="theme-toggle" id="theme-toggle" title="Đổi giao diện">🌙</button>
    </div>`;

  document.getElementById('theme-toggle').addEventListener('click', toggleTheme);
  updateThemeIcon();
  document.getElementById('sidebar-home-btn')?.addEventListener('click', () => showHome());
  sidebar.querySelectorAll('.tool-item:not(.coming-soon)').forEach(item => {
    item.addEventListener('click', e => { e.preventDefault(); activateTool(item.dataset.tool); });
  });
}

function toggleTheme() {
  const h = document.documentElement;
  const n = h.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  h.setAttribute('data-theme', n);
  localStorage.setItem('pdf-tools-theme', n);
  updateThemeIcon();
}

function updateThemeIcon() {
  const b = document.getElementById('theme-toggle');
  if (b) b.textContent = document.documentElement.getAttribute('data-theme') === 'dark' ? '🌙' : '☀️';
}

async function activateTool(id, opts = {}) {
  document.querySelectorAll('.tool-item').forEach(i => i.classList.toggle('active', i.dataset.tool === id));
  window.location.hash = id;

  // Lazy-load tool module on first use
  if (!toolMap[id] && toolLoaders[id]) {
    const mod = await toolLoaders[id]();
    toolMap[id] = mod.default;
  }

  const t = toolMap[id];
  if (t) {
    if (opts.mode) t.setMode?.(opts.mode); // đặt chế độ TRƯỚC khi init() render
    t.init();
  }
  document.getElementById('sidebar')?.classList.remove('open');
  document.querySelector('.sidebar-overlay')?.classList.remove('open');
}

function setupMobile() {
  const b = document.createElement('button'); b.className = 'menu-btn'; b.id = 'menu-btn'; b.innerHTML = '☰';
  document.body.appendChild(b);
  const o = document.createElement('div'); o.className = 'sidebar-overlay'; o.id = 'sidebar-overlay';
  document.body.appendChild(o);
  b.addEventListener('click', () => { document.getElementById('sidebar').classList.toggle('open'); o.classList.toggle('open'); });
  o.addEventListener('click', () => { document.getElementById('sidebar').classList.remove('open'); o.classList.remove('open'); });
}

// ═══════════════ Catalog 25 tool (lấy từ MODES của từng module) ═══════════════
const TOOL_CATALOG = [];
let catalogLoaded = false;

async function loadCatalog() {
  if (catalogLoaded) return TOOL_CATALOG;
  const mods = await Promise.allSettled([
    import('./tools/edit.js'), import('./tools/convert.js'),
    import('./tools/advanced.js'), import('./tools/special.js'),
  ]);
  mods.forEach((m, gi) => {
    if (m.status !== 'fulfilled' || !m.value.MODES) return;
    m.value.MODES.forEach(mode => {
      if (mode.id === 'unified') return; // chế độ gộp — trùng 4 mode edit, không đếm là tool riêng
      TOOL_CATALOG.push({
        tool: TOOLS[gi].id,
        toolName: TOOLS[gi].name,
        id: mode.id, label: mode.label, icon: mode.icon, desc: mode.desc,
      });
    });
  });
  catalogLoaded = true;
  return TOOL_CATALOG;
}

function normalize(s) {
  return s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd');
}

function renderToolGrid(items) {
  return items.map(it => `
    <button class="home-tool" data-tool="${it.tool}" data-mode="${it.id}" title="${it.desc}">
      <span class="ht-icon">${it.icon}</span>
      <span class="ht-name">${it.label}</span>
      <span class="ht-group">${it.toolName}</span>
    </button>`).join('');
}

function bindToolGrid(container) {
  container.querySelectorAll('.home-tool').forEach(btn => {
    btn.addEventListener('click', () => activateTool(btn.dataset.tool, { mode: btn.dataset.mode }));
  });
}

function fmtKB(n) {
  if (!n && n !== 0) return '';
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
  return (n / 1048576).toFixed(1) + ' MB';
}

function esc(s) { return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

// ═══════════════ HOME ═══════════════
async function showHome() {
  const container = document.getElementById('tool-container');
  window.location.hash = 'home';

  const catalog = await loadCatalog();
  let recent = [], stats = { opens: 0, downloads: 0, bytes: 0 };
  try {
    const m = await import('./utils/recent.js');
    recent = m.getRecent(); stats = m.getStats();
  } catch { /* noop */ }

  container.innerHTML = `
    <div class="home-hero">
      <h1 class="hero-title">Chỉnh Sửa PDF</h1>
      <p class="hero-sub">25 công cụ — miễn phí, không cần cài đặt, không cần upload</p>
      <p class="hero-desc">Xử lý <strong>100% trên máy bạn</strong>. File của bạn <strong>không bao giờ rời khỏi máy</strong>.</p>
      <div class="hero-stats">
        <div class="hero-stat"><strong>25</strong><span>công cụ</span></div>
        <div class="hero-stat"><strong>0đ</strong><span>miễn phí</span></div>
        <div class="hero-stat"><strong>100%</strong><span>bảo mật</span></div>
        <div class="hero-stat"><strong>${stats.opens || '0'}</strong><span>file đã mở</span></div>
        <div class="hero-stat"><strong>${stats.downloads || '0'}</strong><span>kết quả đã tải</span></div>
      </div>
    </div>

    <div class="home-upload-zone" id="home-upload-zone">
      <div class="upload-icon">📄</div>
      <h3>Kéo thả file PDF vào đây để bắt đầu</h3>
      <p class="sub">hoặc click để chọn file</p>
      <p class="file-info">Hỗ trợ PDF, Word, Excel, PPT, JPG, PNG, HTML · Tối đa 100MB</p>
    </div>
    <input type="file" id="home-file-input" accept=".pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt,.jpg,.jpeg,.png,.webp,.bmp,.html,.htm" hidden>

    <section class="home-section">
      <div class="home-section-head">
        <h2>🧰 Đủ 25 công cụ</h2>
        <input type="search" id="home-tool-search" class="home-search" placeholder="🔍 Tìm công cụ… (vd: watermark, nén, tách)" autocomplete="off">
      </div>
      <div class="home-tool-grid" id="home-tool-grid">${renderToolGrid(catalog)}</div>
    </section>

    <section class="home-section" id="home-recent-wrap">
      <div class="home-section-head"><h2>🕘 Gần đây trên máy này</h2></div>
      <div class="home-recent-list" id="home-recent-list"></div>
    </section>

    <section class="home-section">
      <div class="home-section-head"><h2>⌨️ Phím tắt</h2></div>
      <div class="home-keys">
        <span><kbd>Ctrl</kbd>+<kbd>O</kbd> mở file</span>
        <span><kbd>Ctrl</kbd>+<kbd>S</kbd> tải kết quả</span>
        <span><kbd>1</kbd>–<kbd>5</kbd> đổi chế độ</span>
        <span><kbd>Esc</kbd> về trang chủ</span>
        <span>Shift+click chọn dải trang</span>
      </div>
    </section>
  `;

  // Upload zone events
  const zone = document.getElementById('home-upload-zone');
  const input = document.getElementById('home-file-input');

  const handleFile = (file) => {
    if (!file) return;
    window.__pendingPdfFile = file;
    activateTool('edit', { mode: 'unified' }); // vào thẳng chế độ Tất cả, kể cả tool đang nhớ mode khác
  };

  zone.addEventListener('click', () => input.click());
  input.addEventListener('change', e => { if (e.target.files[0]) handleFile(e.target.files[0]); });
  zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('drag-over'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
  zone.addEventListener('drop', e => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0]);
  });

  // Lưới tool + tìm kiếm
  bindToolGrid(container);
  const grid = document.getElementById('home-tool-grid');
  const search = document.getElementById('home-tool-search');
  search.addEventListener('input', () => {
    const q = normalize(search.value.trim());
    const hit = !q ? catalog : catalog.filter(it =>
      normalize(it.label + ' ' + it.desc + ' ' + it.toolName).includes(q));
    grid.innerHTML = hit.length ? renderToolGrid(hit)
      : '<p class="home-search-empty">Không thấy công cụ nào khớp — thử từ khóa khác nhé.</p>';
    bindToolGrid(grid);
  });

  // File gần đây (có -> danh sách; không -> guidance)
  const recentList = document.getElementById('home-recent-list');
  if (!recent.length) {
    recentList.innerHTML = '<p class="home-search-empty">Chưa có lịch sử. Mở file đầu tiên và mọi thứ sẽ xuất hiện ở đây — tên, số trang, tool đã dùng.</p>';
  } else {
    import('./utils/recent.js').then(m => {
      recentList.innerHTML = recent.map(f => `
        <button class="home-recent" data-tool="${f.tool}" data-mode="${f.tool === 'edit' ? 'unified' : ''}">
          <span class="hr-icon">${f.tool === 'edit' ? '📑' : f.tool === 'convert' ? '🔄' : f.tool === 'advanced' ? '⚙️' : '🔧'}</span>
          <span class="hr-main">
            <span class="hr-name">${esc(f.name)}</span>
            <span class="hr-sub">${fmtKB(f.size)}${f.pages ? ' · ' + f.pages + ' trang' : ''} · ${esc(f.toolLabel || '')} · ${m.timeAgo(f.t)}</span>
          </span>
          <span class="hr-go">Mở tool →</span>
        </button>`).join('');
      recentList.querySelectorAll('.home-recent').forEach(btn => {
        btn.addEventListener('click', () => activateTool(btn.dataset.tool, { mode: btn.dataset.mode || undefined }));
      });
    });
  }
}

document.addEventListener('DOMContentLoaded', async () => {
  document.documentElement.setAttribute('data-theme', localStorage.getItem('pdf-tools-theme') || 'dark');
  const h = window.location.hash.replace('#', '');
  renderSidebar(h || 'home');
  setupMobile();
  setupKeyboardShortcuts();
  if (toolLoaders[h]) await activateTool(h); else showHome();
  window.addEventListener('hashchange', async () => {
    const nh = window.location.hash.replace('#','');
    if (toolLoaders[nh]) await activateTool(nh); else showHome();
  });
});

// Keyboard Shortcuts
function setupKeyboardShortcuts() {
  document.addEventListener('keydown', (e) => {
    // Ignore if typing in an input/textarea
    const tag = document.activeElement?.tagName?.toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || document.activeElement?.isContentEditable) return;

    const ctrl = e.ctrlKey || e.metaKey;

    // Ctrl+S — trigger download button
    if (ctrl && e.key === 's') {
      e.preventDefault();
      const btn = document.getElementById('btn-action');
      if (btn && !btn.disabled) btn.click();
      return;
    }

    // Ctrl+O — open file picker
    if (ctrl && e.key === 'o') {
      e.preventDefault();
      const input = document.getElementById('file-input');
      if (input) input.click();
      return;
    }

    // Escape — go home (v6.0.8: đồng thời xóa file đang load khỏi bộ nhớ
    // các tool để lần mở lại là trang trống, làm file mới ngay)
    if (e.key === 'Escape') {
      for (const t of Object.values(toolMap)) {
        try { t.resetFile?.({ silent: true }); } catch { /* noop */ }
      }
      showHome();
      return;
    }

    // Left/Right arrows — page navigation (for redact/sign modes)
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      const prevBtn = document.getElementById('btn-prev-page');
      const nextBtn = document.getElementById('btn-next-page');
      if (e.key === 'ArrowLeft' && prevBtn && !prevBtn.disabled) { prevBtn.click(); return; }
      if (e.key === 'ArrowRight' && nextBtn && !nextBtn.disabled) { nextBtn.click(); return; }
    }

    // 1-5 — mode switching
    if (e.key >= '1' && e.key <= '5') {
      const modeBtns = document.querySelectorAll('.mode-btn');
      const idx = parseInt(e.key) - 1;
      if (modeBtns[idx]) { modeBtns[idx].click(); return; }
    }
  });
}
