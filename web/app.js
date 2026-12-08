/* ============================================================
   译作 · 前端
   ------------------------------------------------------------
   约定：
   - 所有来自模型的内容插入 DOM 前必须过 esc()，避免注入。
   - 批注渲染以服务端保存的 session.translation 为准，
     否则用户改了输入框而没重新批改，标注会和文字错位。
   ============================================================ */

const $ = (id) => document.getElementById(id);

const TYPE_LABEL = {
  grammar: '语法错误',
  wording: '用词不当',
  chinglish: '中式英语',
  mistranslation: '理解偏差',
  omission: '漏译/增译',
  style: '表达可优化',
  strength: '亮点表达',
};

const SEV_LABEL = { high: '严重', medium: '中等', low: '轻微' };

const FONT_GROUPS = [
  ['衬线 Serif', ['Times New Roman', 'Georgia', 'Garamond', 'Cambria', 'Palatino Linotype', 'Book Antiqua', 'Baskerville']],
  ['无衬线 Sans', ['Arial', 'Calibri', 'Verdana', 'Tahoma', 'Segoe UI', 'Trebuchet MS']],
  ['等宽 Mono', ['Consolas', 'Courier New', 'Cascadia Mono']],
  ['中文', ['宋体', '楷体', '微软雅黑', '仿宋', '黑体']],
];

const state = {
  health: null,
  settings: { level: 'cet6', fontFamily: 'Times New Roman', fontSize: 17 },
  session: null,
  chatting: false,
  busy: false,
  spellIssues: [],
  spellOn: true,
  preview: { score: null, segments: [] },
};

/* ============================================================
   工具
   ============================================================ */

function esc(str) {
  return String(str == null ? '' : str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function toast(message, kind = '') {
  const stack = $('toast-stack');
  const el = document.createElement('div');
  el.className = 'toast' + (kind ? ' ' + kind : '');
  el.textContent = message;
  stack.appendChild(el);
  const life = kind === 'err' ? 6000 : 3600;
  setTimeout(() => {
    el.classList.add('leaving');
    setTimeout(() => el.remove(), 340);
  }, life);
}

function setBusy(busy) {
  state.busy = busy;
  const btn = $('btn-review');
  btn.disabled = busy;
  btn.classList.toggle('busy', busy);
  const label = btn.querySelector('.btn-label');
  if (label) label.textContent = busy ? '批改中' : '开始批改';
  if (!busy) setStage('');
}

function setStage(text) {
  const bar = $('statusbar');
  const el = $('stage-text');
  if (el) el.textContent = text || '';
  if (bar) bar.classList.toggle('on', Boolean(text));
}

/* ---------- 流式 SSE（POST，需手动解析） ---------- */

async function sse(url, body, onEvent) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  if (!res.ok) {
    let message = `请求失败（${res.status}）`;
    try {
      const data = await res.json();
      if (data && data.error) message = data.error;
    } catch (_) { /* 忽略 */ }
    throw new Error(message);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const chunks = buffer.split('\n\n');
    buffer = chunks.pop();

    for (const chunk of chunks) {
      const line = chunk.trim();
      if (!line.startsWith('data:')) continue;
      try {
        onEvent(JSON.parse(line.slice(5).trim()));
      } catch (_) { /* 半个包，跳过 */ }
    }
  }
}

/* ============================================================
   编辑器样式
   ============================================================ */

function applyEditorStyle() {
  const root = document.documentElement.style;
  const family = state.settings.fontFamily || 'Times New Roman';
  const quoted = /[\u4e00-\u9fa5]/.test(family) ? `"${family}"` : `"${family}", serif`;
  root.setProperty('--editor-font', quoted);
  root.setProperty('--editor-size', `${state.settings.fontSize || 17}px`);
}

function buildFontSelect() {
  const sel = $('font-select');
  sel.innerHTML = FONT_GROUPS.map(([label, items]) => {
    const opts = items
      .map((f) => `<option value="${esc(f)}" style="font-family:'${esc(f)}'">${esc(f)}</option>`)
      .join('');
    return `<optgroup label="${esc(label)}">${opts}</optgroup>`;
  }).join('');
  sel.value = state.settings.fontFamily;
  if (!sel.value) sel.value = 'Times New Roman';
}

/* ============================================================
   图片导入与题面识别
   ============================================================ */

function compressImage(file, maxSide = 1800, quality = 0.88) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error('这张图片无法解析'));
      img.onload = () => {
        let { width, height } = img;
        const scale = Math.min(1, maxSide / Math.max(width, height));
        width = Math.round(width * scale);
        height = Math.round(height * scale);

        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, width, height);
        ctx.drawImage(img, 0, 0, width, height);
        resolve(canvas.toDataURL('image/jpeg', quality));
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

async function handleImage(file) {
  if (!file || !file.type.startsWith('image/')) {
    toast('请选择图片文件', 'err');
    return;
  }
  if (file.size > 16 * 1024 * 1024) {
    toast('图片太大了，请压缩后再试', 'err');
    return;
  }

  const zone = $('dropzone');
  const stateEl = $('dz-state');
  zone.classList.add('loading');
  stateEl.textContent = '识别中…';

  try {
    const dataUrl = await compressImage(file);
    const res = await fetch('/api/ocr', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: dataUrl, mode: currentMode() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '识别失败');

    $('source-text').value = data.text;
    updateSourceCount();
    saveDraft();
    stateEl.textContent = '已识别 ✓';
    toast('题面已识别，请核对一下有没有错字', 'ok');
    setTimeout(() => { stateEl.textContent = ''; }, 2600);
  } catch (err) {
    stateEl.textContent = '';
    toast(err.message || '识别失败', 'err');
  } finally {
    zone.classList.remove('loading');
  }
}

/* ============================================================
   字数 / 草稿
   ============================================================ */

function updateSourceCount() {
  const text = $('source-text').value;
  const n = text.replace(/\s/g, '').length;
  $('source-count').textContent = `${n} 字`;
}

function updateWordCount() {
  const text = $('translation').value.trim();
  const n = text ? text.split(/\s+/).filter(Boolean).length : 0;
  $('word-count').textContent = n;
}

/* ============================================================
   拼写检查
   ============================================================
   textarea 画不了波浪线，所以叠一层同字体的 mirror：
   mirror 显示文字（含红波浪线），textarea 负责输入（文字透明）。
   两者 padding / 字体 / 行高必须一致，否则线条会错位。 */

const SPELL_KEY = 'yiping.spell.v1';
let spellTimer = null;
let spellSeq = 0;

function spellOn() {
  const el = $('spell-toggle');
  return el ? el.checked : state.spellOn;
}

function buildMirrorHTML(text, issues) {
  if (!text) return '';
  const list = issues || [];
  if (!list.length) return esc(text);

  const sorted = [...list].sort((a, b) => a.start - b.start);
  let out = '';
  let cur = 0;
  for (const it of sorted) {
    if (it.start < cur || it.start >= text.length) continue;
    const end = Math.min(it.end, text.length);
    out += esc(text.slice(cur, it.start));
    out += `<span class="sp-err">${esc(text.slice(it.start, end))}</span>`;
    cur = end;
  }
  out += esc(text.slice(cur));
  return out;
}

function syncMirror() {
  const input = $('translation');
  const mirror = $('editor-mirror');
  if (!input || !mirror) return;

  // textarea 出滚动条时内容区会窄一截，镜像层补上同样的宽度，
  // 否则换行位置不同，波浪线整体错位
  const sbw = Math.max(0, input.offsetWidth - input.clientWidth);
  mirror.style.paddingRight = (16 + sbw) + 'px';

  mirror.innerHTML = buildMirrorHTML(input.value, state.spellIssues || []);
  syncMirrorScroll();
}

