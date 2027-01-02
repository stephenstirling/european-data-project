// European Data Project — dashboard logic.
//
// Panels are built from what the API sends: the figure AND its context (what
// it measures, what it doesn't, source, cadence). No chart or copy lives here,
// so a caveat can never drift out of sync with the number it belongs to.
// To change a panel, edit PANELS in api/main.py.

const API = '';

// --------------------------------------------------------------- consent ---
// Analytics are opt-in and load nothing until accepted. The Consent Mode
// defaults in index.html run first and deny everything; this module loads
// gtag.js only on an explicit accept, then flips analytics_storage.
//
// Do Not Track and Global Privacy Control are honoured as a decline without
// asking. A visitor who has already said "don't track me" at browser level
// should not be made to say it again, and asking anyway is the kind of thing
// that makes consent banners worthless.
const Consent = {
  KEY: 'edp-analytics-consent',

  configured() {
    const id = window.EDP_GA_ID;
    return typeof id === 'string' && /^G-[A-Z0-9]+$/i.test(id);
  },

  stored() {
    try { return localStorage.getItem(this.KEY); } catch (e) { return null; }
  },

  save(value) {
    try { localStorage.setItem(this.KEY, value); } catch (e) { /* storage blocked */ }
  },

  signalsDecline() {
    return navigator.doNotTrack === '1'
        || window.doNotTrack === '1'
        || navigator.msDoNotTrack === '1'
        || navigator.globalPrivacyControl === true;
  },

  load() {
    if (!this.configured() || window.__edpGaLoaded) return;
    window.__edpGaLoaded = true;
    const id = window.EDP_GA_ID;
    const s = document.createElement('script');
    s.async = true;
    s.src = `https://www.googletagmanager.com/gtag/js?id=${encodeURIComponent(id)}`;
    document.head.appendChild(s);
    gtag('js', new Date());
    // anonymize_ip is the GA4 default and cannot be turned off, but being
    // explicit documents the intent for whoever reads this next.
    gtag('config', id, { anonymize_ip: true });
  },

  accept() {
    this.save('granted');
    gtag('consent', 'update', { analytics_storage: 'granted' });
    this.load();
    this.hide();
  },

  decline() {
    this.save('denied');
    gtag('consent', 'update', { analytics_storage: 'denied' });
    this.hide();
  },

  hide() {
    const el = document.getElementById('consent');
    if (el) el.hidden = true;
  },

  init() {
    const el = document.getElementById('consent');
    if (el) {
      el.querySelector('#consent-accept').addEventListener('click', () => this.accept());
      el.querySelector('#consent-decline').addEventListener('click', () => this.decline());
    }
    if (!this.configured()) return;            // analytics not set up at all
    if (this.signalsDecline()) { this.save('denied'); return; }

    const choice = this.stored();
    if (choice === 'granted') {
      gtag('consent', 'update', { analytics_storage: 'granted' });
      this.load();
    } else if (choice !== 'denied' && el) {
      el.hidden = false;                        // no choice yet: ask
    }
  },
};

// ---------------------------------------------------------------- theme ---
// The charts are rendered server-side, so flipping the theme means asking the
// API for new figures — CSS alone can't recolour a Plotly SVG that Python
// already drew. The DOM attribute is set pre-paint by an inline script in
// index.html; this module owns changes to it from here on.
const Theme = {
  current() {
    return document.documentElement.getAttribute('data-theme') || 'dark';
  },
  set(next) {
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('edp-theme', next); } catch (e) { /* storage blocked */ }
    const btn = document.getElementById('theme-toggle');
    const label = document.getElementById('theme-state');
    if (label) label.textContent = next;
    if (btn) btn.setAttribute('aria-pressed', String(next === 'light'));
  },
  toggle() {
    this.set(this.current() === 'dark' ? 'light' : 'dark');
    // Re-request figures in the new palette — only for the visible tab.
    Router.rerenderVisible();
  },
  init() {
    this.set(this.current());
    const btn = document.getElementById('theme-toggle');
    if (btn) btn.addEventListener('click', () => this.toggle());

    // Dark is the default for everyone. The OS preference is deliberately
    // NOT followed — light is available, but only if the reader asks for it.
  },
};

// Charts are interactive: hover gives a unified multi-series readout, drag
// zooms, double-click resets, and clicking a legend entry toggles that series.
// Drag-zoom and double-click-reset work with no toolbar at all, but nobody
// discovers them — so a trimmed toolbar appears on hover to make the same
// actions visible. Buttons are chosen rather than filtered, so a future Plotly
// version can't quietly add one.
// Touch devices have no hover state, so Plotly renders the modebar
// permanently — where it sits on top of the legend and the plot line. The
// buttons are also unusable without a pointer, and the gestures they duplicate
// (pinch, drag) already work by touch. So: pointer devices get the toolbar,
// touch devices don't.
const HAS_HOVER = window.matchMedia
  && window.matchMedia('(hover: hover) and (pointer: fine)').matches;

// Buttons that do what dragging does (see "charts by keyboard" below).
const ARROWS = {
  left: ['Move left', -1, 0, 'M700 150 300 500 700 850Z'],
  right: ['Move right', 1, 0, 'M300 150 700 500 300 850Z'],
  up: ['Move up', 0, 1, 'M150 700 500 300 850 700Z'],
  down: ['Move down', 0, -1, 'M150 300 500 700 850 300Z'],
};

const PLOTLY_CONFIG = {
  responsive: true,
  displaylogo: false,
  displayModeBar: HAS_HOVER ? 'hover' : false,
  modeBarButtons: [['zoomIn2d', 'zoomOut2d', moveButton('left'), moveButton('right'), 'autoScale2d', 'toImage']],
  scrollZoom: false,          // would hijack page scrolling over a chart
  doubleClick: 'reset',
  toImageButtonOptions: { format: 'png', scale: 2, filename: 'european-data-project' },
  staticPlot: false,
};

// The corridor map: a zoom-and-pan toolbar in place of the chart default,
// plus two preset views. Label sets swap when the view is zoomed in far enough
// (short names and codes cannot be read as full names at close range, and full
// names would collide at the wide view), so the figure carries both and this
// shows one.
const MAP_CONFIG = {
  ...PLOTLY_CONFIG,
  modeBarButtons: [['zoomIn2d', 'zoomOut2d', 'resetScale2d', 'toImage']],
};

