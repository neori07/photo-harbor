'use strict';
/* 光屿 · 网页版核心：设置 / EXIF / 缩略图 / 在线视觉识别 / IndexedDB 存储
   纯浏览器实现，无任何外部依赖。 */

const GH = window.GH = {};

/* ------------------------------ 工具 ------------------------------ */
GH.$ = (sel, root = document) => root.querySelector(sel);
GH.$$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
GH.escapeHtml = (v) => String(v ?? '')
  .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
GH.icon = (name, cls = 'icon') => `<svg class="${cls}"><use href="#i-${name}"></use></svg>`;
GH.uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
GH.formatSize = (n) => {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
};
GH.formatDate = (iso, fallback = '日期未知') => {
  if (!iso) return fallback;
  const d = String(iso).slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(d) ? d.replaceAll('-', '.') : fallback;
};
GH.formatMonth = (v) => (v && /^\d{4}-\d{2}/.test(v)
  ? `${v.slice(0, 4)}年${Number(v.slice(5, 7))}月` : '日期未知');
GH.haversine = (a, b) => {
  const R = 6371000, rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad, dLng = (b.lng - a.lng) * rad;
  const s = Math.sin(dLat / 2) ** 2 +
    Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(s));
};
GH.debounce = (fn, wait) => {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), wait); };
};

/* ------------------------------ 设置 ------------------------------ */
const SETTINGS_KEY = 'photoharbor.web.settings.v1';
GH.PRESETS = {
  openrouter: {
    label: 'OpenRouter · 推荐（网页可直连，有免费视觉模型）',
    host: 'https://openrouter.ai/api/v1',
    model: 'qwen/qwen3.5-flash-02-23',
  },
  dashscope: {
    label: '阿里云百炼 · 通义千问 VL（可能跨域受限）',
    host: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model: 'qwen-vl-max-latest',
  },
  openai: {
    label: 'OpenAI（网页直连可能跨域受限）',
    host: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
  },
  gemini: {
    label: 'Google Gemini（网页直连可能跨域受限）',
    host: 'https://generativelanguage.googleapis.com/v1beta/openai',
    model: 'gemini-2.0-flash',
  },
  ollamacloud: {
    label: 'Ollama 云（网页直连可能跨域受限）',
    host: 'https://ollama.com/v1',
    model: 'qwen3-vl:4b',
  },
  custom: { label: '自定义 OpenAI 兼容服务', host: '', model: '' },
};
GH.defaultSettings = () => ({
  preset: 'openrouter',
  host: GH.PRESETS.openrouter.host,
  model: GH.PRESETS.openrouter.model,
  apiKey: '',
  maxTags: 5,
  maxSide: 1024,
  autoRecognize: true,
  radiusM: 10000,
});
GH.loadSettings = () => {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return GH.defaultSettings();
    return { ...GH.defaultSettings(), ...JSON.parse(raw) };
  } catch (_) { return GH.defaultSettings(); }
};
GH.saveSettings = (s) => {
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(s));
  return s;
};

/* ------------------------------ EXIF ------------------------------ */
function readAscii(view, offset, length) {
  let out = '';
  for (let i = 0; i < length; i++) {
    const c = view.getUint8(offset + i);
    if (!c) break;
    out += String.fromCharCode(c);
  }
  return out;
}

function readValue(view, tiff, entryOffset, le) {
  const type = view.getUint16(entryOffset + 2, le);
  const count = view.getUint32(entryOffset + 4, le);
  const sizes = { 1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8 };
  const unit = sizes[type] || 1;
  const total = unit * count;
  const inline = total <= 4;
  const base = inline ? entryOffset + 8 : tiff + view.getUint32(entryOffset + 8, le);
  if (base + total > view.byteLength) return null;
  const out = [];
  for (let i = 0; i < count; i++) {
    const p = base + i * unit;
    if (type === 2) return readAscii(view, base, count);
    if (type === 1 || type === 6 || type === 7) out.push(view.getUint8(p));
    else if (type === 3) out.push(view.getUint16(p, le));
    else if (type === 4) out.push(view.getUint32(p, le));
    else if (type === 9) out.push(view.getInt32(p, le));
    else if (type === 5 || type === 10) {
      const num = type === 5 ? view.getUint32(p, le) : view.getInt32(p, le);
      const den = type === 5 ? view.getUint32(p + 4, le) : view.getInt32(p + 4, le);
      out.push(den ? num / den : 0);
    } else if (type === 11) out.push(view.getFloat32(p, le));
    else if (type === 12) out.push(view.getFloat64(p, le));
    else out.push(0);
  }
  return count === 1 ? out[0] : out;
}

