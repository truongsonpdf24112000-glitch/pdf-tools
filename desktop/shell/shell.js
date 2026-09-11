/* shell.js — VỎ DESKTOP "AERIAL DECK" (V4) — chỉ chạy trong Electron.
   Được main.cjs chèn bằng <script> vào app://web/index.html.
   Nguyên tắc: KHÔNG sửa state của tool — chỉ ĐỌC DOM + listener read-only.
   Mọi thứ bọc try/catch: hỏng cũng không được làm chết app gốc. */
(function () {
  'use strict';
  window.__dtShell = true;

  var $ = function (s) { return document.querySelector(s); };

  /* ============================ SPLASH ============================ */
  window.__dtSplashShown = true;
  var splashT0 = Date.now();

  function makeSplash() {
    if (document.getElementById('dt-splash')) return;
    var s = document.createElement('div');
    s.id = 'dt-splash';
    s.innerHTML =
      '<div class="dt-sp-inner">' +
      '  <div class="dt-sp-mark">P</div>' +
      '  <div class="dt-sp-name">PDF Tools</div>' +
      '  <div class="dt-sp-sub">Desktop · Offline · 25 công cụ</div>' +
      '  <div class="dt-sp-bar"></div>' +
      '</div>';
    document.body.appendChild(s);
  }
  if (document.body) makeSplash();
  else document.addEventListener('DOMContentLoaded', makeSplash);

  function dismissSplash() {
    var el = document.getElementById('dt-splash');
    if (!el || el.classList.contains('out')) return;
    el.classList.add('out');
    setTimeout(function () { el.remove(); }, 600);
  }

  function splashLoop() {
    try {
      var ready = !!document.querySelector('.tool-item');
      var waited = Date.now() - splashT0;
      if (ready && waited >= 900) { dismissSplash(); return; }
      if (waited >= 3500) { dismissSplash(); return; } // hard timeout
      setTimeout(splashLoop, 120);
    } catch (e) { dismissSplash(); }
  }

  /* ============================ CHROME ============================ */
  var GROUP_ICONS = { 'Chỉnh sửa PDF': 'edit', 'Chuyển đổi định dạng': 'convert' };
  var MAX_ICON = '<svg width="10" height="10" viewBox="0 0 10 10"><rect x=".7" y=".7" width="8.6" height="8.6" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
  var RES_ICON = '<svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="2.4" y=".8" width="6.8" height="6.8"/><rect x=".8" y="2.4" width="6.8" height="6.8" fill="#0f1530"/></svg>';

  function fmtKB(n) {
    if (!n && n !== 0) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  function buildChrome() {
    if (document.getElementById('dt-chrome')) return;

    var stage = [
      '<div class="dt-aerial"></div>',
      '<div class="dt-veil"></div>',
      '<header id="dt-chrome" class="dt-chrome">',
      '  <div class="dt-chrome-drag">',
      '    <div class="dt-brand"><span class="dt-mark">P</span><span class="dt-brandtxt">PDF Tools</span></div>',
      '    <div class="dt-tape" id="dt-tape">',
      '      <span class="dt-tcell live" id="dt-t-file"><i class="dt-dot a"></i>Chưa mở file nào</span>',
      '      <span class="dt-tcell" id="dt-t-group">Nhóm: <b>—</b></span>',
      '      <span class="dt-tcell" id="dt-t-pages">Trang: <b>—</b></span>',
      '      <span class="dt-tcell" id="dt-t-size">Dung lượng: <b>—</b></span>',
      '    </div>',
      '  </div>',
      '  <div class="dt-window-controls">',
      '    <button class="dt-wbtn" id="dt-theme" title="Sáng / tối"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1"/></svg></button>',
      '    <button class="dt-wbtn" id="dt-min" title="Thu nhỏ"><svg width="10" height="10" viewBox="0 0 10 10"><path d="M0 5h10" stroke="currentColor" stroke-width="1.2"/></svg></button>',
      '    <button class="dt-wbtn" id="dt-max" title="Phóng to">' + MAX_ICON + '</button>',
      '    <button class="dt-wbtn close" id="dt-close" title="Đóng"><svg width="10" height="10" viewBox="0 0 10 10"><path d="M1 1l8 8M9 1l-8 8" stroke="currentColor" stroke-width="1.2"/></svg></button>',
      '  </div>',
      '</header>',
      '<div class="dt-drop-hint" id="dt-drop-hint">Thả file vào đây để mở</div>',
    ].join('\n');
    document.body.insertAdjacentHTML('afterbegin', stage);

    function call(fn) { return function () { try { fn.apply(null, arguments); } catch (e) { /* noop */ } }; }
    // nút theme trên chrome = click đúng nút #theme-toggle SẴN CÓ của app (không nhân đôi logic)
    $('#dt-theme').addEventListener('click', call(function () {
      var t = document.getElementById('theme-toggle');
      if (t) t.click();
    }));
    $('#dt-min').addEventListener('click', call(function () { window.__pdfDesktop.winControl('min'); }));
    $('#dt-max').addEventListener('click', call(function () {
      window.__pdfDesktop.winControl('max').then(function (max) {
        $('#dt-max').innerHTML = max ? RES_ICON : MAX_ICON;
        $('#dt-max').title = max ? 'Khôi phục' : 'Phóng to';
      });
    }));
    $('#dt-close').addEventListener('click', call(function () { window.__pdfDesktop.winControl('close'); }));
    $('#dt-chrome').addEventListener('dblclick', call(function (e) {
      if (e.target.closest('.dt-window-controls, .dt-tape')) return;
      $('#dt-max').click();
    }));
  }

  /* ============================ FILE TAPE ============================ */
  // Chỉ ĐỌC DOM + capture 'change' của input file — không đụng handler của tool.
  var lastFile = { name: '', size: 0 };

  function bindTape() {
    document.addEventListener('change', function (e) {
      try {
        var t = e.target;
        if (t && t.tagName === 'INPUT' && t.type === 'file' && t.files && t.files[0]) {
          lastFile = { name: t.files[0].name, size: t.files[0].size };
        }
      } catch (err) { /* noop */ }
    }, true); // capture — chạy trước handler bubble của tool

    setInterval(function () {
      try { updateTape(); } catch (e) { /* noop */ }
    }, 600);
  }

  function updateTape() {
    var fileCell = $('#dt-t-file'), grpCell = $('#dt-t-group'),
        pgCell = $('#dt-t-pages'), szCell = $('#dt-t-size');
    if (!fileCell) return;

    var name = lastFile.name;
    var pend = window.__pendingPdfFile;
    if (pend && pend.name) { name = pend.name; lastFile = { name: pend.name, size: pend.size }; }

    if (name) {
      fileCell.className = 'dt-tcell live';
      fileCell.innerHTML = '<i class="dt-dot g"></i><b></b>';
      fileCell.querySelector('b').textContent = name;
    } else {
      fileCell.className = 'dt-tcell live';
      fileCell.innerHTML = '<i class="dt-dot a"></i>Chưa mở file nào';
    }
    szCell.innerHTML = 'Dung lượng: <b>' + fmtKB(lastFile.size) + '</b>';

    var grid = document.getElementById('thumbnail-grid');
    var n = grid ? grid.querySelectorAll('.unified-card, .thumbnail-card').length : 0;
    pgCell.innerHTML = 'Trang: <b>' + (n ? n : '—') + '</b>';

    var active = document.querySelector('.tool-item.active .tool-name');
    grpCell.innerHTML = 'Nhóm: <b>' + (active ? active.textContent.trim() : '—') + '</b>';

    var chrome = $('#dt-chrome');
    if (chrome) chrome.classList.toggle('busy', !!document.getElementById('loading-overlay'));
  }

  /* ============================ DRAG-DROP TOÀN CỬA SỔ ============================ */
  var dragTick = 0;

  function bindDrop() {
    function hasFiles(e) {
      var dt = e.dataTransfer;
      if (!dt || !dt.types) return false;
      for (var i = 0; i < dt.types.length; i++) if (dt.types[i] === 'Files') return true;
      return false;
    }
    function hint(on) {
      var h = $('#dt-drop-hint');
      if (h) h.classList[on ? 'add' : 'remove']('show');
    }
    window.addEventListener('dragover', function (e) {
      try {
        dragTick = Date.now();
        if (e.defaultPrevented || !hasFiles(e)) return; // tool đang tự xử lý
        e.preventDefault();
        hint(true);
      } catch (err) { /* noop */ }
    });
    window.addEventListener('dragleave', function (e) {
      try { if (!e.relatedTarget) hint(false); } catch (err) { /* noop */ }
    });
    window.addEventListener('drop', function (e) {
      try {
        hint(false);
        if (e.defaultPrevented) return; // upload-zone của tool đã nhận file
        if (!hasFiles(e)) return;
        e.preventDefault();
        var f = e.dataTransfer.files && e.dataTransfer.files[0];
        if (!f) return;
        lastFile = { name: f.name, size: f.size };
        window.__pendingPdfFile = f;      // cùng cơ chế với trang chủ
        if (window.location.hash !== '#edit') window.location.hash = 'edit';
      } catch (err) { /* noop */ }
    });
    setInterval(function () {
      try { if (Date.now() - dragTick > 400) hint(false); } catch (e) { /* noop */ }
    }, 350);
  }

  /* ============================ KHỞI ĐỘNG ============================ */
  function boot() {
    try { buildChrome(); } catch (e) { /* noop */ }
    try { bindTape(); } catch (e) { /* noop */ }
    try { bindDrop(); } catch (e) { /* noop */ }
    try { splashLoop(); } catch (e) { dismissSplash(); }
    // Esc/toàn màn hình: giữ chrome khỏi che khi F11
    document.addEventListener('keydown', function (e) {
      try {
        if (e.key === 'F11') document.documentElement.classList.toggle('dt-fs');
      } catch (err) { /* noop */ }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
