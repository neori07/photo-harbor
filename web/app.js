'use strict';
/* 光屿 · 网页版主逻辑 */

const $ = GH.$, $$ = GH.$$, escapeHtml = GH.escapeHtml, icon = GH.icon;

const state = {
  photos: [],
  places: [],
  filters: {
    q: '', folder: '', category: '', tag: '', placeId: '', year: '', month: '',
    favorite: false, untagged: false, noPlace: false, sort: 'taken_desc',
  },
  selection: new Set(),
  currentId: null,
  visibleCount: 60,
  importing: false,
  importCancel: false,
  aiRunning: false,
  aiCancel: null,
  size: localStorage.getItem('photoharbor.web.size') || 'm',
  expandedYears: new Set(),
  tagsExpanded: false,
  noteTimer: null,
};

const els = {};

function cacheEls() {
  const ids = [
    'app', 'main', 'sidebar', 'sidebarScrim', 'menuBtn', 'searchInput', 'searchClear',
    'addPhotosBtn', 'addPhotosMini', 'helpBtn', 'aiPill', 'aiPillText',
    'folderList', 'quickFilters', 'quickAll', 'quickUntagged', 'quickFav', 'quickNoPlace',
    'categoryList', 'timeline', 'placesList', 'tagsList', 'managePlacesLink', 'manageTagsLink',
    'tagManagerBtn', 'placeManagerBtn', 'aiSettingsBtn', 'clearDataBtn',
    'viewTitle', 'viewSubtitle', 'heroStats', 'activeFilters', 'sortSelect', 'sizeToggle',
    'gallery', 'emptyState', 'loadMoreWrap', 'loadMoreBtn', 'footStats',
    'selectionBar', 'selectionCount', 'clearSelection',
    'detailDrawer', 'detailBackdrop', 'detailBody', 'detailClose', 'detailPrev', 'detailNext',
    'lightbox', 'lightboxTitle', 'lightboxImg', 'lightboxCaption', 'lightboxClose',
    'lightboxPrev', 'lightboxNext', 'lightboxAi',
    'modalRoot', 'toastRoot', 'fileInput', 'folderInput',
  ];
  for (const id of ids) els[id] = document.getElementById(id);
}

/* ------------------------------ 通用 UI ------------------------------ */
function toast(message, type = 'info') {
  const node = document.createElement('div');
  node.className = `toast ${type}`;
  const name = type === 'error' ? 'info' : type === 'success' ? 'check' : 'sparkles';
  node.innerHTML = `${icon(name)}<span>${escapeHtml(message)}</span>`;
  els.toastRoot.appendChild(node);
  setTimeout(() => {
    node.style.transition = 'opacity .2s, transform .2s';
    node.style.opacity = '0';
    node.style.transform = 'translateY(4px)';
    setTimeout(() => node.remove(), 230);
  }, type === 'error' ? 6000 : 3200);
}

function closeModal() {
  els.modalRoot.innerHTML = '';
}

function showModal({ title, subtitle = '', body = '', footer = '', onMount, wide = false }) {
  closeModal();
  const wrap = document.createElement('div');
  wrap.className = 'modal-backdrop';
  wrap.innerHTML = `
    <div class="modal ${wide ? 'modal-wide' : ''}">
      <div class="modal-head">
        <div><h2>${escapeHtml(title)}</h2>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}</div>
        <button class="modal-close" data-modal-close aria-label="关闭">${icon('close')}</button>
      </div>
      <div class="modal-body">${body}</div>
      ${footer ? `<div class="modal-foot">${footer}</div>` : ''}
    </div>`;
  els.modalRoot.appendChild(wrap);
  wrap.addEventListener('click', (e) => {
    if (e.target === wrap || e.target.closest('[data-modal-close]')) closeModal();
  });
  if (onMount) onMount(wrap);
  return wrap;
}

function confirmDialog(title, message, okText = '确定') {
  return new Promise((resolve) => {
    let settled = false;
    const done = (value) => { if (!settled) { settled = true; closeModal(); resolve(value); } };
    showModal({
      title,
      body: `<p class="modal-note-text">${escapeHtml(message)}</p>`,
      footer: `<button class="btn btn-ghost" data-no>取消</button>
               <button class="btn btn-primary" data-yes>${escapeHtml(okText)}</button>`,
      onMount(root) {
        $('[data-no]', root).addEventListener('click', () => done(false));
        $('[data-yes]', root).addEventListener('click', () => done(true));
        $$('[data-modal-close]', root).forEach((b) => b.addEventListener('click', () => done(false)));
        root.addEventListener('click', (e) => { if (e.target === root) done(false); });
      },
    });
  });
}

function getPhoto(id) { return state.photos.find((p) => p.id === id); }

function mergedTags(photo) {
  const manual = (photo.manualTags || []).map((name) => ({ name, source: 'manual' }));
  const names = new Set(manual.map((t) => t.name));
  const ai = (photo.tags || [])
    .filter((t) => !names.has(t.name))
    .map((t) => ({ name: t.name, source: 'ai', confidence: t.confidence }));
  return [...manual, ...ai];
}

function placeName(id) {
  const place = state.places.find((p) => p.id === id);
  return place ? place.name : '';
}

function settings() { return GH.loadSettings(); }

/* ------------------------------ 筛选与渲染 ------------------------------ */
function parseQuery(text) {
  const out = { text: [], tag: '', category: '', place: '', year: '' };
  for (const token of String(text || '').trim().split(/\s+/).filter(Boolean)) {
    const m = token.match(/^(tag|cat|place|year):(.+)$/i);
    if (!m) { out.text.push(token); continue; }
    const key = m[1].toLowerCase();
    const value = m[2].trim();
    if (key === 'tag') out.tag = value;
    else if (key === 'cat') out.category = value;
    else if (key === 'place') out.place = value;
    else if (key === 'year') out.year = value;
  }
  out.text = out.text.join(' ');
  return out;
}

function filteredPhotos() {
  const f = state.filters;
  const q = parseQuery(f.q);
  const needle = q.text.toLowerCase();
  let list = state.photos.filter((p) => {
    if (f.folder && p.folder !== f.folder) return false;
    if (f.category && p.category !== f.category) return false;
    if (f.tag && !mergedTags(p).some((t) => t.name.toLowerCase().includes(f.tag.toLowerCase()))) return false;
    if (f.placeId && p.placeId !== f.placeId) return false;
    if (f.year && String(p.takenAt || '').slice(0, 4) !== f.year) return false;
    if (f.month && String(p.takenAt || '').slice(0, 7) !== `${f.year}-${f.month}`) return false;
    if (f.favorite && !p.favorite) return false;
    if (f.untagged && mergedTags(p).length) return false;
    if (f.noPlace && p.placeId) return false;
    if (q.tag && !mergedTags(p).some((t) => t.name.toLowerCase().includes(q.tag.toLowerCase()))) return false;
    if (q.category && p.category !== q.category) return false;
    if (q.place && !(placeName(p.placeId) || '').toLowerCase().includes(q.place.toLowerCase())) return false;
    if (q.year && String(p.takenAt || '').slice(0, 4) !== q.year) return false;
    if (needle) {
      const hay = [p.displayName, p.name, p.description, p.category, p.camera, placeName(p.placeId),
        ...mergedTags(p).map((t) => t.name)].join(' ').toLowerCase();
      if (!hay.includes(needle)) return false;
    }
    return true;
  });
  const by = f.sort;
  list = list.slice().sort((a, b) => {
    if (by === 'taken_asc') return String(a.takenAt || '').localeCompare(String(b.takenAt || ''));
    if (by === 'added_desc') return String(b.addedAt || '').localeCompare(String(a.addedAt || ''));
    if (by === 'name_asc') return a.displayName.localeCompare(b.displayName, 'zh-CN');
    if (by === 'rating_desc') return (b.rating || 0) - (a.rating || 0);
    if (by === 'size_desc') return (b.size || 0) - (a.size || 0);
    return String(b.takenAt || '').localeCompare(String(a.takenAt || ''));
  });
  return list;
}