function parseIfd(view, tiff, offset, le) {
  const result = {};
  if (offset + 2 > view.byteLength) return result;
  const count = view.getUint16(offset, le);
  for (let i = 0; i < count; i++) {
    const entry = offset + 2 + i * 12;
    if (entry + 12 > view.byteLength) break;
    const tag = view.getUint16(entry, le);
    result[tag] = readValue(view, tiff, entry, le);
  }
  return result;
}

function dmsToDecimal(values, ref) {
  if (!Array.isArray(values) || values.length < 3) return null;
  const v = values[0] + values[1] / 60 + values[2] / 3600;
  return /^(S|W)$/i.test(String(ref || '')) ? -v : v;
}

function exifDateToIso(value) {
  const m = String(value || '').match(/(\d{4})[:/-](\d{2})[:/-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})/);
  if (!m) return null;
  const pad = (x) => String(x).padStart(2, '0');
  return `${m[1]}-${m[2]}-${m[3]}T${pad(m[4])}:${pad(m[5])}:${pad(m[6])}`;
}

GH.parseExif = (buffer) => {
  const result = { takenAt: null, lat: null, lng: null, camera: '', orientation: 1 };
  try {
    const view = new DataView(buffer);
    if (view.byteLength < 12 || view.getUint16(0, false) !== 0xffd8) return result;
    let offset = 2;
    while (offset + 4 < view.byteLength) {
      if (view.getUint8(offset) !== 0xff) { offset++; continue; }
      const marker = view.getUint8(offset + 1);
      if (marker === 0xd8 || marker === 0x01 || (marker >= 0xd0 && marker <= 0xd7)) { offset += 2; continue; }
      if (marker === 0xd9 || marker === 0xda) break;
      const len = view.getUint16(offset + 2, false);
      if (len < 2) break;
      if (marker === 0xe1 && offset + 10 < view.byteLength && readAscii(view, offset + 4, 6) === 'Exif\0\0') {
        const tiff = offset + 10;
        if (tiff + 8 > view.byteLength) break;
        const le = view.getUint16(tiff, false) === 0x4949;
        if (view.getUint16(tiff + 2, le) !== 0x2a) break;
        const ifd0 = parseIfd(view, tiff, tiff + view.getUint32(tiff + 4, le), le);
        const exif = ifd0[0x8769] ? parseIfd(view, tiff, tiff + ifd0[0x8769], le) : {};
        const gps = ifd0[0x8825] ? parseIfd(view, tiff, tiff + ifd0[0x8825], le) : {};
        result.takenAt = exifDateToIso(exif[0x9003] || exif[0x9004] || ifd0[0x0132]);
        result.lat = dmsToDecimal(gps[2], gps[1]);
        result.lng = dmsToDecimal(gps[4], gps[3]);
        if (result.lat != null && (result.lat < -90 || result.lat > 90)) result.lat = null;
        if (result.lng != null && (result.lng < -180 || result.lng > 180)) result.lng = null;
        result.orientation = Number(ifd0[0x0112]) || 1;
        const make = String(ifd0[0x010f] || '').trim();
        const model = String(ifd0[0x0110] || '').trim();
        result.camera = [make, model].filter(Boolean).join(' ').slice(0, 80);
        break;
      }
      offset += 2 + len;
    }
  } catch (_) { /* 无效 EXIF 时静默降级 */ }
  return result;
};