function syncMirrorScroll() {
  const input = $('translation');
  const mirror = $('editor-mirror');
  if (!input || !mirror) return;
  mirror.scrollTop = input.scrollTop;
  mirror.scrollLeft = input.scrollLeft;
}

function scheduleSpell() {
  clearTimeout(spellTimer);
  // 文本一变，旧位置就失效了，先撤掉再重检，免得标到别的词上
  state.spellIssues = [];
  syncMirror();
  updateSpellHint(0);
  if (!spellOn()) return;
  spellTimer = setTimeout(runSpell, 450);
}

async function runSpell() {
  const input = $('translation');
  if (!input) return;
  const text = input.value;

  if (!spellOn() || text.trim().length < 3) {
    state.spellIssues = [];
    syncMirror();
    updateSpellHint(0);
    return;
  }

  const seq = ++spellSeq;
  try {
    const res = await fetch('/api/spell', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    if (seq !== spellSeq) return;
    const data = await res.json();
    if (!res.ok) return;
    if ($('translation').value !== text) return;  // 期间又改了，丢弃这次结果
    state.spellIssues = data.issues || [];
    syncMirror();
    updateSpellHint(state.spellIssues.length);
  } catch (_) {
    /* 后端不可用时静默失败，不打断输入 */
  }
}

function updateSpellHint(n) {
  const hint = $('spell-hint');
  if (!hint) return;
  if (!n || !spellOn()) {
    hint.classList.remove('on');
    hint.textContent = '';
    return;
  }
  const words = (state.spellIssues || []).slice(0, 3).map((i) => i.word);
  const more = n > words.length ? ' 等' : '';
  hint.textContent = `⚠ ${n} 处拼写可疑：${words.join('、')}${more}`;
  hint.classList.add('on');
}

function applySpellToggle(on) {
  state.spellOn = on;
  try { localStorage.setItem(SPELL_KEY, on ? '1' : '0'); } catch (_) {}
  const status = $('spell-status');
  if (status) {
    status.textContent = on
      ? '已开启。基于本地 2.2 万词词库，输入时实时检查'
      : '已关闭';
  }
  if (on) {
    scheduleSpell();
  } else {
    state.spellIssues = [];
    syncMirror();
    updateSpellHint(0);
  }
}

const DRAFT_KEY = 'yiping.draft.v1';

function saveDraft() {
  try {
    localStorage.setItem(DRAFT_KEY, JSON.stringify({
      source: $('source-text').value,
      translation: $('translation').value,
    }));
  } catch (_) { /* 隐私模式下可能失败，忽略 */ }
}

function restoreDraft() {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    if (!raw) return;
    const d = JSON.parse(raw);
    if (d.source) $('source-text').value = d.source;
    if (d.translation) $('translation').value = d.translation;
  } catch (_) { /* 忽略 */ }
}

/* ============================================================
   批改
   ============================================================ */

async function runReview() {
  if (state.busy) return;

  const source = $('source-text').value.trim();
  const translation = $('translation').value.trim();

  const essayMode = currentMode() === 'essay';
  if (source.length < 10) {
    toast(essayMode ? '先把作文题目粘进来' : '先把中文原文导进来', 'err');
    $('source-text').focus();
    return;
  }
  if (translation.length < (essayMode ? 40 : 10)) {
    toast(essayMode ? '作文还太短，至少写完一段再来批改' : '译文还太短，先写完一两句再来批改', 'err');
    $('translation').focus();
    return;
  }

  setBusy(true);
  setStage('正在通读译文…');
  beginLiveReview();

  try {
    await sse('/api/review', {
      level: state.settings.level,
      mode: currentMode(),
      source,
      translation,
    }, (ev) => {
      if (ev.error) throw new Error(ev.error);
      if (ev.stage) setStage(ev.stage);
      if (ev.score) applyLiveScore(ev.score);
      if (ev.segs) applyLiveSegments(ev.segs);
      if (ev.result) {
        state.session = ev.result;
        renderResult(ev.result);
        switchTab('review');
        loadHistoryCount();
        setStage('');
      }
    });
    toast('批改完成', 'ok');
  } catch (err) {
    toast(err.message || '批改失败', 'err');
  } finally {
    setBusy(false);
  }
}

/* ---------- 批改过程中的实时渲染 ----------
   模型是边想边写的，与其让用户干等 20 秒，不如把已经写完的批注先摆出来。
   结构：先出分数印章，再一条条追加批注，最后整块替换成完整结果。 */

function beginLiveReview() {
  const content = $('review-content');
  $('review-empty').hidden = true;
  content.hidden = false;
  content.innerHTML = `
    <div class="result-body">
      <div id="live-score"><p class="live-hint">正在判定分数…</p></div>
      <div id="live-annotated"></div>
      <div id="live-notes"></div>
    </div>`;
  content.scrollTop = 0;
  state.preview = { score: null, segments: [] };
}

function _previewSession() {
  return {
    level: state.settings.level,
    level_name: state.settings.level === 'cet4' ? '大学英语四级' : '大学英语六级',
    translation: $('translation').value,
    review: {
      score: state.preview.score || {},
      segments: state.preview.segments,
      dimensions: [],
    },
  };
}

function applyLiveScore(sc) {
  state.preview.score = sc;
  const pseudo = _previewSession();
  $('live-score').innerHTML = renderScore(pseudo, sc || {});
}

function applyLiveSegments(list) {
  state.preview.segments.push(...list);
  const pseudo = _previewSession();
  $('live-annotated').innerHTML = renderAnnotated(pseudo, pseudo.review);
  $('live-notes').innerHTML = renderNotes(pseudo.review, pseudo.translation);
}

/* ============================================================
   渲染批改结果
   ============================================================ */

function renderResult(session) {
  const rv = session.review || {};
  const score = rv.score || {};
  const empty = $('review-empty');
  const content = $('review-content');
  empty.hidden = true;
  content.hidden = false;

  const parts = [];
  parts.push(renderScore(session, score));
  parts.push(renderAnnotated(session, rv));
  const revised = renderRevisedFull(session, rv);
  if (revised) parts.push(revised);
  parts.push(renderNotes(rv));
  if ((rv.sentence_rewrites || []).length) parts.push(renderRewrites(rv.sentence_rewrites));
  if ((rv.grammar_notes || []).length) parts.push(renderGrammarNotes(rv.grammar_notes));
  if ((rv.phrases || []).length) parts.push(renderPhrases(rv.phrases));
  parts.push(renderVerdict(rv));

  content.innerHTML = `<div class="result-body">${parts.join('')}</div>`;
  content.scrollTop = 0;

  bindNoteInteraction();
  renderChatForSession(session);
}

/* ---------- 修正版全文 ----------
   不是范文，是把学生自己的文字改到合格：保留观点和段落骨架，只动有问题的地方。 */

function renderRevisedFull(session, rv) {
  const text = (rv.revised_full || '').trim();
  if (!text) return '';

  const paras = text.split(/\n+/).map((p) => p.trim()).filter(Boolean);
  const body = paras.map((p) => `<p>${esc(p)}</p>`).join('');

  return section('02', '修正版全文', `
    <div class="revised" id="revised-full">${body}</div>
    ${rv.revised_note ? `<p class="revised-note">${esc(rv.revised_note)}</p>` : ''}
    <div class="revised-actions">
      <button type="button" class="btn-text" id="btn-copy-revised">复制全文</button>
      <span class="revised-hint">保留你的观点与结构，只修正语言</span>
    </div>`);
}

/* ---------- 分节容器（可折叠） ---------- */

function section(num, title, body, collapsed = false) {
  return `<section class="section${collapsed ? ' collapsed' : ''}">
    <h3 class="section-title"><span class="num">${num}</span>${esc(title)}<span class="chev"></span></h3>
    <div class="section-body"><div class="section-inner">${body}</div></div>
  </section>`;
}

