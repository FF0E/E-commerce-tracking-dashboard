// Small SVG charts that follow the data-visualization rules used across this app: thin marks with a
// rounded data end, hairline grids, one accent hue, selective labels, a hover tooltip on every mark,
// and a table view for every chart so no value depends on hovering or on color alone.
import { el } from './common.js';

const SVG = 'http://www.w3.org/2000/svg';

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

// A bar whose data end is rounded (4px) and whose baseline end stays square.
function barPath(x, y, w, h, orientation) {
  const r = Math.min(4, w / 2, h / 2);
  if (h <= 0 || w <= 0) return '';
  if (orientation === 'vertical') {
    return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
  }
  return `M${x},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h - r} Q${x + w},${y + h} ${x + w - r},${y + h} H${x} Z`;
}

function niceMax(value) {
  if (value <= 0) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find(s => s * magnitude >= value / 4) * magnitude;
  return Math.ceil(value / step) * step;
}

function frame(container, title) {
  const tooltip = el('div', { class: 'tooltip', hidden: true });
  const holder = el('div', { class: 'chart' }, tooltip);
  const tableHolder = el('div', { class: 'table-view', hidden: true });
  const toggle = el('button', { type: 'button', class: 'link view-toggle', text: 'Show table' });
  toggle.addEventListener('click', () => {
    tableHolder.hidden = !tableHolder.hidden;
    toggle.textContent = tableHolder.hidden ? 'Show table' : 'Hide table';
  });
  container.replaceChildren(holder, el('div', { class: 'actions' }, toggle), tableHolder);
  return { holder, tooltip, tableHolder, title };
}

function showTip(f, event, lines) {
  f.tooltip.replaceChildren(...lines.map((line, i) => i === 0 ? el('div', {}, el('strong', { text: line })) : el('div', { class: 'muted', text: line })));
  f.tooltip.hidden = false;
  const box = f.holder.getBoundingClientRect();
  const x = Math.min(event.clientX - box.left + 12, box.width - f.tooltip.offsetWidth - 4);
  f.tooltip.style.left = Math.max(0, x) + 'px';
  f.tooltip.style.top = (event.clientY - box.top - 40) + 'px';
}

function table(f, headers, rows) {
  f.tableHolder.replaceChildren(el('table', {}, el('thead', {}, el('tr', {}, headers.map((h, i) => el('th', { class: i ? 'num' : '', text: h })))),
    el('tbody', {}, rows.map(r => el('tr', {}, r.map((v, i) => el('td', { class: i ? 'num' : '', text: v })))))));
}

// Columns over time, one series. The selected column is in the accent; the rest are de-emphasized.
export function columnChart(container, data, { format, tickFormat, selected, onSelect, valueName }) {
  const f = frame(container);
  const width = Math.max(320, container.clientWidth || 640);
  const height = 220, left = 46, right = 8, top = 22, bottom = 26;
  const plotW = width - left - right, plotH = height - top - bottom;
  const max = niceMax(Math.max(...data.map(d => d.value)));
  const slot = plotW / data.length;
  const barW = Math.min(24, Math.max(2, slot - 2));
  const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': `${valueName} by day` });
  for (let i = 0; i <= 4; i += 1) {
    const y = top + plotH - (plotH * i) / 4;
    chart.append(svg('line', { class: i === 0 ? 'baseline' : 'gridline', x1: left, x2: width - right, y1: y, y2: y }));
    chart.append(svg('text', { class: 'tick', x: left - 6, y: y + 4, 'text-anchor': 'end' }, tickFormat((max * i) / 4)));
  }
  data.forEach((d, i) => {
    const h = (d.value / max) * plotH;
    const x = left + i * slot + (slot - barW) / 2;
    const isSelected = d.key === selected;
    const bar = svg('path', { class: 'bar' + (isSelected ? '' : ' muted'), d: barPath(x, top + plotH - h, barW, h, 'vertical') });
    const hit = svg('rect', { class: 'hit', x: left + i * slot, y: top, width: slot, height: plotH, tabindex: 0,
      'aria-label': `${d.label}: ${format(d.value)}` });
    const tip = e => { bar.classList.add('hover'); showTip(f, e, [format(d.value), d.label + (d.detail ? ' · ' + d.detail : '')]); };
    hit.addEventListener('pointermove', tip);
    hit.addEventListener('focus', e => { const r = hit.getBoundingClientRect(); tip({ clientX: r.left + r.width / 2, clientY: r.top + 40 }); });
    hit.addEventListener('pointerleave', () => { bar.classList.remove('hover'); f.tooltip.hidden = true; });
    hit.addEventListener('blur', () => { bar.classList.remove('hover'); f.tooltip.hidden = true; });
    if (onSelect) {
      hit.addEventListener('click', () => onSelect(d.key));
      hit.addEventListener('keydown', e => { if (e.key === 'Enter') onSelect(d.key); });
    }
    chart.append(bar, hit);
    if (isSelected) chart.append(svg('text', { class: 'value-label', x: x + barW / 2, y: top + plotH - h - 6, 'text-anchor': 'middle' }, format(d.value)));
    if (i % 7 === (data.length - 1) % 7) chart.append(svg('text', { class: 'tick', x: x + barW / 2, y: height - 8, 'text-anchor': 'middle' }, d.short));
  });
  f.holder.append(chart);
  table(f, ['Day', valueName], data.map(d => [d.label, format(d.value)]));
}

