'use strict';

/* =========================================================================
   光屿 · Photo Harbor
   纯前端，无构建步骤；所有数据通过本机 Flask-less API 读写。
   ========================================================================= */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const TAG_SOURCE_LABEL = { manual: '手动', folder: '文件夹', filename: '文件名', visual: '画面', ai: 'AI 识别' };
const TAKEN_SOURCE_LABEL = { exif: 'EXIF', filename: '文件名', folder: '文件夹日期', file: '文件时间', manual: '手动修改' };
const PHASE_LABEL = { starting: '准备扫描', discovering: '查找照片', scanning: '读取照片', grouping: '整理同组', finalizing: '整理索引' };

const state = {
  meta: null,
  facets: null,
  photos: [],
  total: 0,
  page: 1,
  pageSize: 60,
  hasMore: false,
  loading: false,
  initialized: false,
  loadError: '',
  filters: {
    q: '', year: '', month: '', place_id: '', tag: '', camera: '',
    favorite: false, untagged: false, no_place: false, grouped: false,
    folder_id: '', sort: 'taken_desc',
  },
  selection: new Set(),
  current: null,
  currentId: null,
  currentIndex: -1,
  lastClickedIndex: -1,
  expandedYears: new Set(),
  tagsExpanded: false,
  size: localStorage.getItem('guangyu-size') || 'm',
  requestId: 0,
  scanTimer: null,
  aiTimer: null,
  scanWasRunning: false,
  pendingPhoto: null,
  noteTimer: null,
  confirmResolve: null,
};

const els = {};

function cacheEls() {
  const ids = [
    'app', 'main', 'sidebar', 'sidebarScrim', 'menuBtn', 'searchInput', 'searchClear',
    'addFolderBtn', 'addFolderMini', 'helpBtn', 'scanPill', 'scanPillText',
    'folderList', 'quickFilters', 'quickAll', 'quickUntagged', 'quickFav', 'quickNoPlace',
    'timeline', 'placesList', 'tagsList', 'manageTagsLink', 'managePlacesLink',
    'tagManagerBtn', 'placeManagerBtn', 'aiSettingsBtn', 'dataPathBtn', 'updateBtn',
    'viewTitle', 'viewSubtitle', 'heroStats', 'activeFilters', 'sortSelect',
    'sizeToggle', 'gallery', 'skeletonGallery', 'emptyState', 'loadMoreWrap',
    'loadMoreBtn', 'scrollSentinel', 'footStats', 'selectionBar', 'selectionCount',
    'clearSelection', 'detailDrawer', 'detailBackdrop', 'detailBody', 'detailClose',
    'detailPrev', 'detailNext', 'lightbox', 'lightboxTitle', 'lightboxImg',
    'lightboxCaption', 'lightboxClose', 'lightboxPrev', 'lightboxNext', 'lightboxOpen',
    'modalRoot', 'toastRoot',
  ];
  for (const id of ids) els[id] = document.getElementById(id);
}

/* ------------------------------ 工具 ------------------------------ */

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
}

function icon(name, cls = 'icon') {
  return `<svg class="${cls}"><use href="#i-${name}"></use></svg>`;
}

function debounce(fn, wait) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

function formatDate(iso, fallback = '日期未知') {
  if (!iso) return fallback;
  const date = String(iso).slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return fallback;
  return date.replaceAll('-', '.');
}

function formatMonth(value) {
  if (!value || !/^\d{4}-\d{2}/.test(value)) return '';
  return `${value.slice(0, 4)}年${Number(value.slice(5, 7))}月`;
}

function formatSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

function formatRange(min, max) {
  if (!min || !max) return '—';
  const a = String(min).slice(0, 4);
  const b = String(max).slice(0, 4);
  return a === b ? a : `${a}–${b}`;
}

function placeName(place) {
  if (!place) return '';
  return place.name || '未命名地点';
}

function stats() {
  return state.facets?.stats || state.meta?.stats || {};
}

async function api(path, options = {}) {
  const init = { ...options, headers: { ...(options.headers || {}) } };
  if (init.body && typeof init.body !== 'string') {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(init.body);
  }
  const res = await fetch(path, init);
  const type = res.headers.get('content-type') || '';
  let data = null;
  if (type.includes('application/json')) {
    data = await res.json().catch(() => null);
  }
  if (!res.ok) {
    throw new Error((data && data.error) || `请求失败（${res.status}）`);
  }
  return data;
}

function toast(message, type = 'info') {
  const node = document.createElement('div');
  node.className = `toast ${type}`;
  const iconName = type === 'error' ? 'info' : type === 'success' ? 'check' : 'sparkles';
  node.innerHTML = `${icon(iconName)}<span>${escapeHtml(message)}</span>`;
  els.toastRoot.appendChild(node);
  setTimeout(() => {
    node.style.transition = 'opacity .2s, transform .2s';
    node.style.opacity = '0';
    node.style.transform = 'translateY(4px)';
    setTimeout(() => node.remove(), 230);
  }, type === 'error' ? 5200 : 3200);
}

function copyText(text) {
  const value = String(text || '');
  if (!value) return Promise.reject(new Error('没有可复制的内容'));
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(value);
  }
  return new Promise((resolve, reject) => {
    const area = document.createElement('textarea');
    area.value = value;
    area.style.position = 'fixed';
    area.style.left = '-9999px';
    document.body.appendChild(area);
    area.select();
    try {
      document.execCommand('copy');
      resolve();
    } catch (err) {
      reject(err);
    } finally {
      area.remove();
    }
  });
}

/* ------------------------------ 初始化 ------------------------------ */

document.addEventListener('DOMContentLoaded', () => {
  cacheEls();
  bindEvents();
  parseURL();
  applySize();
  initInfiniteScroll();
  refreshAll();
});

function parseURL() {
  const params = new URLSearchParams(location.search);
  const f = state.filters;
  f.q = params.get('q') || '';
  f.year = params.get('year') || '';
  f.month = params.get('month') || '';
  f.place_id = params.get('place') || '';
  f.tag = params.get('tag') || '';
  f.camera = params.get('camera') || '';
  f.favorite = params.get('fav') === '1';
  f.untagged = params.get('untagged') === '1';
  f.no_place = params.get('noplace') === '1';
  f.grouped = params.get('grouped') === '1';
  f.folder_id = params.get('folder') || '';
  f.sort = params.get('sort') || 'taken_desc';
  state.pendingPhoto = params.get('photo') ? Number(params.get('photo')) : null;
  els.searchInput.value = f.q;
  els.searchClear.hidden = !f.q;
  els.sortSelect.value = f.sort;
  if (f.year) state.expandedYears.add(f.year);
}

function syncURL() {
  const p = new URLSearchParams();
  const f = state.filters;
  if (f.q) p.set('q', f.q);
  if (f.year) p.set('year', f.year);
  if (f.month) p.set('month', f.month);
  if (f.place_id) p.set('place', f.place_id);
  if (f.tag) p.set('tag', f.tag);
  if (f.camera) p.set('camera', f.camera);
  if (f.favorite) p.set('fav', '1');
  if (f.untagged) p.set('untagged', '1');
  if (f.no_place) p.set('noplace', '1');
  if (f.grouped) p.set('grouped', '1');
  if (f.folder_id) p.set('folder', f.folder_id);
  if (f.sort && f.sort !== 'taken_desc') p.set('sort', f.sort);
  const query = p.toString();
  history.replaceState(null, '', query ? `${location.pathname}?${query}` : location.pathname);
}

function applySize() {
  document.body.dataset.size = state.size;
  $$('button', els.sizeToggle).forEach((button) => {
    button.classList.toggle('active', button.dataset.size === state.size);
  });
}

function hasFilters() {
  const f = state.filters;
  return Boolean(f.q || f.year || f.month || f.place_id || f.tag || f.camera ||
    f.favorite || f.untagged || f.no_place || f.grouped || f.folder_id);
}

function clearFilters({ keepSearch = false } = {}) {
  const q = keepSearch ? state.filters.q : '';
  state.filters = {
    q, year: '', month: '', place_id: '', tag: '', camera: '',
    favorite: false, untagged: false, no_place: false, grouped: false,
    folder_id: '', sort: state.filters.sort,
  };
  if (!keepSearch) {
    els.searchInput.value = '';
    els.searchClear.hidden = true;
  }
  state.expandedYears.clear();
}

async function refreshAll({ keepScroll = false } = {}) {
  try {
    await Promise.all([loadState(), loadFacets()]);
  } catch (error) {
    toast(error.message, 'error');
  }
  await loadPhotos(true, { keepScroll });
}

async function loadState() {
  const data = await api('/api/state');
  state.meta = data;
  renderFolders();
  renderHero();
  renderEmpty();
  if (data.scan?.running) {
    state.scanWasRunning = true;
    startScanPolling();
  }
}

async function loadFacets() {
  const data = await api('/api/facets');
  state.facets = data;
  renderQuick();
  renderTimeline();
  renderPlaces();
  renderTags();
  renderHero();
}

/* ------------------------------ 照片列表 ------------------------------ */

function buildQuery(includePage = true) {
  const p = new URLSearchParams();
  const f = state.filters;
  if (f.q) p.set('q', f.q);
  if (f.year) p.set('year', f.year);
  if (f.month) p.set('month', f.month);
  if (f.place_id) p.set('place_id', f.place_id);
  if (f.tag) p.set('tag', f.tag);
  if (f.camera) p.set('camera', f.camera);
  if (f.favorite) p.set('favorite', '1');
  if (f.untagged) p.set('untagged', '1');
  if (f.no_place) p.set('no_place', '1');
  if (f.grouped) p.set('grouped', '1');
  if (f.folder_id) p.set('folder_id', f.folder_id);
  p.set('sort', f.sort || 'taken_desc');
  if (includePage) {
    p.set('page', String(state.page));
    p.set('page_size', String(state.pageSize));
  }
  return p;
}

async function loadPhotos(reset = true, { keepScroll = false, keepDetail = false } = {}) {
  if (!state.meta?.folders?.length) {
    state.photos = [];
    state.total = 0;
    state.hasMore = false;
    state.initialized = true;
    state.loading = false;
    renderGallery();
    renderEmpty();
    renderActiveFilters();
    renderHero();
    return;
  }
  if (state.loading && !reset) return;
  if (reset) {
    state.page = 1;
    state.photos = [];
    state.hasMore = false;
    state.loadError = '';
    state.initialized = false;
    state.lastClickedIndex = -1;
    if (!keepScroll && state.selection.size) {
      state.selection.clear();
      updateSelectionUI();
    }
    if (!keepScroll) els.main.scrollTo({ top: 0, behavior: 'smooth' });
    if (!keepDetail && state.current) closeDetail();
    showSkeleton();
  }
  const requestId = ++state.requestId;
  state.loading = true;
  try {
    const query = buildQuery(true);
    const data = await api(`/api/photos?${query.toString()}`);
    if (requestId !== state.requestId) return;
    if (reset) state.photos = data.items || [];
    else state.photos = state.photos.concat(data.items || []);
    state.total = data.total || 0;
    state.page = data.page || 1;
    state.hasMore = Boolean(data.has_more);
    state.initialized = true;
    state.loadError = '';
    hideSkeleton();
    renderGallery();
    renderEmpty();
    renderActiveFilters();
    renderHero();
    updateLoadMore();
    syncURL();
    if (state.current) {
      state.currentIndex = state.photos.findIndex((item) => item.id === state.current.id);
      updateDetailNav();
    }
    if (state.pendingPhoto && reset) {
      const pending = state.pendingPhoto;
      state.pendingPhoto = null;
      if (state.photos.some((item) => item.id === pending)) openDetail(pending);
    }
  } catch (error) {
    if (requestId !== state.requestId) return;
    state.loadError = error.message;
    state.initialized = true;
    hideSkeleton();
    renderGallery();
    renderEmpty();
    toast(error.message, 'error');
  } finally {
    if (requestId === state.requestId) {
      state.loading = false;
      updateLoadMore();
    }
  }
}

function showSkeleton() {
  if (!els.skeletonGallery) return;
  if (!els.skeletonGallery.dataset.ready) {
    els.skeletonGallery.innerHTML = Array.from({ length: 12 }, () => '<div class="skeleton-card"></div>').join('');
    els.skeletonGallery.dataset.ready = '1';
  }
  els.skeletonGallery.hidden = false;
  els.gallery.hidden = true;
}

function hideSkeleton() {
  if (els.skeletonGallery) els.skeletonGallery.hidden = true;
  els.gallery.hidden = false;
}

function renderGallery() {
  if (!els.gallery) return;
  const fragment = document.createDocumentFragment();
  state.photos.forEach((item, index) => {
    const card = document.createElement('article');
    card.className = 'photo-card';
    card.dataset.id = String(item.id);
    card.tabIndex = 0;
    card.setAttribute('aria-label', item.filename || '照片');
    card.classList.toggle('selected', state.selection.has(item.id));
    const tags = (item.tags || []).slice(0, 3);
    const tagHtml = tags.map((tag) => {
      const cls = tag.source === 'manual' ? 'manual' : 'auto';
      return `<span class="card-tag ${cls}" title="${escapeHtml(TAG_SOURCE_LABEL[tag.source] || '自动')}标签">${escapeHtml(tag.name)}</span>`;
    }).join('');
    const place = item.place?.name || '';
    const date = formatDate(item.taken_at);
    const sub = place
      ? `<span>${escapeHtml(date)}</span><i class="dot"></i><span class="place">${escapeHtml(place)}</span>`
      : `<span>${escapeHtml(date)}</span>`;
    const img = item.thumb
      ? `<img src="${escapeHtml(item.thumb)}" alt="${escapeHtml(item.filename)}" loading="lazy" decoding="async" style="background:${escapeHtml(item.dominant || '#22262e')}">`
      : `<div class="photo-fallback">${icon('image-off')}</div>`;
    card.innerHTML = `
      <div class="photo-frame" style="background:${escapeHtml(item.dominant || '#22262e')}">
        ${img}
        <button class="select-box" aria-label="选择照片" title="选择">${icon('check')}</button>
        <button class="fav-btn ${item.favorite ? 'active' : ''}" aria-label="收藏" title="收藏">${icon('heart')}</button>
        ${item.group ? `<span class="group-badge" title="同组素材：${item.group.count} 个尺寸 / 版本">${icon('layers')}${item.group.count}</span>` : ''}
        <div class="card-tags">${tagHtml}</div>
      </div>
      <div class="photo-meta">
        <div class="photo-name" title="${escapeHtml(item.filename)}">${escapeHtml(item.filename)}</div>
        <div class="photo-sub">${sub}</div>
      </div>`;
    const imgEl = card.querySelector('img');
    if (imgEl) {
      imgEl.addEventListener('error', () => {
        const frame = card.querySelector('.photo-frame');
        imgEl.remove();
        if (frame && !frame.querySelector('.photo-fallback')) {
          frame.insertAdjacentHTML('afterbegin', `<div class="photo-fallback">${icon('image-off')}</div>`);
        }
      });
    }
    card.querySelector('.select-box').addEventListener('click', (event) => {
      event.stopPropagation();
      toggleSelect(item.id);
    });
    card.querySelector('.fav-btn').addEventListener('click', (event) => {
      event.stopPropagation();
      toggleFavorite(item, event.currentTarget);
    });
    card.addEventListener('click', (event) => handleCardClick(event, item, index));
    card.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        openDetail(item.id);
      }
    });
    fragment.appendChild(card);
  });
  els.gallery.replaceChildren(fragment);
  updateSelectionUI();
}