/* ---------- 释义列表（带常用度标记） ----------
   词典没有给出释义级词频，但释义本身是按常用度排的：
   第一条最常用，越往后越偏、越专业。用序号 + 「常用」标出这一层，
   不编造百分比。 */

function renderEntries(entries, opts = {}) {
  const list = entries || [];
  if (!list.length) return '';

  return list.map((e, i) => {
    const hot = i === 0;
    return `
      <div class="lk-entry${hot ? ' is-hot' : ''}">
        <span class="lk-rank">${i + 1}</span>
        <div class="lk-entry-body">
          <div class="lk-mean">
            ${e.pos ? `<span class="lk-pos-inline">${esc(e.pos)}</span>` : ''}
            ${esc(e.meaning || '')}
            ${hot && !opts.noHot ? '<span class="lk-hot">最常用</span>' : ''}
          </div>
          ${e.note ? `<span class="lk-note">${esc(e.note)}</span>` : ''}
        </div>
      </div>`;
  }).join('');
}

function renderScore(session, score) {
  const dims = session.review.dimensions || [];
  const dimHtml = dims.map((d) => {
    const val = Number(d.score) || 0;
    const pct = Math.max(0, Math.min(100, (val / 5) * 100));
    return `
      <div class="dim">
        <div class="dim-name"><span>${esc(d.label || '')}</span><b>${val.toFixed(1)}</b></div>
        <div class="dim-bar"><div class="dim-fill" style="width:${pct}%;animation-delay:${dims.indexOf(d) * 70}ms"></div></div>
        <p class="dim-note">${esc(d.note || '')}</p>
      </div>`;
  }).join('');

  const converted = score.converted
    ? `<p class="converted">折合 710 分制约 <b>${Number(score.converted).toFixed(1)}</b> / 106.5</p>`
    : '';

  return `
    <div class="score-head">
      <div class="score-seal" aria-label="得分 ${esc(String(score.raw || 0))} 分，满分 15 分">
        <div class="score-value">${esc(String(score.raw || 0))}<span class="of">/15</span></div>
        <div class="score-level">${esc(session.level_name || '')}</div>
      </div>
      <div class="score-side">
        <div class="score-band">
          <h3>${esc(bandTitle(score.band, session.mode))}</h3>
          <span class="band-chip">${esc(score.band || '')} 分档</span>
        </div>
        <p class="band-note">${esc(score.band_note || '')}</p>
        ${converted}
      </div>
    </div>
    ${dims.length ? `<div class="dims">${dimHtml}</div>` : ''}`;
}

function bandTitle(band, mode) {
  // 翻译和作文的档位描述不是一套词：译文讲"达意"，作文讲"切题"
  const translate = {
    '13-15': '表达准确，行文流畅',
    '10-12': '基本达意，略有瑕疵',
    '7-9': '勉强达意，错误较多',
    '4-6': '只译出一小部分',
    '1-3': '支离破碎',
    '0': '未成篇',
  };
  const essay = {
    '13-15': '切题，通顺连贯',
    '10-12': '切题，少量错误',
    '7-9': '基本切题，错误较多',
    '4-6': '表达不清，连贯性差',
    '1-3': '条理不清，思路紊乱',
    '0': '未成篇或跑题',
  };
  const map = mode === 'essay' ? essay : translate;
  return map[band] || '本次批改';
}

/* ---------- 标注版译文：把 quote 精确定位并上色 ---------- */

function buildSpans(text, segments) {
  const raw = [];
  segments.forEach((seg, si) => {
    if (!seg.quote || !seg.located) return;
    const pos = text.indexOf(seg.quote);
    if (pos < 0) return;
    raw.push({
      start: pos,
      end: pos + seg.quote.length,
      type: (seg.issues && seg.issues[0] && seg.issues[0].type) || 'style',
      si,
    });
  });

  // 起点升序；同起点时长的先占，避免短片段割碎长片段
  raw.sort((a, b) => a.start - b.start || b.end - a.end);

  const kept = [];
  let lastEnd = -1;
  for (const span of raw) {
    if (span.start >= lastEnd) {
      kept.push(span);
      lastEnd = span.end;
    }
  }

  kept.forEach((span, i) => { span.no = i + 1; });
  return kept;
}

function renderAnnotated(session, rv) {
  const text = session.translation || '';
  const segments = rv.segments || [];
  const spans = buildSpans(text, segments);
  const title = session.mode === 'essay' ? '批注版作文' : '批注版译文';

  if (!spans.length) {
    return section('01', title, `
      <div class="annotated">${esc(text)}</div>
      <div class="legend"><span>本次没有检出需要标注的问题</span></div>`);
  }

  let html = '';
  let cursor = 0;
  for (const span of spans) {
    html += esc(text.slice(cursor, span.start));
    const quote = text.slice(span.start, span.end);
    html += `<mark class="mk" data-type="${esc(span.type)}" data-si="${span.si}" data-no="${span.no}" title="点击查看批注">${esc(quote)}<sup class="mk-num">${span.no}</sup></mark>`;
    cursor = span.end;
  }
  html += esc(text.slice(cursor));

  const used = [...new Set(spans.map((s) => s.type))];
  const legend = used.map((t) => {
    const colorVar = `var(--c-${t})`;
    return `<span><i style="--lg:${colorVar}"></i>${esc(TYPE_LABEL[t] || t)}</span>`;
  }).join('');

  return section('01', title, `
    <div class="annotated" id="annotated">${html}</div>
    <div class="legend">${legend}</div>`);
}

/* ---------- 批注卡片 ---------- */

function renderNotes(rv, translation) {
  const segments = rv.segments || [];
  if (!segments.length) return '';

  const text = translation != null
    ? translation
    : (state.session ? state.session.translation : '');
  const spans = buildSpans(text, segments);
  const noBySi = {};
  spans.forEach((s) => { noBySi[s.si] = s.no; });

  let order = 0;
  const cards = [];
  segments.forEach((seg, si) => {
    const no = noBySi[si];
    (seg.issues || []).forEach((issue, ii) => {
      order += 1;
      const type = issue.type || 'style';
      cards.push(`
        <article class="note" data-type="${esc(type)}" data-si="${si}">
          <div class="note-head">
            <span class="note-idx">${no ? no : order}</span>
            <span class="note-type">${esc(TYPE_LABEL[type] || type)}</span>
            <span class="note-sev">${esc(SEV_LABEL[issue.severity] || '')}</span>
          </div>
          ${seg.quote ? `<p class="note-quote">“${esc(seg.quote)}”</p>` : ''}
          <p class="note-problem">${esc(issue.problem || '')}</p>
          ${issue.suggestion ? `<div class="note-fix"><span class="tag">改为</span><span>${esc(issue.suggestion)}</span></div>` : ''}
          <p class="note-exp">${esc(issue.explanation || '')}</p>
        </article>`);
    });
  });

  return section('03', '逐条批注', cards.join(''));
}