// ------------------------------------------------- charts by keyboard ---
// Plotly draws its toolbar and legend for a mouse only. These helpers make
// both work from the keyboard, give every drag a button that does the same
// thing, and keep axis ticks and other loose text out of the reading order:
// the chart's label and its data table say it better.

// Shift an axis range by a quarter of its width. Dates are handled as times.
function shiftRange(axis, by) {
  const isDate = axis.type === 'date';
  const [a, b] = axis.range.map(v => (isDate ? new Date(String(v).replace(' ', 'T') + (/T| /.test(v) ? 'Z' : '')).getTime() : Number(v)));
  const d = (b - a) * by;
  return [a + d, b + d].map(v => (isDate ? new Date(v).toISOString().replace('T', ' ').replace('Z', '') : v));
}

function moveChart(gd, dx, dy) {
  const fl = gd._fullLayout;
  const change = {};
  if (dx && fl.xaxis) change['xaxis.range'] = shiftRange(fl.xaxis, dx * 0.25);
  if (dy && fl.yaxis) change['yaxis.range'] = shiftRange(fl.yaxis, dy * 0.25);
  return Plotly.relayout(gd, change);
}

function moveButton(dir) {
  const [title, dx, dy, path] = ARROWS[dir];
  return { name: title, title, icon: { width: 1000, height: 1000, path }, click: gd => moveChart(gd, dx, dy) };
}

function legendEntries(gd) {
  return [...gd.querySelectorAll('.legend .legendtoggle')];
}

function toggleSeries(gd, index) {
  const t = gd._fullData[index];
  if (!t) return;
  // Grouped traces (a line and its points, say) switch together, as on click.
  const group = t.legendgroup;
  const on = t.visible === true;
  const which = gd._fullData.filter(d => (group ? d.legendgroup === group : d.index === index)).map(d => d.index);
  Plotly.restyle(gd, { visible: on ? 'legendonly' : true }, which);
}

// WCAG 1.4.13: a hover label must stay while the pointer is on it, and Escape
// must close it. Plotly does neither, but it asks these handlers first.
function keepHoverLabel(gd) {
  if (gd._keepsHover) return;
  gd._keepsHover = true;
  const onLabel = e => !!e && e.clientX != null
    && [...gd.querySelectorAll('.hoverlayer .hovertext, .hoverlayer .legend')].some(l => {
      const r = l.getBoundingClientRect();
      return r.width > 0 && e.clientX >= r.left - 6 && e.clientX <= r.right + 6
        && e.clientY >= r.top - 6 && e.clientY <= r.bottom + 6;
    });
  gd.on('plotly_beforehover', e => !onLabel(e));
  // A label can stick out past the plot. Leaving the plot over it is not leaving.
  let held = false;
  gd.addEventListener('mouseout', e => {
    if (onLabel(e)) { held = true; e.stopPropagation(); }
  }, true);
  document.addEventListener('mousemove', e => {
    if (!held || onLabel(e)) return;
    held = false;
    if (!gd.contains(e.target) || !e.target.closest('.draglayer')) Plotly.Fx.unhover(gd);
  });
}
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  document.querySelectorAll('.block:not([hidden]) .js-plotly-plot').forEach(gd => {
    if (gd.querySelector('.hoverlayer *')) Plotly.Fx.unhover(gd);
  });
});

function makeChartAccessible(gd) {
  keepHoverLabel(gd);
  gd.querySelectorAll('.main-svg > g:not(.infolayer), .infolayer > g:not(.legend), .hoverlayer')
    .forEach(g => g.setAttribute('aria-hidden', 'true'));
  gd.querySelectorAll('.modebar-btn').forEach(b => {
    if (b.dataset.a11y) return;
    b.dataset.a11y = '1';
    b.setAttribute('role', 'button');
    b.setAttribute('tabindex', '0');
    b.setAttribute('aria-label', b.getAttribute('data-title') || 'Chart tool');
    b.addEventListener('keydown', e => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      e.preventDefault();
      b.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    });
  });
  legendEntries(gd).forEach((r, i) => {
    const d = r.__data__ && (Array.isArray(r.__data__) ? r.__data__[0] : r.__data__);
    const trace = d && d.trace;
    if (!trace) return;
    const label = r.parentNode.querySelector('text');
    if (label) label.setAttribute('aria-hidden', 'true');
    r.setAttribute('role', 'button');
    r.setAttribute('tabindex', '0');
    r.setAttribute('aria-pressed', String(trace.visible === true));
    r.setAttribute('aria-label', `Show ${label ? (label.getAttribute('data-unformatted') || label.textContent).replace(/<[^>]+>/g, ' ') : trace.name}`);
    r.onkeydown = e => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      e.preventDefault();
      gd._refocusLegend = i;      // the legend is redrawn, so focus is put back
      toggleSeries(gd, trace.index);
    };
  });
  // Keep the toolbar off the legend: below it if the two would overlap.
  gd.style.removeProperty('--modebar-top');
  const tools = gd.querySelector('.modebar-group');
  if (tools) {
    const all = [...gd.querySelectorAll('.modebar-group')].map(m => m.getBoundingClientRect());
    const left = Math.min(...all.map(m => m.left)), bottom = Math.max(...all.map(m => m.bottom));
    const rows = legendEntries(gd).map(r => r.getBoundingClientRect()).filter(r => r.right > left);
    const hit = rows.some(r => r.top < bottom) ? rows : [];
    if (hit.length) {
      const top = gd.getBoundingClientRect().top;
      gd.style.setProperty('--modebar-top', `${Math.round(Math.max(...hit.map(r => r.bottom)) - top + 2)}px`);
    }
  }
  if (gd._refocusLegend != null) {
    const again = legendEntries(gd)[gd._refocusLegend];
    gd._refocusLegend = null;
    if (again) again.focus();
  }
}

// The figures behind a chart, as a real table. It is the chart's text
// alternative, so it is loaded into the page rather than left as a download.
const TABLE_MAX_ROWS = 400;
const COLUMN_NAMES = { period_start: 'Period', plotted_value: 'Plotted value', country_code: 'Code',
                       x_value: 'x', y_value: 'y' };