function handleCardClick(event, item, index) {
  if (event.target.closest('button')) return;
  if (event.shiftKey && state.lastClickedIndex >= 0) {
    const start = Math.min(state.lastClickedIndex, index);
    const end = Math.max(state.lastClickedIndex, index);
    for (let i = start; i <= end; i += 1) {
      const id = state.photos[i]?.id;
      if (id) state.selection.add(id);
    }
    updateSelectionUI();
    return;
  }
  if (event.ctrlKey || event.metaKey) {
    toggleSelect(item.id);
    state.lastClickedIndex = index;
    return;
  }
  state.lastClickedIndex = index;
  openDetail(item.id);
}

function updateLoadMore() {
  if (!els.loadMoreWrap) return;
  els.loadMoreWrap.hidden = !state.hasMore || state.loading;
}

function renderActiveFilters() {
  if (!els.activeFilters) return;
  const f = state.filters;
  const chips = [];
  const add = (key, label, value = '') => chips.push({ key, label, value });
  if (f.q) add('q', `搜索“${f.q}”`);
  if (f.tag) add('tag', `#${f.tag}`);
  if (f.place_id) {
    const place = (state.facets?.places || []).find((p) => String(p.id) === String(f.place_id));
    add('place', place ? place.name : '地点');
  }
  if (f.year || f.month) add('time', f.month ? formatMonth(f.month) : `${f.year}年`);
  if (f.folder_id) {
    const folder = (state.meta?.folders || []).find((item) => String(item.id) === String(f.folder_id));
    add('folder', folder ? folder.name : '文件夹');
  }
  if (f.camera) add('camera', f.camera);
  if (f.favorite) add('favorite', '收藏');
  if (f.untagged) add('untagged', '待手动标记');
  if (f.no_place) add('no_place', '无地点');
  if (f.grouped) add('grouped', '同组素材');
  if (!chips.length) {
    els.activeFilters.innerHTML = `<span class="filter-hint">按 <b>/</b> 搜索 · 支持 tag:关键词、year:2024、is:untagged</span>`;
    return;
  }
  els.activeFilters.innerHTML = chips.map((chip) => `
    <span class="filter-chip" data-remove-filter="${escapeHtml(chip.key)}">
      ${escapeHtml(chip.label)}
      <button aria-label="移除筛选">${icon('close')}</button>
    </span>`).join('') + (chips.length > 1 ? '<button class="clear-all" data-clear-all>清除全部</button>' : '');
}

function renderEmpty() {
  if (!els.emptyState) return;
  const hasFolders = Boolean(state.meta?.folders?.length);
  const scanning = state.meta?.scan?.running;
  if (!hasFolders) {
    els.emptyState.hidden = false;
    els.gallery.hidden = true;
    const demo = state.meta?.demo_available
      ? `<button class="btn btn-ghost" id="emptyDemo">${icon('sparkles')} 先看看示例</button>` : '';
    els.emptyState.innerHTML = `
      <div class="empty-inner">
        <svg class="empty-illustration" viewBox="0 0 92 72" fill="none" aria-hidden="true">
          <rect x="7" y="15" width="52" height="44" rx="5" stroke="currentColor" stroke-width="1.6" opacity=".45" transform="rotate(-7 33 37)"/>
          <rect x="24" y="11" width="58" height="48" rx="5" fill="#14181f" stroke="currentColor" stroke-width="1.8"/>
          <circle cx="48" cy="29" r="7" stroke="currentColor" stroke-width="1.6"/>
          <path d="M30 51c6-7 11.5-7 17.5 0S58 58 64 51" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>
          <path d="M68 19h6M71 16v6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" opacity=".6"/>
        </svg>
        <div class="empty-kicker">YOUR PRIVATE PHOTO ARCHIVE</div>
        <h2>把散落的照片，<br>收进一座光屿。</h2>
        <p>选择一个照片文件夹，光屿会读取拍摄时间、GPS 地点和画面线索，自动建立可搜索的索引。你可以随时补充关键词、修正地点——所有照片都留在原处，不会被移动或上传。</p>
        <div class="empty-actions">
          <button class="btn btn-primary" id="emptyAdd">${icon('plus')} 选择照片文件夹</button>
          ${demo}
        </div>
        <div class="empty-features">
          <div class="empty-feature">${icon('calendar')}<b>时间线</b><span>按年月自动归档，支持精确到日</span></div>
          <div class="empty-feature">${icon('pin')}<b>GPS 地点</b><span>相近照片自动聚类，可命名复用</span></div>
          <div class="empty-feature">${icon('tag')}<b>关键词</b><span>文件名 + 画面线索 + 手动标签</span></div>
          <div class="empty-feature">${icon('shield')}<b>完全离线</b><span>不上传照片，不修改原文件</span></div>
        </div>
        <div class="empty-tip">${icon('info')}<span>支持 JPG / PNG / WEBP / TIFF / GIF，以及 CR2 / CR3 / NEF / ARW / DNG 等 RAW（读取内嵌预览，速度快）；HEIC 需要额外解码器。示例照片仅用于体验，可随时从左侧移除。</span></div>
      </div>`;
    const add = $('#emptyAdd');
    if (add) add.addEventListener('click', openScanModal);
    const demoBtn = $('#emptyDemo');
    if (demoBtn) demoBtn.addEventListener('click', loadDemo);
    return;
  }
  if (state.loadError) {
    els.emptyState.hidden = false;
    els.gallery.hidden = true;
    els.emptyState.innerHTML = `
      <div class="empty-inner">
        <div class="empty-kicker">CONNECTION PROBLEM</div>
        <h2>照片库暂时没有响应</h2>
        <p>${escapeHtml(state.loadError)}</p>
        <div class="empty-actions"><button class="btn btn-primary" id="retryLoad">${icon('refresh')} 重试</button></div>
      </div>`;
    $('#retryLoad')?.addEventListener('click', () => refreshAll());
    return;
  }
  if (state.total === 0) {
    els.emptyState.hidden = false;
    els.gallery.hidden = true;
    const filtered = hasFilters();
    if (scanning && !filtered) {
      els.emptyState.innerHTML = `
        <div class="empty-inner filtered">
          <div class="spinner" style="margin:0 auto 16px;width:20px;height:20px"></div>
          <h2>正在建立照片索引…</h2>
          <p>首次扫描会生成缩略图，照片较多时需要一点时间。你可以先去喝杯茶。</p>
        </div>`;
      return;
    }
    const title = filtered ? '没有找到符合条件的照片' : '这个文件夹里还没有照片';
    const desc = filtered
      ? '试试换一个关键词，或清除部分筛选条件。搜索支持 tag:关键词、place:地点、year:2024。'
      : '确认文件夹里包含 JPG / PNG / WEBP / TIFF / GIF 照片，或重新扫描一次。';
    els.emptyState.innerHTML = `
      <div class="empty-inner filtered">
        <svg class="empty-illustration" viewBox="0 0 92 72" fill="none" aria-hidden="true">
          <rect x="16" y="15" width="46" height="40" rx="5" stroke="currentColor" stroke-width="1.6" opacity=".42"/>
          <circle cx="34" cy="30" r="6" stroke="currentColor" stroke-width="1.5"/>
          <path d="M23 47c5-6 9-6 14 0s9 6 14 0" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
          <circle cx="62" cy="24" r="13" stroke="currentColor" stroke-width="1.8"/>
          <path d="m71 34 9 9" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
        </svg>
        <h2>${title}</h2>
        <p>${desc}</p>
        <div class="empty-actions">
          ${filtered ? '<button class="btn btn-primary" id="emptyClear">清除筛选</button>' : '<button class="btn btn-primary" id="emptyRescan">重新扫描</button>'}
          <button class="btn btn-ghost" id="emptyAdd2">${icon('plus')} 添加文件夹</button>
        </div>
      </div>`;
    $('#emptyClear')?.addEventListener('click', () => { clearFilters(); loadPhotos(true); });
    $('#emptyRescan')?.addEventListener('click', () => scanAll());
    $('#emptyAdd2')?.addEventListener('click', openScanModal);
    return;
  }
  els.emptyState.hidden = true;
}

/* ------------------------------ 侧栏渲染 ------------------------------ */

function renderFolders() {
  const folders = state.meta?.folders || [];
  if (!folders.length) {
    els.folderList.innerHTML = '<div class="empty-folders">尚未添加照片文件夹</div>';
    return;
  }
  els.folderList.innerHTML = folders.map((folder) => `
    <div class="folder-row ${String(state.filters.folder_id) === String(folder.id) ? 'active' : ''}"
         data-folder-id="${folder.id}" role="button" tabindex="0" title="${escapeHtml(folder.path)}">
      ${icon('folder')}
      <span class="folder-name">${escapeHtml(folder.name)}</span>
      ${folder.tags?.length ? `<span class="folder-tag-count" title="文件夹关键词：${escapeHtml(folder.tags.map((tag) => tag.name).join('、'))}">${icon('tag')}${folder.tags.length}</span>` : ''}
      ${folder.place_count ? `<span class="folder-place-count" title="已设置 ${folder.place_count} 个子文件夹地点">${icon('pin')}${folder.place_count}</span>` : ''}
      <span class="folder-count">${Number(folder.photo_count) || 0}</span>
      <span class="folder-actions">
        <button class="folder-action" data-folder-action="ai" title="AI 识别整个文件夹">${icon('sparkles')}</button>
        <button class="folder-action" data-folder-action="places" title="子文件夹地点">${icon('pin')}</button>
        <button class="folder-action" data-folder-action="tags" title="文件夹关键词">${icon('tag')}</button>
        <button class="folder-action" data-folder-action="rescan" title="重新扫描">${icon('refresh')}</button>
        <button class="folder-action danger" data-folder-action="remove" title="移除文件夹">${icon('trash')}</button>
      </span>
    </div>`).join('');
}

function renderQuick() {
  const s = stats();
  els.quickAll.textContent = Number(s.photos) || 0;
  els.quickUntagged.textContent = Number(s.untagged) || 0;
  els.quickFav.textContent = Number(s.favorites) || 0;
  els.quickNoPlace.textContent = Number(s.no_place) || 0;
  const groupedEl = $('#quickGrouped');
  if (groupedEl) groupedEl.textContent = Number(s.grouped) || 0;
  const f = state.filters;
  $$('.quick-card', els.quickFilters).forEach((card) => {
    const quick = card.dataset.quick;
    const active = quick === 'all'
      ? !hasFilters()
      : quick === 'untagged' ? f.untagged
        : quick === 'favorite' ? f.favorite
          : quick === 'no_place' ? f.no_place
            : quick === 'grouped' ? f.grouped : false;
    card.classList.toggle('active', Boolean(active));
  });
}

function renderTimeline() {
  const years = state.facets?.years || [];
  if (!years.length) {
    els.timeline.innerHTML = '<div class="timeline-empty">扫描后按拍摄时间归档</div>';
    return;
  }
  const f = state.filters;
  const html = [];
  for (const year of years) {
    const expanded = state.expandedYears.has(year.value) || f.year === year.value;
    const active = f.year === year.value;
    html.push(`
      <div class="year-row ${active ? 'active' : ''} ${expanded ? 'expanded' : ''}" data-year="${year.value}">
        <button class="year-toggle" data-year-toggle="${year.value}" aria-label="展开月份">${icon('chevron-right')}</button>
        <button class="year-btn" data-year-btn="${year.value}"><span>${year.value}年</span><b>${year.count}</b></button>
      </div>`);
    if (expanded) {
      html.push(`<div class="months">${year.months.map((month) => `
        <button class="month-btn ${f.month === month.value ? 'active' : ''}" data-month="${month.value}">
          <span>${Number(month.value.slice(5, 7))}月</span><b>${month.count}</b>
        </button>`).join('')}</div>`);
    }
  }
  els.timeline.innerHTML = html.join('');
}

function renderPlaces() {
  const places = (state.facets?.places || []).filter((place) => place.count > 0);
  if (!places.length) {
    els.placesList.innerHTML = '<div class="timeline-empty">带 GPS 的照片会自动聚类</div>';
    return;
  }
  const visible = places.slice(0, 8);
  const html = visible.map((place) => `
    <button class="place-row ${String(state.filters.place_id) === String(place.id) ? 'active' : ''}" data-place-id="${place.id}">
      <i class="place-dot" style="background:${escapeHtml(place.color || '#e8b46f')}"></i>
      <span class="place-name">${escapeHtml(place.name)}</span>
      <span class="place-count">${place.count}</span>
    </button>`).join('');
  const auto = places.some((place) => place.kind === 'auto');
  els.placesList.innerHTML = html + (auto ? `
    <div class="place-unnamed">GPS 自动聚类的地点还没有名字。<button data-manage-places>去命名</button></div>` : '');
}

function renderTags() {
  const tags = (state.facets?.tags || []).filter((tag) => tag.count > 0);
  if (!tags.length) {
    els.tagsList.innerHTML = '<div class="timeline-empty">扫描后自动提取关键词</div>';
    return;
  }
  const limit = 16;
  const expanded = state.tagsExpanded;
  const visible = expanded ? tags : tags.slice(0, limit);
  els.tagsList.innerHTML = visible.map((tag) => `
    <button class="tag-pill ${state.filters.tag === tag.name ? 'active' : ''}" data-tag="${escapeHtml(tag.name)}" title="${tag.count} 张照片">
      <i style="background:${escapeHtml(tag.color || '#8b939f')}"></i>
      ${escapeHtml(tag.name)}<b>${tag.count}</b>
    </button>`).join('') + (tags.length > limit
      ? `<button class="tag-more ${expanded ? 'expanded' : ''}" data-tag-more>${expanded ? '收起 ↑' : `+${tags.length - limit} 个 ↓`}</button>`
      : '');
}

function renderHero() {
  const s = stats();
  const total = Number(s.photos) || 0;
  const tagged = Number(s.tagged) || 0;
  const places = Number(s.places) || 0;
  const range = formatRange(s.date_min, s.date_max);
  els.heroStats.innerHTML = `
    <div class="hero-stat"><b>${total}</b><span>张照片</span></div>
    <div class="hero-stat"><b>${tagged}</b><span>已手动标记</span></div>
    <div class="hero-stat"><b>${places}</b><span>个地点</span></div>
    <div class="hero-stat"><b>${range}</b><span>时间跨度</span></div>`;

  const f = state.filters;
  let title = '全部照片';
  if (f.q) title = `搜索 “${f.q}”`;
  else if (f.tag) title = `#${f.tag}`;
  else if (f.place_id) {
    const place = (state.facets?.places || []).find((p) => String(p.id) === String(f.place_id));
    title = place?.name || '地点';
  } else if (f.month) title = formatMonth(f.month);
  else if (f.year) title = `${f.year}年`;
  else if (f.favorite) title = '收藏';
  else if (f.untagged) title = '待手动标记';
  else if (f.no_place) title = '没有地点';
  else if (f.grouped) title = '同组素材';
  else if (f.folder_id) {
    const folder = (state.meta?.folders || []).find((item) => String(item.id) === String(f.folder_id));
    title = folder?.name || '文件夹';
  }
  els.viewTitle.textContent = title;

  let subtitle = '';
  if (!state.meta?.folders?.length) {
    subtitle = '选择一个文件夹开始，照片不会被上传或改动。';
  } else if (state.loading && !state.initialized) {
    subtitle = '正在读取照片…';
  } else {
    const countText = `共 <b>${state.total || total}</b> 张`;
    if (f.q) subtitle = `搜索到 ${countText}${total ? ` · 本地索引 ${total} 张` : ''}`;
    else if (f.untagged) subtitle = `${countText}还没有手动关键词，试试在详情里补充`;
    else if (f.favorite) subtitle = `${countText}被你标记为喜欢的照片`;
    else if (f.no_place) subtitle = `${countText}没有 GPS 地点，可手动归入地点`;
    else if (f.grouped) subtitle = `${countText}内容相同、尺寸或压缩版本不同，已自动归组`;
    else subtitle = `${countText} · 拍摄于 ${range} · 全部保存在本机`;
  }
  els.viewSubtitle.innerHTML = subtitle;
  els.footStats.textContent = `${total} 张 · ${formatSize(s.size || 0)} · 本地数据库`;
}