function bindNoteInteraction() {
  const panel = $('review-content');

  // 修正版全文的复制按钮（每次渲染都要重新绑，DOM 是重建的）
  const copyBtn = $('btn-copy-revised');
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      const box = $('revised-full');
      if (!box) return;
      const text = [...box.querySelectorAll('p')].map((n) => n.textContent).join('\n');
      try {
        await navigator.clipboard.writeText(text);
        copyBtn.textContent = '已复制';
        setTimeout(() => { copyBtn.textContent = '复制全文'; }, 1600);
      } catch (_) {
        toast('复制失败，请手动选中文本', 'err');
      }
    });
  }
  panel.querySelectorAll('.mk').forEach((mark) => {
    mark.addEventListener('click', () => {
      const si = mark.dataset.si;
      const notes = panel.querySelectorAll(`.note[data-si="${si}"]`);
      if (!notes.length) return;

      panel.querySelectorAll('.mk.active, .note.active').forEach((n) => n.classList.remove('active'));
      mark.classList.add('active');
      notes.forEach((n) => n.classList.add('active'));
      notes[0].scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  });
}

/* ============================================================
   快速查词
   ============================================================ */

let lookupSeq = 0;

async function doLookup(forceAi = false) {
  const input = $('lookup-input');
  const query = input.value.trim();
  if (!query) {
    input.focus();
    return;
  }

  const panel = $('lookup-panel');
  panel.hidden = false;

  // 走本地词典时几乎是瞬时的，不必显示"查询中"，避免闪一下
  if (!forceAi) {
    panel.innerHTML = '<div class="lk-loading"><i></i>查询中…</div>';
  } else {
    const tip = panel.querySelector('[data-enrich]');
    if (tip) {
      tip.classList.add('loading');
      tip.textContent = '正在请求例句和搭配…';
    }
  }

  const seq = ++lookupSeq;
  try {
    const res = await fetch('/api/lookup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, force_ai: forceAi }),
    });
    const data = await res.json();
    if (seq !== lookupSeq) return;
    if (!res.ok) throw new Error(data.error || '查询失败');

    if (data.source === 'local' && data.direction === 'zh2en') {
      panel.innerHTML = renderCnCandidates(data);
    } else if (data.source === 'local') {
      panel.innerHTML = renderLocalLookup(data);
    } else {
      panel.innerHTML = renderLookup(data);
    }
  } catch (err) {
    if (seq !== lookupSeq) return;
    panel.innerHTML = `<div class="lk-err">${esc(err.message || '查询失败，再试一次')}</div>`;
  }
}

/* ---------- 本地词典结果 ---------- */

function stars(n) {
  const k = Math.max(0, Math.min(5, Number(n) || 0));
  return k ? `<span class="lk-stars" title="柯林斯词频星级">${"★".repeat(k)}${"☆".repeat(5 - k)}</span>` : '';
}

function renderLocalLookup(d) {
  const entries = renderEntries(d.entries);

  const defs = (d.definition || []).map((x) => `<p class="lk-def">${esc(x)}</p>`).join('');
  const tags = (d.tags || []).map((t) => `<span class="tag-exam">${esc(t)}</span>`).join('');
  const forms = (d.forms || []).map((f) => `${esc(f.label)} ${esc(f.form)}`).join(' · ');

  const examples = (d.examples || []).map((x) => `
    <div class="lk-ex">
      <span class="en">${esc(x.en || '')}</span>
      <span class="zh">${esc(x.zh || '')}</span>
    </div>`).join('');

  const cols = (d.collocations || []);
  const collocations = cols.length
    ? `<p class="lk-sub">常见搭配</p><div class="lk-tags">${cols.map((c) => `<span>${esc(c)}</span>`).join('')}</div>`
    : '';

  // 只有缺搭配时才提示去生成，避免已经有数据还催人点
  const missing = (!cols.length && d.can_enrich) ? `
    <div class="lk-missing">
      <span>常见搭配 · 例句　尚未生成</span>
      <button type="button" class="lk-enrich" data-enrich="1">用 AI 生成例句和搭配</button>
    </div>` : '';

  return `
    <div class="lk-head">
      <span class="lk-word">${esc(d.head || d.query || '')}</span>
      ${d.phonetic ? `<span class="lk-phonetic">${esc(d.phonetic)}</span>` : ''}
      ${stars(d.collins)}
      <span class="lk-badge">词典</span>
    </div>
    ${d.matched ? `<p class="lk-matched">由 ${esc(d.matched)} 变化而来</p>` : ''}
    ${entries}
    ${defs ? `<div class="lk-defs">${defs}</div>` : ''}
    ${examples ? `<p class="lk-sub">例句</p>${examples}` : ''}
    ${collocations}
    ${tags ? `<div class="lk-tags lk-tags-tight">${tags}</div>` : ''}
    ${forms ? `<p class="lk-forms">${forms}</p>` : ''}
    ${missing}`;
}

function renderCnCandidates(d) {
  const items = (d.candidates || []).map((c) => `
    <div class="lk-cand">
      <div class="lk-cand-head">
        <span class="lk-cand-word">${esc(c.head)}</span>
        ${c.phonetic ? `<span class="lk-phonetic">${esc(c.phonetic)}</span>` : ''}
        ${stars(c.collins)}
      </div>
      ${(c.entries || []).map((e) => `
        <div class="lk-cand-mean">${e.pos ? `<i>${esc(e.pos)}</i>` : ''}${esc(e.meaning)}</div>`).join('')}
    </div>`).join('');

  return `
    <div class="lk-head">
      <span class="lk-word">${esc(d.query)}</span>
      <span class="lk-dir">中 → 英</span>
      <span class="lk-badge">词典</span>
    </div>
    <p class="lk-sub" style="margin-top:10px">可能对应的英文</p>
    ${items}
    <button type="button" class="lk-enrich" data-enrich="1">
      让 AI 给出更贴切的表达
    </button>`;
}

function renderLookup(d) {
  const dirLabel = d.direction === 'en2zh' ? '英 → 中' : '中 → 英';
  const entries = renderEntries(d.entries);

  const examples = (d.examples || []).map((x) => `
    <div class="lk-ex">
      <span class="en">${esc(x.en || '')}</span>
      <span class="zh">${esc(x.zh || '')}</span>
    </div>`).join('');

  const collocations = (d.collocations || []).length
    ? `<p class="lk-sub">常见搭配</p><div class="lk-tags">${d.collocations.map((c) => `<span>${esc(c)}</span>`).join('')}</div>`
    : '';

  const confusables = (d.confusables || []).length
    ? `<p class="lk-sub">易混辨析</p><div class="lk-tags">${d.confusables.map((c) => `<span>${esc(c)}</span>`).join('')}</div>`
    : '';

  return `
    <div class="lk-head">
      <span class="lk-word">${esc(d.head || d.query || '')}</span>
      ${d.phonetic ? `<span class="lk-phonetic">${esc(d.phonetic)}</span>` : ''}
      <span class="lk-dir">${dirLabel}</span>
    </div>
    ${entries}
    ${examples ? `<p class="lk-sub">例句</p>${examples}` : ''}
    ${collocations}
    ${confusables}
    ${d.exam_tip ? `<div class="lk-tip"><b>考点</b>　${esc(d.exam_tip)}</div>` : ''}`;
}

function closeLookup() {
  $('lookup-panel').hidden = true;
}

/* ============================================================
   折叠：题面 / 右栏
   ============================================================ */

function toggleSource(force) {
  const col = $('col-left');
  const collapsed = typeof force === 'boolean' ? force : !col.classList.contains('source-collapsed');
  col.classList.toggle('source-collapsed', collapsed);
  $('btn-collapse-source').setAttribute('aria-expanded', String(!collapsed));
  try { localStorage.setItem('yiping.sourceCollapsed', collapsed ? '1' : '0'); } catch (_) {}
}

function setRightVisible(visible) {
  const ws = document.querySelector('.workspace');
  ws.classList.toggle('right-collapsed', !visible);
  $('btn-show-right').hidden = visible;

  // 边缘把手：先取掉 hidden 强制回流一帧，过渡才会真的播放
  const handle = $('edge-handle');
  if (visible) {
    handle.classList.remove('in');
    handle.hidden = true;
  } else {
    handle.hidden = false;
    void handle.offsetHeight;
    handle.classList.add('in');
  }

  try { localStorage.setItem('yiping.rightCollapsed', visible ? '0' : '1'); } catch (_) {}
}

/* ---------- 其余分节 ---------- */