/* ------------------------------ 缩略图 ------------------------------ */
GH.makeThumb = async (blob, maxSide = 1024) => {
  maxSide = Math.min(1536, Math.max(320, Number(maxSide) || 1024));
  let bitmap = null;
  try {
    if (window.createImageBitmap) {
      bitmap = await createImageBitmap(blob, { imageOrientation: 'from-image' });
    }
  } catch (_) { bitmap = null; }

  const draw = (source, width, height) => {
    const scale = Math.min(1, maxSide / Math.max(width, height));
    const w = Math.max(1, Math.round(width * scale));
    const h = Math.max(1, Math.round(height * scale));
    const canvas = document.createElement('canvas');
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(source, 0, 0, w, h);
    return { dataUrl: canvas.toDataURL('image/jpeg', 0.82), width, height };
  };

  try {
    if (bitmap) {
      const result = draw(bitmap, bitmap.width, bitmap.height);
      bitmap.close();
      return result;
    }
  } catch (e) { if (bitmap) { try { bitmap.close(); } catch (_) {} } }

  return await new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      try {
        const result = draw(img, img.naturalWidth, img.naturalHeight);
        URL.revokeObjectURL(url);
        resolve(result);
      } catch (err) { URL.revokeObjectURL(url); reject(err); }
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('无法解码图片')); };
    img.src = url;
  });
};

/* ------------------------------ 视觉识别 ------------------------------ */
GH.CATEGORY_VOCAB = {
  '人物': ['人像', '自拍', '合影', '儿童', '婴儿', '老人', '婚纱', '婚礼', '聚会', '人群', '工作照'],
  '动物': ['宠物', '猫', '狗', '鸟', '昆虫', '鱼', '野生动物', '马', '动物园'],
  '自然': ['天空', '云', '海边', '沙滩', '湖泊', '河流', '瀑布', '山', '森林', '草原',
    '花草', '绿植', '树木', '雪景', '日出', '日落', '秋叶', '樱花', '星空', '雾气', '雨景', '月亮', '倒影'],
  '建筑': ['建筑', '城市', '街景', '夜景', '室内', '家居', '办公室', '酒店', '客房', '民宿', '古迹', '寺庙', '桥梁', '地标'],
  '设计': ['艺术品', '绘画', '油画', '插画', '素描', '水彩', '海报', 'Logo', 'UI界面', '排版', '抽象', '对称', '极简', '手作'],
  '美食': ['美食', '蛋糕', '咖啡', '酒水', '水果', '蔬菜', '食材', '中餐', '西餐', '甜点', '餐桌'],
  '交通': ['汽车', '交通', '火车', '飞机', '船', '自行车', '摩托车', '公路'],
  '文档': ['文档', '截图', '屏幕', '文字', '票据', '图表', '书籍', '笔记', '代码'],
  '其他': ['黑白', '微距', '火焰', '玩具', '首饰', '美妆', '烟雾', '光影'],
};
GH.CATEGORY_RULES = {
  '人物': '主体是真人（真实的男人/女人/小孩）的脸、人像、自拍、合影或工作/婚礼场景中的人。判据：能看清真人的脸或人体轮廓，且人占画面主要位置。注意：动物的正面特写、大眼睛特写、宠物肖像、拟人化姿势的动物、动物玩偶和雕塑都不是真人，一律归动物或其他，绝不归人物；聚餐照主体是菜归美食；风景里的小人不算人物。',
  '动物': '主体是猫、狗、鸟、鱼、昆虫等动物，或宠物。判据：画面焦点是动物本体。注意：猫/狗的正面特写、大眼睛特写、竖耳朵和胡须、拟人化坐姿、宠物写真都归动物，不要因为构图像肖像就归人物；动物玩偶/动物插画若主体是动物本体仍归动物。',
  '自然': '主体是自然景物或风光：天空、海、湖、山、森林、花草树木、雪景、日出日落、红叶/枫叶/秋叶、花卉等。判据：画面主体是真实或描绘的自然景观。注意：海边、山景、红叶的插画/绘画/抽象画都按内容归自然，不要因画风抽象、对称、唯美就归设计；有遮阳伞的海滩度假仍归自然；室内盆栽、花草绿植即使拍在室内也归自然（除非主体是家具/房间本身）。',
  '建筑': '主体是建筑物、城市街景、室内空间、酒店/客房/大堂/民宿、家居或办公室。判据：建筑或空间占主要画面。注意：酒店房间、酒店餐厅环境、客房内景、带床头柜的卧房都归建筑；即使桌上有果盘、欢迎饮品、迷你吧或食物，只要主体是空间环境就归建筑而不是美食；空餐厅、空街道归建筑；只有食物特写且食物占主体才归美食。',
  '设计': '主体是平面/视觉设计作品（海报、Logo、UI 界面、排版、图表、书籍封面），或一张“拍摄实体画作”的照片。归设计须满足其一：①明显的平面设计作品（有文字排版/界面/Logo/图表）；②画面里能看到画的实体载体——画框/装裱、画布边缘、挂在展墙或美术馆、旁边有展签、画架——即“拍的是一幅挂在墙上的画”，即使画的内容是食物/自然/动物。除此之外，即便画风是油画/插画/卡通/抽象/唯美/对称，也按画面主体内容归类：红叶/树叶/花海等风景意象即使画成抽象色块也归自然，海边插画归自然，插画里的猫归动物，画着食物的插画归美食。关键：看不到实体画框/展陈证据就不要归设计，画风本身不是归设计的理由。',
  '美食': '主体是可食用的食物、菜肴、饮品、水果、食材，且食物必须是画面绝对主角、占据主要面积。判据：盘中/碗里/杯里的食物是画面中心并清晰可见。注意：酒店房间/客房里的果盘、餐桌一角、迷你吧、宴会合影都不算主体（房间归建筑、合影归人物）；餐厅环境为主归建筑；如果拍的是一幅静物油画/绘画作品，即使画的是食物也归设计；只有真实食物的特写或食物占主体才归美食。',
  '交通': '主体是汽车、火车、飞机、船、自行车等交通工具或交通场景。',
  '文档': '主体是文字文档、屏幕截图、票据、图表、代码、书籍内页。判据：以文字信息为主。',
  '其他': '主体不明确，或确实不属于以上任何类（如火焰、烟雾、抽象光影特效）。注意：不要用本类来偷懒，只有真的无法归类时才选。',
};