/* ------------------------------ 筛选操作 ------------------------------ */

async function setFilter(key, value) {
  const f = state.filters;
  if (key === 'year') {
    f.year = f.year === value ? '' : value;
    f.month = '';
    if (f.year) state.expandedYears.add(f.year);
  } else if (key === 'month') {
    if (f.month === value) f.month = '';
    else {
      f.month = value;
      f.year = value.slice(0, 4);
      state.expandedYears.add(f.year);
    }
  } else if (key === 'place_id') {
    f.place_id = f.place_id === value ? '' : value;
  } else if (key === 'tag') {
    f.tag = f.tag === value ? '' : value;
  } else if (key === 'folder_id') {
    f.folder_id = f.folder_id === value ? '' : value;
  }
  await loadPhotos(true);
  closeSidebar();
}

async function toggleQuick(quick) {
  const f = state.filters;
  if (quick === 'all') {
    clearFilters();
  } else if (quick === 'untagged') {
    f.untagged = !f.untagged;
    f.favorite = false;
    f.no_place = false;
  } else if (quick === 'favorite') {
    f.favorite = !f.favorite;
    f.untagged = false;
    f.no_place = false;
  } else if (quick === 'no_place') {
    f.no_place = !f.no_place;
    f.untagged = false;
    f.favorite = false;
    f.grouped = false;
  } else if (quick === 'grouped') {
    f.grouped = !f.grouped;
    f.untagged = false;
    f.favorite = false;
    f.no_place = false;
  }
  if (quick !== 'grouped') f.grouped = false;
  await loadPhotos(true);
  closeSidebar();
}

async function removeFilter(key) {
  const f = state.filters;
  if (key === 'q') {
    f.q = '';
    els.searchInput.value = '';
    els.searchClear.hidden = true;
  } else if (key === 'tag') f.tag = '';
  else if (key === 'place') f.place_id = '';
  else if (key === 'time') { f.year = ''; f.month = ''; state.expandedYears.clear(); }
  else if (key === 'folder') f.folder_id = '';
  else if (key === 'camera') f.camera = '';
  else if (key === 'favorite') f.favorite = false;
  else if (key === 'untagged') f.untagged = false;
  else if (key === 'no_place') f.no_place = false;
  else if (key === 'grouped') f.grouped = false;
  await loadPhotos(true);
}

async function clearAllFilters() {
  clearFilters();
  els.searchClear.hidden = true;
  await loadPhotos(true);
  closeSidebar();
}

/* ------------------------------ 选择与收藏 ------------------------------ */

function toggleSelect(id) {
  if (state.selection.has(id)) state.selection.delete(id);
  else state.selection.add(id);
  updateSelectionUI();
}

function updateSelectionUI() {
  const count = state.selection.size;
  els.selectionBar.hidden = count === 0;
  els.selectionCount.textContent = String(count);
  $$('.photo-card', els.gallery).forEach((card) => {
    const selected = state.selection.has(Number(card.dataset.id));
    card.classList.toggle('selected', selected);
  });
}

function clearSelection() {
  state.selection.clear();
  updateSelectionUI();
}

async function toggleFavorite(item, button) {
  const next = !item.favorite;
  item.favorite = next;
  if (button) button.classList.toggle('active', next);
  if (state.current?.id === item.id) {
    state.current.favorite = next;
    const detailBtn = $('.fav-toggle', els.detailBody);
    if (detailBtn) detailBtn.classList.toggle('active', next);
  }
  try {
    await api(`/api/photos/${item.id}`, { method: 'PATCH', body: { favorite: next } });
    await loadFacets();
    renderHero();
  } catch (error) {
    item.favorite = !next;
    if (button) button.classList.toggle('active', !next);
    toast(error.message, 'error');
  }
}

/* ------------------------------ 详情 ------------------------------ */

async function openDetail(id) {
  state.currentId = id;
  state.current = null;
  els.detailDrawer.hidden = false;
  els.detailBackdrop.hidden = false;
  document.body.classList.add('detail-open');
  els.detailBody.innerHTML = '<div class="drawer-empty"><div class="spinner" style="margin:0 auto 12px"></div>正在读取照片信息…</div>';
  els.detailBody.scrollTop = 0;
  try {
    const detail = await api(`/api/photos/${id}`);
    if (state.currentId !== id) return;
    state.current = detail;
    state.currentIndex = state.photos.findIndex((item) => item.id === id);
    renderDetail(detail);
  } catch (error) {
    els.detailBody.innerHTML = `<div class="drawer-empty">${escapeHtml(error.message)}</div>`;
    toast(error.message, 'error');
  }
}

async function reloadDetail(id, { keepScroll = true } = {}) {
  if (!id) return;
  const scrollTop = els.detailBody.scrollTop;
  try {
    const detail = await api(`/api/photos/${id}`);
    if (state.currentId !== id) return;
    state.current = detail;
    renderDetail(detail);
    if (keepScroll) els.detailBody.scrollTop = scrollTop;
  } catch (error) {
    toast(error.message, 'error');
  }
}

function closeDetail() {
  const note = $('#detailNote');
  if (note && state.current && note.value !== (state.current.note || '')) {
    api(`/api/photos/${state.current.id}`, { method: 'PATCH', body: { note: note.value } }).catch(() => {});
    state.current.note = note.value;
  }
  els.detailDrawer.hidden = true;
  els.detailBackdrop.hidden = true;
  document.body.classList.remove('detail-open');
  state.current = null;
  state.currentId = null;
  state.currentIndex = -1;
}

function updateDetailNav() {
  const index = state.currentIndex;
  els.detailPrev.disabled = index <= 0;
  els.detailNext.disabled = index < 0 || index >= state.photos.length - 1;
}

function renderDetail(detail) {
  const visual = detail.visual || {};
  const metrics = visual.metrics || {};
  const exif = detail.exif || {};
  const tags = detail.tags || [];
  const manualTags = tags.filter((tag) => tag.source === 'manual');
  const suggestions = (state.facets?.tags || [])
    .filter((tag) => !tags.some((current) => current.name === tag.name))
    .slice(0, 6);
  const placeOptions = [...(state.facets?.places || [])];
  if (detail.place && !placeOptions.some((place) => place.id === detail.place.id)) {
    placeOptions.unshift(detail.place);
  }
  const dateValue = detail.taken_at ? String(detail.taken_at).slice(0, 16) : '';
  const preview = detail.thumb || detail.file_url;
  const camera = [exif.make, exif.model].filter(Boolean).join(' ');
  const dimensions = detail.width && detail.height ? `${detail.width} × ${detail.height}` : '—';
  const gps = detail.gps ? `${Number(detail.gps[0]).toFixed(5)}, ${Number(detail.gps[1]).toFixed(5)}` : '—';
  const place = detail.place;
  const sourceLabel = TAKEN_SOURCE_LABEL[detail.taken_source] || detail.taken_source || '未知';

  const tagHtml = tags.map((tag) => {
    const sourceText = (tag.source === 'visual' || tag.source === 'ai') && tag.confidence
      ? `${TAG_SOURCE_LABEL[tag.source] || '自动'} ${Math.round(tag.confidence * 100)}%`
      : (TAG_SOURCE_LABEL[tag.source] || '自动');
    return `
    <span class="detail-tag ${tag.source === 'manual' ? 'manual' : 'auto'}" title="${escapeHtml((tag.source === 'visual' || tag.source === 'ai') && tag.confidence ? `${TAG_SOURCE_LABEL[tag.source]} · 置信度 ${Math.round(tag.confidence * 100)}%` : TAG_SOURCE_LABEL[tag.source] || '自动标签')}">
      ${escapeHtml(tag.name)}<span class="tag-src">${escapeHtml(sourceText)}</span>
      <button data-remove-tag="${escapeHtml(tag.name)}" aria-label="移除标签">${icon('close')}</button>
    </span>`;
  }).join('');

  const placeOptionHtml = placeOptions.map((item) => `
    <option value="${item.id}" ${place && place.id === item.id ? 'selected' : ''}>${escapeHtml(item.name)}${item.kind === 'auto' ? '（未命名）' : ''}</option>`).join('');


  const groupMembers = detail.group?.members || [];
  const groupHtml = groupMembers.length > 1 ? `
    <section class="detail-section">
      <div class="detail-label"><span>同组素材</span><span class="label-hint">${groupMembers.length} 个尺寸 / 版本 · 自动归组</span></div>
      <div class="group-grid">
        ${groupMembers.map((member) => `
          <button class="group-member ${member.current ? 'current' : ''}" data-group-open="${member.id}" title="${escapeHtml(member.filename)}">
            ${member.thumb ? `<img src="${escapeHtml(member.thumb)}" alt="${escapeHtml(member.filename)}" loading="lazy">` : `<div class="photo-fallback">${icon('image-off')}</div>`}
            ${member.current ? '<span class="group-current">当前</span>' : ''}
            <span>${member.width || '?'}×${member.height || '?'} · ${formatSize(member.size)}</span>
          </button>`).join('')}
      </div>
      <p class="input-hint">这些文件的内容相同，只是尺寸、压缩或格式不同；点击缩略图可切换查看。重新扫描时会自动更新分组。</p>
    </section>` : '';

  const visualRows = [
    ['亮度', metrics.brightness, 'accent'],
    ['饱和度', metrics.saturation, 'accent'],
    ['绿色占比', metrics.green, 'sage'],
    ['边缘密度', metrics.edges, 'sage'],
  ].map(([label, value, tone]) => {
    const num = Number(value) || 0;
    return `<div class="visual-row"><span>${label}</span><span class="visual-track"><span class="visual-fill ${tone}" style="width:${Math.min(100, num * 100)}%"></span></span><b>${Math.round(num * 100)}%</b></div>`;
  }).join('');

  const metaItems = [
    ['相机', camera || '—'],
    ['镜头', exif.lens || '—'],
    ['光圈 / 快门', [exif.f_number ? `f/${exif.f_number}` : '', exif.exposure || ''].filter(Boolean).join(' · ') || '—'],
    ['ISO / 焦距', [exif.iso ? `ISO ${exif.iso}` : '', exif.focal_length ? `${exif.focal_length}mm` : ''].filter(Boolean).join(' · ') || '—'],
    ['尺寸', dimensions],
    ['文件大小', formatSize(detail.size)],
    ['GPS', gps],
    ['所在文件夹', detail.folder?.name || '—'],
  ].map(([key, value]) => `<div class="meta-item"><dt>${key}</dt><dd>${escapeHtml(value)}</dd></div>`).join('');

  els.detailBody.innerHTML = `
    <div class="detail-hero" data-open-lightbox>
      <img src="${escapeHtml(preview)}" alt="${escapeHtml(detail.filename)}" id="detailPreview">
      <span class="zoom-hint">${icon('zoom')} 查看大图</span>
    </div>
    <h2 class="detail-title">${escapeHtml(detail.filename)}</h2>
    <p class="detail-path">${escapeHtml(detail.rel_path || '')}</p>
    <div class="detail-actions">
      <button class="fav-toggle ${detail.favorite ? 'active' : ''}" data-action="favorite" aria-label="收藏">${icon('heart')}</button>
      <button class="btn btn-ghost btn-sm" data-action="ai">${icon('sparkles')} AI 识别</button>
      <button class="btn btn-ghost btn-sm" data-action="open">${icon('external')} 打开</button>
      <button class="btn btn-ghost btn-sm" data-action="reveal">${icon('folder')} 定位</button>
      <div class="rating" aria-label="评分">
        ${[1, 2, 3, 4, 5].map((value) => `<button class="${detail.rating >= value ? 'on' : ''}" data-rating="${value}" aria-label="${value} 星">${icon('star')}</button>`).join('')}
      </div>
    </div>

    <section class="detail-section">
      <div class="detail-label"><span>关键词</span><span class="label-hint">虚线为自动标签 · 共 ${tags.length} 个</span></div>
      <div class="tag-editor">${tagHtml || '<span style="color:var(--dim);font-size:11px">还没有关键词</span>'}</div>
      <div class="tag-input-row">
        <input id="detailTagInput" class="modal-input" list="tagOptions" placeholder="输入关键词，回车添加…" autocomplete="off">
        <button class="btn btn-primary btn-sm" id="detailAddTag">添加</button>
      </div>
      <datalist id="tagOptions">${(state.facets?.tags || []).slice(0, 200).map((tag) => `<option value="${escapeHtml(tag.name)}">`).join('')}</datalist>
      ${suggestions.length ? `<div class="tag-suggestions">${suggestions.map((tag) => `<button class="suggest-tag" data-add-suggest="${escapeHtml(tag.name)}">+ ${escapeHtml(tag.name)}</button>`).join('')}</div>` : ''}
    </section>

    ${groupHtml}

    <section class="detail-section">
      <div class="detail-label"><span>地点</span><span class="label-hint">${place ? (place.source === 'folder' ? '来自子文件夹地点' : place.source === 'manual' ? '手动归属' : place.source === 'auto' ? 'GPS 自动聚类' : (place.kind === 'auto' || place.kind === 'gazetteer' ? 'GPS 自动聚类' : '手动归属')) : '未设置'}</span></div>
      <select class="place-select" id="detailPlaceSelect">
        <option value="">未设置地点</option>
        ${placeOptionHtml}
        <option value="__new__">+ 新建地点…</option>
      </select>
      ${place ? `<div class="input-hint" style="display:flex;gap:8px;align-items:center;justify-content:space-between"><span>${place.lat != null ? `${Number(place.lat).toFixed(5)}, ${Number(place.lon).toFixed(5)} · 半径 ${place.radius_m}m` : '手动地点'}</span><button class="link-btn" data-copy-coords>复制坐标</button></div>` : ''}
    </section>

    <section class="detail-section">
      <div class="detail-label"><span>拍摄时间</span><span class="label-hint">${escapeHtml(sourceLabel)}</span></div>
      <div class="date-row">
        <input type="datetime-local" class="date-input" id="detailDate" value="${escapeHtml(dateValue)}">
        <span class="date-src">${detail.taken_source === 'folder' ? '来自文件夹名' : detail.taken_source === 'file' ? '来自文件时间' : ''}</span>
      </div>
    </section>

    <section class="detail-section">
      <div class="detail-label"><span>备注</span><span class="label-hint" id="noteStatus"></span></div>
      <textarea class="note-input" id="detailNote" placeholder="写下这组素材的用途、客户或拍摄想法…">${escapeHtml(detail.note || '')}</textarea>
    </section>

    <section class="detail-section">
      <div class="detail-label"><span>照片信息</span></div>
      <dl class="meta-grid">${metaItems}</dl>
    </section>

    <section class="detail-section">
      <div class="detail-label"><span>画面线索</span><span class="label-hint">本地分析 · 仅供参考</span></div>
      <div class="visual-bars">${visualRows}</div>
      <p class="visual-note">${visual.tags?.length ? `自动识别：${visual.tags.map((tag) => escapeHtml(tag.name)).join('、')}。以虚线标签形式加入上方关键词，可随时删除。` : '未识别出明显场景，可手动补充关键词。'}</p>
    </section>

    ${detail.ai && (detail.ai.category || detail.ai.description || detail.ai.tags?.length) ? `
    <section class="detail-section">
      <div class="detail-label"><span>AI 识别</span><span class="label-hint">本地视觉模型 · ${escapeHtml(detail.ai.model || '')}</span></div>
      ${detail.ai.category ? `<div class="ai-category">主体类别：<strong>${escapeHtml(detail.ai.category)}</strong></div>` : ''}
      ${detail.ai.description ? `<p class="ai-description">${escapeHtml(detail.ai.description)}</p>` : ''}
      <p class="visual-note">${detail.ai.tags?.length ? `识别标签：${detail.ai.tags.map((tag) => escapeHtml(tag.name)).join('、')}。已作为「AI 识别」来源加入上方关键词，可随时删除。` : '本次未识别出可用标签。'}</p>
    </section>` : ''}

    <section class="detail-section">
      <div class="detail-label"><span>文件位置</span></div>
      <div class="file-path"><span>${escapeHtml(detail.path)}</span><button data-copy-path title="复制路径">${icon('copy')}</button></div>
    </section>`;

  updateDetailNav();
  const tagInput = $('#detailTagInput');
  if (tagInput) {
    tagInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        addTagsFromInput();
      }
    });
  }
  const note = $('#detailNote');
  if (note) {
    const saveNote = async () => {
      if (!state.current) return;
      try {
        await api(`/api/photos/${state.current.id}`, { method: 'PATCH', body: { note: note.value } });
        state.current.note = note.value;
        const status = $('#noteStatus');
        if (status) status.textContent = '已保存';
      } catch (error) {
        const status = $('#noteStatus');
        if (status) status.textContent = '保存失败';
        toast(error.message, 'error');
      }
    };
    note.addEventListener('input', () => {
      clearTimeout(state.noteTimer);
      const status = $('#noteStatus');
      if (status) status.textContent = '输入中…';
      state.noteTimer = setTimeout(saveNote, 700);
    });
    note.addEventListener('blur', () => {
      clearTimeout(state.noteTimer);
      saveNote();
    });
  }
}