function viewTitle() {
  const f = state.filters;
  if (f.category) return `分类 · ${f.category}`;
  if (f.tag) return `关键词 · ${f.tag}`;
  if (f.placeId) return placeName(f.placeId) || '地点';
  if (f.folder) return f.folder.split('/').pop();
  if (f.year) return `${f.year} 年${f.month ? ` ${Number(f.month)} 月` : ''}`;
  if (f.favorite) return '收藏的照片';
  if (f.untagged) return '待标记';
  if (f.noPlace) return '无地点';
  if (f.q) return `搜索 · ${f.q}`;
  return '全部照片';
}

function renderStats() {
  const all = state.photos;
  els.quickAll.textContent = all.length;
  els.quickUntagged.textContent = all.filter((p) => !mergedTags(p).length).length;
  els.quickFav.textContent = all.filter((p) => p.favorite).length;
  els.quickNoPlace.textContent = all.filter((p) => !p.placeId).length;
  els.viewTitle.textContent = viewTitle();
  const dates = all.map((p) => String(p.takenAt || '').slice(0, 10)).filter(Boolean).sort();
  const places = new Set(all.map((p) => p.placeId).filter(Boolean));
  const cats = new Set(all.map((p) => p.category).filter(Boolean));
  els.viewSubtitle.textContent = all.length
    ? `共 ${all.length} 张照片 · ${cats.size} 个分类 · ${places.size} 处地点 · 按时间、地点与关键词整理`
    : '选择照片开始整理';
  els.heroStats.innerHTML = `
    <div><b>${all.length}</b><span>张照片</span></div>
    <div><b>${cats.size}</b><span>个分类</span></div>
    <div><b>${places.size}</b><span>处地点</span></div>
    <div><b>${dates.length ? `${dates[0].slice(0, 4)}–${dates[dates.length - 1].slice(0, 4)}` : '—'}</b><span>时间跨度</span></div>`;
  els.footStats.textContent = `共 ${all.length} 张 · 已用 ${GH.formatSize(all.reduce((s, p) => s + (p.size || 0), 0))} 本地空间`;
}

function renderSidebar() {
  const all = state.photos;
  const f = state.filters;

  const folders = [...new Set(all.map((p) => p.folder).filter(Boolean))].sort();
  els.folderList.innerHTML = folders.length
    ? folders.map((folder) => `<div class="folder-row ${f.folder === folder ? 'active' : ''}" data-folder="${escapeHtml(folder)}" role="button" tabindex="0" title="${escapeHtml(folder)}">
        ${icon('folder')}<span class="folder-name">${escapeHtml(folder.split('/').pop())}</span><span class="folder-count">${all.filter((p) => p.folder === folder).length}</span>
      </div>`).join('')
    : '<div class="empty-folders">按文件夹添加照片后会分组显示</div>';

  const cats = new Map();
  for (const p of all) if (p.category) cats.set(p.category, (cats.get(p.category) || 0) + 1);
  els.categoryList.innerHTML = cats.size
    ? [...cats.entries()].sort((a, b) => b[1] - a[1]).map(([name, count]) => `
        <button class="place-row ${f.category === name ? 'active' : ''}" data-category="${escapeHtml(name)}">
          <i class="place-dot" style="background:#e8b46f"></i><span class="place-name">${escapeHtml(name)}</span><span class="place-count">${count}</span>
        </button>`).join('')
    : '<div class="timeline-empty">AI 识别后显示分类</div>';

  const years = new Map();
  for (const p of all) {
    const year = String(p.takenAt || '').slice(0, 4);
    if (!/^\d{4}$/.test(year)) continue;
    if (!years.has(year)) years.set(year, { count: 0, months: new Map() });
    const y = years.get(year);
    y.count += 1;
    const month = String(p.takenAt).slice(5, 7);
    y.months.set(month, (y.months.get(month) || 0) + 1);
  }
  if (!years.size) {
    els.timeline.innerHTML = '<div class="timeline-empty">暂无拍摄时间</div>';
  } else {
    const html = [];
    for (const year of [...years.keys()].sort().reverse()) {
      const y = years.get(year);
      const expanded = state.expandedYears.has(year) || f.year === year;
      const active = f.year === year;
      html.push(`<div class="year-row ${active ? 'active' : ''} ${expanded ? 'expanded' : ''}" data-year="${year}">
        <button class="year-toggle" data-year-toggle="${year}" aria-label="展开月份">${icon('chevron-right')}</button>
        <button class="year-btn" data-year-btn="${year}"><span>${year}年</span><b>${y.count}</b></button>
      </div>`);
      if (expanded) {
        html.push(`<div class="months">${[...y.months.entries()].sort((a, b) => b[0].localeCompare(a[0])).map(([month, count]) => `
          <button class="month-btn ${f.year === year && f.month === month ? 'active' : ''}" data-month="${year}-${month}">
            <span>${Number(month)}月</span><b>${count}</b>
          </button>`).join('')}</div>`);
      }
    }
    els.timeline.innerHTML = html.join('');
  }

  const placeCounts = new Map();
  for (const p of all) if (p.placeId) placeCounts.set(p.placeId, (placeCounts.get(p.placeId) || 0) + 1);
  els.placesList.innerHTML = placeCounts.size
    ? [...placeCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([id, count]) => `
        <button class="place-row ${f.placeId === id ? 'active' : ''}" data-place="${escapeHtml(id)}">
          <i class="place-dot" style="background:#7fd1b9"></i><span class="place-name">${escapeHtml(placeName(id) || '未命名地点')}</span><span class="place-count">${count}</span>
        </button>`).join('')
    : '<div class="timeline-empty">有 GPS 的照片会自动按 10km 聚类</div>';

  const tagCounts = new Map();
  for (const p of all) for (const t of mergedTags(p)) tagCounts.set(t.name, (tagCounts.get(t.name) || 0) + 1);
  const tagEntries = [...tagCounts.entries()].sort((a, b) => b[1] - a[1]);
  const visibleTags = state.tagsExpanded ? tagEntries : tagEntries.slice(0, 16);
  const moreLabel = state.tagsExpanded ? '收起 ↑' : `+${tagEntries.length - 16} 个 ↓`;
  els.tagsList.innerHTML = tagEntries.length
    ? visibleTags.map(([name, count]) => `
        <button class="tag-pill ${f.tag === name ? 'active' : ''}" data-tag="${escapeHtml(name)}" title="${count} 张照片">
          <i style="background:#8b939f"></i>${escapeHtml(name)}<b>${count}</b>
        </button>`).join('')
      + (tagEntries.length > 16 ? `<button class="tag-more ${state.tagsExpanded ? 'expanded' : ''}" data-tag-more>${moreLabel}</button>` : '')
    : '<div class="timeline-empty">AI 识别或手动添加后出现</div>';

  $$('[data-clear="time"]').forEach((btn) => { btn.hidden = !(f.year || f.month); });
}