// Ranked horizontal bars in one hue: compare magnitudes across named categories.
export function rankedBars(container, data, { format, href, valueName, emptyText }) {
  const f = frame(container);
  if (!data.length) { f.holder.append(el('div', { class: 'empty', text: emptyText || 'No data for this day.' })); return; }
  const width = Math.max(320, container.clientWidth || 480);
  const rowH = 28, barH = 16, labelW = Math.min(150, width * 0.34), valueW = 74;
  const height = data.length * rowH + 4;
  const max = Math.max(...data.map(d => d.value)) || 1;
  const plotW = width - labelW - valueW;
  const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': valueName });
  chart.append(svg('line', { class: 'baseline', x1: labelW, x2: labelW, y1: 0, y2: height }));
  data.forEach((d, i) => {
    const y = i * rowH + (rowH - barH) / 2;
    const w = Math.max(1, (d.value / max) * plotW);
    const link = href ? svg('a', { href: href(d) }) : svg('g');
    const hit = svg('rect', { class: 'hit', x: 0, y: i * rowH, width, height: rowH });
    const bar = svg('path', { class: 'bar', d: barPath(labelW, y, w, barH, 'horizontal') });
    link.append(svg('text', { class: 'label', x: labelW - 8, y: y + barH - 3, 'text-anchor': 'end' }, d.label.length > 22 ? d.label.slice(0, 21) + '…' : d.label),
      bar, svg('text', { class: 'value-label', x: labelW + w + 6, y: y + barH - 3 }, format(d.value)), hit);
    hit.addEventListener('pointermove', e => { bar.classList.add('hover'); showTip(f, e, [format(d.value), d.label + (d.detail ? ' · ' + d.detail : '')]); });
    hit.addEventListener('pointerleave', () => { bar.classList.remove('hover'); f.tooltip.hidden = true; });
    chart.append(link);
  });
  f.holder.append(chart);
  table(f, ['Name', valueName], data.map(d => [d.label, format(d.value)]));
}

// One whole split into parts (at most six): a tall segmented bar with the share printed where it fits,
// a 2px surface gap between blocks, and a legend of names in block order.
export function segmentedBar(container, parts, { colors, onFill, format, href }) {
  const f = frame(container);
  const total = parts.reduce((s, p) => s + p.value, 0);
  if (!total) { f.holder.append(el('div', { class: 'empty', text: 'No orders on this day.' })); return; }
  const width = Math.max(320, container.clientWidth || 480), height = 28;
  const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Orders by status' });
  f.holder.append(chart);
  let x = 0;
  const visible = parts.filter(p => p.value > 0);
  visible.forEach((p, i) => {
    const gap = i < visible.length - 1 ? 2 : 0;
    const w = (p.value / total) * width - gap;
    const share = Math.round((p.value / total) * 100) + '%';
    const link = href ? svg('a', { href: href(p) }) : svg('g');
    const block = svg('rect', { x, y: 0, width: Math.max(0, w), height, rx: 4, fill: colors[p.key] });
    link.append(block);
    const label = svg('text', { class: 'seg-label', x: x + 8, y: 19, fill: onFill[p.key] }, share);
    link.append(label);
    chart.append(link);
    if (label.getComputedTextLength() + 16 > w) label.remove();  // a label that does not fit is not drawn
    block.addEventListener('pointermove', e => showTip(f, e, [format(p.value) + ' (' + share + ')', p.label]));
    block.addEventListener('pointerleave', () => { f.tooltip.hidden = true; });
    x += w + gap;
  });
  f.holder.append(el('div', { class: 'legend' }, visible.map(p => el('span', {}, el('span', { class: 'swatch', style: { background: colors[p.key] } }), p.label))));
  table(f, ['Status', 'Orders', 'Share'], visible.map(p => [p.label, format(p.value), Math.round((p.value / total) * 100) + '%']));
}