async function addTagsFromInput() {
  const input = $('#detailTagInput');
  if (!input || !state.current) return;
  const names = input.value.split(/[,，]/).map((name) => name.trim()).filter(Boolean);
  if (!names.length) return;
  input.value = '';
  await addTagsToCurrent(names);
}

async function addTagsToCurrent(names) {
  if (!state.current || !names.length) return;
  const id = state.current.id;
  try {
    await api('/api/photos/batch', { method: 'POST', body: { ids: [id], add_tags: names } });
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
    await reloadDetail(id);
    toast('关键词已添加', 'success');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function removeTagFromCurrent(name) {
  if (!state.current) return;
  const id = state.current.id;
  try {
    await api('/api/photos/batch', { method: 'POST', body: { ids: [id], remove_tags: [name] } });
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
    await reloadDetail(id);
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function setCurrentPlace(value) {
  if (!state.current) return;
  if (value === '__new__') {
    openNewPlaceModal([state.current.id]);
    return;
  }
  const id = state.current.id;
  try {
    await api(`/api/photos/${id}`, { method: 'PATCH', body: { place_id: value ? Number(value) : null } });
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
    await reloadDetail(id);
  } catch (error) {
    toast(error.message, 'error');
    await reloadDetail(id);
  }
}

async function setCurrentRating(value) {
  if (!state.current) return;
  const id = state.current.id;
  const rating = state.current.rating === value ? 0 : value;
  try {
    await api(`/api/photos/${id}`, { method: 'PATCH', body: { rating } });
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
    await reloadDetail(id);
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function setCurrentFavorite() {
  if (!state.current) return;
  const id = state.current.id;
  const next = !state.current.favorite;
  try {
    await api(`/api/photos/${id}`, { method: 'PATCH', body: { favorite: next } });
    state.current.favorite = next;
    $('.fav-toggle', els.detailBody)?.classList.toggle('active', next);
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function setCurrentDate(value) {
  if (!state.current || !value) return;
  const id = state.current.id;
  try {
    await api(`/api/photos/${id}`, { method: 'PATCH', body: { taken_at: value } });
    await loadFacets();
    await loadPhotos(true, { keepScroll: true, keepDetail: true });
    await reloadDetail(id);
  } catch (error) {
    toast(error.message, 'error');
  }
}

/* ------------------------------ 批量 ------------------------------ */

async function applyBatch(payload, { clear = true, successMessage = '' } = {}) {
  try {
    const result = await api('/api/photos/batch', { method: 'POST', body: payload });
    if (clear) clearSelection();
    await refreshAll({ keepScroll: true });
    if (successMessage) toast(successMessage, 'success');
    else toast(`已更新 ${result.updated || payload.ids?.length || 0} 张照片`, 'success');
    closeModal();
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function batchFavorite() {
  if (!state.selection.size) return;
  await applyBatch({ ids: [...state.selection], favorite: true }, { successMessage: '已加入收藏' });
}

function openBatchTagModal() {
  const count = state.selection.size;
  if (!count) return;
  const suggestions = (state.facets?.tags || []).slice(0, 12);
  showModal({
    title: `给 ${count} 张照片加关键词`,
    subtitle: '批量添加会合并已有标签；移除只影响选中的照片。',
    body: `
      <div class="segmented" id="batchTagMode">
        <button class="active" data-mode="add">添加关键词</button>
        <button data-mode="remove">移除关键词</button>
      </div>
      <label class="modal-label" for="batchTagInput">关键词，多个用逗号分隔</label>
      <input class="modal-input" id="batchTagInput" list="batchTagOptions" placeholder="例如：客户A，待修，海边" autocomplete="off">
      <datalist id="batchTagOptions">${(state.facets?.tags || []).slice(0, 200).map((tag) => `<option value="${escapeHtml(tag.name)}">`).join('')}</datalist>
      <div class="tag-suggestions" style="margin-top:10px">${suggestions.map((tag) => `<button class="suggest-tag" data-batch-suggest="${escapeHtml(tag.name)}">+ ${escapeHtml(tag.name)}</button>`).join('')}</div>
      <div class="form-error" id="batchError" hidden></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="batchApply">应用</button>`,
    onMount: (modal) => {
      let mode = 'add';
      const input = $('#batchTagInput', modal);
      $('#batchTagMode', modal).addEventListener('click', (event) => {
        const button = event.target.closest('[data-mode]');
        if (!button) return;
        mode = button.dataset.mode;
        $$('#batchTagMode button', modal).forEach((item) => item.classList.toggle('active', item === button));
      });
      modal.querySelectorAll('[data-batch-suggest]').forEach((button) => {
        button.addEventListener('click', () => {
          const value = button.dataset.batchSuggest;
          const current = input.value.split(/[,，]/).map((item) => item.trim()).filter(Boolean);
          if (!current.includes(value)) current.push(value);
          input.value = current.join('，');
          input.focus();
        });
      });
      $('#batchApply', modal).addEventListener('click', async () => {
        const names = input.value.split(/[,，]/).map((name) => name.trim()).filter(Boolean);
        if (!names.length) {
          const error = $('#batchError', modal);
          error.hidden = false;
          error.textContent = '请先输入至少一个关键词';
          return;
        }
        const payload = { ids: [...state.selection] };
        if (mode === 'add') payload.add_tags = names;
        else payload.remove_tags = names;
        await applyBatch(payload, { successMessage: mode === 'add' ? '关键词已添加' : '关键词已移除' });
      });
      input.focus();
    },
  });
}

function openBatchPlaceModal() {
  const count = state.selection.size;
  if (!count) return;
  const places = state.facets?.places || [];
  showModal({
    title: `给 ${count} 张照片设置地点`,
    subtitle: '设置后会覆盖这些照片原有的地点归属。',
    body: `
      <label class="modal-label" for="batchPlaceSelect">选择已有地点</label>
      <select class="place-select" id="batchPlaceSelect" style="height:38px">
        <option value="">不设置（清除地点）</option>
        ${places.map((place) => `<option value="${place.id}">${escapeHtml(place.name)} · ${place.count} 张</option>`).join('')}
        <option value="__new__">+ 新建地点…</option>
      </select>
      <div class="modal-note">${icon('info')}<span>地点可以由 GPS 自动聚类生成，也可以手动创建。批量设置后，这些照片会被标记为“手动归属”。</span></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="batchPlaceApply">应用</button>`,
    onMount: (modal) => {
      $('#batchPlaceApply', modal).addEventListener('click', async () => {
        const value = $('#batchPlaceSelect', modal).value;
        if (value === '__new__') {
          closeModal();
          openNewPlaceModal([...state.selection]);
          return;
        }
        await applyBatch({ ids: [...state.selection], place_id: value ? Number(value) : null }, { successMessage: '地点已更新' });
      });
    },
  });
}

function openBatchRatingModal() {
  const count = state.selection.size;
  if (!count) return;
  showModal({
    title: `给 ${count} 张照片评分`,
    body: `<div class="rating" style="justify-content:center;gap:5px;margin:16px 0 8px" id="batchRating">
      ${[1, 2, 3, 4, 5].map((value) => `<button data-batch-rating="${value}" style="width:38px;height:38px">${icon('star')}</button>`).join('')}
    </div><p style="text-align:center;color:var(--dim);font-size:10.5px">点击星星设置评分，再次点击可清除</p>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="batchRatingApply">应用</button>`,
    onMount: (modal) => {
      let rating = 0;
      modal.querySelectorAll('[data-batch-rating]').forEach((button) => {
        button.addEventListener('click', () => {
          const value = Number(button.dataset.batchRating);
          rating = rating === value ? 0 : value;
          modal.querySelectorAll('[data-batch-rating]').forEach((item) => {
            item.classList.toggle('on', Number(item.dataset.batchRating) <= rating);
          });
        });
      });
      $('#batchRatingApply', modal).addEventListener('click', () => {
        applyBatch({ ids: [...state.selection], rating }, { successMessage: '评分已更新' });
      });
    },
  });
}

function handleBatchAction(action) {
  if (action === 'ai') openAIRecognizeModal();
  else if (action === 'tags') openBatchTagModal();
  else if (action === 'place') openBatchPlaceModal();
  else if (action === 'favorite') batchFavorite();
  else if (action === 'rating') openBatchRatingModal();
}

/* ------------------------------ 扫描 ------------------------------ */

function openScanModal() {
  if (state.meta?.scan?.running) {
    openScanProgress(state.meta.scan);
    return;
  }
  const folders = state.meta?.folders || [];
  const suggested = state.meta?.suggested_path || '';
  showModal({
    title: '添加照片文件夹',
    subtitle: '照片不会被移动或上传；首次扫描会生成缩略图并读取 EXIF。',
    wide: true,
    body: `
      <label class="modal-label" for="scanPath">文件夹路径</label>
      <div class="path-row">
        <input class="modal-input" id="scanPath" placeholder="例如 D:\\Photos\\2024" value="${escapeHtml(suggested)}" autocomplete="off">
        <button class="btn btn-ghost" id="scanBrowse">${icon('folder')} 浏览…</button>
      </div>
      ${folders.length ? `<label class="modal-label">最近使用</label><div class="recent-list">${folders.map((folder) => `<button class="recent-item" data-scan-recent="${escapeHtml(folder.path)}">${icon('folder')}<span>${escapeHtml(folder.path)}</span></button>`).join('')}</div>` : ''}
      <div class="form-error" id="scanError" hidden></div>
      <div class="modal-note">${icon('info')}<span>支持 JPG / JPEG / PNG / WEBP / BMP / TIFF / GIF，以及 CR2 / CR3 / NEF / ARW / DNG 等常见 RAW（只读取相机内嵌预览，扫描和识别速度接近普通 JPEG）。会自动递归子文件夹；含多个照片子文件夹的总文件夹会自动拆成多个库条目。<b>总文件夹和子文件夹可以同时添加</b>，同一张照片只归入路径最具体的那个，不会重复索引。若照片很多，扫描会花几分钟，期间可以继续浏览旧索引。</span></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="scanStart">开始扫描</button>`,
    onMount: (modal) => {
      const input = $('#scanPath', modal);
      const start = $('#scanStart', modal);
      const error = $('#scanError', modal);
      input.focus();
      input.select();
      modal.querySelectorAll('[data-scan-recent]').forEach((button) => {
        button.addEventListener('click', () => {
          input.value = button.dataset.scanRecent;
          input.focus();
        });
      });
      $('#scanBrowse', modal).addEventListener('click', async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        button.innerHTML = '<span class="spinner"></span> 选择中…';
        try {
          const desktopApi = window.pywebview && window.pywebview.api;
          const data = desktopApi && typeof desktopApi.pick_folder === 'function'
            ? await desktopApi.pick_folder(input.value.trim())
            : await api('/api/pick-folder', { method: 'POST' });
          if (data && data.ok === false) throw new Error(data.error || '无法打开文件夹选择框');
          if (data && data.path) {
            input.value = data.path;
            input.focus();
          }
        } catch (err) {
          error.hidden = false;
          error.textContent = err.message;
        } finally {
          button.disabled = false;
          button.innerHTML = `${icon('folder')} 浏览…`;
        }
      });
      const submit = async () => {
        const path = input.value.trim();
        if (!path) {
          error.hidden = false;
          error.textContent = '请先选择或输入照片文件夹路径';
          input.focus();
          return;
        }
        start.disabled = true;
        start.innerHTML = '<span class="spinner"></span> 正在添加…';
        error.hidden = true;
        try {
          const folder = await api('/api/folders', { method: 'POST', body: { path } });
          const ids = folder.ids || [folder.id];
          const status = await api('/api/scan', { method: 'POST', body: { folder_ids: ids } });
          state.scanWasRunning = true;
          openScanProgress(status);
          startScanPolling();
        } catch (err) {
          error.hidden = false;
          error.textContent = err.message;
        } finally {
          start.disabled = false;
          start.innerHTML = '开始扫描';
        }
      };
      start.addEventListener('click', submit);
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          submit();
        }
      });
    },
  });
}

async function scanAll() {
  if (!state.meta?.folders?.length) {
    openScanModal();
    return;
  }
  try {
    const status = await api('/api/scan', { method: 'POST', body: {} });
    state.scanWasRunning = true;
    openScanProgress(status);
    startScanPolling();
  } catch (error) {
    if (String(error.message).includes('正在进行')) {
      openScanProgress(state.meta?.scan || {});
      startScanPolling();
    } else {
      toast(error.message, 'error');
    }
  }
}

async function scanFolder(folderId) {
  try {
    const status = await api('/api/scan', { method: 'POST', body: { folder_ids: [Number(folderId)] } });
    state.scanWasRunning = true;
    openScanProgress(status);
    startScanPolling();
  } catch (error) {
    toast(error.message, 'error');
  }
}

function scanStatusText(status) {
  if (!status) return '';
  if (status.running) {
    const label = PHASE_LABEL[status.phase] || '扫描中';
    return `${label} ${status.processed || 0}/${status.total || 0}`;
  }
  if (status.phase === 'done') return '扫描完成';
  if (status.phase === 'cancelled') return '扫描已停止';
  if (status.phase === 'error') return '扫描失败';
  return '';
}

function updateScanPill(status) {
  const text = scanStatusText(status);
  if (!status?.running) {
    els.scanPill.hidden = true;
    return;
  }
  els.scanPill.hidden = false;
  els.scanPillText.textContent = text;
}

function openScanProgress(status = {}) {
  showModal({
    title: status.running ? '正在扫描照片' : '扫描结果',
    subtitle: status.folder || '正在建立本地索引',
    wide: true,
    body: `<div id="scanProgressBody">${scanProgressHtml(status)}</div>`,
    footer: `<button class="btn btn-ghost" id="scanCancel" ${status.running ? '' : 'hidden'}>停止扫描</button><button class="btn btn-primary" id="scanDone">${status.running ? '后台运行' : '完成'}</button>`,
    onMount: (modal) => {
      $('#scanCancel', modal)?.addEventListener('click', async () => {
        try {
          await api('/api/scan/cancel', { method: 'POST' });
        } catch (error) {
          toast(error.message, 'error');
        }
      });
      $('#scanDone', modal).addEventListener('click', () => closeModal());
      modal.dataset.scanModal = '1';
    },
  });
  updateScanModal(status);
}

function scanProgressHtml(status) {
  const total = Number(status.total) || 0;
  const processed = Number(status.processed) || 0;
  const percent = total ? Math.min(100, Math.round((processed / total) * 100)) : (status.running ? 3 : 100);
  const phase = status.running ? (PHASE_LABEL[status.phase] || '扫描中') : status.phase === 'done' ? '完成' : status.phase === 'cancelled' ? '已停止' : status.phase === 'error' ? '出错' : '准备中';
  const errors = status.error_samples || [];
  return `
    <div class="progress-box">
      <div class="progress-head"><b>${percent}%</b><span>${escapeHtml(phase)} · ${processed}/${total}</span></div>
      <div class="progress-track"><div class="progress-fill" id="scanProgressFill" style="width:${percent}%"></div></div>
      <div class="progress-current" id="scanCurrent">${escapeHtml(status.current || status.message || '正在准备…')}</div>
      <div class="progress-grid">
        <div class="progress-stat"><b id="scanAdded">${status.added || 0}</b><span>新增</span></div>
        <div class="progress-stat"><b id="scanUpdated">${status.updated || 0}</b><span>更新</span></div>
        <div class="progress-stat"><b id="scanSkipped">${status.skipped || 0}</b><span>跳过</span></div>
        <div class="progress-stat"><b id="scanErrors">${status.errors || 0}</b><span>错误</span></div>
      </div>
      ${status.unsupported ? `<div class="input-hint">另有 ${status.unsupported} 个 HEIC / AVIF 文件暂不支持，已跳过。</div>` : ''}
      ${status.ai_started ? `<div class="input-hint">扫描后已自动开始 AI 识别 ${status.ai_started} 张照片。</div>` : ''}
      ${errors.length ? `<div class="scan-errors">${errors.map(escapeHtml).join('<br>')}</div>` : ''}
    </div>`;
}

function updateScanModal(status) {
  const modal = $('[data-scan-modal]');
  if (!modal) return;
  const body = $('#scanProgressBody', modal);
  if (body) body.innerHTML = scanProgressHtml(status);
  const cancel = $('#scanCancel', modal);
  const done = $('#scanDone', modal);
  if (cancel) cancel.hidden = !status.running;
  if (done) done.textContent = status.running ? '后台运行' : '完成';
}

function startScanPolling() {
  if (state.scanTimer) return;
  const poll = async () => {
    try {
      const status = await api('/api/scan');
      state.meta = state.meta ? { ...state.meta, scan: status } : state.meta;
      updateScanPill(status);
      updateScanModal(status);
      if (!status.running) {
        clearInterval(state.scanTimer);
        state.scanTimer = null;
        if (state.scanWasRunning) {
          state.scanWasRunning = false;
          toast(status.message || scanStatusText(status) || '扫描结束', status.phase === 'error' ? 'error' : 'success');
          await refreshAll({ keepScroll: true });
          if (status.ai_started > 0 && !state.aiTimer) {
            try {
              const job = await api('/api/ai/job');
              if (job?.running) openAIProgressModal(job, `扫描后自动识别 ${status.ai_started} 张`);
            } catch (_) { /* 自动识别进度拉取失败不影响扫描结果 */ }
          }
          const modal = $('[data-scan-modal]');
          if (modal && status.phase === 'done') {
            const done = $('#scanDone', modal);
            if (done) done.textContent = '完成';
          }
        }
      }
    } catch (error) {
      clearInterval(state.scanTimer);
      state.scanTimer = null;
      toast(error.message, 'error');
    }
  };
  poll();
  state.scanTimer = setInterval(poll, 900);
}

async function loadDemo() {
  if (!state.meta?.demo_path) return;
  try {
    const folder = await api('/api/folders', { method: 'POST', body: { path: state.meta.demo_path } });
    const ids = folder.ids || [folder.id];
    const status = await api('/api/scan', { method: 'POST', body: { folder_ids: ids } });
    state.scanWasRunning = true;
    openScanProgress(status);
    startScanPolling();
  } catch (error) {
    toast(error.message, 'error');
  }
}

/* ------------------------------ 文件夹操作 ------------------------------ */

async function removeFolder(folder) {
  const ok = await confirmDialog(
    '移除照片文件夹？',
    `将从光屿移除「${folder.name}」的 ${folder.photo_count || 0} 张照片索引。原文件和手动标签不会删除，但索引和缩略图会消失。`,
    '移除',
    true,
  );
  if (!ok) return;
  try {
    await api(`/api/folders/${folder.id}`, { method: 'DELETE' });
    if (String(state.filters.folder_id) === String(folder.id)) state.filters.folder_id = '';
    await refreshAll();
    toast('文件夹已移除', 'success');
  } catch (error) {
    toast(error.message, 'error');
  }
}

/* ------------------------------ AI 识别 ------------------------------ */

function openAISettingsModal() {
  const ai = state.meta?.ai || {};
  const provider = ai.provider || 'ollama';
  const presets = {
    custom: null,
    ollama: { provider: 'ollama', host: 'http://127.0.0.1:11434', model: 'qwen3-vl:4b-instruct' },
    dashscope: { provider: 'openai', host: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-vl-max-latest' },
    openai: { provider: 'openai', host: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
    gemini: { provider: 'openai', host: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.0-flash' },
    ollamacloud: { provider: 'openai', host: 'https://ollama.com/v1', model: 'qwen3-vl:4b' },
  };
  showModal({
    title: 'AI 识别设置',
    subtitle: '本地或在线视觉模型 · 按服务商决定是否上传照片',
    body: `
      <p class="modal-note-text">选择<b>本地 Ollama</b>时照片只在本机处理；选择<b>在线服务</b>时，没有本地模型的朋友也能用 AI 识别，但照片会上传到所选服务商，可能产生费用。</p>
      <label class="modal-label" for="aiProvider">服务商</label>
      <select class="place-select" id="aiProvider">
        <option value="ollama" ${provider === 'ollama' ? 'selected' : ''}>本地 Ollama（照片不上传）</option>
        <option value="openai" ${provider === 'openai' ? 'selected' : ''}>在线 · OpenAI 兼容 API（照片会上传）</option>
      </select>
      <label class="modal-label" for="aiPreset">常用服务（选择后自动填入地址与模型）</label>
      <select class="place-select" id="aiPreset">
        <option value="custom">自定义</option>
        <option value="ollama">本地 Ollama · qwen3-vl:4b-instruct</option>
        <option value="dashscope">阿里云百炼 · 通义千问 VL</option>
        <option value="openai">OpenAI · GPT-4o mini</option>
        <option value="gemini">Google Gemini（OpenAI 兼容）</option>
        <option value="ollamacloud">Ollama 云</option>
      </select>
      <div class="modal-note" id="aiOnlineWarning" ${provider === 'openai' ? '' : 'hidden'}>${icon('shield')}<span><b>隐私与费用：</b>在线模式下照片会上传到下方填写的服务商，请自行确认其隐私政策与计费方式。API Key 只保存在本机数据目录，<b>不要把 settings.json 分享给他人</b>。</span></div>
      <div class="modal-note">${icon('info')}<span>扫描导入后会<b>自动识别新照片</b>；识别成功会用 AI 标签<b>替换</b>文件名/画面启发式标签（例如把猫误判成「人像」），手动标签与文件夹标签始终保留。已有照片可全选后手动识别一次。</span></div>
      <label class="modal-toggle"><input type="checkbox" id="aiAutoRecognize" ${ai.auto_recognize !== false ? 'checked' : ''}><span>扫描导入后自动识别新照片</span></label>
      <label class="modal-label">服务状态</label>
      <div class="ai-status off" id="aiStatusBox"></div>
      <label class="modal-label" for="aiHost" id="aiHostLabel">${provider === 'openai' ? 'API 基础地址（含 /v1 或等价路径）' : 'Ollama 地址'}</label>
      <input class="modal-input" id="aiHost" value="${escapeHtml(ai.host || (provider === 'openai' ? '' : 'http://127.0.0.1:11434'))}" placeholder="${provider === 'openai' ? 'https://api.openai.com/v1' : 'http://127.0.0.1:11434'}">
      <div id="aiApiKeyRow" ${provider === 'openai' ? '' : 'hidden'}>
        <label class="modal-label" for="aiApiKey">API Key${ai.has_api_key ? '（已保存，留空表示不修改）' : ''}</label>
        <input class="modal-input" id="aiApiKey" type="password" autocomplete="off" placeholder="${ai.has_api_key ? '已保存，留空表示不修改' : '输入服务商 API Key'}">
      </div>
      <label class="modal-label" for="aiModel">模型名称（以服务商最新文档为准）</label>
      <input class="modal-input" id="aiModel" value="${escapeHtml(ai.model || '')}" placeholder="qwen3-vl:4b-instruct">
      <label class="modal-label">每张最多标签数（1–10）</label>
      <input class="modal-input" id="aiMaxTags" type="number" min="1" max="10" value="${Number(ai.max_tags) || 5}">
      <label class="modal-label">单张超时秒数（10–600）</label>
      <input class="modal-input" id="aiTimeout" type="number" min="10" max="600" value="${Number(ai.timeout) || 180}">
      <label class="modal-label">送入模型的最大边长（256–1536，越大越精细也越慢）</label>
      <input class="modal-input" id="aiMaxSide" type="number" min="256" max="1536" value="${Number(ai.max_side) || 1024}">
      <div class="form-error" id="aiSettingsError" hidden></div>`,
    footer: `
      <button class="btn btn-ghost" id="aiTestBtn">测试连接</button>
      <button class="btn btn-ghost" data-modal-close>取消</button>
      <button class="btn btn-primary" id="aiSaveBtn">保存设置</button>`,
    onMount: (modal) => {
      const error = $('#aiSettingsError', modal);
      const fail = (err) => { error.hidden = false; error.textContent = err.message || String(err); };
      const renderStatus = (fresh, selected) => {
        const box = $('#aiStatusBox', modal);
        const matches = (fresh.provider || 'ollama') === selected;
        const onlineNow = matches && !!fresh.online;
        const readyNow = onlineNow && !!fresh.model_ready;
        const label = selected === 'openai' ? '在线服务' : 'Ollama';
        box.className = `ai-status ${onlineNow ? (readyNow ? 'ready' : 'warn') : 'off'}`;
        box.textContent = onlineNow
          ? (readyNow ? `✓ 已连接${label}，模型「${fresh.model}」就绪` : `! 已连接${label}，但模型「${fresh.model}」不可用`)
          : (matches ? `! 未连接${label}${fresh.error ? `：${fresh.error}` : ''}` : '! 切换服务商后请点「测试连接」');
      };
      const refresh = () => {
        const selected = $('#aiProvider', modal).value;
        const online = selected === 'openai';
        $('#aiApiKeyRow', modal).hidden = !online;
        $('#aiOnlineWarning', modal).hidden = !online;
        $('#aiHostLabel', modal).textContent = online ? 'API 基础地址（含 /v1 或等价路径）' : 'Ollama 地址';
        $('#aiHost', modal).placeholder = online ? 'https://api.openai.com/v1' : 'http://127.0.0.1:11434';
        renderStatus(state.meta?.ai || {}, selected);
      };
      const collect = () => {
        const selected = $('#aiProvider', modal).value;
        const body = {
          provider: selected,
          host: $('#aiHost', modal).value.trim() || (selected === 'openai' ? '' : 'http://127.0.0.1:11434'),
          model: $('#aiModel', modal).value.trim(),
          max_tags: Number($('#aiMaxTags', modal).value) || 5,
          timeout: Number($('#aiTimeout', modal).value) || 180,
          max_side: Number($('#aiMaxSide', modal).value) || 1024,
          auto_recognize: $('#aiAutoRecognize', modal).checked,
        };
        if (selected === 'openai') {
          if (!body.host) throw new Error('请填写在线服务的 API 基础地址');
          const key = $('#aiApiKey', modal).value.trim();
          if (key || !ai.has_api_key) body.api_key = key;
        }
        return body;
      };
      renderStatus(ai, provider);
      $('#aiProvider', modal).addEventListener('change', refresh);
      $('#aiPreset', modal).addEventListener('change', (event) => {
        const preset = presets[event.target.value];
        if (!preset) return;
        $('#aiProvider', modal).value = preset.provider;
        $('#aiHost', modal).value = preset.host;
        $('#aiModel', modal).value = preset.model;
        refresh();
      });
      $('#aiTestBtn', modal).addEventListener('click', async () => {
        error.hidden = true;
        try {
          await api('/api/ai/settings', { method: 'POST', body: collect() });
          await loadState();
          renderStatus(state.meta?.ai || {}, $('#aiProvider', modal).value);
        } catch (err) { fail(err); }
      });
      $('#aiSaveBtn', modal).addEventListener('click', async () => {
        error.hidden = true;
        try {
          await api('/api/ai/settings', { method: 'POST', body: collect() });
          await loadState();
          toast('AI 设置已保存', 'success');
          closeModal();
        } catch (err) { fail(err); }
      });
    },
  });
}

function openDataPathModal() {
  const dataDir = state.meta?.data_dir || '';
  showModal({
    title: '数据位置',
    subtitle: '记录保存在本机，更新应用后自动沿用',
    body: `
      <label class="modal-label" for="dataPathValue">当前数据目录</label>
      <div class="path-row">
        <input class="modal-input" id="dataPathValue" readonly value="${escapeHtml(dataDir)}">
        <button class="btn btn-ghost" id="copyDataPath">${icon('copy')} 复制</button>
      </div>
      <div class="modal-note">${icon('info')}<span>标签、地点、缩略图等记录都保存在这个目录里，<b>更新到新版本不需要重新导入照片</b>，新版本会自动读取同一份记录。备份时先关闭应用，再复制整个目录即可；原照片不会被移动或修改。</span></div>`,
    footer: `<button class="btn btn-primary" data-modal-close>知道了</button>`,
    onMount: (modal) => {
      $('#copyDataPath', modal).addEventListener('click', async () => {
        try {
          await copyText(dataDir);
          toast('数据目录已复制', 'success');
        } catch (err) {
          toast('复制失败，请手动选择路径', 'error');
        }
      });
    },
  });
}

/* Tauri 桌面环境：window.__TAURI_INTERNALS__ 由 Tauri 注入；浏览器/旧桌面版不存在 */
const isTauri = () => !!(window.__TAURI_INTERNALS__ || window.__TAURI__);
const tauriInvoke = (cmd, args = {}) => {
  const invoke = window.__TAURI_INTERNALS__?.invoke
    || (window.__TAURI__?.core && window.__TAURI__.core.invoke);
  if (typeof invoke !== 'function') throw new Error('当前环境不支持桌面更新');
  return invoke(cmd, args);
};

async function openUpdateModal() {
  showModal({
    title: '检查更新',
    subtitle: '光屿桌面版',
    body: `<div id="updateBox" class="ai-status ready">${icon('info')} 正在检查新版本…</div>
      <div class="modal-note">${icon('info')}<span>更新包由 GitHub 发布并通过签名校验。若长时间无响应，请检查网络连接后重试。</span></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>关闭</button>
      <button class="btn btn-primary" id="updateAction" hidden>安装更新</button>`,
    onMount: (modal) => {
      const box = $('#updateBox', modal);
      const action = $('#updateAction', modal);
      let available = false;
      tauriInvoke('check_update').then((info) => {
        if (info && info.available) {
          available = true;
          box.className = 'ai-status warn';
          box.textContent = `发现新版本 ${info.version}（当前 ${info.current || '—'}）`;
          action.hidden = false;
          action.textContent = '下载并安装';
        } else {
          box.className = 'ai-status ready';
          box.textContent = '✓ 当前已是最新版本';
        }
      }).catch((err) => {
        box.className = 'ai-status off';
        box.textContent = `检查失败：${err.message || err}`;
      });
      action.addEventListener('click', async () => {
        if (!available) return;
        action.disabled = true;
        box.className = 'ai-status ready';
        box.textContent = '正在下载更新，完成后将自动重启…';
        try {
          await tauriInvoke('install_update');
        } catch (err) {
          action.disabled = false;
          box.className = 'ai-status off';
          box.textContent = `安装失败：${err.message || err}`;
        }
      });
    },
  });
}

async function startAIRecognition(ids, scopeLabel) {
  const ai = state.meta?.ai || {};
  if (!ai.online) {
    toast('视觉模型未连接，请先在「AI 识别设置」里确认服务', 'error');
    openAISettingsModal();
    return;
  }
  if (!ai.model_ready) {
    if (!await confirmDialog('模型未就绪', `模型「${ai.model || ''}」不可用。请在「AI 识别设置」里检查服务地址、API Key 和模型名。仍要继续尝试吗？`, '继续')) return;
  }
  try {
    const job = await api('/api/ai/recognize', { method: 'POST', body: { ids } });
    openAIProgressModal(job, scopeLabel);
  } catch (err) { toast(err.message, 'error'); }
}

async function openAIRecognizeModal(folderId = null, explicitIds = null) {
  let ids;
  let label;
  if (folderId != null) {
    const folder = (state.meta?.folders || []).find((f) => String(f.id) === String(folderId));
    label = folder ? folder.name : '文件夹';
    try {
      const res = await api(`/api/folders/${folderId}/photo-ids`);
      ids = res.ids || [];
    } catch (err) { toast(err.message, 'error'); return; }
  } else if (explicitIds) {
    ids = [...explicitIds];
    label = `${ids.length} 张照片`;
  } else {
    ids = [...state.selection];
    label = `${ids.length} 张已选照片`;
  }
  if (!ids.length) { toast('没有需要识别的照片', 'error'); return; }
  const ai = state.meta?.ai || {};
  showModal({
    title: 'AI 识别画面内容',
    subtitle: `范围：${label} · 共 ${ids.length} 张`,
    body: `
      <p class="modal-note-text">将用本机视觉模型 <b>${escapeHtml(ai.model || '')}</b> 逐张识别画面，生成带「AI 识别」来源的关键词。${icon('shield')} 照片不会离开这台电脑。</p>
      <div class="modal-note">${icon('info')}<span>识别成功后会<b>替换</b>文件名/画面自动生成的关键词（如误判的「人像」），手动标签与文件夹标签不会被覆盖。识别较慢，请耐心等待进度完成。</span></div>`,
    footer: `
      <button class="btn btn-ghost" data-modal-close>取消</button>
      <button class="btn btn-primary" id="aiStartBtn">${icon('sparkles')} 开始识别</button>`,
    onMount: (modal) => {
      $('#aiStartBtn', modal).addEventListener('click', () => {
        closeModal();
        startAIRecognition(ids, label);
      });
    },
  });
}

function openAIProgressModal(job, label) {
  showModal({
    title: 'AI 识别进行中',
    subtitle: label,
    body: `<div id="aiProgress">${aiProgressHtml(job)}</div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>后台运行</button>
             <button class="btn btn-danger" id="aiCancelBtn">停止识别</button>`,
    onMount: (modal) => {
      $('#aiCancelBtn', modal).addEventListener('click', async () => {
        try { await api('/api/ai/cancel', { method: 'POST' }); } catch (err) { toast(err.message, 'error'); }
      });
    },
  });
  if (state.aiTimer) clearInterval(state.aiTimer);
  state.aiTimer = setInterval(async () => {
    try {
      const status = await api('/api/ai/job');
      const box = $('#aiProgress');
      if (!box) { clearInterval(state.aiTimer); state.aiTimer = null; return; }
      box.innerHTML = aiProgressHtml(status);
      if (!status.running) {
        clearInterval(state.aiTimer); state.aiTimer = null;
        if (status.phase === 'done') toast(status.message, 'success');
        else if (status.phase === 'cancelled') toast('识别已停止');
        else if (status.failed) toast(status.message, 'error');
        await refreshAll();
      }
    } catch (err) {
      clearInterval(state.aiTimer); state.aiTimer = null;
    }
  }, 1000);
}

function aiProgressHtml(status) {
  const total = Number(status.total) || 0;
  const processed = Number(status.processed) || 0;
  const percent = total ? Math.min(100, Math.round((processed / total) * 100)) : (status.running ? 3 : 100);
  const phase = status.running ? '识别中' : status.phase === 'done' ? '完成' : status.phase === 'cancelled' ? '已停止' : status.phase === 'error' ? '出错' : '准备中';
  const errors = status.error_samples || [];
  return `
    <div class="progress-box">
      <div class="progress-head"><b>${percent}%</b><span>${phase} · ${processed}/${total}</span></div>
      <div class="progress-track"><div class="progress-fill" style="width:${percent}%"></div></div>
      <div class="progress-current">${escapeHtml(status.current ? `正在识别：${status.current}` : status.message || '准备中…')}</div>
      <div class="progress-grid">
        <div class="progress-stat"><b>${Number(status.recognized) || 0}</b><span>已识别</span></div>
        <div class="progress-stat"><b>${Number(status.updated) || 0}</b><span>更新标签</span></div>
        <div class="progress-stat"><b>${Number(status.failed) || 0}</b><span>失败</span></div>
        <div class="progress-stat"><b>${Number(status.elapsed) || 0}s</b><span>用时</span></div>
      </div>
      ${errors.length ? `<div class="scan-errors">${errors.map(escapeHtml).join('<br>')}</div>` : ''}
    </div>`;
}

/* ------------------------------ 子文件夹地点 ------------------------------ */

async function openFolderPlaceModal(folder) {
  let data;
  try {
    data = await api(`/api/folders/${folder.id}/places`);
  } catch (err) { toast(err.message, 'error'); return; }
  const places = state.facets?.places || [];
  const placeOptions = places.map((p) => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join('');
  const rows = data.items.map((item) => {
    const options = places.map((p) => `<option value="${p.id}" ${p.id === item.place_id ? 'selected' : ''}>${escapeHtml(p.name)}</option>`).join('');
    const indent = Math.min(item.depth || 0, 6) * 14;
    return `
      <div class="folder-place-row" style="padding-left:${indent}px">
        <label class="fpr-check" title="选中以批量设置"><input type="checkbox" class="fpr-cb" data-fpr-dir="${escapeHtml(item.rel_dir)}"></label>
        <span class="fpr-name" title="${escapeHtml(item.rel_dir)}">${icon('folder')} ${escapeHtml(item.path)}</span>
        <span class="fpr-count">${item.photo_count} 张</span>
        <select class="place-select fpr-select" data-fpr-single="${escapeHtml(item.rel_dir)}">
          <option value="">未设置（用 GPS / 手动）</option>
          ${options}
          <option value="__new__">+ 新建地点…</option>
        </select>
      </div>`;
  }).join('');
  showModal({
    title: '子文件夹地点',
    subtitle: `「${folder.name}」· 可逐个设置，也可勾选多个子文件夹批量标记`,
    wide: true,
    body: `
      <div class="folder-place-batch">
        <label class="fpr-select-all"><input type="checkbox" id="fprSelectAll"> 全选</label>
        <select class="place-select" id="fprBatchPlace">
          <option value="__choose__">选择地点…</option>
          ${placeOptions}
          <option value="__new__">+ 新建地点…</option>
        </select>
        <button class="btn btn-primary" id="fprBatchApply">批量标记</button>
        <span class="fpr-batch-hint" id="fprBatchHint">未选中目录</span>
      </div>
      <div class="folder-place-list" id="folderPlaceList">${rows || '<div class="timeline-empty">这个文件夹里还没有照片，扫描后再来设置地点</div>'}</div>
      <div class="modal-note">${icon('info')}<span>给某个目录设地点后，会递归应用到它及所有下级目录；<b>已经手动设过地点的照片不会被覆盖</b>。勾选多个目录可用上方「批量标记」一次设为同一地点。新扫描进来的照片会自动继承。</span></div>`,
    footer: '<button class="btn btn-primary" data-modal-close>完成</button>',
    onMount: (modal) => {
      const selectAll = modal.querySelector('#fprSelectAll');
      const batchPlace = modal.querySelector('#fprBatchPlace');
      const batchApply = modal.querySelector('#fprBatchApply');
      const batchHint = modal.querySelector('#fprBatchHint');
      const checks = () => Array.from(modal.querySelectorAll('.fpr-cb'));
      const selectedDirs = () => checks().filter((cb) => cb.checked).map((cb) => cb.dataset.fprDir);
      const syncHint = () => {
        const n = selectedDirs().length;
        batchHint.textContent = n ? `已选中 ${n} 个目录` : '未选中目录';
        batchApply.disabled = n === 0;
      };
      batchApply.disabled = true;

      if (selectAll) selectAll.addEventListener('change', () => {
        checks().forEach((cb) => { cb.checked = selectAll.checked; });
        syncHint();
      });
      checks().forEach((cb) => cb.addEventListener('change', () => {
        selectAll.checked = checks().length > 0 && checks().every((c) => c.checked);
        syncHint();
      }));

      batchApply.addEventListener('click', async () => {
        const dirs = selectedDirs();
        if (!dirs.length) { toast('请先勾选子文件夹', 'error'); return; }
        if (batchPlace.value === '__choose__') { toast('请先选择地点', 'error'); return; }
        if (batchPlace.value === '__new__') {
          openNewPlaceModal([], { onCreated: (place) => applyBatch(folder, dirs, place.id) });
          return;
        }
        await applyBatch(folder, dirs, Number(batchPlace.value));
      });

      let pending = null;
      modal.querySelectorAll('[data-fpr-single]').forEach((select) => {
        select.addEventListener('change', async () => {
          const relDir = select.dataset.fprSingle;
          const value = select.value;
          if (value === '__new__') {
            pending = relDir;
            openNewPlaceModal([], {
              onCreated: async (place) => {
                if (pending) await assignFolderPlace(folder, pending, place.id);
                pending = null;
              },
            });
            return;
          }
          await assignFolderPlace(folder, relDir, value ? Number(value) : null);
        });
      });
    },
  });
}

async function applyBatch(folder, relDirs, placeId) {
  try {
    const result = await api(`/api/folders/${folder.id}/places`, {
      method: 'POST',
      body: { rules: relDirs.map((rel_dir) => ({ rel_dir, place_id: placeId })) },
    });
    toast(`已将 ${relDirs.length} 个目录标记地点${result.updated ? `，更新 ${result.updated} 张照片` : ''}`, 'success');
    await refreshFolderPlaces(folder);
  } catch (err) { toast(err.message, 'error'); }
}

async function assignFolderPlace(folder, relDir, placeId) {
  try {
    const result = await api(`/api/folders/${folder.id}/places`, {
      method: 'POST', body: { rel_dir: relDir, place_id: placeId },
    });
    toast(`地点已应用${result.updated ? `到 ${result.updated} 张照片` : ''}`, 'success');
    await refreshFolderPlaces(folder);
  } catch (err) { toast(err.message, 'error'); }
}

async function refreshFolderPlaces(folder) {
  await Promise.all([loadState(), loadFacets(), loadPhotos(true, { keepScroll: true })]);
  if (state.current) await reloadDetail(state.current.id);
  await openFolderPlaceModal(folder);
}

/* ------------------------------ 文件夹关键词 ------------------------------ */

async function refreshAfterFolderTags() {
  await Promise.all([loadState(), loadFacets()]);
  await loadPhotos(true, { keepScroll: true, keepDetail: true });
  if (state.current) await reloadDetail(state.current.id);
}

function openFolderTagModal(folder) {
  const current = (state.meta?.folders || []).find((item) => String(item.id) === String(folder.id)) || folder;
  const tags = current.tags || [];
  const suggestions = (state.facets?.tags || []).slice(0, 20);
  showModal({
    title: '文件夹关键词',
    subtitle: `「${current.name}」内 ${current.photo_count || 0} 张照片（含子文件夹）`,
    body: `
      <div class="tag-editor" id="folderTagEditor">
        ${tags.length ? tags.map((tag) => `
          <span class="folder-tag-chip">${escapeHtml(tag.name)}
            <button data-folder-tag-remove="${escapeHtml(tag.name)}" aria-label="移除">${icon('close')}</button>
          </span>`).join('') : '<span style="color:var(--dim);font-size:11px">还没有文件夹关键词</span>'}
      </div>
      <div class="tag-input-row">
        <input class="modal-input" id="folderTagInput" list="folderTagOptions" placeholder="输入关键词，回车添加…" autocomplete="off">
        <button class="btn btn-primary btn-sm" id="folderTagAdd">添加</button>
      </div>
      <datalist id="folderTagOptions">${suggestions.map((tag) => `<option value="${escapeHtml(tag.name)}">`).join('')}</datalist>
      <div class="form-error" id="folderTagError" hidden></div>
      <div class="modal-note">${icon('info')}<span>这里设置的是<b>文件夹级关键词</b>：会立即应用到当前文件夹内所有照片，也会自动继承给以后扫描到的新照片。移除时只移除“来自文件夹”的标签，不会删除照片上你自己手动加的同名标签。</span></div>`,
    footer: '<button class="btn btn-ghost" data-modal-close>关闭</button>',
    onMount: (modal) => {
      const input = $('#folderTagInput', modal);
      const error = $('#folderTagError', modal);
      const add = async () => {
        const names = input.value.split(/[,，]/).map((name) => name.trim()).filter(Boolean);
        if (!names.length) { input.focus(); return; }
        try {
          const result = await api(`/api/folders/${current.id}/tags`, { method: 'POST', body: { add_tags: names } });
          await refreshAfterFolderTags();
          toast(`文件夹关键词已应用${result.updated ? `到 ${result.updated} 张照片` : ''}`, 'success');
          const updatedFolder = (state.meta?.folders || []).find((item) => String(item.id) === String(current.id));
          openFolderTagModal(updatedFolder || current);
        } catch (err) {
          error.hidden = false;
          error.textContent = err.message;
        }
      };
      $('#folderTagAdd', modal).addEventListener('click', add);
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') { event.preventDefault(); add(); }
      });
      modal.querySelectorAll('[data-folder-tag-remove]').forEach((button) => {
        button.addEventListener('click', async () => {
          try {
            await api(`/api/folders/${current.id}/tags`, {
              method: 'POST', body: { remove_tags: [button.dataset.folderTagRemove] },
            });
            await refreshAfterFolderTags();
            toast('文件夹关键词已移除', 'success');
            const updatedFolder = (state.meta?.folders || []).find((item) => String(item.id) === String(current.id));
            openFolderTagModal(updatedFolder || current);
          } catch (err) {
            error.hidden = false;
            error.textContent = err.message;
          }
        });
      });
      input.focus();
    },
  });
}

/* ------------------------------ 标签管理 ------------------------------ */

async function openTagManager() {
  const tags = state.facets?.tags || [];
  showModal({
    title: '关键词管理',
    subtitle: '标签会跨照片复用。重命名时如果名称已存在，会自动合并。',
    wide: true,
    body: `
      <div class="manager-add">
        <input class="modal-input" id="newTagName" placeholder="新建关键词，例如：客户A / 待修 / 封面">
        <button class="btn btn-primary" id="newTagBtn">${icon('plus')} 新建</button>
      </div>
      <div class="form-error" id="tagManagerError" hidden></div>
      <div class="manager-list">
        ${tags.length ? tags.map((tag) => `
          <div class="manager-row">
            <i class="manager-color" style="background:${escapeHtml(tag.color || '#8b939f')}"></i>
            <div class="manager-main"><b>${escapeHtml(tag.name)}</b><span>${tag.count} 张 · 其中手动标记 ${tag.manual} 张</span></div>
            <div class="manager-actions">
              <button class="icon-btn" data-tag-edit="${tag.id}" title="编辑">${icon('edit')}</button>
              <button class="icon-btn" data-tag-delete="${tag.id}" title="删除">${icon('trash')}</button>
            </div>
          </div>`).join('') : '<div class="manager-empty">还没有关键词。扫描后会从文件名和画面自动提取，也可以现在新建。</div>'}
      </div>`,
    footer: '<button class="btn btn-ghost" data-modal-close>关闭</button>',
    onMount: (modal) => {
      const input = $('#newTagName', modal);
      const create = async () => {
        const name = input.value.trim();
        if (!name) { input.focus(); return; }
        try {
          await api('/api/tags', { method: 'POST', body: { name } });
          await loadFacets();
          toast('关键词已创建', 'success');
          openTagManager();
        } catch (error) {
          const box = $('#tagManagerError', modal);
          box.hidden = false;
          box.textContent = error.message;
        }
      };
      $('#newTagBtn', modal).addEventListener('click', create);
      input.addEventListener('keydown', (event) => { if (event.key === 'Enter') create(); });
      modal.querySelectorAll('[data-tag-edit]').forEach((button) => {
        button.addEventListener('click', () => {
          const tag = tags.find((item) => String(item.id) === button.dataset.tagEdit);
          if (tag) openTagEdit(tag);
        });
      });
      modal.querySelectorAll('[data-tag-delete]').forEach((button) => {
        button.addEventListener('click', async () => {
          const tag = tags.find((item) => String(item.id) === button.dataset.tagDelete);
          if (!tag) return;
          const ok = await confirmDialog('删除关键词？', `将从所有照片上移除「${tag.name}」，不会删除照片。`, '删除', true);
          if (!ok) return;
          try {
            await api(`/api/tags/${tag.id}`, { method: 'DELETE' });
            if (state.filters.tag === tag.name) state.filters.tag = '';
            await loadFacets();
            await loadPhotos(true, { keepScroll: true });
            toast('关键词已删除', 'success');
            openTagManager();
          } catch (error) {
            toast(error.message, 'error');
          }
        });
      });
      input.focus();
    },
  });
}

function openTagEdit(tag) {
  showModal({
    title: '编辑关键词',
    body: `
      <label class="modal-label" for="editTagName">名称</label>
      <input class="modal-input" id="editTagName" value="${escapeHtml(tag.name)}">
      <label class="modal-label">颜色</label>
      <div class="color-row" id="tagColorRow">
        ${['#e8b46f', '#7fd1b9', '#8ab4f8', '#e58f8f', '#b8a1e3', '#9ccf72', '#f2a7c3', '#78c7d2'].map((color) => `
          <button class="color-swatch ${tag.color === color ? 'active' : ''}" data-color="${color}" style="background:${color}" aria-label="颜色 ${color}"></button>`).join('')}
      </div>
      <div class="form-error" id="tagEditError" hidden></div>`,
    footer: `<button class="btn btn-danger left" id="tagEditDelete">${icon('trash')} 删除</button><button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="tagEditSave">保存</button>`,
    onMount: (modal) => {
      let color = tag.color || '#e8b46f';
      modal.querySelectorAll('[data-color]').forEach((button) => {
        button.addEventListener('click', () => {
          color = button.dataset.color;
          modal.querySelectorAll('[data-color]').forEach((item) => item.classList.toggle('active', item === button));
        });
      });
      const save = async () => {
        const name = $('#editTagName', modal).value.trim();
        if (!name) return;
        try {
          await api(`/api/tags/${tag.id}`, { method: 'PATCH', body: { name, color } });
          if (state.filters.tag === tag.name) state.filters.tag = name;
          await loadFacets();
          await loadPhotos(true, { keepScroll: true });
          toast('关键词已保存', 'success');
          openTagManager();
        } catch (error) {
          const box = $('#tagEditError', modal);
          box.hidden = false;
          box.textContent = error.message;
        }
      };
      $('#tagEditSave', modal).addEventListener('click', save);
      $('#editTagName', modal).addEventListener('keydown', (event) => { if (event.key === 'Enter') save(); });
      $('#tagEditDelete', modal).addEventListener('click', async () => {
        const ok = await confirmDialog('删除关键词？', `将从所有照片上移除「${tag.name}」。`, '删除', true);
        if (!ok) return;
        try {
          await api(`/api/tags/${tag.id}`, { method: 'DELETE' });
          if (state.filters.tag === tag.name) state.filters.tag = '';
          await loadFacets();
          await loadPhotos(true, { keepScroll: true });
          toast('关键词已删除', 'success');
          openTagManager();
        } catch (error) {
          toast(error.message, 'error');
        }
      });
      $('#editTagName', modal).focus();
      $('#editTagName', modal).select();
    },
  });
}

/* ------------------------------ 地点管理 ------------------------------ */

async function openPlaceManager() {
  const places = state.facets?.places || [];
  showModal({
    title: '地点管理',
    subtitle: 'GPS 相近的照片会自动归入同一聚类。命名后，后续同位置的照片会自动使用这个名字。',
    wide: true,
    body: `
      <div class="manager-add">
        <input class="modal-input" id="newPlaceName" placeholder="新地点名称，例如：杭州 · 西湖">
        <button class="btn btn-primary" id="newPlaceBtn">${icon('plus')} 新建</button>
      </div>
      <div class="form-error" id="placeManagerError" hidden></div>
      <div class="manager-list">
        ${places.length ? places.map((place) => `
          <div class="manager-row">
            <i class="manager-color" style="background:${escapeHtml(place.color || '#7fd1b9')}"></i>
            <div class="manager-main">
              <b>${escapeHtml(place.name)} ${place.kind === 'auto' ? '<span style="color:var(--dim);font-weight:400">· 未命名</span>' : ''}</b>
              <span>${place.count} 张${place.lat != null ? ` · ${Number(place.lat).toFixed(4)}, ${Number(place.lon).toFixed(4)} · 半径 ${place.radius_m}m` : ' · 手动地点'}</span>
            </div>
            <div class="manager-actions">
              <button class="icon-btn" data-place-edit="${place.id}" title="编辑">${icon('edit')}</button>
              <button class="icon-btn" data-place-delete="${place.id}" title="删除">${icon('trash')}</button>
            </div>
          </div>`).join('') : '<div class="manager-empty">还没有地点。带 GPS 的照片在扫描后会自动聚类；也可以手动创建地点并批量归入。</div>'}
      </div>
      ${places.length > 1 ? `<div class="merge-row"><span style="color:var(--dim);font-size:10px">合并</span><select id="mergeSource">${places.map((place) => `<option value="${place.id}">${escapeHtml(place.name)}</option>`).join('')}</select><span style="color:var(--dim)">→</span><select id="mergeTarget">${places.map((place, index) => `<option value="${place.id}" ${index === 1 ? 'selected' : ''}>${escapeHtml(place.name)}</option>`).join('')}</select><button class="btn btn-ghost btn-sm" id="mergeBtn">合并</button></div>` : ''}`,
    footer: '<button class="btn btn-ghost" data-modal-close>关闭</button>',
    onMount: (modal) => {
      const input = $('#newPlaceName', modal);
      const create = async () => {
        const name = input.value.trim();
        if (!name) { input.focus(); return; }
        try {
          await api('/api/places', { method: 'POST', body: { name } });
          await loadFacets();
          toast('地点已创建', 'success');
          openPlaceManager();
        } catch (error) {
          const box = $('#placeManagerError', modal);
          box.hidden = false;
          box.textContent = error.message;
        }
      };
      $('#newPlaceBtn', modal).addEventListener('click', create);
      input.addEventListener('keydown', (event) => { if (event.key === 'Enter') create(); });
      modal.querySelectorAll('[data-place-edit]').forEach((button) => {
        button.addEventListener('click', () => {
          const place = places.find((item) => String(item.id) === button.dataset.placeEdit);
          if (place) openPlaceEdit(place);
        });
      });
      modal.querySelectorAll('[data-place-delete]').forEach((button) => {
        button.addEventListener('click', async () => {
          const place = places.find((item) => String(item.id) === button.dataset.placeDelete);
          if (!place) return;
          const ok = await confirmDialog('删除地点？', `「${place.name}」将从 ${place.count} 张照片上解除关联，照片不会删除。`, '删除', true);
          if (!ok) return;
          try {
            await api(`/api/places/${place.id}`, { method: 'DELETE' });
            if (String(state.filters.place_id) === String(place.id)) state.filters.place_id = '';
            await loadFacets();
            await loadPhotos(true, { keepScroll: true });
            toast('地点已删除', 'success');
            openPlaceManager();
          } catch (error) {
            toast(error.message, 'error');
          }
        });
      });
      const mergeBtn = $('#mergeBtn', modal);
      if (mergeBtn) {
        mergeBtn.addEventListener('click', async () => {
          const source = Number($('#mergeSource', modal).value);
          const target = Number($('#mergeTarget', modal).value);
          if (source === target) {
            const box = $('#placeManagerError', modal);
            box.hidden = false;
            box.textContent = '不能合并到自身';
            return;
          }
          try {
            await api('/api/places/merge', { method: 'POST', body: { source_id: source, target_id: target } });
            await loadFacets();
            await loadPhotos(true, { keepScroll: true });
            toast('地点已合并', 'success');
            openPlaceManager();
          } catch (error) {
            toast(error.message, 'error');
          }
        });
      }
      input.focus();
    },
  });
}

function openPlaceEdit(place) {
  showModal({
    title: '编辑地点',
    body: `
      <label class="modal-label" for="editPlaceName">名称</label>
      <input class="modal-input" id="editPlaceName" value="${escapeHtml(place.name)}">
      <label class="modal-label" for="editPlaceRadius">聚类半径（米）</label>
      <input class="modal-input" id="editPlaceRadius" type="number" min="30" max="100000" value="${place.radius_m || 300}">
      <div class="input-hint">半径只影响未来扫描时的自动归属，不会移动已有照片。</div>
      <div class="form-error" id="placeEditError" hidden></div>`,
    footer: `<button class="btn btn-danger left" id="placeEditDelete">${icon('trash')} 删除</button><button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="placeEditSave">保存</button>`,
    onMount: (modal) => {
      const save = async () => {
        const name = $('#editPlaceName', modal).value.trim();
        if (!name) return;
        try {
          await api(`/api/places/${place.id}`, { method: 'PATCH', body: { name, radius_m: Number($('#editPlaceRadius', modal).value) || 300 } });
          await loadFacets();
          await loadPhotos(true, { keepScroll: true });
          toast('地点已保存', 'success');
          openPlaceManager();
        } catch (error) {
          const box = $('#placeEditError', modal);
          box.hidden = false;
          box.textContent = error.message;
        }
      };
      $('#placeEditSave', modal).addEventListener('click', save);
      $('#editPlaceName', modal).addEventListener('keydown', (event) => { if (event.key === 'Enter') save(); });
      $('#placeEditDelete', modal).addEventListener('click', async () => {
        const ok = await confirmDialog('删除地点？', `「${place.name}」将从 ${place.count} 张照片上解除关联。`, '删除', true);
        if (!ok) return;
        try {
          await api(`/api/places/${place.id}`, { method: 'DELETE' });
          if (String(state.filters.place_id) === String(place.id)) state.filters.place_id = '';
          await loadFacets();
          await loadPhotos(true, { keepScroll: true });
          toast('地点已删除', 'success');
          openPlaceManager();
        } catch (error) {
          toast(error.message, 'error');
        }
      });
      $('#editPlaceName', modal).focus();
      $('#editPlaceName', modal).select();
    },
  });
}

function openNewPlaceModal(assignIds = [], options = {}) {
  const points = state.photos.filter((item) => assignIds.includes(item.id) && item.gps);
  const lat = points.length ? points.reduce((sum, item) => sum + item.gps[0], 0) / points.length : '';
  const lon = points.length ? points.reduce((sum, item) => sum + item.gps[1], 0) / points.length : '';
  showModal({
    title: '新建地点',
    subtitle: assignIds.length ? `创建后会归入已选的 ${assignIds.length} 张照片。` : '',
    body: `
      <label class="modal-label" for="newPlaceDetailName">地点名称</label>
      <input class="modal-input" id="newPlaceDetailName" placeholder="例如：大理 · 洱海">
      <div class="form-row">
        <div><label class="modal-label" for="newPlaceLat">纬度（可选）</label><input class="modal-input" id="newPlaceLat" value="${lat !== '' ? Number(lat).toFixed(5) : ''}" placeholder="30.24650"></div>
        <div><label class="modal-label" for="newPlaceLon">经度（可选）</label><input class="modal-input" id="newPlaceLon" value="${lon !== '' ? Number(lon).toFixed(5) : ''}" placeholder="120.14900"></div>
      </div>
      <label class="modal-label" for="newPlaceRadius">聚类半径（米）</label>
      <input class="modal-input" id="newPlaceRadius" type="number" min="30" max="100000" value="500">
      <div class="input-hint">${points.length ? '已根据选中照片的 GPS 预填中心点。以后同一位置的照片会自动归入这里。' : '没有 GPS 也可以创建手动地点，之后可批量归入照片。'}</div>
      <div class="form-error" id="newPlaceError" hidden></div>`,
    footer: `<button class="btn btn-ghost" data-modal-close>取消</button><button class="btn btn-primary" id="newPlaceSave">创建地点</button>`,
    onMount: (modal) => {
      const nameInput = $('#newPlaceDetailName', modal);
      $('#newPlaceSave', modal).addEventListener('click', async () => {
        const name = nameInput.value.trim();
        if (!name) { nameInput.focus(); return; }
        const latValue = $('#newPlaceLat', modal).value.trim();
        const lonValue = $('#newPlaceLon', modal).value.trim();
        const body = {
          name,
          radius_m: Number($('#newPlaceRadius', modal).value) || 500,
        };
        if (latValue && lonValue) {
          body.lat = Number(latValue);
          body.lon = Number(lonValue);
        }
        if (assignIds.length) body.assign_ids = assignIds;
        try {
          const created = await api('/api/places', { method: 'POST', body });
          await loadFacets();
          await loadPhotos(true, { keepScroll: true });
          if (assignIds.length > 1) clearSelection();
          toast('地点已创建', 'success');
          closeModal();
          if (typeof options.onCreated === 'function') options.onCreated(created);
          if (state.current && assignIds.includes(state.current.id)) await reloadDetail(state.current.id);
        } catch (error) {
          const box = $('#newPlaceError', modal);
          box.hidden = false;
          box.textContent = error.message;
        }
      });
      nameInput.focus();
    },
  });
}

/* ------------------------------ 通用弹窗 ------------------------------ */

function showModal({ title, subtitle = '', body = '', footer = '', wide = false, onMount }) {
  closeModal();
  const backdrop = document.createElement('div');
  backdrop.className = 'modal-backdrop';
  backdrop.innerHTML = `
    <div class="modal ${wide ? 'modal-wide' : ''}" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="modal-head">
        <div><h2>${escapeHtml(title)}</h2>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}</div>
        <button class="modal-close" data-modal-close aria-label="关闭">${icon('close')}</button>
      </div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot">${footer}</div>
    </div>`;
  els.modalRoot.appendChild(backdrop);
  backdrop.addEventListener('mousedown', (event) => {
    if (event.target === backdrop) closeModal();
  });
  backdrop.querySelectorAll('[data-modal-close]').forEach((button) => {
    button.addEventListener('click', closeModal);
  });
  if (onMount) onMount(backdrop);
  document.body.classList.add('modal-open');
  return backdrop;
}

function closeModal() {
  if (state.confirmResolve) {
    const resolve = state.confirmResolve;
    state.confirmResolve = null;
    resolve(false);
  }
  els.modalRoot.replaceChildren();
  document.body.classList.remove('modal-open');
}

function confirmDialog(title, message, confirmLabel = '确认', danger = false) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      state.confirmResolve = null;
      resolve(value);
    };
    const modal = showModal({
      title,
      body: `<p style="margin:4px 0 8px;color:var(--text-soft);font-size:12px;line-height:1.7">${escapeHtml(message)}</p>`,
      footer: `<button class="btn btn-ghost" data-confirm-cancel>取消</button><button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-confirm-ok>${escapeHtml(confirmLabel)}</button>`,
      onMount: (root) => {
        root.querySelector('[data-confirm-ok]').addEventListener('click', () => { finish(true); closeModal(); });
        root.querySelector('[data-confirm-cancel]').addEventListener('click', () => { finish(false); closeModal(); });
        root.querySelector('.modal-close').addEventListener('click', () => finish(false));
        root.addEventListener('mousedown', (event) => { if (event.target === root) finish(false); });
      },
    });
    state.confirmResolve = finish;
  });
}

/* ------------------------------ 搜索帮助 ------------------------------ */

function openSearchHelp() {
  showModal({
    title: '搜索语法',
    subtitle: '普通文字会同时搜索文件名、标签、地点、相机和备注。',
    body: `
      <div class="manager-list" style="gap:7px">
        ${[
          ['tag:旅行', '包含“旅行”标签的照片；可用逗号写多个'],
          ['place:杭州', '地点名包含“杭州”'],
          ['year:2024', '拍摄于 2024 年'],
          ['month:2024-05', '拍摄于 2024 年 5 月'],
          ['camera:sony', '相机品牌或型号包含 sony'],
          ['is:fav', '收藏的照片'],
          ['is:untagged', '还没有手动关键词的照片'],
          ['is:nogps', '没有 GPS 的照片'],
          ['is:grouped', '有同内容不同尺寸版本的照片'],
          ['-tag:截图', '排除某个标签'],
        ].map(([syntax, desc]) => `<button class="manager-row" data-search-example="${escapeHtml(syntax)}" style="text-align:left;width:100%"><div class="manager-main"><b style="font-family:Consolas,monospace;color:var(--accent)">${escapeHtml(syntax)}</b><span>${desc}</span></div></button>`).join('')}
      </div>
      <div class="modal-note">${icon('info')}<span>搜索词之间是“并且”关系。例如 <b>tag:旅行 year:2024</b> 会找到 2024 年、带“旅行”标签的照片。按 <b>/</b> 随时聚焦搜索框。</span></div>`,
    footer: '<button class="btn btn-ghost" data-modal-close>知道了</button>',
    onMount: (modal) => {
      modal.querySelectorAll('[data-search-example]').forEach((button) => {
        button.addEventListener('click', () => {
          els.searchInput.value = button.dataset.searchExample;
          state.filters.q = button.dataset.searchExample;
          els.searchClear.hidden = false;
          closeModal();
          loadPhotos(true);
        });
      });
    },
  });
}

/* ------------------------------ 灯箱 ------------------------------ */

function openLightbox() {
  if (!state.current) return;
  const index = state.photos.findIndex((item) => item.id === state.current.id);
  state.currentIndex = index;
  updateLightbox();
  els.lightbox.hidden = false;
}

function updateLightbox() {
  const detail = state.current;
  if (!detail) return;
  els.lightboxTitle.textContent = detail.filename;
  els.lightboxImg.src = detail.file_url;
  els.lightboxImg.alt = detail.filename;
  els.lightboxOpen.href = detail.file_url;
  const date = formatDate(detail.taken_at);
  const place = detail.place?.name || '';
  els.lightboxCaption.innerHTML = `<b>${escapeHtml(detail.filename)}</b><span>${escapeHtml(date)}${place ? ` · ${escapeHtml(place)}` : ''}</span>`;
  els.lightboxPrev.disabled = state.currentIndex <= 0;
  els.lightboxNext.disabled = state.currentIndex < 0 || state.currentIndex >= state.photos.length - 1;
}

function closeLightbox() {
  els.lightbox.hidden = true;
  els.lightboxImg.src = '';
}

async function lightboxStep(direction) {
  if (!state.photos.length) return;
  let index = state.currentIndex;
  if (index < 0) return;
  index += direction;
  if (index < 0 || index >= state.photos.length) return;
  state.currentIndex = index;
  const item = state.photos[index];
  await openDetail(item.id);
  updateLightbox();
}

/* ------------------------------ 侧栏/移动端 ------------------------------ */

function openSidebar() {
  els.sidebar.classList.add('open');
  els.sidebarScrim.hidden = false;
}

function closeSidebar() {
  els.sidebar.classList.remove('open');
  els.sidebarScrim.hidden = true;
}

/* ------------------------------ 无限加载 ------------------------------ */

function initInfiniteScroll() {
  if (!('IntersectionObserver' in window)) return;
  const observer = new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting) && state.hasMore && !state.loading) {
      state.page += 1;
      loadPhotos(false);
    }
  }, { root: els.main, rootMargin: '500px 0px' });
  observer.observe(els.scrollSentinel);
}