function cardHtml(photo) {
  const tags = mergedTags(photo).slice(0, 4).map((t) =>
    `<span class="card-tag ${t.source === 'manual' ? 'manual' : 'auto'}">${escapeHtml(t.name)}</span>`).join('');
  const badge = photo.aiStatus === 'done' && photo.category
    ? `<span class="ai-badge">${icon('sparkles')}${escapeHtml(photo.category)}</span>`
    : photo.aiStatus === 'failed'
      ? `<span class="ai-badge failed">${icon('info')}识别失败</span>`
      : `<span class="ai-badge pending">待识别</span>`;
  return `
    <div class="photo-card ${state.selection.has(photo.id) ? 'selected' : ''}" data-id="${photo.id}" tabindex="0">
      <div class="photo-frame">
        <img src="${photo.thumb}" alt="${escapeHtml(photo.displayName)}" loading="lazy">
        <button class="select-box" title="选择这张照片">${icon('check')}</button>
        <button class="fav-btn ${photo.favorite ? 'active' : ''}" title="${photo.favorite ? '取消收藏' : '收藏'}">${icon('heart')}</button>
        ${badge}
        <div class="card-tags">${tags}</div>
      </div>
      <div class="photo-meta">
        <div class="photo-name" title="${escapeHtml(photo.name)}">${escapeHtml(photo.displayName)}</div>
        <div class="photo-sub">
          <span>${GH.formatDate(photo.takenAt)}</span><span class="dot"></span>
          <span class="place">${escapeHtml(placeName(photo.placeId))}</span>
        </div>
      </div>
    </div>`;
}

function renderOnboard() {
  els.emptyState.hidden = false;
  els.emptyState.className = '';
  els.emptyState.innerHTML = `
    <div class="onboard">
      <div class="onboard-hero">
        <h2>把照片变成能搜到的素材库</h2>
        <p>在浏览器里选择照片，AI 会识别画面内容并打上分类标签。之后按<b>时间、地点、关键词</b>搜索，几秒钟找到想要的照片。无需安装任何软件。</p>
        <div class="onboard-actions">
          <button class="btn btn-primary" data-onboard="add">${icon('plus')} 添加照片</button>
          <button class="btn btn-ghost" data-onboard="ai">${icon('sparkles')} 先设置 AI</button>
        </div>
      </div>
      <div class="onboard-steps">
        <div class="onboard-step"><span class="step-no">1</span><h3>填入 AI Key</h3><p>左下角「AI 识别设置」选 OpenRouter（网页可直连），到 openrouter.ai/keys 免费申请 Key，测试连接即可。</p></div>
        <div class="onboard-step"><span class="step-no">2</span><h3>选择照片</h3><p>可一次选多张，也可以选整个文件夹。浏览器会生成缩略图并读取拍摄时间与 GPS。</p></div>
        <div class="onboard-step"><span class="step-no">3</span><h3>自动识别分类</h3><p>导入后自动识别：人物、动物、自然、建筑、设计、美食等，并给出细分关键词。</p></div>
      </div>
      <div class="onboard-note"><b>隐私说明：</b>照片和标签只保存在这台设备的浏览器里，不会自动上传；只有识别时缩略图会发送给你自己填写的 AI 服务商。支持 JPG / PNG / WEBP / GIF / TIFF / BMP（RAW 请用桌面版）。</div>
    </div>`;
  $('[data-onboard="add"]', els.emptyState).addEventListener('click', openAddMenu);
  $('[data-onboard="ai"]', els.emptyState).addEventListener('click', openAISettings);
}

function renderGallery() {
  const list = filteredPhotos();
  const shown = list.slice(0, state.visibleCount);
  if (!state.photos.length) {
    els.gallery.innerHTML = '';
    renderOnboard();
    els.loadMoreWrap.hidden = true;
    return;
  }
  els.emptyState.hidden = true;
  if (!list.length) {
    els.gallery.innerHTML = '';
    els.emptyState.hidden = false;
    els.emptyState.className = 'empty-state filtered';
    els.emptyState.innerHTML = `${icon('image-off')}<h2>没有符合条件的照片</h2><p>换个关键词，或清除左侧筛选条件再试试。</p>
      <div class="empty-actions"><button class="btn btn-ghost" data-reset-filters>清除筛选</button></div>`;
    $('[data-reset-filters]', els.emptyState).addEventListener('click', resetFilters);
    return;
  }
  els.gallery.innerHTML = shown.map(cardHtml).join('');
  els.loadMoreWrap.hidden = shown.length >= list.length;
}

function renderActiveFilters() {
  const f = state.filters;
  const chips = [];
  const add = (key, label) => chips.push(`<button class="filter-chip" data-clear-filter="${key}">${escapeHtml(label)} ${icon('close')}</button>`);
  if (f.folder) add('folder', f.folder.split('/').pop());
  if (f.category) add('category', `分类：${f.category}`);
  if (f.tag) add('tag', `关键词：${f.tag}`);
  if (f.placeId) add('placeId', `地点：${placeName(f.placeId)}`);
  if (f.year) add('year', `${f.year}${f.month ? `-${f.month}` : ''}`);
  if (f.favorite) add('favorite', '收藏');
  if (f.untagged) add('untagged', '待标记');
  if (f.noPlace) add('noPlace', '无地点');
  els.activeFilters.innerHTML = chips.join('');
}

function renderSelectionBar() {
  const n = state.selection.size;
  els.selectionBar.hidden = n === 0;
  els.selectionCount.textContent = n;
}

function renderAll() {
  renderStats();
  renderSidebar();
  renderActiveFilters();
  renderGallery();
  renderSelectionBar();
  if (state.currentId) renderDetail();
}

function resetFilters() {
  state.filters = {
    q: '', folder: '', category: '', tag: '', placeId: '', year: '', month: '',
    favorite: false, untagged: false, noPlace: false, sort: state.filters.sort,
  };
  els.searchInput.value = '';
  els.searchClear.hidden = true;
  state.visibleCount = 60;
  renderAll();
}

/* ------------------------------ 详情与灯箱 ------------------------------ */
let detailList = [];
function openDetail(id) {
  state.currentId = id;
  detailList = filteredPhotos();
  els.detailDrawer.hidden = false;
  els.detailBackdrop.hidden = false;
  renderDetail();
}

function closeDetail() {
  state.currentId = null;
  els.detailDrawer.hidden = true;
  els.detailBackdrop.hidden = true;
}