function renderRewrites(list) {
  const items = list.map((x) => `
    <div class="rewrite">
      <p class="from">${esc(x.original || '')}</p>
      <p class="to">${esc(x.revised || '')}</p>
      ${x.why ? `<p class="why">${esc(x.why)}</p>` : ''}
    </div>`).join('');
  return section('04', '整句改写', items);
}

function renderGrammarNotes(list) {
  const items = list.map((g) => `
    <div class="grammar-item">
      <h4>${esc(g.title || '')}</h4>
      <p>${esc(g.detail || '')}</p>
      ${g.example ? `<div class="eg">${esc(g.example)}</div>` : ''}
    </div>`).join('');
  // 语法讲解通常最长，默认折叠，避免把后面的词组挤到看不见
  return section('05', '语法讲解', items);
}

function renderPhrases(list) {
  const items = list.map((p) => `
    <div class="phrase">
      <span class="cn">${esc(p.cn || '')}</span>
      <span class="en">${esc(p.en || '')}</span>
      ${p.note ? `<span class="hint">${esc(p.note)}</span>` : ''}
    </div>`).join('');
  return section('06', '本题值得背的词组', `<div class="phrase-grid">${items}</div>`);
}

function renderVerdict(rv) {
  const highlights = (rv.highlights || []).filter(Boolean);
  const steps = (rv.next_steps || []).filter(Boolean);

  const body = `
    <div class="verdict">
      <p>${esc(rv.overall || '')}</p>
      ${highlights.length ? `<div style="margin-top:14px">
        <div class="legend" style="margin:0 0 8px"><span>写得好的地方</span></div>
        <div class="highlight-list">${highlights.map((h) => `<span>${esc(h)}</span>`).join('')}</div>
      </div>` : ''}
      ${steps.length ? `<ol class="next-steps">${steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol>` : ''}
    </div>`;

  return section('07', '总评', body);
}

/* ============================================================
   问答
   ============================================================ */

function renderChatForSession(session) {
  const log = $('chat-log');
  const history = session.chat || [];

  if (!history.length) {
    log.innerHTML = `<p class="chat-hint">就这道题追问，比如某个语法点为什么错、<br>还能怎么表达、或者让老师再讲一遍。</p>`;
  } else {
    log.innerHTML = history.map((m) => `
      <div class="msg ${m.role === 'user' ? 'user' : 'bot'}">${m.role === 'user' ? esc(m.content) : renderMarkdown(m.content)}</div>
    `).join('');
    log.scrollTop = log.scrollHeight;
  }
  $('chat-dot').hidden = true;
}

function renderMarkdown(text) {
  let html = esc(text);
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/(^|\n)\s*[-•]\s+/g, '$1· ');
  html = html.replace(/\n{2,}/g, '<br><br>');
  html = html.replace(/\n/g, '<br>');
  return html;
}

async function sendQuestion(question) {
  if (!state.session) {
    toast('先批改一次，再来追问', 'err');
    return;
  }
  if (state.chatting) return;

  const log = $('chat-log');
  if (log.querySelector('.chat-hint')) log.innerHTML = '';

  state.chatting = true;
  $('chat-input').disabled = true;

  const userEl = document.createElement('div');
  userEl.className = 'msg user';
  userEl.textContent = question;
  log.appendChild(userEl);

  const botEl = document.createElement('div');
  botEl.className = 'msg bot';
  botEl.innerHTML = '<span class="cursor"></span>';
  log.appendChild(botEl);
  log.scrollTop = log.scrollHeight;

  let answer = '';
  try {
    await sse('/api/chat', { session_id: state.session.id, question }, (ev) => {
      if (ev.error) throw new Error(ev.error);
      if (ev.delta) {
        answer += ev.delta;
        botEl.innerHTML = renderMarkdown(answer) + '<span class="cursor"></span>';
        log.scrollTop = log.scrollHeight;
      }
      if (ev.done) {
        botEl.innerHTML = renderMarkdown(answer);
      }
    });
  } catch (err) {
    botEl.innerHTML = `<span style="color:var(--red)">${esc(err.message || '回答失败')}</span>`;
  } finally {
    state.chatting = false;
    $('chat-input').disabled = false;
    $('chat-input').focus();
    log.scrollTop = log.scrollHeight;
  }
}

/* ============================================================
   标签页
   ============================================================ */

function switchTab(name) {
  document.querySelectorAll('.tab').forEach((t) => {
    t.classList.toggle('on', t.dataset.tab === name);
  });
  $('panel-review').hidden = name !== 'review';
  $('panel-chat').hidden = name !== 'chat';
  if (name === 'chat') {
    setTimeout(() => $('chat-input').focus(), 60);
  }
}

/* ============================================================
   拖拽调整面板尺寸
   ============================================================ */

function initSplitters() {
  const ws = $('workspace');
  const colLeft = $('col-left');
  const vSplit = $('splitter-v');
  const hSplit = $('splitter-h');

  const box = () => {
    const rect = ws.getBoundingClientRect();
    const cs = getComputedStyle(ws);
    const padL = parseFloat(cs.paddingLeft) || 0;
    const padR = parseFloat(cs.paddingRight) || 0;
    return { rect, padL, inner: Math.max(1, rect.width - padL - padR) };
  };

  const currentLeftPct = () => {
    const { inner } = box();
    return ($('col-left').getBoundingClientRect().width / inner) * 100;
  };

  const drag = (el, axis, apply) => {
    let active = false;
    let originPx = 0;
    let startPos = { x: 0, y: 0 };

    const onMove = (ev) => {
      if (!active) return;
      const delta = axis === 'col' ? ev.clientX - startPos.x : ev.clientY - startPos.y;
      apply(delta, originPx);
    };

    const onUp = () => {
      if (!active) return;
      active = false;
      el.classList.remove('dragging');
      document.body.classList.remove('drag-' + axis);
      document.removeEventListener('pointermove', onMove);
      document.removeEventListener('pointerup', onUp);
      document.removeEventListener('pointercancel', onUp);
      saveLayout();
    };

    el.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault();
      active = true;
      startPos = { x: ev.clientX, y: ev.clientY };
      originPx = axis === 'col'
        ? currentLeftPct()
        : $('card-source').getBoundingClientRect().height;
      el.classList.add('dragging');
      document.body.classList.add('drag-' + axis);
      document.addEventListener('pointermove', onMove);
      document.addEventListener('pointerup', onUp);
      document.addEventListener('pointercancel', onUp);
    });

    // 键盘也能调：方向键微调，Shift 加速
    el.addEventListener('keydown', (ev) => {
      const step = ev.shiftKey ? 48 : 12;
      if (axis === 'col' && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
        ev.preventDefault();
        const dir = ev.key === 'ArrowLeft' ? -1 : 1;
        apply(dir * step, currentLeftPct(), true);
        saveLayout();
      }
      if (axis === 'row' && (ev.key === 'ArrowUp' || ev.key === 'ArrowDown')) {
        ev.preventDefault();
        const dir = ev.key === 'ArrowUp' ? -1 : 1;
        apply(dir * step, $('card-source').getBoundingClientRect().height, true);
        saveLayout();
      }
    });
  };

  // 左右：delta 是像素，originPct 是百分比
  drag(vSplit, 'col', (deltaPx, originPct) => {
    const { inner } = box();
    const pct = Math.max(26, Math.min(74, originPct + (deltaPx / inner) * 100));
    ws.style.setProperty('--left-pct', pct.toFixed(2) + '%');
  });

  // 上下：delta 是像素，originPx 是像素
  drag(hSplit, 'row', (deltaPx, originPx) => {
    // 下限 110（够放标题栏+一行输入），上限要给译文卡留够 190px，
    // 否则底部的字数统计和「开始批改」会被挤出卡片下边缘
    const maxH = Math.max(110, $('col-left').getBoundingClientRect().height - 12 - 190);
    const h = Math.max(110, Math.min(maxH, originPx + deltaPx));
    colLeft.style.setProperty('--source-h', Math.round(h) + 'px');
  });

  // 窗口变化时别让题面卡把译文挤没
  window.addEventListener('resize', () => {
    const cur = parseFloat(colLeft.style.getPropertyValue('--source-h'));
    if (Number.isNaN(cur)) return;
    const maxH = $('col-left').getBoundingClientRect().height - 12 - 190;
    if (cur > maxH) colLeft.style.setProperty('--source-h', Math.max(110, Math.round(maxH)) + 'px');
  });
}

