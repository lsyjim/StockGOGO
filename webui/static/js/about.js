// 關於／授權：第三方元件授權標示（TradingView Lightweight Charts™ 授權要求的 NOTICE 與連結）
import { h, state } from './core.js';

export function init(root) {
  const sec = (title, tag, ...body) => h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '10px', lineHeight: 1.7 } },
    h('h3', { class: 'st' }, `${title} `, h('span', { class: 'tag' }, `// ${tag}`)), ...body);
  root.append(h('header', { class: 'ph' }, h('div', {}, h('div', { class: 'crumb' }, 'StockGOGO'), h('h1', {}, '關於／授權'))));
  root.append(
    sec('StockGOGO 科技藍介面', 'ABOUT',
      h('div', { class: 'sub' }, `版本 ${state.boot ? state.boot.version : ''}。本介面與舊版 tkinter 介面共用同一套分析模組與資料庫，所有分數、評級、訊號由既有模組計算。`),
      h('div', { class: 'note' }, '外部連結一律以系統瀏覽器開啟。')),
    sec('第三方元件', 'THIRD-PARTY NOTICES',
      h('div', {}, h('b', {}, 'TradingView Lightweight Charts™'), '　v4.2.3（K 線、副圖、資金曲線、回撤圖）'),
      h('pre', { class: 'notice' }, 'TradingView Lightweight Charts™\nCopyright (c) 2025 TradingView, Inc. https://www.tradingview.com/\n\nLicensed under the Apache License, Version 2.0.'),
      h('div', {}, '圖表技術由 ', h('a', { href: 'https://www.tradingview.com/' }, 'TradingView'),
        ' 提供；授權條款：', h('a', { href: 'https://www.apache.org/licenses/LICENSE-2.0' }, 'Apache License 2.0'),
        '（全文隨附於 webui/static/vendor/lightweight-charts/LICENSE）。'),
      h('div', { class: 'note' }, '原始碼：', h('a', { href: 'https://github.com/tradingview/lightweight-charts' }, 'github.com/tradingview/lightweight-charts'))));
}
export function show() {}