function renderDetail() {
  const p = getPhoto(state.currentId);
  if (!p) { closeDetail(); return; }
  const tags = mergedTags(p);
  const idx = detailList.findIndex((x) => x.id === p.id);
  const stars = [1, 2, 3, 4, 5].map((n) =>
    `<button data-star="${n}" title="${n} 星" style="border:0;background:none;padding:0 2px;font-size:19px;line-height:1;color:${n <= (p.rating || 0) ? 'var(--accent)' : '#4a525e'}">★</button>`).join('');
  els.detailBody.innerHTML = `
    <div class="detail-hero" data-zoom><img src="${p.thumb}" alt="${escapeHtml(p.displayName)}"><span class="zoom-hint">${icon('zoom')} 点击放大</span></div>
    <h3 class="detail-title">${escapeHtml(p.displayName)}</h3>
    <p class="detail-path">${escapeHtml(p.folder || '根目录')} · ${GH.formatSize(p.size)} · ${p.width}×${p.height} · ${escapeHtml(p.camera || '无相机信息')}</p>
    <div class="detail-actions">
      <button class="btn btn-ghost" data-act="ai">${icon('sparkles')} ${p.aiStatus === 'done' ? '重新识别' : 'AI 识别'}</button>
      <button class="btn btn-ghost" data-act="favorite">${icon('heart')} ${p.favorite ? '取消收藏' : '收藏'}</button>
      <button class="btn btn-ghost danger" data-act="delete">${icon('trash')} 删除</button>
    </div>
    ${p.description ? `<section class="detail-section"><div class="detail-label">AI 描述</div><p class="detail-desc">${escapeHtml(p.description)}</p></section>` : ''}
    <section class="detail-section">
      <div class="detail-label">拍摄信息</div>
      <div class="detail-info">${GH.formatDate(p.takenAt)} · 来源：${p.takenSource === 'exif' ? 'EXIF' : '文件时间'}${p.lat != null ? ` · GPS ${p.lat.toFixed(3)}, ${p.lng.toFixed(3)}` : ''}</div>
    </section>
    <section class="detail-section">
      <div class="detail-label">地点 <span class="label-hint">手动设置优先</span></div>
      <div class="detail-place-row">
        <span class="place-name">${escapeHtml(placeName(p.placeId) || '未设置')}</span>
        <button class="btn btn-ghost" data-act="place" style="height:25px;padding:0 8px;font-size:10px">设置 / 修改</button>
      </div>
    </section>
    <section class="detail-section">
      <div class="detail-label">关键词 <span class="label-hint">金色为手动标签</span></div>
      <div class="detail-tags">${tags.length ? tags.map((t) => `
        <span class="detail-tag ${t.source === 'manual' ? 'manual' : 'auto'}">${escapeHtml(t.name)}
          <span class="tag-src">${t.source === 'manual' ? '手动' : 'AI'}</span>
          <button data-remove-tag="${escapeHtml(t.name)}" title="移除">${icon('close')}</button>
        </span>`).join('') : '<span class="label-hint">还没有关键词</span>'}</div>
      <button class="btn btn-ghost" data-act="addtag" style="margin-top:9px;height:28px;padding:0 9px;font-size:10.5px">${icon('plus')} 添加关键词</button>
      ${p.aiStatus === 'failed' && p.aiError ? `<div class="detail-ai-error">识别失败：${escapeHtml(p.aiError)}</div>` : ''}
    </section>
    <section class="detail-section">
      <div class="detail-label">评分</div><div>${stars}</div>
    </section>
    <section class="detail-section">
      <div class="detail-label">备注</div>
      <textarea class="modal-textarea detail-note" placeholder="写点备注…">${escapeHtml(p.note || '')}</textarea>
    </section>
    <div class="detail-path" style="margin-top:16px">${idx >= 0 ? `第 ${idx + 1} / ${detailList.length} 张` : ''}</div>`;

  els.detailBody.querySelectorAll('[data-act]').forEach((btn) => {
    btn.addEventListener('click', () => handleDetailAction(btn.dataset.act));
  });
  $('[data-zoom]', els.detailBody).addEventListener('click', () => openLightbox(p.id));
  els.detailBody.querySelectorAll('[data-star]').forEach((btn) => {
    btn.addEventListener('click', () => {
      p.rating = Number(btn.dataset.star);
      GH.store.putPhotos([p]).then(() => { renderDetail(); renderGallery(); });
    });
  });
  els.detailBody.querySelectorAll('[data-remove-tag]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const name = btn.dataset.removeTag;
      p.manualTags = (p.manualTags || []).filter((t) => t !== name);
      p.tags = (p.tags || []).filter((t) => t.name !== name);
      GH.store.putPhotos([p]).then(() => { renderDetail(); renderAll(); });
    });
  });
  const note = $('.detail-note', els.detailBody);
  note.addEventListener('input', () => {
    clearTimeout(state.noteTimer);
    state.noteTimer = setTimeout(() => {
      p.note = note.value;
      GH.store.putPhotos([p]);
    }, 400);
  });
}

async function handleDetailAction(action) {
  const p = getPhoto(state.currentId);
  if (!p) return;
  if (action === 'ai') { await startAI([p.id]); renderDetail(); return; }
  if (action === 'favorite') {
    p.favorite = !p.favorite;
    await GH.store.putPhotos([p]); renderAll(); return;
  }
  if (action === 'delete') {
    const ok = await confirmDialog('删除照片', `确定从照片库移除「${p.displayName}」吗？原图不会被删除。`, '删除');
    if (!ok) return;
    await GH.store.deletePhoto(p.id);
    state.photos = state.photos.filter((x) => x.id !== p.id);
    state.selection.delete(p.id);
    closeDetail(); renderAll(); toast('已从照片库移除', 'success'); return;
  }
  if (action === 'place') { await promptPlace([p.id]); renderDetail(); return; }
  if (action === 'addtag') { await promptTags([p.id]); renderDetail(); return; }
}

let lightboxList = [];
function openLightbox(id) {
  lightboxList = filteredPhotos();
  state.currentId = id;
  els.lightbox.hidden = false;
  renderLightbox();
}

function closeLightbox() {
  els.lightbox.hidden = true;
  els.lightboxImg.removeAttribute('src');
}

function renderLightbox() {
  const p = getPhoto(state.currentId);
  if (!p) { closeLightbox(); return; }
  els.lightboxImg.src = p.thumb;
  els.lightboxTitle.textContent = `${p.displayName} · ${GH.formatDate(p.takenAt)}`;
  els.lightboxCaption.innerHTML = `<b>${escapeHtml(p.category || '未分类')}</b>
    <span>${escapeHtml(mergedTags(p).map((t) => t.name).slice(0, 6).join(' · ') || '无关键词')}</span>`;
}

function stepPhoto(delta) {
  const list = !els.lightbox.hidden ? lightboxList : detailList;
  const idx = list.findIndex((p) => p.id === state.currentId);
  if (idx < 0 || idx + delta < 0 || idx + delta >= list.length) return;
  state.currentId = list[idx + delta].id;
  if (!els.lightbox.hidden) renderLightbox(); else renderDetail();
}

/* ------------------------------ 导入与识别 ------------------------------ */
function showProgress(title) {
  let box = $('#webProgress');
  if (!box) {
    box = document.createElement('div');
    box.id = 'webProgress';
    box.className = 'web-progress';
    els.main.insertBefore(box, els.gallery);
  }
  box.innerHTML = `<div class="web-progress-head"><span id="webProgressLabel">${escapeHtml(title)}</span>
    <b id="webProgressCount">准备中…</b></div><div class="web-progress-track"><div class="web-progress-bar" id="webProgressBar"></div></div>`;
  box.hidden = false;
}