function saveLayout() {
  try {
    localStorage.setItem('yiping.layout', JSON.stringify({
      leftPct: $('workspace').style.getPropertyValue('--left-pct'),
      sourceH: $('col-left').style.getPropertyValue('--source-h'),
    }));
  } catch (_) { /* 忽略 */ }
}

function restoreLayout() {
  try {
    const raw = localStorage.getItem('yiping.layout');
    if (!raw) return;
    const d = JSON.parse(raw);
    if (d.leftPct) $('workspace').style.setProperty('--left-pct', d.leftPct);
    if (d.sourceH) $('col-left').style.setProperty('--source-h', d.sourceH);
  } catch (_) { /* 忽略 */ }
}

/* ============================================================
   历史记录
   ============================================================ */

async function loadHistoryCount() {
  try {
    const res = await fetch('/api/sessions');
    const data = await res.json();
    $('history-count').textContent = data.count || 0;
    return data.sessions || [];
  } catch (_) {
    return [];
  }
}

async function openHistory() {
  const list = $('history-list');
  list.innerHTML = '<p class="setting-note">读取中…</p>';
  openOverlay('overlay-history');

  const sessions = await loadHistoryCount();
  if (!sessions.length) {
    list.innerHTML = `<div class="empty-state" style="height:auto;padding:30px 10px">
      <p class="empty-title">还没有记录</p>
      <p class="empty-sub">完成第一次批改后会自动存下来</p>
    </div>`;
    return;
  }

  list.innerHTML = sessions.map((s) => `
    <div class="hist-item" data-id="${esc(s.id)}">
      <div class="hist-score">${esc(String(s.score || 0))}</div>
      <div class="hist-main">
        <span class="hist-title">${esc(s.source_preview || '')}…</span>
        <span class="hist-meta">${esc(s.level_name || '')} · ${esc(fmtTime(s.created_at))} · ${esc(s.band || '')} 分档</span>
      </div>
      <button type="button" class="hist-del" data-del="${esc(s.id)}">删除</button>
    </div>`).join('');

  list.querySelectorAll('.hist-item').forEach((item) => {
    item.addEventListener('click', async (e) => {
      if (e.target.closest('.hist-del')) return;
      await loadSession(item.dataset.id);
    });
  });

  list.querySelectorAll('.hist-del').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      if (!confirm('删除这条记录？删了就找不回来了。')) return;
      await fetch(`/api/sessions/${btn.dataset.del}`, { method: 'DELETE' });
      btn.closest('.hist-item').remove();
      loadHistoryCount();
      if (state.session && state.session.id === btn.dataset.del) {
        state.session = null;
        $('review-empty').hidden = false;
        $('review-content').hidden = true;
      }
    });
  });
}

async function loadSession(id) {
  try {
    const res = await fetch(`/api/sessions/${id}`);
    const session = await res.json();
    if (!res.ok) throw new Error(session.error || '读取失败');

    state.session = session;
    $('source-text').value = session.source || '';
    $('translation').value = session.translation || '';
    updateSourceCount();
    updateWordCount();
    setLevel(session.level || 'cet6', false);

    renderResult(session);
    switchTab('review');
    closeOverlay('overlay-history');
  } catch (err) {
    toast(err.message || '读取失败', 'err');
  }
}

function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/* ============================================================
   汇总清单
   ============================================================ */

let summaryCache = null;

async function runSummary() {
  const body = $('summary-body');
  body.innerHTML = `<div class="empty-state" style="height:auto;padding:40px 10px">
    <p class="empty-title">正在归纳…</p>
    <p class="empty-sub" id="sum-timer">把最近几轮的批注合并同类项</p>
  </div>`;

  // 这一步要十几二十秒，给个走动的秒数，免得看起来像卡住
  let sec = 0;
  const timer = setInterval(() => {
    const el = $('sum-timer');
    if (el) el.textContent = `把最近几轮的批注合并同类项 · 已用 ${++sec} 秒`;
  }, 1000);

  try {
    const res = await fetch('/api/summary', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: currentMode() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '汇总失败');
    summaryCache = data;
    renderSummary(data);
  } catch (err) {
    body.innerHTML = `<div class="empty-state" style="height:auto;padding:40px 10px">
      <p class="empty-title" style="color:var(--red)">没能生成</p>
      <p class="empty-sub">${esc(err.message || '')}</p>
      <button type="button" class="btn-primary btn-sm" onclick="location.reload()">重试</button>
    </div>`;
  } finally {
    clearInterval(timer);
  }
}

function renderSummary(data) {
  const meta = data._meta || {};
  const blocks = [];

  if (data.profile) {
    blocks.push(`<div class="sum-block">
      <h4>学情诊断</h4>
      <p class="sum-profile">${esc(data.profile)}</p>
      <p class="setting-note" style="margin-top:8px">基于最近 ${esc(String(meta.count || ''))} 轮练习</p>
    </div>`);
  }

  if ((data.weak_points || []).length) {
    const items = data.weak_points.map((w) => `
      <div class="weak-item">
        <div class="weak-head">
          <strong>${esc(w.title || '')}</strong>
          ${w.count ? `<span class="freq">${esc(String(w.count))} 次</span>` : ''}
        </div>
        <p>${esc(w.detail || '')}</p>
        ${w.fix ? `<p class="fix">→ ${esc(w.fix)}</p>` : ''}
      </div>`).join('');
    blocks.push(`<div class="sum-block"><h4>反复出现的问题</h4>${items}</div>`);
  }

  if ((data.grammar_checklist || []).length) {
    const items = data.grammar_checklist.map((g) => `
      <li><b>${esc(g.point || '')}</b>　${esc(g.explain || '')}
        ${g.example ? `<br><span style="color:var(--ink-3)">${esc(g.example)}</span>` : ''}</li>`).join('');
    blocks.push(`<div class="sum-block"><h4>语法自查清单</h4><ul class="sum-list">${items}</ul></div>`);
  }

  if ((data.phrases || []).length) {
    const items = data.phrases.map((p) => `
      <div class="phrase">
        <span class="cn">${esc(p.cn || '')}${p.freq ? ` · 出现 ${esc(String(p.freq))} 次` : ''}</span>
        <span class="en">${esc(p.en || '')}</span>
        ${p.note ? `<span class="hint">${esc(p.note)}</span>` : ''}
      </div>`).join('');
    blocks.push(`<div class="sum-block"><h4>背诵词组</h4><div class="phrase-grid">${items}</div></div>`);
  }

  if ((data.action_plan || []).length) {
    const items = data.action_plan.map((a) => `<li>${esc(a)}</li>`).join('');
    blocks.push(`<div class="sum-block"><h4>下一步</h4><ol class="sum-list">${items}</ol></div>`);
  }

  if (!blocks.length) {
    blocks.push('<p class="setting-note">没有拿到有效内容，请重试。</p>');
  }
  $('summary-body').innerHTML = blocks.join('');
}