/* ------------------------------ 事件绑定 ------------------------------ */

function bindEvents() {
  els.addFolderBtn.addEventListener('click', openScanModal);
  els.addFolderMini.addEventListener('click', openScanModal);
  els.helpBtn.addEventListener('click', openSearchHelp);
  els.manageTagsLink.addEventListener('click', openTagManager);
  els.managePlacesLink.addEventListener('click', openPlaceManager);
  els.tagManagerBtn.addEventListener('click', openTagManager);
  els.placeManagerBtn.addEventListener('click', openPlaceManager);
  els.aiSettingsBtn.addEventListener('click', openAISettingsModal);
  els.dataPathBtn.addEventListener('click', openDataPathModal);
  if (isTauri()) {
    els.updateBtn.hidden = false;
    els.updateBtn.addEventListener('click', openUpdateModal);
  }
  els.menuBtn.addEventListener('click', openSidebar);
  els.sidebarScrim.addEventListener('click', closeSidebar);
  els.scanPill.addEventListener('click', () => openScanProgress(state.meta?.scan || {}));

  els.searchInput.addEventListener('input', debounce(() => {
    state.filters.q = els.searchInput.value.trim();
    els.searchClear.hidden = !state.filters.q;
    loadPhotos(true);
  }, 300));
  els.searchInput.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      els.searchInput.value = '';
      state.filters.q = '';
      els.searchClear.hidden = true;
      loadPhotos(true);
      els.searchInput.blur();
    }
  });
  els.searchClear.addEventListener('click', () => {
    els.searchInput.value = '';
    state.filters.q = '';
    els.searchClear.hidden = true;
    loadPhotos(true);
    els.searchInput.focus();
  });

  els.sortSelect.addEventListener('change', () => {
    state.filters.sort = els.sortSelect.value;
    loadPhotos(true);
  });
  els.sizeToggle.addEventListener('click', (event) => {
    const button = event.target.closest('[data-size]');
    if (!button) return;
    state.size = button.dataset.size;
    localStorage.setItem('guangyu-size', state.size);
    applySize();
  });

  els.quickFilters.addEventListener('click', (event) => {
    const button = event.target.closest('[data-quick]');
    if (button) toggleQuick(button.dataset.quick);
  });

  els.folderList.addEventListener('click', (event) => {
    const action = event.target.closest('[data-folder-action]');
    const row = event.target.closest('.folder-row');
    if (!row) return;
    if (action) {
      event.stopPropagation();
      const folder = (state.meta?.folders || []).find((item) => String(item.id) === row.dataset.folderId);
      if (!folder) return;
      if (action.dataset.folderAction === 'tags') openFolderTagModal(folder);
      else if (action.dataset.folderAction === 'places') openFolderPlaceModal(folder);
      else if (action.dataset.folderAction === 'ai') openAIRecognizeModal(folder.id);
      else if (action.dataset.folderAction === 'rescan') scanFolder(folder.id);
      else removeFolder(folder);
      return;
    }
    setFilter('folder_id', row.dataset.folderId);
  });
  els.folderList.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      const row = event.target.closest('.folder-row');
      if (row) {
        event.preventDefault();
        setFilter('folder_id', row.dataset.folderId);
      }
    }
  });

  els.timeline.addEventListener('click', (event) => {
    const toggle = event.target.closest('[data-year-toggle]');
    if (toggle) {
      const year = toggle.dataset.yearToggle;
      if (state.expandedYears.has(year)) state.expandedYears.delete(year);
      else state.expandedYears.add(year);
      renderTimeline();
      return;
    }
    const yearButton = event.target.closest('[data-year-btn]');
    if (yearButton) { setFilter('year', yearButton.dataset.yearBtn); return; }
    const monthButton = event.target.closest('[data-month]');
    if (monthButton) setFilter('month', monthButton.dataset.month);
  });

  els.placesList.addEventListener('click', (event) => {
    if (event.target.closest('[data-manage-places]')) { openPlaceManager(); return; }
    const button = event.target.closest('[data-place-id]');
    if (button) setFilter('place_id', button.dataset.placeId);
  });
  els.tagsList.addEventListener('click', (event) => {
    if (event.target.closest('[data-tag-more]')) {
      state.tagsExpanded = !state.tagsExpanded;
      renderTags();
      return;
    }
    const button = event.target.closest('[data-tag]');
    if (button) setFilter('tag', button.dataset.tag);
  });

  els.activeFilters.addEventListener('click', (event) => {
    if (event.target.closest('[data-clear-all]')) { clearAllFilters(); return; }
    const chip = event.target.closest('[data-remove-filter]');
    if (chip) removeFilter(chip.dataset.removeFilter);
  });

  els.loadMoreBtn.addEventListener('click', () => {
    if (state.hasMore && !state.loading) {
      state.page += 1;
      loadPhotos(false);
    }
  });

  els.selectionBar.addEventListener('click', (event) => {
    const action = event.target.closest('[data-batch]');
    if (action) { handleBatchAction(action.dataset.batch); return; }
    if (event.target.closest('#clearSelection')) clearSelection();
  });

  els.detailClose.addEventListener('click', closeDetail);
  els.detailBackdrop.addEventListener('click', closeDetail);
  els.detailPrev.addEventListener('click', () => stepDetail(-1));
  els.detailNext.addEventListener('click', () => stepDetail(1));
  els.detailBody.addEventListener('click', handleDetailClick);
  els.detailBody.addEventListener('change', handleDetailChange);

  els.lightboxClose.addEventListener('click', closeLightbox);
  els.lightboxPrev.addEventListener('click', () => lightboxStep(-1));
  els.lightboxNext.addEventListener('click', () => lightboxStep(1));
  els.lightbox.addEventListener('click', (event) => {
    if (event.target.closest('.lightbox-top, .lightbox-arrow')) return;
    if (event.target === els.lightbox) closeLightbox();
  });
  els.lightboxImg.addEventListener('click', (event) => event.stopPropagation());

  window.addEventListener('keydown', handleGlobalKeydown);
  window.addEventListener('popstate', () => {
    parseURL();
    refreshAll();
  });
}