GH.buildPrompt = (maxTags = 5) => {
  const categories = Object.keys(GH.CATEGORY_VOCAB).join('、');
  const ruleLines = Object.entries(GH.CATEGORY_RULES).map(([k, v]) => `- ${k}：${v}`).join('\n');
  const categoryLines = Object.entries(GH.CATEGORY_VOCAB)
    .map(([k, v]) => `- ${k}：${v.join('、')}`).join('\n');
  return `你是照片内容识别助手。请严格按“先判主体、后定大类、再选标签”的步骤分析这张照片。

# 第一步：确定画面主体
观察画面里最主要、最突出的内容是什么（例如：一杯咖啡、一只猫、一张人脸、一片海、一栋楼）。
**只按画面主体实际是什么来判断，不要按画风、色调或艺术风格判断。**
卡通、插画、油画、黑白、像素风都只是表现形式：画的是猫就归动物，画的是海边就归自然，画的是食物就归美食。

# 第二步：判定主体所属的大类
大类只能从这些里选一个：${categories}

各大类的判定准则（务必遵守，别被画风或背景带偏）：
${ruleLines}

# 第三步：只从所选大类下面的候选标签中，挑 1 到 ${maxTags} 个画面里确实可见的细分标签。
不要跨大类挑选，也不要自造标签。

各大类候选标签：
${categoryLines}

# 最后：用一句不超过 30 字的中文客观描述画面里实际拍了什么。

输出要求：
- 只输出一个 JSON 对象，不要解释、不要 Markdown 代码块。
- 格式：{"category":"大类","tags":[{"name":"细分标签名","confidence":0.0到1.0的数字}],"description":"一句话描述"}
- category 必须是上面列出的大类之一；tags 必须全部来自该大类的候选标签。
- 置信度表示对标签的把握；没把握的宁可不选。
- 确实无法判断时，category 填“其他”，tags 返回空数组，description 写“无法识别画面内容”。`;
};

function extractJson(text) {
  let s = String(text || '').trim();
  s = s.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '').trim();
  const start = s.indexOf('{');
  const end = s.lastIndexOf('}');
  if (start < 0 || end <= start) throw new Error('模型未返回 JSON');
  return JSON.parse(s.slice(start, end + 1));
}