function summaryToMarkdown() {
  if (!summaryCache) return '';
  const d = summaryCache;
  const meta = d._meta || {};
  const lines = [`# 四六级翻译 · 阶段汇总清单`, '', `> 基于最近 ${meta.count || ''} 轮练习　${meta.generated_at || ''}`, ''];

  if (d.profile) lines.push('## 学情诊断', '', d.profile, '');
  if ((d.weak_points || []).length) {
    lines.push('## 反复出现的问题', '');
    d.weak_points.forEach((w) => {
      lines.push(`- **${w.title}**（${w.count || 0} 次）${w.detail || ''}`);
      if (w.fix) lines.push(`  - 改法：${w.fix}`);
    });
    lines.push('');
  }
  if ((d.grammar_checklist || []).length) {
    lines.push('## 语法自查清单', '');
    d.grammar_checklist.forEach((g) => lines.push(`- **${g.point}**：${g.explain}${g.example ? `　例：${g.example}` : ''}`));
    lines.push('');
  }
  if ((d.phrases || []).length) {
    lines.push('## 背诵词组', '');
    d.phrases.forEach((p) => lines.push(`- ${p.cn} → ${p.en}${p.note ? `（${p.note}）` : ''}`));
    lines.push('');
  }
  if ((d.action_plan || []).length) {
    lines.push('## 下一步', '');
    d.action_plan.forEach((a, i) => lines.push(`${i + 1}. ${a}`));
  }
  return lines.join('\n');
}

/* ============================================================
   设置
   ============================================================ */

async function loadHealth() {
  try {
    const res = await fetch('/api/health');
    state.health = await res.json();
    const h = state.health;

    $('key-status').textContent = h.key_configured
      ? `已配置：${h.key_masked}`
      : '尚未配置密钥，批改功能不可用';
    $('key-status').classList.toggle('warn', !h.key_configured);

    $('model-list').innerHTML = `
      <dt>图片识别</dt><dd>${esc(h.models.vision)}</dd>
      <dt>批改</dt><dd>${esc(h.models.review)}</dd>
      <dt>问答</dt><dd>${esc(h.models.chat)}</dd>`;
  } catch (_) {
    $('key-status').textContent = '无法连接后端';
    $('key-status').classList.add('warn');
  }
}

async function saveKey() {
  const input = $('key-input');
  const key = input.value.trim();
  if (!key) {
    toast('请填入密钥', 'err');
    return;
  }
  try {
    const res = await fetch('/api/key', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '保存失败');
    input.value = '';
    toast('密钥已保存到本机 .env', 'ok');
    loadHealth();
  } catch (err) {
    toast(err.message || '保存失败', 'err');
  }
}

/* ============================================================
   弹层
   ============================================================ */

function openOverlay(id) {
  $(id).hidden = false;
  document.body.style.overflow = 'hidden';
}

function closeOverlay(id) {
  $(id).hidden = true;
  document.body.style.overflow = '';
}

/* ============================================================
   级别
   ============================================================ */

function setLevel(level, persist = true) {
  state.settings.level = level;
  document.querySelectorAll('.level-switch button').forEach((b) => {
    b.classList.toggle('on', b.dataset.level === level);
  });
  if (persist) {
    fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level }),
    }).catch(() => {});
  }
}

/* 翻译 / 作文 两种批改模式：输入区文案、请求参数、结果标题都要跟着换 */
const MODE_TEXT = {
  translate: {
    step: '题面',
    hint: '导入图片或粘贴中文原文',
    placeholder: '把中文原文粘贴到这里，或从图片识别后在此校对…',
    inputLabel: '你的译文',
    inputPlaceholder: 'Write your translation here…',
    reviewed: '批注版译文',
    submit: '开始批改',
  },
  essay: {
    step: '作文题',
    hint: '粘贴英文题目与中文提纲',
    placeholder: '把作文题目、提纲粘贴到这里。例如：\nDirections: Write an essay on the importance of reading.\n1. 阅读的重要性\n2. 如何培养阅读习惯',
    inputLabel: '你的作文',
    inputPlaceholder: 'Write your essay here…',
    reviewed: '批注版作文',
    submit: '开始批改',
  },
};

function currentMode() {
  return state.settings.mode === 'essay' ? 'essay' : 'translate';
}

function setMode(mode, persist = true) {
  const m = mode === 'essay' ? 'essay' : 'translate';
  state.settings.mode = m;
  document.querySelectorAll('.mode-switch button').forEach((b) => {
    b.classList.toggle('on', b.dataset.mode === m);
  });

  const t = MODE_TEXT[m];
  const step = document.querySelector('#card-source .step');
  const title = document.querySelector('#card-source h2');
  if (step) step.textContent = '01';
  if (title) title.textContent = t.step;
  $('source-hint').textContent = t.hint;
  $('source-text').placeholder = t.placeholder;

  const writeTitle = document.querySelector('#card-write h2');
  if (writeTitle) writeTitle.textContent = t.inputLabel;
  $('translation').placeholder = t.inputPlaceholder;

  // 只能改按钮里那个 span。整块 textContent 赋值会把 .btn-spinner 一起冲掉，
  // 之后 setBusy 找不到 .btn-label 就抛错，点批改会像卡住一样没有任何反馈
  const reviewLabel = document.querySelector('#btn-review .btn-label');
  if (reviewLabel) reviewLabel.textContent = t.submit;

  document.body.classList.toggle('mode-essay', m === 'essay');

  if (persist) {
    fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: m }),
    }).catch(() => {});
  }
}

/* ============================================================
   事件绑定与初始化
   ============================================================ */