// Text from the API goes through this before it is put into the page. Some of
// it, such as news headlines, was written by other sites.
const esc = v => String(v).replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
// Only ordinary web links are followed.
const safeUrl = u => (/^https?:\/\//i.test(u || '') ? esc(u) : '');

function setupDataTable(el, name, title) {
  const box = el.querySelector('.panel-table');
  if (!box) return;
  box.addEventListener('toggle', async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = '1';
    const out = box.querySelector('.panel-table-body');
    out.innerHTML = '<p>Loading the figures&hellip;</p>';
    try {
      const d = await getJSON(`/api/export/${encodeURIComponent(name)}?format=json`);
      const used = d.columns.filter(c => d.data.some(r => r[c] !== null && r[c] !== undefined && r[c] !== ''));
      // A column that says the same on every row is said once, above the table.
      const fixed = d.data.length < 2 ? [] : used.filter(c => ['series', 'country', 'unit'].includes(c)
        && d.data.every(r => r[c] === d.data[0][c]));
      const cols = used.filter(c => !fixed.includes(c));
      const rows = d.data.slice().sort((a, b) =>
        String(b.period_start || '').localeCompare(String(a.period_start || '')));
      const shown = rows.slice(0, TABLE_MAX_ROWS);
      const head = c => COLUMN_NAMES[c] || (c[0].toUpperCase() + c.slice(1).replace(/_/g, ' '));
      const cell = (c, v) => (v === null || v === undefined ? ''
        : c === 'period_start' ? String(v).slice(0, 10)
        : typeof v === 'number' ? v.toLocaleString(undefined, { maximumFractionDigits: 2 })
        : c === 'series' ? esc(v).replace(/_/g, ' ') : esc(v));
      out.innerHTML = !shown.length ? '<p>There are no figures for this period.</p>' : `
        ${fixed.length ? `<p>${fixed.map(c => `${head(c)}: ${cell(c, d.data[0][c])}`).join('. ')}.</p>` : ''}
        <div class="panel-table-scroll" tabindex="0" role="region" aria-label="${esc(title)}: figures">
          <table><caption class="sr-only">${esc(title)}, newest first</caption>
            <thead><tr>${cols.map(c => `<th scope="col">${head(c)}</th>`).join('')}</tr></thead>
            <tbody>${shown.map(r => `<tr>${cols.map(c =>
              `<td${typeof r[c] === 'number' ? ' class="num"' : c === 'period_start' ? ' class="date"' : ''}>${cell(c, r[c])}</td>`).join('')}</tr>`).join('')}</tbody>
          </table>
        </div>
        <p>${rows.length > shown.length
          ? `The newest ${shown.length.toLocaleString()} of ${rows.length.toLocaleString()} rows. The CSV download has them all.`
          : `${rows.length.toLocaleString()} rows, newest first.`} ${(d.notes || []).map(esc).join(' ')}</p>`;
    } catch (err) {
      delete box.dataset.loaded;
      out.innerHTML = '<p>The figures could not be loaded. Close this and open it again to retry.</p>';
      console.error(err);
    }
  });
}

function setupMapViews(chartEl, views) {
  const bar = document.createElement('div');
  bar.className = 'map-views';
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Map view');
  const presets = [['corridor', 'Full corridor'], ['balkans', 'Balkans']];
  // The map keeps its aspect (countries never stretch), so a view only fills
  // the panel when the panel has the same shape. Size the chart to the view:
  // wide enough screens would otherwise leave empty bands either side.
  const show = async (id) => {
    const v = views[id];
    const want = chartEl.clientWidth * Math.abs(v.y[1] - v.y[0]) / Math.abs(v.x[1] - v.x[0]);
    const h = Math.round(Math.min(Math.max(want, 430), Math.max(430, window.innerHeight * 0.85)));
    chartEl.style.height = h + 'px';
    await Plotly.Plots.resize(chartEl);
    await Plotly.relayout(chartEl, { 'xaxis.range': v.x, 'yaxis.range': v.y });
  };
  const buttons = {};
  for (const [id, label] of presets) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.addEventListener('click', () => show(id));
    buttons[id] = b;
    bar.appendChild(b);
  }
  // Moving around a zoomed map without dragging it.
  for (const dir of ['left', 'right', 'up', 'down']) {
    const [title, dx, dy] = ARROWS[dir];
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'map-move';
    b.setAttribute('aria-label', title);
    b.innerHTML = `<svg viewBox="0 0 1000 1000" aria-hidden="true" focusable="false"><path d="${ARROWS[dir][3]}"/></svg>`;
    b.addEventListener('click', () => moveChart(chartEl, dx, dy));
    bar.appendChild(b);
  }
  chartEl.parentNode.insertBefore(bar, chartEl);

  const base = [], detail = [];
  chartEl.data.forEach((t, i) => {
    if (t.meta === 'detail') detail.push(i);
    else if (t.meta === 'base') base.push(i);
  });
  let zoomedIn = null;
  let hiresAdded = false;
  const sync = () => {
    const r = chartEl._fullLayout.xaxis.range;
    const span = Math.abs(r[1] - r[0]);
    const close = span <= views.detail_span;
    // The sharper basemap (a few MB) is only fetched once someone zooms in.
    if (!hiresAdded && views.hires && span < Math.abs(views.corridor.x[1] - views.corridor.x[0]) * 0.8) {
      hiresAdded = true;
      Plotly.relayout(chartEl, { images: [...(chartEl.layout.images || []), views.hires] });
    }
    if (close !== zoomedIn) {
      zoomedIn = close;
      Plotly.restyle(chartEl, { visible: close }, detail);
      Plotly.restyle(chartEl, { visible: !close }, base);
    }
    const near = (id) => Math.abs(span - Math.abs(views[id].x[1] - views[id].x[0])) < 6;
    for (const [id] of presets) buttons[id].setAttribute('aria-pressed', near(id) ? 'true' : 'false');
  };
  chartEl.on('plotly_relayout', sync);
  show('corridor');

}