function updateProgress(done, total, label) {
  const count = $('#webProgressCount');
  const bar = $('#webProgressBar');
  const text = $('#webProgressLabel');
  if (count) count.textContent = `${done} / ${total}`;
  if (bar) bar.style.width = `${total ? (done / total) * 100 : 0}%`;
  if (text && label) text.textContent = label;
}

function hideProgress() { const box = $('#webProgress'); if (box) box.hidden = true; }

function openAddMenu() {
  showModal({
    title: '添加照片',
    subtitle: '支持 JPG / JPEG / PNG / WEBP / BMP / TIFF / GIF',
    body: `<p class="modal-note-text">照片只在你的浏览器里处理，不会自动上传。选择后会自动读取拍摄时间与 GPS，并在配置好 AI 后自动识别分类。</p>
      <div class="onboard-actions" style="margin-top:18px">
        <button class="btn btn-primary" data-pick="files">${icon('photo')} 选择照片</button>
        <button class="btn btn-ghost" data-pick="folder">${icon('folder')} 选择整个文件夹</button>
      </div>
      <div class="modal-note">${icon('info')}<span>一次可导入多张。浏览器版本暂不支持相机 RAW，RAW 请用桌面版光屿。</span></div>`,
    onMount(root) {
      $('[data-pick="files"]', root).addEventListener('click', () => { closeModal(); els.fileInput.click(); });
      $('[data-pick="folder"]', root).addEventListener('click', () => { closeModal(); els.folderInput.click(); });
    },
  });
}

async function refreshPlaces() {
  const groups = GH.applyPlaces(state.photos, Number(settings().radiusM) || 10000);
  const manual = state.places.filter((p) => p.manual);
  const result = [];
  for (const [i, g] of groups.entries()) {
    let best = null, bestD = Infinity;
    for (const old of state.places) {
      if (old.lat == null || old.lng == null || old.manual) continue;
      const d = GH.haversine(old, g);
      if (d < bestD) { bestD = d; best = old; }
    }
    const id = best ? best.id : `place-${Date.now()}-${i}`;
    const name = best ? best.name : `地点 ${result.length + 1}`;
    result.push({ id, name, lat: g.lat, lng: g.lng });
    for (const photo of g.members) if (!photo.placeManual) photo.placeId = id;
  }
  state.places = result.concat(manual);
  await GH.store.putPlaces(state.places);
  await GH.store.putPhotos(state.photos);
}

async function startImport(fileList) {
  const current = settings();
  const files = Array.from(fileList || []).filter((f) =>
    (f.type && f.type.startsWith('image/')) || /\.(jpe?g|png|webp|bmp|tiff?|gif)$/i.test(f.name));
  if (!files.length) { toast('没有可导入的图片', 'error'); return; }
  if (state.importing) { toast('正在导入，请稍候', 'error'); return; }

  const targets = files.filter((f) =>
    !state.photos.some((p) => p.name === f.name && p.size === f.size));
  if (!targets.length) { toast('这些照片已经在库里了', 'info'); return; }

  state.importing = true;
  state.importCancel = false;
  showProgress('正在读取照片');
  const addedIds = [];
  let errors = 0;
  for (const [i, file] of targets.entries()) {
    if (state.importCancel) break;
    updateProgress(i, targets.length, `正在读取 · ${file.name.slice(0, 32)}`);
    try {
      const photo = await GH.prepareFile(file, current);
      state.photos.push(photo);
      addedIds.push(photo.id);
      if (addedIds.length % 4 === 0) { await GH.store.putPhotos(state.photos.slice(-4)); renderGallery(); }
    } catch (err) { errors += 1; }
  }
  await GH.store.putPhotos(state.photos);
  await refreshPlaces();
  renderAll();
  hideProgress();
  state.importing = false;

  if (errors) toast(`导入完成，${errors} 张无法解码已跳过`, 'error');
  else toast(`已添加 ${addedIds.length} 张照片`, 'success');

  if (current.autoRecognize && current.apiKey) {
    await startAI(addedIds);
  } else if (!current.apiKey) {
    toast('还没配置 AI Key，识别前请先到「AI 识别设置」填写', 'info');
  }
}

async function startAI(ids) {
  if (state.aiRunning) { toast('已有识别任务正在运行', 'error'); return; }
  const targets = ids.map(getPhoto).filter((p) => p && p.thumb);
  if (!targets.length) return;
  const cfg = settings();
  if (!cfg.apiKey || !cfg.host || !cfg.model) {
    toast('请先到「AI 识别设置」填写服务商、模型和 API Key', 'error');
    openAISettings();
    return;
  }
  state.aiRunning = true;
  const controller = new AbortController();
  state.aiCancel = controller;
  els.aiPill.hidden = false;
  let done = 0, ok = 0, fail = 0, networkFail = false;
  for (const photo of targets) {
    if (controller.signal.aborted) break;
    els.aiPillText.textContent = `正在识别 ${done + 1}/${targets.length}`;
    try {
      const result = await GH.recognize(photo.thumb, cfg, controller.signal);
      photo.tags = result.tags;
      photo.category = result.category;
      photo.description = result.description;
      photo.aiStatus = 'done';
      photo.aiError = '';
      ok += 1;
    } catch (err) {
      photo.aiStatus = 'failed';
      photo.aiError = String(err.message || err).slice(0, 300);
      fail += 1;
      if (/fetch|network|CORS|Failed/i.test(photo.aiError)) networkFail = true;
    }
    done += 1;
    await GH.store.putPhotos([photo]);
    if (done % 3 === 0 || done === targets.length) renderAll();
  }
  state.aiRunning = false;
  state.aiCancel = null;
  els.aiPill.hidden = true;
  renderAll();
  if (networkFail) toast('连接失败：该服务商可能不允许浏览器直接跨域调用，请换一个预设试试', 'error');
  else toast(`识别完成：成功 ${ok} 张${fail ? `，失败 ${fail} 张` : ''}`, fail ? 'error' : 'success');
}

/* ------------------------------ 设置与管理 ------------------------------ */
function collectSettings(root) {
  const preset = $('#aiPreset', root).value;
  return {
    preset,
    host: $('#aiHost', root).value.trim(),
    model: $('#aiModel', root).value.trim(),
    apiKey: $('#aiKey', root).value.trim(),
    maxTags: Math.max(1, Math.min(10, Number($('#aiTags', root).value) || 5)),
    maxSide: Math.max(320, Math.min(1536, Number($('#aiSide', root).value) || 1024)),
    autoRecognize: $('#aiAuto', root).checked,
    radiusM: Math.max(100, Number($('#aiRadius', root).value) || 10000),
  };
}

function setAiStatus(root, cls, text) {
  const box = $('#aiStatus', root);
  box.className = `ai-status ${cls}`;
  box.innerHTML = `${icon(cls === 'ready' ? 'check' : 'info')}<span>${escapeHtml(text)}</span>`;
}