function bindEvents() {
  // 批改类型（翻译 / 作文）
  document.querySelectorAll('.mode-switch button').forEach((btn) => {
    btn.addEventListener('click', () => setMode(btn.dataset.mode));
  });

  // 级别
  document.querySelectorAll('.level-switch button').forEach((btn) => {
    btn.addEventListener('click', () => setLevel(btn.dataset.level));
  });

  // 字体
  const fontSel = $('font-select');
  fontSel.addEventListener('change', () => {
    state.settings.fontFamily = fontSel.value;
    applyEditorStyle();
    fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fontFamily: fontSel.value }),
    }).catch(() => {});
  });

  const stepSize = (delta) => {
    const next = Math.min(26, Math.max(13, (state.settings.fontSize || 17) + delta));
    state.settings.fontSize = next;
    applyEditorStyle();
    fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ fontSize: next }),
    }).catch(() => {});
  };
  $('font-smaller').addEventListener('click', () => stepSize(-1));
  $('font-bigger').addEventListener('click', () => stepSize(1));

  // 拼写检查开关
  $('spell-toggle').addEventListener('change', (e) => applySpellToggle(e.target.checked));

  // 图片
  const zone = $('dropzone');
  const fileInput = $('file-input');

  zone.addEventListener('click', () => fileInput.click());
  zone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener('change', () => {
    if (fileInput.files[0]) handleImage(fileInput.files[0]);
    fileInput.value = '';
  });

  ['dragenter', 'dragover'].forEach((evt) => {
    zone.addEventListener(evt, (e) => {
      e.preventDefault();
      zone.classList.add('dragging');
    });
  });
  ['dragleave', 'drop'].forEach((evt) => {
    zone.addEventListener(evt, (e) => {
      e.preventDefault();
      zone.classList.remove('dragging');
    });
  });
  zone.addEventListener('drop', (e) => {
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) handleImage(file);
  });

  // 粘贴截图（在整个页面上生效，方便边看题边粘）
  document.addEventListener('paste', (e) => {
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          handleImage(file);
          return;
        }
      }
    }
  });

  // 输入
  $('source-text').addEventListener('input', () => {
    updateSourceCount();
    saveDraft();
  });
  $('translation').addEventListener('input', () => {
    updateWordCount();
    saveDraft();
    syncMirror();
    scheduleSpell();
  });
  $('translation').addEventListener('scroll', syncMirrorScroll);

  // ---------- 段落自动首行缩进 ----------
  // textarea 没有段落概念，CSS text-indent 只作用于整块的第一行；
  // 而镜像层一旦自己缩进，换行位置就和输入层错开，拼写波浪线会整体错位。
  // 所以把缩进写进文本本身：两个全角空格，视觉上正好 2 字符宽。
  const INDENT = '\u3000\u3000';

  function withIndent(text) {
    if (!text) return text;
    return text.split('\n').map((line) => {
      if (!line.trim()) return '';                    // 空行清干净，不留全角空格
      if (/^[\s\u3000]/.test(line)) return line;      // 已有缩进就不重复加
      return INDENT + line;
    }).join('\n');
  }

  function insertAtCursor(ta, text) {
    const start = ta.selectionStart;
    const end = ta.selectionEnd;
    ta.setRangeText(text, start, end, 'end');
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }

  $('translation').addEventListener('keydown', (e) => {
    // Shift+Enter 保留原样换行，方便临时不分段
    if (e.key !== 'Enter' || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
    const ta = e.target;

    // 当前这一行本来就是空的（连续回车），新行也不再缩进，否则空行里会夹两枚全角空格
    const before = ta.value.slice(0, ta.selectionStart);
    const currentLine = before.slice(before.lastIndexOf('\n') + 1);

    e.preventDefault();
    insertAtCursor(ta, currentLine.trim() ? '\n' + INDENT : '\n');
  });

  // 空编辑器点进去就先摆好缩进，第一段不用等失焦才对齐
  $('translation').addEventListener('focus', (e) => {
    const ta = e.target;
    if (ta.value === '') {
      ta.value = INDENT;
      ta.setSelectionRange(INDENT.length, INDENT.length);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
  });

  $('translation').addEventListener('paste', (e) => {
    const text = e.clipboardData && e.clipboardData.getData('text/plain');
    if (!text) return;
    e.preventDefault();
    insertAtCursor(e.target, withIndent(text));
  });

  // 离开输入框时统一整理一遍：兜住第一段、上次保存的草稿、以及粘贴进来的残缺缩进
  $('translation').addEventListener('blur', (e) => {
    const ta = e.target;
    const fixed = withIndent(ta.value);
    if (fixed !== ta.value) {
      ta.value = fixed;
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
  });
  $('btn-clear-source').addEventListener('click', () => {
    $('source-text').value = '';
    updateSourceCount();
    saveDraft();
    $('source-text').focus();
  });

  // 批改
  $('btn-review').addEventListener('click', runReview);
  $('translation').addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      runReview();
    }
  });

  // 标签页
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => switchTab(tab.dataset.tab));
  });

  // 问答
  $('chat-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('chat-input');
    const q = input.value.trim();
    if (!q) return;
    input.value = '';
    sendQuestion(q);
  });
  $('chat-quick').addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (btn) sendQuestion(btn.textContent.trim());
  });

  // 弹层
  $('btn-history').addEventListener('click', openHistory);
  $('btn-summary').addEventListener('click', () => {
    if (!summaryCache) {
      $('summary-body').innerHTML = `<div class="empty-state" style="height:auto;padding:36px 10px">
        <p class="empty-title">把多轮练习汇成一张清单</p>
        <p class="empty-sub">我会找出你反复踩的坑，合并同类项，<br>按出现频次排成可打印的复习清单</p>
        <button type="button" class="btn-primary" id="btn-run-summary">生成汇总清单</button>
      </div>`;
    } else {
      renderSummary(summaryCache);
    }
    openOverlay('overlay-summary');
  });
  $('btn-settings').addEventListener('click', () => {
    loadHealth();
    openOverlay('overlay-settings');
  });

  document.addEventListener('click', (e) => {
    if (e.target.closest('[data-close]')) {
      const overlay = e.target.closest('.overlay');
      if (overlay) closeOverlay(overlay.id);
    }
    if (e.target.classList && e.target.classList.contains('overlay')) {
      closeOverlay(e.target.id);
    }
    if (e.target.id === 'btn-run-summary') runSummary();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      document.querySelectorAll('.overlay:not([hidden])').forEach((o) => closeOverlay(o.id));
    }
  });

  $('btn-save-key').addEventListener('click', saveKey);
  $('key-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') saveKey();
  });

  // ---------- 查词 ----------
  $('lookup-submit').addEventListener('click', () => doLookup(false));
  $('lookup-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      doLookup(false);
    }
    if (e.key === 'Escape') closeLookup();
  });

  // 本地词典结果里的「补充例句和搭配」
  $('lookup-panel').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-enrich]');
    if (btn && !btn.classList.contains('loading')) doLookup(true);
  });

  // 点空白处收起查词面板
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#lookup')) closeLookup();
  });

  // ---------- 折叠 ----------
  $('btn-collapse-source').addEventListener('click', (e) => {
    e.stopPropagation();
    toggleSource();
  });

  $('btn-collapse-right').addEventListener('click', () => setRightVisible(false));
  $('btn-show-right').addEventListener('click', () => setRightVisible(true));
  $('edge-handle').addEventListener('click', () => setRightVisible(true));

  // 分节折叠（委托，避免每次重渲染重复绑定）
  $('review-content').addEventListener('click', (e) => {
    const title = e.target.closest('.section-title');
    if (!title || e.target.closest('.mk')) return;
    title.closest('.section').classList.toggle('collapsed');
  });

  $('btn-copy-summary').addEventListener('click', async () => {
    const md = summaryToMarkdown();
    if (!md) {
      toast('先生成清单', 'err');
      return;
    }
    try {
      await navigator.clipboard.writeText(md);
      toast('已复制到剪贴板', 'ok');
    } catch (_) {
      toast('复制失败，请手动选择文本', 'err');
    }
  });

  $('btn-clear-all').addEventListener('click', async () => {
    if (!confirm('这会删除全部练习记录，无法恢复。确定吗？')) return;
    const sessions = await loadHistoryCount();
    for (const s of sessions) {
      await fetch(`/api/sessions/${s.id}`, { method: 'DELETE' });
    }
    state.session = null;
    summaryCache = null;
    $('review-empty').hidden = false;
    $('review-content').hidden = true;
    loadHistoryCount();
    toast('已清空', 'ok');
    closeOverlay('overlay-settings');
  });
}

async function init() {
  buildFontSelect();
  bindEvents();

  // 设置
  try {
    const res = await fetch('/api/settings');
    const s = await res.json();
    Object.assign(state.settings, s);
    $('font-select').value = state.settings.fontFamily;
    if (!$('font-select').value) $('font-select').value = 'Times New Roman';
    applyEditorStyle();
    setLevel(state.settings.level || 'cet6', false);
    setMode(state.settings.mode || 'translate', false);
  } catch (_) { /* 用默认值 */ }

  restoreDraft();
  updateSourceCount();
  updateWordCount();

  // 拼写检查：恢复开关状态，并把当前译文铺到镜像层上
  try {
    const saved = localStorage.getItem(SPELL_KEY);
    const on = saved === null ? true : saved === '1';
    $('spell-toggle').checked = on;
    state.spellOn = on;
    const st = $('spell-status');
    if (st) st.textContent = on ? '已开启。基于本地 2.2 万词词库，输入时实时检查' : '已关闭';
  } catch (_) { /* 忽略 */ }
  syncMirror();
  if (spellOn() && $('translation').value.trim()) runSpell();

  window.addEventListener('resize', syncMirror);

  // 恢复上次的折叠与尺寸
  restoreLayout();
  initSplitters();
  try {
    if (localStorage.getItem('yiping.sourceCollapsed') === '1') toggleSource(true);
    if (localStorage.getItem('yiping.rightCollapsed') === '1') setRightVisible(false);
  } catch (_) { /* 忽略 */ }

  await loadHealth();
  await loadHistoryCount();
}

init();
