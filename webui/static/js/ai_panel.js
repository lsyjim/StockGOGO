// AI 判讀面板（總覽精簡版 / 報告完整版）——流程沿用 ai_interpreter，結果只顯示與存檔
import { h, call, waitJob, toast, confirmBox, esc, mdToHtml, ICONS } from './core.js';
import { info, withInfo } from './help.js';

let _config = null;
async function config() { return (_config ||= await call('ai_config')); }

export function createAIPanel(root, { variant = 'full' } = {}) {
  const S = { symbol: null, ready: false, busy: false, jobId: null, provider: 'claude', model: '', mode: 'full',
              web: true, useHistory: true, history: [], status: {} };
  const compact = variant === 'compact';

  const statusEl = h('span', { style: { fontSize: '12px', color: '#7F9BC2' } }, '讀取中…');
  const provBox = h('div', { role: 'radiogroup', 'aria-label': 'AI 來源', style: { display: 'flex', gap: '6px' } });
  const modelSel = h('select', { class: 'in', 'aria-label': '模型' });
  const modeSel = h('select', { class: 'in', 'aria-label': '模式' });
  const webChk = h('input', { type: 'checkbox' });
  const histChk = h('input', { type: 'checkbox', checked: true });
  const histLabel = h('span', {}, '帶入歷史比較');
  const webNote = h('span', {}, '允許網路查詢（約 1–3 分鐘）');
  const startBtn = h('button', { class: 'btnp' }, '開始判讀');
  const cancelBtn = h('button', { class: 'btn hidden' }, '取消判讀');
  const out = h('div', { class: 'ai-out' });
  const qInput = h('input', { class: compact ? '' : 'in', placeholder: compact ? '追問：停損設在這裡合理嗎？（留空＝直接判讀）' : '例如：停損設在這裡合理嗎？', 'aria-label': '追問 AI' });
  const histSel = h('select', { class: 'in', 'aria-label': '歷史判讀' });
  const chipMode = h('button', { class: 'chip', title: '切換判讀模式' });
  const chipWeb = h('button', { class: 'chip', title: '切換是否允許網路查詢' });
  const chipHist = h('button', { class: 'chip', title: '切換是否帶入歷史比較' });
  [chipMode, chipWeb, chipHist].forEach(c => { c.style.cursor = 'pointer'; });

  root.classList.add('cy', 'accent');
  root.setAttribute('aria-label', 'AI 判讀');
  root.style.display = 'flex'; root.style.flexDirection = 'column'; root.style.gap = '12px';

  const head = h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px' } },
    compact ? h('span', { html: ICONS.spark, style: { lineHeight: 0 } }) : null,
    h('h3', { class: `st ${compact ? '' : 'lg'}`, style: { marginRight: 'auto' } }, 'AI 判讀 ', h('span', { class: 'tag' }, '// AI ANALYST')),
    statusEl);
  root.append(head);

  if (compact) {
    modelSel.style.height = '34px'; modelSel.style.fontSize = '12px'; modelSel.style.marginLeft = 'auto';
    modelSel.style.color = '#B9CCE8'; modelSel.style.background = 'transparent';
    provBox.append(modelSel);
    root.append(provBox, h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '6px', alignItems: 'center' } }, chipMode, chipWeb, chipHist, info('ai.mode', 'AI 模式')), out,
      h('label', { class: 'askbox' }, qInput, h('button', { 'aria-label': '送出', html: ICONS.send, onclick: () => start() })),
      h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center' } }, cancelBtn,
        h('span', { class: 'note', style: { marginLeft: 'auto' } }, '完整面板與歷史判讀在「完整報告」')));
  } else {
    root.append(provBox,
      h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(2,minmax(0,1fr))', gap: '8px' } },
        h('label', { class: 'lb' }, withInfo('模型', 'ai.provider'), modelSel), h('label', { class: 'lb' }, withInfo('模式', 'ai.mode'), modeSel)),
      h('label', { class: 'chk' }, webChk, webNote, info('ai.web', '網路搜尋')),
      h('label', { class: 'chk' }, histChk, histLabel, info('ai.history', '納入區間變化')),
      h('div', { style: { display: 'flex', gap: '8px' } }, startBtn, cancelBtn),
      out,
      h('label', { class: 'lb' }, '補充問題', qInput),
      h('label', { class: 'lb' }, '歷史判讀', histSel));
  }

  // ── 事件 ──
  startBtn.onclick = () => start();
  cancelBtn.onclick = () => { if (S.jobId) call('job_cancel', S.jobId).catch(() => {}); };
  // 只有按「送出／開始判讀」才開始：Enter（含中文輸入法選字的 Enter）一律不觸發判讀
  qInput.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });
  modelSel.onchange = () => { S.model = modelSel.value; };
  modeSel.onchange = () => { S.mode = modeSel.value; renderChips(); };
  webChk.onchange = () => { S.web = webChk.checked; call('ai_set_web', S.web).catch(() => {}); renderChips(); };
  histChk.onchange = () => { S.useHistory = histChk.checked; renderChips(); };
  chipMode.onclick = async () => {
    const cfg = await config(); const keys = cfg.modes.map(m => m.key);
    S.mode = keys[(keys.indexOf(S.mode) + 1) % keys.length]; modeSel.value = S.mode; renderChips();
  };
  chipWeb.onclick = () => { S.web = !S.web; webChk.checked = S.web; call('ai_set_web', S.web).catch(() => {}); renderChips(); };
  chipHist.onclick = () => { S.useHistory = !S.useHistory; histChk.checked = S.useHistory; renderChips(); };
  histSel.onchange = () => {
    const r = S.history[Number(histSel.value)];
    if (r) showResult({ text: r.response, sources: r.sources, conclusion: r.conclusion,
      meta: { provider_label: r.provider_label, model: r.model, mode_label: r.mode_label, elapsed: r.elapsed,
              created_at: r.created_at, web: r.web, gap: r.gap, question: r.question,
              outdated: r.outdated, snapshot_version: r.snapshot_version } }, true);
  };

  function renderProviders(cfg) {
    provBox.querySelectorAll('button[role=radio]').forEach(b => b.remove());
    for (const [key, p] of Object.entries(cfg.providers)) {
      const on = key === S.provider;
      const b = h('button', { role: 'radio', 'aria-checked': String(on), style: {
        height: compact ? '34px' : '40px', padding: '0 14px', flex: compact ? null : '1', borderRadius: '2px', cursor: 'pointer',
        fontSize: compact ? '12px' : '14px', border: `1px solid ${on ? '#38E1FF' : '#1B4C8A'}`,
        background: on ? '#0B3A75' : 'transparent', color: on ? '#fff' : '#B9CCE8', fontWeight: on ? '600' : '400' },
        onclick: () => { if (S.busy) return; S.provider = key; S.model = ''; renderProviders(cfg); renderModels(cfg); checkStatus(); } }, p.label);
      provBox.insertBefore(b, compact ? modelSel : null);
    }
  }
  function renderModels(cfg) {
    const p = cfg.providers[S.provider] || { models: [] };
    modelSel.innerHTML = '';
    const models = p.models.length ? p.models : [''];
    models.forEach(m => modelSel.append(h('option', { value: m }, m || '（CLI 預設）')));
    S.model = S.model && models.includes(S.model) ? S.model : (p.default_model || models[0]);
    modelSel.value = S.model;
  }
  function renderChips() {
    const label = (_config?.modes.find(m => m.key === S.mode) || {}).label || S.mode;
    chipMode.textContent = label;
    chipWeb.textContent = S.web ? '含網路查詢' : '不含網路查詢';
    chipWeb.style.opacity = S.web ? 1 : .55;
    chipHist.textContent = S.useHistory ? (S.prevText || '帶入歷史比較') : '不帶歷史比較';
    chipHist.style.opacity = S.useHistory ? 1 : .55;
    histLabel.textContent = `帶入歷史比較${S.prevText ? `（${S.prevText.replace('對比 ', '')}）` : ''}`;
  }
  async function checkStatus(force = false) {
    statusEl.textContent = '檢查中…';
    try {
      const st = await call('ai_status', S.provider, force);
      S.status[S.provider] = st;
      const lab = _config.providers[S.provider].label;
      statusEl.textContent = `${lab} ${st.label}`;
      statusEl.style.color = st.status === 'READY' ? '#7F9BC2' : '#FBBF24';
      statusEl.title = st.status === 'READY' ? '' : '新介面尚無 AI 登入畫面，請到舊介面 AI 判讀完成登入';
      if (st.web && !st.web.ok) { webChk.disabled = true; webNote.textContent = `此來源網路查詢已停用：${st.web.reason}`; }
      else { webChk.disabled = false; webNote.textContent = '允許網路查詢（約 1–3 分鐘）'; }
    } catch (e) { statusEl.textContent = '狀態未知'; }
  }

  function placeholder(msg) {
    out.innerHTML = '';
    out.append(h('div', { class: 'muted' }, msg));
  }
  function setBusy(b) {
    S.busy = b;
    startBtn.disabled = b; cancelBtn.classList.toggle('hidden', !b);
    root.querySelectorAll('button[role=radio]').forEach(x => { x.disabled = b; });
  }

  function showResult(res, fromHistory = false) {
    const m = res.meta || {};
    out.innerHTML = '';
    out.append(h('div', { style: { display: 'flex', justifyContent: 'space-between', gap: '10px', fontSize: '12px', color: '#7F9BC2' } },
      h('span', {}, `${fromHistory ? '[歷史] ' : ''}${m.provider_label || ''} · ${m.model || 'CLI 預設'} · ${m.mode_label || ''}` +
        (m.elapsed != null ? ` · ${Math.round(m.elapsed)} 秒` : '') + (m.web != null ? ` · 網路查詢${m.web ? '有' : '無'}` : '')),
      h('span', {}, (m.created_at || '').slice(5, 16).replace('-', '/'))));
    if (fromHistory && m.outdated) out.append(h('div', { class: 'chip warn', style: { alignSelf: 'flex-start' },
      title: m.snapshot_version ? `判讀時使用快照 v${m.snapshot_version}，之後報告已重新產生` : '這筆判讀早於共用報告快照機制' },
      '根據舊版報告'));
    else if (!fromHistory && m.snapshot_stamp) out.append(h('div', { class: 'note' }, `依據報告：${m.snapshot_stamp} · v${m.snapshot_version}`));
    const uEl = usageLine(m.usage, m.prompt_chars, fromHistory);
    if (uEl) out.append(uEl);
    if (m.question) out.append(h('div', { class: 'sub' }, h('b', { style: { color: '#5FE6FF' } }, '補充問題　'), m.question));
    if (res.conclusion) out.append(h('div', {}, h('b', { style: { color: '#5FE6FF' } }, compact ? '結論　' : '一句話結論'), compact ? '' : h('br'), res.conclusion));
    if (!compact && m.period_change) {
      out.append(h('div', {}, h('b', { style: { color: '#5FE6FF' } }, '區間發生了什麼（程式計算）'),
        h('div', { class: 'md', html: mdToHtml(m.period_change) })));
    }
    if (m.web_note) out.append(h('div', { style: { color: '#FBBF24', fontSize: '12px' } }, `網路查詢未啟用：${m.web_note}`));
    const body = h('div', { class: 'md', html: mdToHtml(res.text || '') });
    if (compact) { body.style.maxHeight = '260px'; body.style.overflow = 'auto'; }
    out.append(body);
    if (res.sources && res.sources.length) {
      const src = h('div', { style: { fontSize: '12px', color: '#7F9BC2' } }, compact ? '來源：' : h('b', { style: { color: '#5FE6FF' } }, '網路查到的來源'), compact ? '' : h('br'));
      res.sources.forEach((s, i) => {
        if (i) src.append('、');
        src.append(h('a', { href: s.url || '#', target: '_blank', rel: 'noopener' }, `${s.source || s.title || '來源'} · ${s.date || '日期不明'}`));
      });
      out.append(src);
    }
    if (res.saved === false) out.append(h('div', { style: { color: '#FBBF24', fontSize: '12px' } }, `判讀結果存檔失敗：${res.save_error || ''}`));
  }

  function usageLine(u, promptChars, fromHistory) {
    if (fromHistory) return null;          // 歷史紀錄（舊介面資料表）沒有存 token 用量
    const box = h('div', { class: 'ai-usage', style: { display: 'flex', flexWrap: 'wrap', gap: '4px 14px', fontSize: '12px',
      color: '#B9CCE8', padding: '8px 10px', border: '1px solid #1B4C8A', background: 'rgba(11,58,117,.25)' } });
    const it = (k, v) => h('span', {}, h('span', { style: { color: '#7F9BC2' } }, `${k} `), h('span', { class: 'mono' }, v));
    const n = v => (v == null ? '—' : Number(v).toLocaleString('en-US'));
    if (!u) {
      box.append(it('Token', 'CLI 未回報用量'), it('提示字數', n(promptChars)));
      return box;
    }
    if (u.input_tokens != null || u.output_tokens != null) {
      box.append(it('輸入', n(u.input_tokens)));
      if (u.cache_read_tokens) box.append(it('快取讀取', n(u.cache_read_tokens)));
      if (u.cache_write_tokens) box.append(it('快取寫入', n(u.cache_write_tokens)));
      box.append(it('輸出', n(u.output_tokens)));
    }
    box.append(it('合計 Token', n(u.total_tokens)));
    const cost = u.cost_usd != null ? `US$${Number(u.cost_usd).toFixed(u.cost_usd < 0.01 ? 4 : 3)}` : '—';
    box.append(h('span', { title: u.cost_note || '' }, h('span', { style: { color: '#7F9BC2' } }, '預估成本 '),
      h('b', { class: 'mono', style: { color: u.cost_usd != null ? '#5FE6FF' : '#7F9BC2' } }, cost)));
    if (u.cost_note) box.append(h('span', { style: { color: '#7F9BC2', flexBasis: '100%' } }, u.cost_note));
    return box;
  }

  async function loadHistory() {
    if (compact || !S.symbol) return;
    try {
      S.history = await call('ai_history', S.symbol);
      histSel.innerHTML = '';
      histSel.append(h('option', { value: '' }, S.history.length ? `共 ${S.history.length} 筆（選擇以檢視）` : '尚無歷史判讀'));
      S.history.forEach((r, i) => histSel.append(h('option', { value: i },
        `${(r.created_at || '').slice(5, 16).replace('-', '/')} · ${r.provider_label} · ${r.mode_label}${r.question ? ' · 追問' : ''}`)));
    } catch { /* ignore */ }
  }

  async function start(providerOverride) {
    if (S.busy) return;
    if (!S.symbol) return toast('請先選擇股票', 'warn');
    if (!S.ready) return toast('分析完成後才能進行 AI 判讀（請稍候分析結束）', 'warn');
    if (providerOverride) { S.provider = providerOverride; S.model = ''; renderProviders(_config); renderModels(_config); }
    setBusy(true);
    placeholder('準備中…');
    const t0 = Date.now();
    const tick = setInterval(() => { statusEl.textContent = `判讀中…已等待 ${Math.round((Date.now() - t0) / 1000)} 秒`; }, 1000);
    try {
      const jobId = await call('start_ai', S.symbol, S.provider, S.model, S.mode, qInput.value.trim(), S.web, S.useHistory);
      S.jobId = jobId;
      const res = await waitJob(jobId, { onProgress: s => { if (s.message) placeholder(s.message); } });
      if (!res.ok) {
        placeholder('');
        out.innerHTML = `<div style="color:#FF8A8A;white-space:pre-wrap">${esc(res.message)}</div>`;
        if (res.kind === 'quota' && await confirmBox('額度用盡', `${res.message}\n\n要改用 ${res.other_label} 判讀嗎？`, `改用 ${res.other_label}`)) {
          clearInterval(tick); setBusy(false); return start(res.other_provider);
        }
      } else {
        showResult(res);
        qInput.value = '';
        loadHistory();
      }
    } catch (e) {
      if (e.cancelled) placeholder('已取消');
      else { out.innerHTML = `<div style="color:#FF8A8A;white-space:pre-wrap">${esc(e.message)}</div>`; }
    } finally {
      clearInterval(tick);
      S.jobId = null;
      setBusy(false);
      checkStatus();
    }
  }

  (async () => {
    try {
      const cfg = await config();
      S.provider = cfg.provider; S.model = cfg.model || ''; S.mode = cfg.mode; S.web = cfg.web_enabled;
      webChk.checked = S.web;
      modeSel.innerHTML = '';
      cfg.modes.forEach(m => modeSel.append(h('option', { value: m.key }, m.label)));
      modeSel.value = S.mode;
      renderProviders(cfg); renderModels(cfg); renderChips(); checkStatus();
    } catch (e) { statusEl.textContent = `AI 設定讀取失敗：${e.message}`; }
  })();
  placeholder('選擇股票並完成分析後即可開始判讀。');

  return {
    async setSymbol(sym, ready) {
      const changed = sym !== S.symbol;
      S.symbol = sym; S.ready = !!ready;
      if (changed) {
        S.prevText = '';
        placeholder(ready ? '可開始判讀。' : '分析中，完成後即可判讀…');
        try {
          const pv = await call('ai_previous', sym);
          S.prevText = pv && pv.date ? `對比 ${pv.date.slice(5).replace('-', '/')} 上次看法` : '';
        } catch { S.prevText = ''; }
        renderChips();
        loadHistory();
      } else if (ready && out.textContent.includes('分析中')) placeholder('可開始判讀。');
    },
    setReady(r) { S.ready = r; if (r && out.textContent.includes('分析中')) placeholder('可開始判讀。'); },
    get busy() { return S.busy; },
  };
}