function openAISettings() {
  const s = settings();
  const options = Object.entries(GH.PRESETS)
    .map(([key, value]) => `<option value="${key}" ${s.preset === key ? 'selected' : ''}>${escapeHtml(value.label)}</option>`).join('');
  showModal({
    title: 'AI 识别设置',
    subtitle: '在线视觉模型 · 照片会发送给你填写的服务商',
    body: `
      <label class="modal-label">常用服务</label>
      <select class="preset-select" id="aiPreset">${options}</select>
      <div class="modal-note-text" style="margin-top:9px">
        推荐 <b>OpenRouter</b>：到 <a href="https://openrouter.ai/keys" target="_blank" rel="noopener">openrouter.ai/keys</a> 免费注册并创建 Key，选一个带视觉能力的模型即可（有免费模型）。网页可直连，不需要代理。
      </div>
      <label class="modal-label">API 地址（一般到 /v1 为止）</label>
      <input class="modal-input" id="aiHost" value="${escapeHtml(s.host)}" placeholder="https://api.openai.com/v1">
      <label class="modal-label">模型名称</label>
      <input class="modal-input" id="aiModel" value="${escapeHtml(s.model)}" placeholder="qwen-vl-max-latest">
      <label class="modal-label">API Key</label>
      <input class="modal-input" id="aiKey" type="password" value="${escapeHtml(s.apiKey)}" placeholder="sk-...">
      <label class="modal-toggle"><input type="checkbox" id="aiAuto" ${s.autoRecognize ? 'checked' : ''}><span>导入后自动识别新照片</span></label>
      <label class="modal-label">每张最多标签数（1–10）</label>
      <input class="modal-input" id="aiTags" type="number" min="1" max="10" value="${s.maxTags}">
      <label class="modal-label">缩略图边长（320–1536，越大越精细也越慢；仅影响之后导入的照片）</label>
      <input class="modal-input" id="aiSide" type="number" min="320" max="1536" value="${s.maxSide}">
      <label class="modal-label">地点聚类半径（米）</label>
      <input class="modal-input" id="aiRadius" type="number" min="100" step="100" value="${s.radiusM}">
      <div class="ai-status off" id="aiStatus" style="margin-top:15px">${icon('info')}<span>尚未测试连接</span></div>
      <div class="modal-note">${icon('shield')}<span><b>隐私与费用：</b>识别时照片会上传到你选择的服务商，费用由服务商按用量收取。API Key 只保存在这台设备的浏览器里，请勿在公共设备保存。</span></div>
      <div class="form-error" id="aiError" hidden></div>`,
    footer: `
      <button class="btn btn-ghost" id="aiTest">测试连接</button>
      <button class="btn btn-ghost" data-modal-close>取消</button>
      <button class="btn btn-primary" id="aiSave">保存设置</button>`,
    wide: true,
    onMount(root) {
      $('#aiPreset', root).addEventListener('change', (e) => {
        const preset = GH.PRESETS[e.target.value];
        if (!preset || e.target.value === 'custom') return;
        $('#aiHost', root).value = preset.host;
        $('#aiModel', root).value = preset.model;
        setAiStatus(root, 'off', '预设已填入，请点「测试连接」确认');
      });
      $('#aiTest', root).addEventListener('click', async () => {
        const cfg = collectSettings(root);
        const error = $('#aiError', root);
        error.hidden = true;
        setAiStatus(root, 'off', '正在连接…');
        try {
          await GH.testConnection(cfg, null);
          setAiStatus(root, 'ready', `连接成功，模型「${cfg.model}」可用`);
          toast('AI 服务连接正常', 'success');
        } catch (err) {
          const msg = String(err.message || err);
          const hint = /fetch|network|CORS|Failed/i.test(msg)
            ? '（可能是服务商不允许浏览器跨域调用，请换一个预设）' : '';
          setAiStatus(root, 'off', `连接失败：${msg.slice(0, 120)} ${hint}`);
        }
      });
      $('#aiSave', root).addEventListener('click', () => {
        const cfg = collectSettings(root);
        if (!cfg.host || !cfg.model || !cfg.apiKey) {
          const error = $('#aiError', root);
          error.hidden = false;
          error.textContent = '请填写 API 地址、模型名称和 API Key。';
          return;
        }
        GH.saveSettings(cfg);
        closeModal();
        toast('AI 设置已保存', 'success');
      });
    },
  });
}

async function promptTags(ids) {
  showModal({
    title: '添加关键词',
    subtitle: `将作为手动标签加到 ${ids.length} 张照片`,
    body: `<label class="modal-label">关键词（多个用空格或逗号分隔）</label>
      <input class="modal-input" id="tagNames" placeholder="例如：猫 旅行 高松">
      <div class="form-error" id="tagError" hidden></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="tagSave">添加</button>`,
    onMount(root) {
      $('#tagSave', root).addEventListener('click', async () => {
        const names = $('#tagNames', root).value.split(/[\s,，]+/).map((s) => s.trim()).filter(Boolean);
        if (!names.length) { const e = $('#tagError', root); e.hidden = false; e.textContent = '请输入至少一个关键词'; return; }
        const targets = ids.map(getPhoto).filter(Boolean);
        for (const p of targets) {
          p.manualTags = p.manualTags || [];
          for (const name of names) if (!p.manualTags.includes(name)) p.manualTags.push(name);
        }
        await GH.store.putPhotos(targets);
        closeModal(); renderAll(); toast(`已添加 ${names.length} 个关键词`, 'success');
      });
    },
  });
}

async function promptPlace(ids) {
  const names = state.places.filter((p) => p.manual).map((p) => p.name);
  showModal({
    title: '设置地点',
    subtitle: `为 ${ids.length} 张照片指定地点（手动设置优先于 GPS 聚类）`,
    body: `<label class="modal-label">地点名称</label>
      <input class="modal-input" id="placeNameInput" list="knownPlaces" placeholder="例如：高松">
      <datalist id="knownPlaces">${names.map((n) => `<option value="${escapeHtml(n)}"></option>`).join('')}</datalist>
      <div class="modal-note">${icon('info')}<span>设置后，这些照片会出现在左侧「地点」筛选里；有 GPS 的照片仍会按 10km 自动聚类。</span></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="placeSave">保存</button>`,
    onMount(root) {
      $('#placeSave', root).addEventListener('click', async () => {
        const name = $('#placeNameInput', root).value.trim();
        if (!name) return;
        let place = state.places.find((p) => p.manual && p.name === name);
        if (!place) {
          place = { id: `manual-${GH.uid()}`, name, lat: null, lng: null, manual: true };
          state.places.push(place);
          await GH.store.putPlaces([place]);
        }
        const targets = ids.map(getPhoto).filter(Boolean);
        for (const p of targets) { p.placeId = place.id; p.placeManual = true; }
        await GH.store.putPhotos(targets);
        closeModal(); renderAll(); toast(`已标记地点：${name}`, 'success');
      });
    },
  });
}