// Moving dashes along the corridor and a pulse on points with live data, on
// every layout including the phone one. Plotly redraws its SVG on every pan
// or zoom, so the classes go back on after each draw. CSS leaves both still
// under prefers-reduced-motion. A border point leads to its daily flow chart.
function setupMapMotion(chartEl) {
  const tagMotion = () => {
    const groups = chartEl.querySelectorAll('.scatterlayer .trace');
    chartEl._fullData.forEach((t, i) => {
      const g = groups[i];
      if (!g) return;
      if (t.meta === 'flowanim') g.classList.add('edp-flow');
      if (t.meta === 'pulse') g.classList.add('edp-pulse');
    });
  };
  tagMotion();
  chartEl.on('plotly_afterplot', tagMotion);

  // Anything that moves for more than five seconds needs a way to stop it.
  let bar = chartEl.parentNode.querySelector('.map-views');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'map-views';
    chartEl.parentNode.insertBefore(bar, chartEl);
  }
  const pause = document.createElement('button');
  pause.type = 'button';
  pause.className = 'map-pause';
  const setPaused = on => {
    chartEl.classList.toggle('motion-off', on);
    pause.textContent = on ? 'Play animation' : 'Pause animation';
  };
  setPaused(document.documentElement.dataset.motion === 'off');
  pause.addEventListener('click', () => {
    const off = !chartEl.classList.contains('motion-off');
    document.documentElement.dataset.motion = off ? 'off' : 'on';   // kept when the theme redraws the map
    setPaused(off);
  });
  bar.appendChild(pause);

  // A border point on the map leads to its daily flow chart below.
  chartEl.on('plotly_click', (ev) => {
    const p = ev && ev.points && ev.points[0];
    if (p && p.data && p.data.meta === 'readings') {
      const target = document.querySelector('[data-panel="gas_route_flows"]');
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  });
}


const FEED_TITLES = {
  ukraine: 'Latest reports',
  accession: 'Accession milestones',
  canada_eu: 'Canada\u2013EU milestones',
  conflict: 'Latest reports',
  cyber: 'Reported incidents',
  defense: 'Latest reports',
  elections: 'Next votes',
  election_results: 'Recent national votes',
};

// Requests take turns, a few at a time. Clicking quickly through the sections
// used to send dozens at once, and the server refuses one visitor that many.
// Whatever is on screen goes first, so nobody waits for charts they left.
const Requests = {
  MAX: 6,
  RETRY_MS: [800, 2000, 5000],
  BUSY: [429, 502, 503, 504],
  active: 0,
  waiting: [],

  // `el` is the panel or list the data is for; without one it always counts as
  // on screen.
  slot(el) {
    return new Promise(go => {
      this.waiting.push({ go, el });
      this.next();
    });
  },

  next() {
    if (this.active >= this.MAX || !this.waiting.length) return;
    const onScreen = this.waiting.findIndex(w => !w.el || !w.el.closest('[hidden]'));
    const pick = Math.max(onScreen, 0);
    this.active += 1;
    this.waiting.splice(pick, 1)[0].go();
  },

  done() {
    this.active -= 1;
    this.next();
  },
};

async function getJSON(path, el) {
  for (let attempt = 0; ; attempt += 1) {
    let problem;
    let retry = true;
    await Requests.slot(el);
    try {
      const res = await fetch(`${API}${path}`);
      if (res.ok) return await res.json();
      problem = new Error(`${path} -> ${res.status}`);
      retry = Requests.BUSY.includes(res.status);
    } catch (err) {
      problem = err;
    } finally {
      Requests.done();
    }
    // A busy server or a dropped connection is worth another try; a 404 is not.
    if (!retry || attempt >= Requests.RETRY_MS.length) throw problem;
    await new Promise(r => setTimeout(r, Requests.RETRY_MS[attempt] * (0.75 + Math.random() / 2)));
  }
}

// Bundled flag PNGs in web/flags/, not emoji: emoji flags render as bare
// letter pairs on Windows, and Kosovo has no emoji flag at all since XK is a
// user-assigned code. Aliases mirror FLAG_ALIASES in api/charts.py.
const FLAG_ALIASES = { EL: 'gr', UK: 'gb', EU: 'eu', EU27_2020: 'eu',
                        EA: 'eu', EA19: 'eu', EA20: 'eu' };

function flagImg(code, label) {
  if (!code) return '';
  const stem = FLAG_ALIASES[code.toUpperCase()] || code.toLowerCase();
  if (!/^[a-z]{2}$/.test(stem)) return '';
  // alt is empty and aria-hidden set: the country code sits next to it as
  // text, so announcing the flag twice would just be noise.
  return `<img class="flag" src="/flags/${stem}.png?v=2" alt="" aria-hidden="true"
                width="18" height="13" loading="lazy">`;
}
// Hide a flag that fails to load. A listener, because the security policy
// blocks inline handlers. Image errors don't bubble, hence the capture.
document.addEventListener('error', e => {
  if (e.target instanceof HTMLImageElement && e.target.classList.contains('flag')) e.target.style.display = 'none';
}, true);

const nf = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });

function fmtValue(v) {
  if (v === null || v === undefined) return '—';
  if (Math.abs(v) >= 1_000_000) return (v / 1_000_000).toFixed(2) + 'M';
  if (Math.abs(v) >= 10_000) return (v / 1000).toFixed(1) + 'k';
  if (Math.abs(v) < 1) return v.toFixed(3);
  return nf.format(v);
}

// A bare date ("2026-08-01") is parsed by JS as UTC midnight, which west of
// Greenwich is the previous evening: August data was labelled "Jul" and a
// 5 Oct story "Oct 04" for every US visitor. Format bare dates in UTC so they
// read as the calendar day they are; real timestamps stay in local time.
const BARE_DATE = /^\d{4}-\d{2}-\d{2}$/;
// Day-only values (a bare date, or a timestamp at exactly midnight UTC, which
// is how day-dated events are stored) are shown in UTC, so a vote on 29
// November never reads as 28 November for a visitor west of Greenwich.
const UTC_MIDNIGHT = /T00:00(:00(\.0+)?)?(Z|[+-]00:?00)$/;
function dateOpts(d, opts) {
  const s = String(d);
  return BARE_DATE.test(s) || UTC_MIDNIGHT.test(s) ? { ...opts, timeZone: 'UTC' } : opts;
}

function fmtDay(d) {
  // The year is added only when it is not the current one.
  const year = new Date(d).getUTCFullYear() !== new Date().getUTCFullYear() ? { year: 'numeric' } : {};
  return new Date(d).toLocaleDateString(undefined, dateOpts(d, { day: '2-digit', month: 'short', ...year }));
}