GH.normalizeResult = (raw, maxTags = 5) => {
  const data = extractJson(raw);
  const category = Object.keys(GH.CATEGORY_VOCAB).includes(data.category) ? data.category : '其他';
  const allowed = new Set(GH.CATEGORY_VOCAB[category]);
  const tags = [];
  for (const item of Array.isArray(data.tags) ? data.tags : []) {
    const name = String(item?.name ?? item ?? '').trim();
    if (!allowed.has(name) || tags.some((t) => t.name === name)) continue;
    const confidence = Math.max(0, Math.min(1, Number(item?.confidence ?? 0.7) || 0.7));
    tags.push({ name, confidence });
    if (tags.length >= maxTags) break;
  }
  return {
    category,
    tags,
    description: String(data.description || '').slice(0, 120),
  };
};

function endpoint(host, suffix) {
  const base = String(host || '').trim().replace(/\/+$/, '') || 'https://api.openai.com/v1';
  return base.endsWith('/' + suffix) ? base : base + '/' + suffix;
}

function extraHeaders(settings) {
  // OpenRouter 的可选归属头：让应用出现在排行榜，同时降低被限流概率。
  if (!String(settings.host || '').includes('openrouter.ai')) return {};
  const ref = typeof location !== 'undefined' ? String(location.href || '').split('?')[0] : '';
  return { 'HTTP-Referer': ref, 'X-OpenRouter-Title': '光屿 · AI 照片库' };
}