function openPlaceManager() {
  showModal({
    title: '地点管理',
    subtitle: '按拍摄 GPS 每 10km 自动聚类，也可以手动命名',
    body: `<div id="placeManageList">${state.places.map((p) => {
      const count = state.photos.filter((x) => x.placeId === p.id).length;
      return `<div class="manage-row" data-place-id="${escapeHtml(p.id)}">
        <span class="grow">${escapeHtml(p.name)}${p.manual ? '（手动）' : ''}</span>
        <span style="color:var(--dim);font-size:10px">${count} 张</span>
        <input value="${escapeHtml(p.name)}" aria-label="地点名称">
        <button data-rename>重命名</button>
      </div>`;
    }).join('') || '<div class="modal-note-text">还没有地点。导入带 GPS 的照片后会自动生成。</div>'}</div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>关闭</button>`,
    onMount(root) {
      root.querySelectorAll('[data-rename]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const row = btn.closest('[data-place-id]');
          const place = state.places.find((p) => p.id === row.dataset.placeId);
          const value = $('input', row).value.trim();
          if (!place || !value) return;
          place.name = value;
          await GH.store.putPlaces([place]);
          renderAll(); toast('地点已重命名', 'success');
        });
      });
    },
  });
}

function openTagManager() {
  const counts = new Map();
  for (const p of state.photos) for (const t of mergedTags(p)) counts.set(t.name, (counts.get(t.name) || 0) + 1);
  showModal({
    title: '标签管理',
    subtitle: '移除某个关键词后，所有照片上的该标签都会被清除',
    body: `<div id="tagManageList">${[...counts.entries()].sort((a, b) => b[1] - a[1]).map(([name, count]) => `
      <div class="manage-row" data-tag-name="${escapeHtml(name)}">
        <span class="grow">${escapeHtml(name)}</span>
        <span style="color:var(--dim);font-size:10px">${count} 张</span>
        <button data-remove-tag>移除</button>
      </div>`).join('') || '<div class="modal-note-text">还没有关键词。</div>'}</div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>关闭</button>`,
    onMount(root) {
      root.querySelectorAll('[data-remove-tag]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const name = btn.closest('[data-tag-name]').dataset.tagName;
          const targets = [];
          for (const p of state.photos) {
            const before = mergedTags(p).length;
            p.manualTags = (p.manualTags || []).filter((t) => t !== name);
            p.tags = (p.tags || []).filter((t) => t.name !== name);
            if (mergedTags(p).length !== before) targets.push(p);
          }
          await GH.store.putPhotos(targets);
          btn.closest('[data-tag-name]').remove();
          renderAll(); toast(`已移除关键词：${name}`, 'success');
        });
      });
    },
  });
}

function openHelp() {
  showModal({
    title: '搜索语法',
    subtitle: '在顶部搜索框里输入，可直接按结构化条件筛选',
    body: `<div class="modal-note-text" style="line-height:2">
      <code>猫</code> 搜索文件名、描述、关键词、地点中包含「猫」的照片<br>
      <code>tag:猫</code> 按关键词筛选<br>
      <code>cat:动物</code> 按 AI 大类筛选<br>
      <code>place:高松</code> 按地点名称筛选<br>
      <code>year:2024</code> 按拍摄年份筛选<br>
      多个条件可组合，例如 <code>cat:动物 tag:猫</code>
    </div>`,
    footer: `<button class="btn btn-primary" data-modal-close>知道了</button>`,
  });
}