async function stepDetail(direction) {
  if (state.currentIndex < 0) return;
  const next = state.currentIndex + direction;
  if (next < 0 || next >= state.photos.length) return;
  await openDetail(state.photos[next].id);
}

function handleDetailClick(event) {
  if (!state.current) return;
  const target = event.target.closest('[data-open-lightbox], [data-action], [data-rating], [data-remove-tag], [data-add-suggest], [data-group-open], #detailAddTag, [data-copy-path], [data-copy-coords]');
  if (!target) return;
  if (target.matches('[data-open-lightbox]')) { openLightbox(); return; }
  if (target.dataset.groupOpen) { openDetail(Number(target.dataset.groupOpen)); return; }
  if (target.closest('#detailAddTag')) { addTagsFromInput(); return; }
  if (target.dataset.rating) { setCurrentRating(Number(target.dataset.rating)); return; }
  if (target.dataset.removeTag) { removeTagFromCurrent(target.dataset.removeTag); return; }
  if (target.dataset.addSuggest) { addTagsToCurrent([target.dataset.addSuggest]); return; }
  if (target.hasAttribute('data-copy-path')) {
    copyText(state.current.path).then(() => toast('路径已复制', 'success')).catch((error) => toast(error.message, 'error'));
    return;
  }
  if (target.hasAttribute('data-copy-coords')) {
    if (state.current.place?.lat != null) {
      copyText(`${state.current.place.lat}, ${state.current.place.lon}`).then(() => toast('坐标已复制', 'success')).catch((error) => toast(error.message, 'error'));
    }
    return;
  }
  const action = target.dataset.action;
  if (action === 'favorite') setCurrentFavorite();
  else if (action === 'ai') openAIRecognizeModal(null, [state.current.id]);
  else if (action === 'open') openPhotoFile('open');
  else if (action === 'reveal') openPhotoFile('reveal');
}