function fmtPeriod(d) {
  return new Date(d).toLocaleDateString(undefined, dateOpts(d, { month: 'short', year: 'numeric' }));
}

// ---------------------------------------------------------------- clock ---
function startClock() {
  const el = document.getElementById('clock');
  const tick = () => {
    el.textContent = new Date().toLocaleTimeString(undefined, { hour12: false });
  };
  tick();
  setInterval(tick, 1000);
}

// --------------------------------------------------------------- ticker ---
async function renderTicker() {
  const el = document.getElementById('ticker');
  const fetchEl = document.getElementById('last-fetch');
  try {
    const [stats, summary] = await Promise.all([
      getJSON('/api/stats'),
      getJSON('/api/summary'),
    ]);

    el.innerHTML = stats.map(s => {
      const hasValue = s.value !== null && s.value !== undefined;
      const delta = s.change_pct === null || s.change_pct === undefined
        ? ''
        : `<span class="tick-delta ${esc(s.direction)}">${s.change_pct >= 0 ? '+' : ''}${s.change_pct.toFixed(1)}%</span>`;
      // Each figure opens the section it comes from.
      const tab = document.querySelector(`.rail-link[data-accent="${s.category}"]`);
      const [open, close] = tab
        ? [`<a class="tick" href="${esc(tab.getAttribute('href'))}" data-section="${esc(s.category)}" data-key="${esc(s.key)}">`, '</a>']
        : [`<div class="tick" data-key="${esc(s.key)}">`, '</div>'];
      return `
        ${open}
          <div class="tick-label">${esc(s.label)}</div>
          <div class="tick-row">
            <span class="tick-value${hasValue ? '' : ' na'}">${hasValue ? fmtValue(s.value) : 'no data'}</span>
            ${delta}
          </div>
          <div class="tick-meta">${esc(s.source)}${s.period ? ' · ' + fmtPeriod(s.period) : ''}</div>
        ${close}`;
    }).join('');

    fetchEl.textContent = summary.last_fetch
      ? 'fetched ' + new Date(summary.last_fetch).toLocaleString(undefined,
          { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false })
      : 'no data yet';
  } catch (err) {
    el.innerHTML = '<div class="ticker-empty">Headline figures are unavailable right now.</div>';
    console.error(err);
  }
}

// ---------------------------------------------------------------- panel ---
// Latest reading at each border point, drawn under the corridor map: the
// numbers a phone cannot fit on the map itself. Everything shown comes from the
// API; a missing reading is greyed out and says so rather than showing zero.
function gasReadingsHTML(rows) {
  const spark = vals => {
    if (!vals || vals.length < 2) return '';
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const span = (hi - lo) || 1;
    const pts = vals.map((v, i) =>
      `${(i / (vals.length - 1) * 100).toFixed(1)},${(22 - (v - lo) / span * 20).toFixed(1)}`).join(' ');
    return `<svg class="gas-spark" viewBox="0 0 100 24" preserveAspectRatio="none"
              aria-hidden="true" focusable="false"><polyline points="${pts}"/></svg>`;
  };
  const cards = rows.map(r => {
    if (r.flow == null) {
      return `<div class="gas-card none"><div class="gas-card-name">${esc(r.label)}</div>
        <div class="gas-card-val">&mdash;<span> GWh/day</span></div>
        <div class="gas-card-meta">No telemetry</div></div>`;
    }
    const pct = r.cap ? Math.min(100, Math.round(r.flow / r.cap * 100)) : null;
    return `<div class="gas-card">
      <div class="gas-card-name">${esc(r.label)}</div>
      <div class="gas-card-route">${esc(r.route)}</div>
      <div class="gas-card-val">${Math.round(r.flow)}<span> GWh/day</span></div>
      ${pct == null ? '' : `<div class="gas-card-meta">Capacity ${Math.round(r.cap)} GWh/day &middot; ${pct}% in use</div>
        <div class="gas-bar" role="img" aria-label="${pct}% of capacity in use"><i style="width:${pct}%"></i></div>`}
      ${spark(r.series)}
      <div class="gas-card-meta">Gas day ${esc(r.date)}${r.series && r.series.length > 1 ? ' &middot; last 30 days' : ''}</div>
    </div>`;
  }).join('');
  return `<div class="gas-readings">${cards}</div>`;
}

// ----------------------------------------------------- tags and download ---
// The four ideas the legend defines. The words shown on a panel's badge and in
// its tooltip are read from the legend itself (#how-to-read), so a definition
// is written once and cannot differ between the legend and the panels.
const TAG_LABELS = { minimum: 'verified minimum', estimate: 'estimate', media: 'media attention' };

function tagsHTML(tags) {
  return (tags || []).filter(t => TAG_LABELS[t]).map(t => {
    const dd = document.querySelector(`#how-to-read [data-tag="${t}"] dd`);
    const tip = dd ? dd.textContent.trim() : '';
    return `<button type="button" class="tag tag-${t}" data-legend="${t}" title="${tip.replace(/"/g, '&quot;')}">${TAG_LABELS[t]}</button>`;
  }).join('');
}

// The source line, with any web address in it made a link.
function sourceHTML(source) {
  return esc(source || '').replace(/https:\/\/[\w./-]+/g,
    (u) => `<a href="${u}" target="_blank" rel="noopener">${u.replace(/^https:\/\/|\/$/g, '')}</a>`);
}

function downloadHTML(panel, title) {
  const base = `${API}/api/export/${encodeURIComponent(panel)}`;
  return `<details class="panel-dl">
    <summary aria-label="Download the data behind ${esc(title)}">Download</summary>
    <div class="panel-dl-menu">
      <a href="${base}?format=csv" download>CSV</a>
      <a href="${base}?format=json" download>JSON</a>
      <p>Each file names the source, when it last updated and the caveat, then lists the figures behind the chart.</p>
    </div>
  </details>`;
}