/* ------------------------------ 批量操作 ------------------------------ */
async function handleBatch(action) {
  const ids = [...state.selection];
  if (!ids.length) return;
  if (action === 'ai') { await startAI(ids); state.selection.clear(); renderSelectionBar(); renderGallery(); return; }
  if (action === 'tags') { await promptTags(ids); return; }
  if (action === 'place') { await promptPlace(ids); return; }
  if (action === 'favorite') {
    const targets = ids.map(getPhoto).filter(Boolean);
    const value = !targets.every((p) => p.favorite);
    for (const p of targets) p.favorite = value;
    await GH.store.putPhotos(targets);
    state.selection.clear(); renderAll(); toast(value ? '已收藏' : '已取消收藏', 'success'); return;
  }
  if (action === 'rating') {
    showModal({
      title: '批量评分', subtitle: `为 ${ids.length} 张照片设置评分`,
      body: `<label class="modal-label">评分</label><select class="modal-select" id="batchRating">
        ${[0, 1, 2, 3, 4, 5].map((n) => `<option value="${n}">${n === 0 ? '清除评分' : `${n} 星`}</option>`).join('')}</select>`,
      footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="batchRatingSave">保存</button>`,
      onMount(root) {
        $('#batchRatingSave', root).addEventListener('click', async () => {
          const value = Number($('#batchRating', root).value);
          const targets = ids.map(getPhoto).filter(Boolean);
          for (const p of targets) p.rating = value;
          await GH.store.putPhotos(targets);
          closeModal(); state.selection.clear(); renderAll(); toast('评分已保存', 'success');
        });
      },
    });
    return;
  }
  if (action === 'delete') {
    const ok = await confirmDialog('批量删除', `确定从照片库移除选中的 ${ids.length} 张照片吗？原图不会被删除。`, '删除');
    if (!ok) return;
    for (const id of ids) await GH.store.deletePhoto(id);
    state.photos = state.photos.filter((p) => !ids.includes(p.id));
    state.selection.clear(); renderAll(); toast(`已移除 ${ids.length} 张照片`, 'success');
  }
}

/* ------------------------------ 事件绑定 ------------------------------ */
function bindEvents() {
  const search = GH.debounce(() => {
    state.filters.q = els.searchInput.value.trim();
    state.visibleCount = 60;
    els.searchClear.hidden = !state.filters.q;
    renderAll();
  }, 180);
  els.searchInput.addEventListener('input', search);
  els.searchClear.addEventListener('click', () => {
    els.searchInput.value = ''; els.searchClear.hidden = true;
    state.filters.q = ''; renderAll();
  });

  els.addPhotosBtn.addEventListener('click', openAddMenu);
  els.addPhotosMini.addEventListener('click', openAddMenu);
  els.aiSettingsBtn.addEventListener('click', openAISettings);
  els.tagManagerBtn.addEventListener('click', openTagManager);
  els.placeManagerBtn.addEventListener('click', openPlaceManager);
  els.manageTagsLink.addEventListener('click', openTagManager);
  els.managePlacesLink.addEventListener('click', openPlaceManager);
  els.helpBtn.addEventListener('click', openHelp);
  els.aiPill.addEventListener('click', () => { if (state.aiCancel) state.aiCancel.abort(); });

  els.clearDataBtn.addEventListener('click', async () => {
    const ok = await confirmDialog('清空照片库', '这会删除本机浏览器里保存的全部照片索引、标签、缩略图和设置。原照片不会受到影响。', '确认清空');
    if (!ok) return;
    await GH.store.clearAll();
    localStorage.removeItem('photoharbor.web.settings.v1');
    state.photos = []; state.places = []; state.selection.clear();
    state.currentId = null; state.filters = { q: '', folder: '', category: '', tag: '', placeId: '', year: '', month: '', favorite: false, untagged: false, noPlace: false, sort: 'taken_desc' };
    els.searchInput.value = ''; renderAll(); toast('照片库已清空', 'success');
  });

  els.menuBtn.addEventListener('click', () => {
    els.sidebar.classList.toggle('open');
    els.sidebarScrim.hidden = !els.sidebar.classList.contains('open');
  });
  els.sidebarScrim.addEventListener('click', () => {
    els.sidebar.classList.remove('open'); els.sidebarScrim.hidden = true;
  });

  els.quickFilters.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-quick]');
    if (!btn) return;
    const key = btn.dataset.quick;
    const map = { all: null, untagged: 'untagged', favorite: 'favorite', no_place: 'noPlace' };
    for (const k of ['favorite', 'untagged', 'noPlace']) state.filters[k] = false;
    if (map[key]) state.filters[map[key]] = true;
    state.visibleCount = 60; renderAll();
  });

  els.folderList.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-folder]');
    if (!btn) return;
    state.filters.folder = state.filters.folder === btn.dataset.folder ? '' : btn.dataset.folder;
    state.visibleCount = 60; renderAll();
  });
  els.categoryList.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-category]');
    if (!btn) return;
    state.filters.category = state.filters.category === btn.dataset.category ? '' : btn.dataset.category;
    state.visibleCount = 60; renderAll();
  });
  els.timeline.addEventListener('click', (e) => {
    const toggle = e.target.closest('[data-year-toggle]');
    if (toggle) {
      const year = toggle.dataset.yearToggle;
      if (state.expandedYears.has(year)) state.expandedYears.delete(year);
      else state.expandedYears.add(year);
      renderSidebar();
      return;
    }
    const yearBtn = e.target.closest('[data-year-btn]');
    if (yearBtn) {
      const year = yearBtn.dataset.yearBtn;
      const same = state.filters.year === year;
      state.filters.year = same ? '' : year;
      state.filters.month = '';
      if (!same) state.expandedYears.add(year);
      state.visibleCount = 60; renderAll();
      return;
    }
    const monthBtn = e.target.closest('[data-month]');
    if (monthBtn) {
      const ym = monthBtn.dataset.month;
      const same = state.filters.year === ym.slice(0, 4) && state.filters.month === ym.slice(5);
      state.filters.year = same ? '' : ym.slice(0, 4);
      state.filters.month = same ? '' : ym.slice(5);
      state.visibleCount = 60; renderAll();
    }
  });
  els.placesList.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-place]');
    if (!btn) return;
    state.filters.placeId = state.filters.placeId === btn.dataset.place ? '' : btn.dataset.place;
    state.visibleCount = 60; renderAll();
  });
  els.tagsList.addEventListener('click', (e) => {
    if (e.target.closest('[data-tag-more]')) {
      state.tagsExpanded = !state.tagsExpanded;
      renderSidebar();
      return;
    }
    const btn = e.target.closest('[data-tag]');
    if (!btn) return;
    state.filters.tag = state.filters.tag === btn.dataset.tag ? '' : btn.dataset.tag;
    state.visibleCount = 60; renderAll();
  });

  els.activeFilters.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-clear-filter]');
    if (!btn) return;
    const key = btn.dataset.clearFilter;
    if (key === 'year') { state.filters.year = ''; state.filters.month = ''; }
    else state.filters[key] = false;
    renderAll();
  });
  $$('[data-clear="time"]').forEach((btn) => btn.addEventListener('click', () => {
    state.filters.year = ''; state.filters.month = ''; renderAll();
  }));

  els.sortSelect.addEventListener('change', () => { state.filters.sort = els.sortSelect.value; renderGallery(); });
  els.sizeToggle.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-size]');
    if (!btn) return;
    state.size = btn.dataset.size;
    localStorage.setItem('photoharbor.web.size', state.size);
    document.body.dataset.size = state.size;
    $$('#sizeToggle button').forEach((b) => b.classList.toggle('active', b === btn));
  });

  els.gallery.addEventListener('click', (e) => {
    const card = e.target.closest('.photo-card');
    if (!card) return;
    const id = card.dataset.id;
    if (e.target.closest('.select-box')) {
      if (state.selection.has(id)) state.selection.delete(id); else state.selection.add(id);
      card.classList.toggle('selected', state.selection.has(id));
      renderSelectionBar();
      return;
    }
    if (e.target.closest('.fav-btn')) {
      const p = getPhoto(id);
      p.favorite = !p.favorite;
      GH.store.putPhotos([p]).then(() => renderAll());
      return;
    }
    openDetail(id);
  });
  els.gallery.addEventListener('keydown', (e) => {
    const card = e.target.closest('.photo-card');
    if (card && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openDetail(card.dataset.id); }
  });

  els.loadMoreBtn.addEventListener('click', () => { state.visibleCount += 60; renderGallery(); });
  els.clearSelection.addEventListener('click', () => { state.selection.clear(); renderSelectionBar(); renderGallery(); });
  els.selectionBar.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-batch]');
    if (btn) handleBatch(btn.dataset.batch);
  });

  els.detailClose.addEventListener('click', closeDetail);
  els.detailBackdrop.addEventListener('click', closeDetail);
  els.detailPrev.addEventListener('click', () => stepPhoto(-1));
  els.detailNext.addEventListener('click', () => stepPhoto(1));

  els.lightboxClose.addEventListener('click', closeLightbox);
  els.lightboxPrev.addEventListener('click', () => stepPhoto(-1));
  els.lightboxNext.addEventListener('click', () => stepPhoto(1));
  els.lightboxAi.addEventListener('click', async () => {
    const id = state.currentId;
    await startAI([id]);
    if (!els.lightbox.hidden) renderLightbox();
  });

  els.fileInput.addEventListener('change', (e) => { startImport(e.target.files); e.target.value = ''; });
  els.folderInput.addEventListener('change', (e) => { startImport(e.target.files); e.target.value = ''; });

  window.addEventListener('dragover', (e) => { e.preventDefault(); });
  window.addEventListener('drop', (e) => {
    e.preventDefault();
    if (!e.dataTransfer?.files?.length) return;
    if ([...e.dataTransfer.files].some((f) => (f.type && f.type.startsWith('image/')) || /\.(jpe?g|png|webp|bmp|tiff?|gif)$/i.test(f.name))) {
      startImport(e.dataTransfer.files);
    }
  });

  document.addEventListener('keydown', (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '');
    if (e.key === '/' && !typing) { e.preventDefault(); els.searchInput.focus(); }
    if (e.key === 'Escape') {
      if (els.modalRoot.firstChild) closeModal();
      else if (!els.lightbox.hidden) closeLightbox();
      else if (!els.detailDrawer.hidden) closeDetail();
    }
    if (!typing && !els.lightbox.hidden && els.detailDrawer.hidden) {
      if (e.key === 'ArrowLeft') stepPhoto(-1);
      if (e.key === 'ArrowRight') stepPhoto(1);
    }
  });
}

/* ------------------------------ 启动 ------------------------------ */
async function init() {
  cacheEls();
  bindEvents();
  document.body.dataset.size = state.size;
  els.sortSelect.value = state.filters.sort;
  $$('#sizeToggle button').forEach((b) => b.classList.toggle('active', b.dataset.size === state.size));
  try {
    const [photos, places] = await Promise.all([GH.store.allPhotos(), GH.store.allPlaces()]);
    state.photos = photos || [];
    state.places = places || [];
  } catch (err) {
    toast('无法读取本地照片库，请检查浏览器是否允许本地存储', 'error');
  }
  renderAll();
}

init();