function handleDetailChange(event) {
  if (!state.current) return;
  if (event.target.id === 'detailPlaceSelect') setCurrentPlace(event.target.value);
  else if (event.target.id === 'detailDate') setCurrentDate(event.target.value);
}

async function openPhotoFile(action) {
  if (!state.current) return;
  try {
    await api(`/api/photos/${state.current.id}/${action}`, { method: 'POST' });
  } catch (error) {
    toast(error.message, 'error');
  }
}

function handleGlobalKeydown(event) {
  const tag = (event.target.tagName || '').toLowerCase();
  const editing = ['input', 'textarea', 'select'].includes(tag) || event.target.isContentEditable;
  if (event.key === 'Escape') {
    if (els.modalRoot.children.length) { closeModal(); return; }
    if (!els.lightbox.hidden) { closeLightbox(); return; }
    if (!els.detailDrawer.hidden) { closeDetail(); return; }
    if (els.sidebar.classList.contains('open')) closeSidebar();
    return;
  }
  if (editing) return;
  if (event.key === '/') {
    event.preventDefault();
    els.searchInput.focus();
    els.searchInput.select();
    return;
  }
  if (!els.lightbox.hidden) {
    if (event.key === 'ArrowLeft') { event.preventDefault(); lightboxStep(-1); }
    else if (event.key === 'ArrowRight') { event.preventDefault(); lightboxStep(1); }
    return;
  }
  if (event.key.toLowerCase() === 'f' && !els.detailDrawer.hidden) {
    event.preventDefault();
    setCurrentFavorite();
  }
}