// Tag buttons jump to the legend and mark the matching definition; menus close
// on an outside click or Escape.
document.addEventListener('click', e => {
  const tag = e.target.closest && e.target.closest('.tag[data-legend]');
  if (tag) {
    const legend = document.getElementById('how-to-read');
    if (legend) {
      legend.open = true;
      legend.scrollIntoView({ behavior: 'smooth', block: 'start' });
      legend.querySelectorAll('[data-tag]').forEach(el =>
        el.classList.toggle('mark', el.dataset.tag === tag.dataset.legend));
    }
  }
  document.querySelectorAll('.panel-dl[open]').forEach(d => {
    if (!d.contains(e.target)) d.removeAttribute('open');
  });
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') document.querySelectorAll('.panel-dl[open]').forEach(d => {
    d.removeAttribute('open');
    const s = d.querySelector('summary'); if (s) s.focus();
  });
});

// ---------------------------------------------------------- data health ---
// Strip under the ticker, built from /api/health/summary (fetch_log plus each
// panel's own freshness window). Amber when anything is stale; click for the
// per-source list.
function ago(iso) {
  if (!iso) return 'never';
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 2) return 'just now';
  if (mins < 90) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 48) return `${hrs} h ago`;
  return `${Math.round(hrs / 24)} days ago`;
}

const HEALTH_LABELS = { ok: 'current', stale: 'stale', error: 'not updating', idle: 'not running',
                         empty: 'no data', inactive: 'not configured' };

async function renderHealth() {
  const root = document.getElementById('health');
  if (!root) return;
  const bar = document.getElementById('health-toggle');
  const list = document.getElementById('health-list');
  const main = document.getElementById('health-main');
  const sub = document.getElementById('health-sub');
  try {
    const h = await getJSON('/api/health/summary');
    root.dataset.state = h.stale_count ? 'stale' : 'ok';
    const when = h.last_refresh ? new Date(h.last_refresh) : null;
    // A phone has room for one line, so it gets the shorter wording.
    main.innerHTML = when
      ? `<span class="wide-only">Last data refresh</span><span class="phone-only">Updated</span> ${ago(h.last_refresh)}`
      : 'No data refresh yet';
    main.title = when ? when.toLocaleString() : '';
    const live = h.source_count - h.inactive_count;
    sub.innerHTML = h.stale_count
      ? `${h.stale_count} <span class="wide-only">of ${live} </span>${h.stale_count === 1 ? '<span class="wide-only">sources</span><span class="phone-only">source</span>' : 'sources'} stale`
      : `All <span class="wide-only">${live} </span>sources current`;
    list.innerHTML = `
      <table class="health-table">
        <caption class="sr-only">Data sources, their status and last successful fetch</caption>
        <thead><tr><th scope="col">Source</th><th scope="col">Status</th>
          <th scope="col">Last successful fetch</th><th scope="col">Newest data</th></tr></thead>
        <tbody>${h.sources.map(s => `
          <tr class="${s.state}">
            <th scope="row">${esc(s.label)}</th>
            <td><span class="panel-flag ${s.state === 'ok' ? 'ok' : (s.state === 'stale' || s.state === 'idle' ? 'stale' : s.state === 'error' ? 'error' : 'inactive')}">${HEALTH_LABELS[s.state] || esc(s.state)}</span></td>
            <td>${s.last_success ? `${ago(s.last_success)}<span class="health-abs"> · ${new Date(s.last_success).toLocaleString(undefined, { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false })}</span>` : '&mdash;'}</td>
            <td>${s.newest_data ? fmtDay(s.newest_data) : '&mdash;'}</td>
          </tr>
          ${s.note && s.state !== 'inactive' ? `<tr class="health-note ${s.state}"><td colspan="4">${esc(s.note)}${
            s.affected_panels.length ? ' Affects: ' + esc(s.affected_panels.join('; ')) + '.' : ''}</td></tr>` : ''}`).join('')}
        </tbody>
      </table>
      <p class="health-foot">A source is stale when its fetcher is failing or idle, or when its newest data is older than that series&rsquo;s own schedule allows. Annual series are not flagged for being a few months old. Sources that are not set up are listed but not counted. Updated ${ago(h.generated_at)}; the fetcher runs about every 30 minutes.</p>`;
  } catch (err) {
    root.dataset.state = 'stale';
    main.textContent = 'Data health unavailable';
    sub.textContent = 'could not reach the data store';
    list.innerHTML = '';
    console.error(err);
  }
}

function initHealth() {
  const bar = document.getElementById('health-toggle');
  const list = document.getElementById('health-list');
  if (!bar) return;
  bar.addEventListener('click', () => {
    const open = bar.getAttribute('aria-expanded') === 'true';
    bar.setAttribute('aria-expanded', open ? 'false' : 'true');
    list.hidden = open;
  });
  renderHealth();
  setInterval(renderHealth, 5 * 60 * 1000);   // API responses are cached for 5 minutes
}