// Several series over the same periods: 2px lines, end labels, a legend, and a crosshair tooltip
// that lists every series at the hovered period.
export function lineChart(container, periods, series, { format, tickFormat, valueName }) {
  const f = frame(container);
  const width = Math.max(360, container.clientWidth || 640);
  const height = 260, left = 56, right = 92, top = 16, bottom = 28;
  const plotW = width - left - right, plotH = height - top - bottom;
  const max = niceMax(Math.max(...series.flatMap(s => s.values)));
  const xAt = i => left + (periods.length === 1 ? plotW / 2 : (plotW * i) / (periods.length - 1));
  const yAt = v => top + plotH - (v / max) * plotH;
  const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': valueName });
  for (let i = 0; i <= 4; i += 1) {
    const y = top + plotH - (plotH * i) / 4;
    chart.append(svg('line', { class: i === 0 ? 'baseline' : 'gridline', x1: left, x2: left + plotW, y1: y, y2: y }));
    chart.append(svg('text', { class: 'tick', x: left - 6, y: y + 4, 'text-anchor': 'end' }, tickFormat((max * i) / 4)));
  }
  periods.forEach((p, i) => chart.append(svg('text', { class: 'tick', x: xAt(i), y: height - 8, 'text-anchor': 'middle' }, p)));
  for (const s of series) {
    chart.append(svg('path', { class: 'line', stroke: s.color, d: s.values.map((v, i) => `${i ? 'L' : 'M'}${xAt(i)},${yAt(v)}`).join(' ') }));
    const last = s.values.length - 1;
    chart.append(svg('circle', { class: 'dot', cx: xAt(last), cy: yAt(s.values[last]), r: 4, fill: s.color }));
  }
  // End labels in text ink. Labels that would overlap are pushed apart (14px apart at least) and,
  // if that runs past the baseline, the whole column moves up so every series keeps its name.
  const ends = series.map(s => ({ s, y: yAt(s.values[s.values.length - 1]) })).sort((a, b) => a.y - b.y);
  ends.forEach((end, i) => { if (i) end.y = Math.max(end.y, ends[i - 1].y + 14); });
  const overflow = ends.length ? ends[ends.length - 1].y - (top + plotH) : 0;
  if (overflow > 0) ends.forEach(end => { end.y -= overflow; });
  for (const end of ends) chart.append(svg('text', { class: 'label', x: left + plotW + 10, y: end.y + 4 }, end.s.name));
  const cross = svg('line', { class: 'crosshair', y1: top, y2: top + plotH, visibility: 'hidden' });
  const hit = svg('rect', { class: 'hit', x: left, y: top, width: plotW, height: plotH });
  chart.append(cross, hit);
  hit.addEventListener('pointermove', e => {
    const box = chart.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * width;
    const i = Math.max(0, Math.min(periods.length - 1, Math.round(((px - left) / plotW) * (periods.length - 1))));
    cross.setAttribute('x1', xAt(i)); cross.setAttribute('x2', xAt(i)); cross.setAttribute('visibility', 'visible');
    f.tooltip.replaceChildren(el('div', { class: 'muted', text: periods[i] }),
      ...series.map(s => el('div', {}, el('span', { class: 'key', style: { background: s.color } }), el('strong', { text: format(s.values[i]) }), ' ' + s.name)));
    f.tooltip.hidden = false;
    const hb = f.holder.getBoundingClientRect();
    f.tooltip.style.left = Math.min(e.clientX - hb.left + 14, hb.width - f.tooltip.offsetWidth - 4) + 'px';
    f.tooltip.style.top = '8px';
  });
  hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); f.tooltip.hidden = true; });
  f.holder.append(chart, el('div', { class: 'legend' }, series.map(s => el('span', {}, el('span', { class: 'swatch line', style: { background: s.color } }), s.name))));
  table(f, ['Period', ...series.map(s => s.name)], periods.map((p, i) => [p, ...series.map(s => format(s.values[i]))]));
}

// The categorical slot colors for the current light or dark mode, read from the stylesheet.
export function seriesColors() {
  const style = getComputedStyle(document.documentElement);
  return [1, 2, 3, 4].map(i => style.getPropertyValue('--series-' + i).trim());
}