GH.testConnection = async (settings, signal) => {
  const res = await fetch(endpoint(settings.host, 'models'), {
    headers: { ...(settings.apiKey ? { Authorization: `Bearer ${settings.apiKey}` } : {}), ...extraHeaders(settings) },
    signal,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    throw new Error(`服务返回 ${res.status}${text ? `：${text.slice(0, 160)}` : ''}`);
  }
  return true;
};

GH.recognize = async (dataUrl, settings, signal) => {
  const maxTags = Math.max(1, Math.min(10, Number(settings.maxTags) || 5));
  const payload = {
    model: String(settings.model || '').trim(),
    messages: [{
      role: 'user',
      content: [
        { type: 'text', text: GH.buildPrompt(maxTags) },
        { type: 'image_url', image_url: { url: dataUrl } },
      ],
    }],
    temperature: 0.1,
    max_tokens: 700,
  };
  const res = await fetch(endpoint(settings.host, 'chat/completions'), {
    method: 'POST',
    signal,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${settings.apiKey || ''}`,
      ...extraHeaders(settings),
    },
    body: JSON.stringify(payload),
  });
  const text = await res.text();
  let body = null;
  try { body = JSON.parse(text); } catch (_) { /* 下方统一报错 */ }
  if (!res.ok) {
    const msg = body?.error?.message || body?.message || text.slice(0, 200) || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  let content = body?.choices?.[0]?.message?.content;
  if (Array.isArray(content)) {
    content = content.map((p) => (typeof p === 'string' ? p : p.text || '')).join('\n');
  }
  if (typeof content !== 'string' || !content.trim()) throw new Error('模型返回内容为空');
  return GH.normalizeResult(content, maxTags);
};

/* ------------------------------ IndexedDB ------------------------------ */
const DB_NAME = 'photoharbor-web';
const DB_VERSION = 1;
let dbPromise = null;

function openDb() {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    let settled = false;
    const finish = (fn, value) => { if (!settled) { settled = true; clearTimeout(timer); fn(value); } };
    const timer = setTimeout(() => finish(reject, new Error('本地存储打开超时，请检查浏览器隐私设置')), 4000);
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('photos')) {
          const store = db.createObjectStore('photos', { keyPath: 'id' });
          store.createIndex('takenAt', 'takenAt');
        }
        if (!db.objectStoreNames.contains('places')) db.createObjectStore('places', { keyPath: 'id' });
        if (!db.objectStoreNames.contains('meta')) db.createObjectStore('meta', { keyPath: 'key' });
      };
      req.onsuccess = () => finish(resolve, req.result);
      req.onerror = () => finish(reject, req.error || new Error('无法打开本地存储'));
      req.onblocked = () => finish(reject, new Error('本地存储被其他标签页占用，请关闭重复页面'));
    } catch (err) { finish(reject, err); }
  });
  return dbPromise;
}

function txDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error('存储操作失败'));
    tx.onabort = () => reject(tx.error || new Error('存储操作被中止'));
  });
}

function reqDone(req) {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('读取失败'));
  });
}

GH.store = {
  async allPhotos() {
    const db = await openDb();
    return reqDone(db.transaction('photos', 'readonly').objectStore('photos').getAll());
  },
  async putPhotos(items) {
    const db = await openDb();
    const tx = db.transaction('photos', 'readwrite');
    const store = tx.objectStore('photos');
    for (const item of items) store.put(item);
    await txDone(tx);
  },
  async deletePhoto(id) {
    const db = await openDb();
    const tx = db.transaction('photos', 'readwrite');
    tx.objectStore('photos').delete(id);
    await txDone(tx);
  },
  async allPlaces() {
    const db = await openDb();
    return reqDone(db.transaction('places', 'readonly').objectStore('places').getAll());
  },
  async putPlaces(items) {
    const db = await openDb();
    const tx = db.transaction('places', 'readwrite');
    const store = tx.objectStore('places');
    for (const item of items) store.put(item);
    await txDone(tx);
  },
  async getMeta(key, fallback = null) {
    const db = await openDb();
    const value = await reqDone(db.transaction('meta', 'readonly').objectStore('meta').get(key));
    return value ? value.value : fallback;
  },
  async setMeta(key, value) {
    const db = await openDb();
    const tx = db.transaction('meta', 'readwrite');
    tx.objectStore('meta').put({ key, value });
    await txDone(tx);
  },
  async clearAll() {
    const db = await openDb();
    const tx = db.transaction(['photos', 'places', 'meta'], 'readwrite');
    for (const name of ['photos', 'places', 'meta']) tx.objectStore(name).clear();
    await txDone(tx);
  },
};

/* ------------------------------ 照片处理 ------------------------------ */
GH.EDIT_ARTIFACT_WORDS = ['拷贝', '副本', '已增强', '已增强-NR', '增强-NR', '编辑', 'copy', 'Copy'];
GH.cleanFileName = (name) => {
  let out = String(name || '未命名');
  for (const word of GH.EDIT_ARTIFACT_WORDS) out = out.replaceAll(word, ' ');
  out = out.replace(/\s*\(\s*\d+\s*\)\s*/g, ' ').replace(/\s{2,}/g, ' ').trim();
  return out || '未命名';
};

GH.prepareFile = async (file, settings) => {
  const buffer = await file.arrayBuffer();
  const exif = GH.parseExif(buffer);
  const thumb = await GH.makeThumb(file, settings.maxSide);
  const takenAt = exif.takenAt || (file.lastModified
    ? new Date(file.lastModified).toISOString().slice(0, 19) : null);
  return {
    id: GH.uid(),
    name: file.name,
    displayName: GH.cleanFileName(file.name),
    size: file.size,
    type: file.type || 'image/jpeg',
    folder: file.webkitRelativePath ? file.webkitRelativePath.split('/').slice(0, -1).join('/') : '',
    addedAt: new Date().toISOString().slice(0, 19),
    takenAt,
    takenSource: exif.takenAt ? 'exif' : 'file',
    lat: exif.lat,
    lng: exif.lng,
    camera: exif.camera,
    thumb: thumb.dataUrl,
    width: thumb.width,
    height: thumb.height,
    category: '',
    description: '',
    tags: [],
    manualTags: [],
    placeId: '',
    rating: 0,
    favorite: false,
    note: '',
    aiStatus: 'pending',
    aiError: '',
  };
};

/* 把照片按 10km 距离聚类（半径可调），返回带 members 的分组 */
GH.applyPlaces = (photos, radiusM) => {
  const groups = [];
  for (const p of photos) {
    if (p.lat == null || p.lng == null) continue;
    let hit = groups.find((g) => GH.haversine(g, p) <= radiusM);
    if (!hit) { hit = { lat: p.lat, lng: p.lng, members: [] }; groups.push(hit); }
    hit.members.push(p);
    hit.lat = hit.members.reduce((s, x) => s + x.lat, 0) / hit.members.length;
    hit.lng = hit.members.reduce((s, x) => s + x.lng, 0) / hit.members.length;
  }
  return groups.map((g, i) => ({
    id: `place-${i + 1}`,
    lat: g.lat,
    lng: g.lng,
    count: g.members.length,
    name: `地点 ${i + 1}`,
    members: g.members,
  }));
};