async function renderPanel(el) {
  const name = el.dataset.panel;
  try {
    // The corridor map has no room for text labels on a phone, so it asks for
    // a compact figure and leans on the readings cards below it instead.
    const compact = el.hasAttribute('data-responsive-map')
      && window.matchMedia('(max-width: 640px)').matches;
    const fig = await getJSON(`/api/chart/${name}?theme=${Theme.current()}${compact ? '&compact=1' : ''}`, el);
    const c = fig.context || {};
    const f = fig.freshness || {};

    // Only flag when something is actually off. A badge on every panel would
    // stop carrying information.
    const FLAG_LABELS = { stale: 'stale', error: 'not updating',
                           empty: 'no data', inactive: 'not configured' };
    const flagged = f.state && f.state !== 'ok';
    const flag = flagged
      ? `<span class="panel-flag ${f.state}" title="${f.state === 'stale'
          ? 'Newer data should exist by now, or its fetcher is failing.'
          : f.state === 'error' ? 'The last fetch from this source failed; the chart shows the last good data.'
          : ''}">${FLAG_LABELS[f.state] || f.state}</span>`
      : '';
    const freshnote = flagged && f.note
      ? `<p class="panel-freshnote ${esc(f.state)}">${esc(f.note)}${
            f.last_success ? ` Last successful fetch ${fmtDay(f.last_success)}.` : ''}</p>`
      : '';

    el.innerHTML = `
      <div class="panel-head${flagged ? ' flagged' : ''}">
        <div class="panel-title-row"><h3 class="panel-title">${esc(c.title || name)}</h3>${flag}${tagsHTML(c.tags)}</div>
        <span class="panel-head-r">
          <span class="panel-src">${sourceHTML(c.source)}</span>
          ${c.downloadable ? downloadHTML(name, c.title || name) : ''}
        </span>
      </div>
      <div class="panel-chart"></div>
      ${Array.isArray(c.readings) ? gasReadingsHTML(c.readings) : ''}
      ${c.downloadable ? `<details class="panel-table"><summary>Show data as a table<span class="sr-only">: ${esc(c.title || name)}</span></summary><div class="panel-table-body" aria-live="polite"></div></details>` : ''}
      <div class="panel-context">
        ${freshnote}
        ${c.measures ? `<p class="panel-measures">${esc(c.measures)}</p>` : ''}
        ${c.caveat ? `<p class="panel-caveat">${esc(c.caveat)}</p>` : ''}
        ${c.cadence ? `<div class="panel-cadence">Updates: ${esc(c.cadence.toLowerCase())}</div>` : ''}
      </div>`;

    const chartEl = el.querySelector('.panel-chart');
    // Category charts declare the vertical room their rows need. Without this
    // Plotly quietly drops alternate tick labels rather than overflowing,
    // which reads as a chart with missing countries rather than a cramped one.
    if (fig.context && fig.context.min_height) {
      const css = parseInt(getComputedStyle(chartEl).height, 10) || 0;
      chartEl.style.height = Math.max(css, fig.context.min_height) + 'px';
    }
    // A Plotly chart is a pile of SVG paths with no accessible name, so a
    // screen reader announces nothing useful. The panel already carries a
    // plain-language description of what the figure measures and what it
    // does not — use that as the chart's label rather than inventing a
    // separate one that could drift out of step with the caption.
    const ctx = fig.context || {};
    const sentence = t => String(t).trim().replace(/\.*$/, '');
    const label = [ctx.title, ctx.measures, ctx.caveat && ('Caveat: ' + ctx.caveat)]
      .filter(Boolean).map(sentence).join('. ') + '.';
    if (label) {
      // A group, not an image: an image would hide the toolbar and legend.
      chartEl.setAttribute('role', 'group');
      chartEl.setAttribute('aria-roledescription', 'chart');
      chartEl.setAttribute('aria-label', label);
    }

    if (ctx.views) {
      // The corridor map can be panned and zoomed. Touch screens have no
      // hover or fine pointer: there a drag would hijack page scrolling, so
      // they get the view buttons only.
      fig.layout.dragmode = HAS_HOVER ? 'pan' : false;
      await Plotly.newPlot(chartEl, fig.data, fig.layout, MAP_CONFIG);
      setupMapViews(chartEl, ctx.views);
      setupMapMotion(chartEl);
    } else {
      // Without a mouse there is no toolbar, so a drag would zoom with no
      // button to undo it, and would catch page scrolling as well.
      if (!HAS_HOVER) fig.layout.dragmode = false;
      await Plotly.newPlot(chartEl, fig.data, fig.layout, PLOTLY_CONFIG);
      if (fig.data.some((t) => t.meta === 'flowanim')) setupMapMotion(chartEl);
    }
    makeChartAccessible(chartEl);
    chartEl.on('plotly_afterplot', () => makeChartAccessible(chartEl));
    setupDataTable(el, name, c.title || name);
  } catch (err) {
    el.innerHTML = `<div class="panel-head"><h3 class="panel-title">${esc(name)}</h3></div>
                     <div class="panel-error">Chart unavailable.</div>`;
    console.error(`panel ${name}:`, err);
  }
}

// ----------------------------------------------------------------- feed ---
async function renderFeed(el) {
  const category = el.dataset.feed;
  el.innerHTML = `<h3 class="feed-head">${FEED_TITLES[category] || 'Latest'}</h3>
                   <div class="feed-list"><div class="feed-empty">Loading&hellip;</div></div>`;
  const list = el.querySelector('.feed-list');
  try {
    // Hand-maintained feeds (accession, Canada) are sparse and dated months
    // apart, so they ask for a longer look-back than the 30-day default.
    let sinceDay = el.dataset.since || '';
    if (el.dataset.days) {
      const d = new Date(Date.now() - Number(el.dataset.days) * 86400000);
      sinceDay = d.toISOString().slice(0, 10);
    }
    const since = sinceDay ? `&since=${sinceDay}` : '';
    const limit = el.dataset.limit || 6;
    const rows = await getJSON(el.dataset.upcoming
      ? `/api/events?category=${category}&upcoming=true&limit=12`
      : `/api/events?category=${category}&limit=${limit}${since}`, el);
    if (!rows.length) {
      list.innerHTML = el.dataset.upcoming
        ? '<div class="feed-empty">No upcoming votes on the calendar.</div>'
        : category === 'election_results'
          ? '<div class="feed-empty">No results recorded yet.</div>'
          : '<div class="feed-empty">No reports recorded yet.</div>';
      return;
    }
    list.innerHTML = rows.map(r => {
      // Results rows carry a one-line outcome and, where the source gives it,
      // turnout; other feeds have neither and render as before.
      const meta = r.metadata || {};
      const turnout = meta.turnout != null ? ` <span class="feed-turnout">Turnout ${esc(meta.turnout)}%</span>` : '';
      const desc = r.description ? `<div class="feed-desc">${esc(r.description)}${turnout}</div>` : '';
      const inner = `<div class="feed-time">${fmtDay(r.event_date)}${r.country ? ' ' + flagImg(r.country) + ' ' + esc(r.country) : ''}</div>
                      <div class="feed-title">${esc(r.title || 'Untitled report')}</div>${desc}`;
      const url = safeUrl(r.url);
      return url
        ? `<a class="feed-item" href="${url}" target="_blank" rel="noopener">${inner}<span class="sr-only"> (opens in a new tab)</span></a>`
        : `<div class="feed-item">${inner}</div>`;
    }).join('');
  } catch (err) {
    list.innerHTML = '<div class="feed-empty">Feed unavailable.</div>';
    console.error(err);
  }
}

// --------------------------------------------------------------- router ---
// Tabs, not a long scroll. Two reasons beyond tidiness:
//   1. The page previously loaded all 14 panels at once, meaning 14 chart
//      requests and 14 server-side Plotly builds before anything settled.
//      Panels now render lazily on first view of their tab, so a cold load
//      costs whatever that one tab needs.
//   2. A category is a shareable thing. The hash drives the router, so
//      /#accession is a link someone can send.
const Router = {
  rendered: new Set(),

  tabs() { return [...document.querySelectorAll('.rail-link[role="tab"]')]; },

  activate(id, { push = false } = {}) {
    const panels = [...document.querySelectorAll('.block[role="tabpanel"]')];
    const target = panels.find(p => p.id === id) || panels[0];
    if (!target) return;

    panels.forEach(p => { p.hidden = p !== target; });
    this.tabs().forEach(a => {
      const on = a.getAttribute('aria-controls') === target.id;
      a.classList.toggle('active', on);
      a.setAttribute('aria-selected', String(on));
      // Every section is a Tab stop. The usual tablist pattern makes only the
      // open one reachable that way, and readers took the rest for skipped.
      a.setAttribute('tabindex', '0');
    });

    if (push && location.hash !== '#' + target.id) {
      history.pushState(null, '', '#' + target.id);
    }
    const heading = target.querySelector('h2');
    // With no hash the page keeps its own title, which is what search engines read.
    if (heading && location.hash) document.title = `${heading.textContent.trim()} | European Data Project`;
    this.renderTab(target);
    // Scroll the content back to the top; otherwise switching from a long tab
    // to a short one leaves the reader mid-page looking at nothing.
    // On a phone the page introduction fills most of the screen, so a section
    // the reader chose opens at its own heading instead.
    if (push && window.matchMedia('(max-width: 760px)').matches) {
      target.scrollIntoView({ block: 'start', behavior: 'auto' });
    } else {
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  },

  // Render only what this tab contains, and only the first time it's shown.
  renderTab(section) {
    section.querySelectorAll('.panel').forEach(el => {
      if (!this.rendered.has(el)) { this.rendered.add(el); renderPanel(el); }
    });
    section.querySelectorAll('.feed').forEach(el => {
      if (!this.rendered.has(el)) { this.rendered.add(el); renderFeed(el); }
    });
  },

  // On a theme change only already-rendered panels need redrawing; the rest
  // will pick up the new theme when their tab is first opened.
  rerenderVisible() {
    const open = document.querySelector('.block:not([hidden])');
    if (open) open.querySelectorAll('.panel').forEach(renderPanel);
    // Panels in other tabs are dropped from the rendered set so they rebuild
    // in the new theme when next shown.
    this.rendered.forEach(el => {
      if (!open || !open.contains(el)) this.rendered.delete(el);
    });
    if (open) {
      open.querySelectorAll('.panel, .feed').forEach(el => this.rendered.add(el));
    }
  },

  init() {
    // A topic page (/energy/) holds one section and plain links, so no tabs.
    const topic = document.querySelector('[data-topic-page]');
    if (topic) {
      const here = document.querySelector('.rail-link.active');
      const nav = here && here.closest('.rail-nav');
      // On a phone the menu is a sideways strip, so bring this topic into view.
      if (nav) nav.scrollLeft = here.offsetLeft - (nav.clientWidth - here.offsetWidth) / 2;
      this.renderTab(topic);
      return;
    }
    this.tabs().forEach(a => {
      a.addEventListener('click', e => {
        // The link is the topic's own page, so opening it in a new tab works.
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        this.activate(a.getAttribute('aria-controls'), { push: true });
      });
      // On a phone the menu is a sideways strip: bring the whole item into view.
      a.addEventListener('focus', () => a.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
      // Arrow keys also move between tabs, and Space opens one like Enter does.
      a.addEventListener('keydown', e => {
        if (e.key === ' ') { e.preventDefault(); a.click(); return; }
        const keys = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };
        const list = this.tabs();
        const step = keys[e.key];
        if (!step && e.key !== 'Home' && e.key !== 'End') return;
        e.preventDefault();
        const next = e.key === 'Home' ? list[0] : e.key === 'End' ? list[list.length - 1]
          : list[(list.indexOf(a) + step + list.length) % list.length];
        next.focus();
        this.activate(next.getAttribute('aria-controls'), { push: true });
      });
    });
    document.getElementById('ticker').addEventListener('click', e => {
      const a = e.target.closest('a[data-section]');
      if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      e.preventDefault();
      this.activate(a.dataset.section, { push: true });
    });
    document.querySelectorAll('.block[role="tabpanel"]').forEach(p => {
      const h = p.querySelector('h2');
      if (h) p.setAttribute('aria-label', h.textContent.trim());
    });
    window.addEventListener('hashchange', () => {
      if (location.hash === '#main') return;      // the skip link, not a tab
      this.activate(location.hash.slice(1) || 'ukraine');
    });
    this.activate(location.hash.slice(1) || 'ukraine');
  },
};

// --------------------------------------------------------- phone menu ---
// The Sections button, shown only on a phone, opens the sideways menu out into
// a list of every section.
function initNavToggle() {
  const btn = document.getElementById('nav-toggle');
  const rail = btn && btn.closest('.rail');
  if (!rail) return;
  const set = open => {
    rail.classList.toggle('nav-open', open);
    btn.setAttribute('aria-expanded', String(open));
    const here = rail.querySelector('.rail-link.active');
    if (!open && here) here.scrollIntoView({ block: 'nearest', inline: 'center' });
  };
  const isOpen = () => rail.classList.contains('nav-open');
  btn.addEventListener('click', () => set(!isOpen()));
  // Capture, so the list has closed before the router scrolls to the section.
  rail.querySelector('.rail-nav').addEventListener('click', e => {
    if (isOpen() && e.target.closest('.rail-link')) set(false);
  }, true);
  document.addEventListener('click', e => { if (isOpen() && !rail.contains(e.target)) set(false); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && isOpen()) { set(false); btn.focus(); } });
}

// ----------------------------------------------------------------- init ---
async function init() {
  Consent.init();
  Theme.init();
  startClock();
  renderTicker();      // not awaited: the menu must work even if this is slow
  initHealth();
  initNavToggle();
  Router.init();
}

init();

// Text that changes on a known date, such as the day a ban starts:
// data-until hides an element from that moment, data-from shows it.
(function datedText(now) {
  document.querySelectorAll('[data-until]').forEach((el) => { el.hidden = now >= Date.parse(el.dataset.until); });
  document.querySelectorAll('[data-from]').forEach((el) => { el.hidden = now < Date.parse(el.dataset.from); });
})(Date.now());
