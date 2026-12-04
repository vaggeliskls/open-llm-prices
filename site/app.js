/* Open LLM Prices: static site. Reads the JSON API next to it; no build step, no dependencies. */
(() => {
  "use strict";

  const API = "api/v1/";
  const FIELDS = [
    { key: "input", label: "Input" },
    { key: "output", label: "Output" },
    { key: "cache_read", label: "Cache read" },
    { key: "cache_write", label: "Cache write" },
    { key: "cache_write_long", label: "Cache write (long TTL)" },
  ];
  // Chart series: fixed slots, never cycled (input, output, cache read).
  const SERIES = [
    { key: "input", label: "Input", color: "var(--series-1)" },
    { key: "output", label: "Output", color: "var(--series-2)" },
    { key: "cache_read", label: "Cache read", color: "var(--series-3)" },
  ];
  const PRECISION_TEXT = {
    official: "date stated by the provider",
    observed: "first seen by our collector (change happened since the previous check)",
    first_seen: "price already in effect at our earliest record; true start date unknown",
    backfill: "reconstructed from an archived price list; the change happened on or shortly before this date",
  };

  const state = {
    meta: null, providers: [], models: [], changes: null, compare: null, differences: null, cache: new Map(),
    filter: { q: "", provider: "all", retired: false, sort: "provider", dir: 1, inTok: "", outTok: "" },
  };
  const app = document.getElementById("app");
  const tooltip = document.getElementById("tooltip");

  // ------------------------------------------------------------------ utils
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (v) => {
    if (v == null || Number.isNaN(v)) return '<span class="dash">-</span>';
    return "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 });
  };
  const moneyText = (v) => (v == null ? "-" : "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 6 }));
  const fmtDate = (iso) => (iso ? new Date(iso + "T00:00:00Z").toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" }) : "");
  const safeUrl = (u) => (/^https?:\/\//i.test(String(u || "")) ? u : "#");
  const today = () => new Date().toISOString().slice(0, 10);
  const providerName = (id) => state.providers.find((p) => p.id === id)?.name || id;
  const provBadge = (id) => `<span class="prov" data-p="${esc(id)}">${esc(providerName(id))}</span>`;
  const statusBadge = (s) => (s && s !== "active" ? `<span class="badge ${esc(s)}">${esc(s)}</span>` : "");
  const offerLabel = (o) => [o.tier, o.endpoint, o.region, o.context !== "all" ? `${o.context} context` : null].filter(Boolean).join(" · ");
  const keyOf = (o) => [o.tier, o.endpoint || "", o.region || "", o.context || "all"].join("|");
  const fetchJSON = async (path) => {
    const r = await fetch(API + path);
    if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
    return r.json();
  };
  const ctxNote = (o) => (o.context_threshold ? ` (${o.context === "short" ? "≤" : ">"}${Math.round(o.context_threshold / 1000)}K input tokens)` : "");

  // ------------------------------------------------------------------ theme
  const themeBtn = document.getElementById("theme-toggle");
  const savedTheme = localStorage.getItem("theme");
  if (savedTheme) document.documentElement.dataset.theme = savedTheme;
  themeBtn.addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    route();
  });

  // ------------------------------------------------------------------ router
  let routeSeq = 0;
  async function route() {
    hideTip();
    routeSeq++;
    const hash = location.hash.replace(/^#\/?/, "");
    const [view, ...rest] = hash.split("/");
    document.querySelectorAll("[data-nav]").forEach((a) =>
      a.classList.toggle("active", a.dataset.nav === (view || "prices") || (view === "model" && a.dataset.nav === "prices")));
    try {
      if (view === "model" && rest.length >= 2) await renderModel(rest[0], decodeURIComponent(rest.slice(1).join("/")));
      else if (view === "compare" && rest.length) await renderCompareModel(decodeURIComponent(rest.join("/")));
      else if (view === "compare") await renderCompare();
      else if (view === "changes") await renderChanges();
      else if (view === "api") renderApi();
      else renderPrices();
    } catch (err) {
      app.innerHTML = `<p class="empty">Could not load data: ${esc(err.message)}</p>`;
      console.error(err);
    }
  }

  // ------------------------------------------------------------------ prices view
  function renderPrices() {
    document.title = "Open LLM Prices: LLM API prices with full history";
    const m = state.meta;
    const lastChange = state.models.reduce((acc, r) => (r.last_change && r.last_change > acc ? r.last_change : acc), "");
    app.innerHTML = `
      <section class="hero">
        <div>
          <h1>LLM API prices, with history</h1>
          <p>${esc(m.tagline)} Collected automatically from official sources, every price linked to where it came from.</p>
        </div>
        <div class="stats">
          <div class="stat"><b>${m.counts.providers}</b><span>providers</span></div>
          <div class="stat"><b>${m.counts.models}</b><span>models</span></div>
          <div class="stat"><b>${m.counts.offers.toLocaleString()}</b><span>price points</span></div>
          <div class="stat"><b>${lastChange ? esc(fmtDate(lastChange)) : "-"}</b><span>last change</span></div>
        </div>
      </section>
      <section class="controls" aria-label="Filters">
        <div class="grow"><input id="q" type="search" placeholder="Search models, e.g. sonnet, gpt-5, llama…" aria-label="Search models" value="${esc(state.filter.q)}"></div>
        <div class="chips" role="group" aria-label="Provider">
          ${[{ id: "all", name: "All" }, ...state.providers].map((p) =>
            `<button class="chip" data-provider="${esc(p.id)}" aria-pressed="${state.filter.provider === p.id}">${esc(p.name)}</button>`).join("")}
        </div>
        <label class="toggle"><input id="retired" type="checkbox" ${state.filter.retired ? "checked" : ""}> Show retired</label>
      </section>
      <section class="controls estimator" aria-label="Cost estimator">
        <strong style="color:var(--text-primary)">Estimate a workload:</strong>
        <label>Input tokens <input id="in-tok" type="number" min="0" step="1000" placeholder="e.g. 2000000" value="${esc(state.filter.inTok)}"></label>
        <label>Output tokens <input id="out-tok" type="number" min="0" step="1000" placeholder="e.g. 500000" value="${esc(state.filter.outTok)}"></label>
        <span class="hint" style="margin:0">Adds a cost column using each model's headline price.</span>
      </section>
      <p class="hint">Headline price per model: standard tier, global endpoint where offered, short context. Open a model for every tier, region and its full history. Download: <a href="api/v1/prices.csv" download>current prices (CSV)</a> · <a href="api/v1/history.csv" download>full history (CSV)</a>.</p>
      <div class="card"><div class="table-wrap"><table id="price-table"></table></div></div>`;

    const q = document.getElementById("q");
    q.addEventListener("input", () => { state.filter.q = q.value; drawTable(); });
    app.querySelectorAll("[data-provider]").forEach((b) => b.addEventListener("click", () => {
      state.filter.provider = b.dataset.provider;
      app.querySelectorAll("[data-provider]").forEach((x) => x.setAttribute("aria-pressed", x === b));
      drawTable();
    }));
    document.getElementById("retired").addEventListener("change", (e) => { state.filter.retired = e.target.checked; drawTable(); });
    const inTok = document.getElementById("in-tok"), outTok = document.getElementById("out-tok");
    inTok.addEventListener("input", () => { state.filter.inTok = inTok.value; drawTable(); });
    outTok.addEventListener("input", () => { state.filter.outTok = outTok.value; drawTable(); });
    drawTable();
  }

  function estimate(prices) {
    const i = Number(state.filter.inTok) || 0, o = Number(state.filter.outTok) || 0;
    if (!prices || (!i && !o)) return null;
    return (i * (prices.input || 0) + o * (prices.output || 0)) / 1e6;
  }

  function drawTable() {
    const f = state.filter;
    const terms = f.q.toLowerCase().split(/\s+/).filter(Boolean);
    const showCost = Number(f.inTok) > 0 || Number(f.outTok) > 0;
    const order = Object.fromEntries(state.providers.map((p, i) => [p.id, i]));
    let rows = state.models.filter((r) => {
      if (f.provider !== "all" && r.provider !== f.provider) return false;
      if (!f.retired && (r.status === "retired" || !r.headline)) return false;
      const hay = `${r.name} ${r.model} ${r.vendor} ${r.provider} ${providerName(r.provider)}`.toLowerCase();
      return terms.every((t) => hay.includes(t));
    });
    const val = (r, k) => {
      if (k === "name") return r.name.toLowerCase();
      if (k === "provider") return `${String(order[r.provider] ?? 99).padStart(2, "0")} ${r.name.toLowerCase()}`;
      if (k === "since") return r.headline?.since || "";
      if (k === "cost") return estimate(r.headline?.prices);
      return r.headline?.prices?.[k];
    };
    rows.sort((a, b) => {
      const x = val(a, f.sort), y = val(b, f.sort);
      const mx = x == null || x === "", my = y == null || y === "";
      if (mx || my) return mx === my ? 0 : mx ? 1 : -1; // missing values last, whatever the direction
      return (x < y ? -1 : x > y ? 1 : 0) * f.dir;
    });

    const cols = [
      { k: "name", label: "Model" }, { k: "provider", label: "Provider" },
      { k: "input", label: "Input", num: true }, { k: "output", label: "Output", num: true },
      { k: "cache_read", label: "Cache read", num: true }, { k: "cache_write", label: "Cache write", num: true },
      { k: "variant", label: "Headline variant", nosort: true }, { k: "since", label: "Price since" },
      ...(showCost ? [{ k: "cost", label: "Est. cost", num: true }] : []),
    ];
    const table = document.getElementById("price-table");
    const head = `<thead><tr>${cols.map((c) => `<th class="${c.num ? "num " : ""}${c.nosort ? "" : "sortable"} ${f.sort === c.k ? "sorted" : ""}" data-sort="${c.nosort ? "" : c.k}" ${c.nosort ? "" : 'tabindex="0" '}${c.nosort ? "" : `aria-sort="${f.sort === c.k ? (f.dir > 0 ? "ascending" : "descending") : "none"}"`}>${esc(c.label)}${c.nosort ? "" : `<span class="arrow">${f.sort === c.k && f.dir < 0 ? "↓" : "↑"}</span>`}</th>`).join("")}</tr></thead>`;
    const body = rows.length ? rows.map((r) => {
      const h = r.headline, p = h?.prices || {};
      const cost = estimate(p);
      return `<tr class="clickable" data-href="#/model/${esc(r.provider)}/${encodeURIComponent(r.model)}" tabindex="0">
        <td><div class="model-cell"><span class="name">${esc(r.name)} ${statusBadge(r.status)}</span>${r.name !== r.model ? `<span class="id">${esc(r.model)}</span>` : ""}</div></td>
        <td>${provBadge(r.provider)}</td>
        <td class="num">${money(p.input)}</td><td class="num">${money(p.output)}</td>
        <td class="num">${money(p.cache_read)}</td><td class="num">${money(p.cache_write)}</td>
        <td>${h ? `<span class="badge">${esc(offerLabel(h))}</span>` : '<span class="dash">no longer sold</span>'}${r.offers > 1 ? ` <span class="dash">+${r.offers - 1}</span>` : ""}</td>
        <td>${h ? `<div class="model-cell"><span>${esc(fmtDate(h.since))}</span>${h.precision === "first_seen" ? '<span class="id" title="Already in effect at our earliest record; the true start is earlier">or earlier</span>' : h.precision === "official" ? '<span class="id" title="Date stated by the provider">provider date</span>' : ""}</div>` : ""}</td>
        ${showCost ? `<td class="num cost">${cost == null ? '<span class="dash">-</span>' : moneyText(Math.round(cost * 100) / 100)}</td>` : ""}
      </tr>`;
    }).join("") : `<tr><td colspan="${cols.length}" class="empty">No models match these filters.</td></tr>`;
    table.innerHTML = head + `<tbody>${body}</tbody>`;
    table.querySelectorAll("th[data-sort]").forEach((th) => {
      if (!th.dataset.sort) return;
      const sortBy = () => {
        const k = th.dataset.sort;
        if (f.sort === k) f.dir = -f.dir; else { f.sort = k; f.dir = 1; }
        drawTable();
        document.querySelector(`#price-table th[data-sort="${k}"]`)?.focus();
      };
      th.addEventListener("click", sortBy);
      th.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sortBy(); } });
    });
    table.querySelectorAll("tr[data-href]").forEach((tr) => {
      tr.addEventListener("click", () => (location.hash = tr.dataset.href));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") location.hash = tr.dataset.href; });
    });
  }

  // ------------------------------------------------------------------ model view
  async function renderModel(provider, model) {
    const seq = routeSeq;
    const cacheKey = `${provider}/${model}`;
    if (!state.cache.has(cacheKey)) {
      app.innerHTML = '<p class="loading">Loading…</p>';
      state.cache.set(cacheKey, await fetchJSON(`models/${provider}/${encodeURIComponent(model)}.json`));
      if (seq !== routeSeq) return; // the user navigated away while this loaded
    }
    const doc = state.cache.get(cacheKey);
    const row = state.models.find((r) => r.provider === provider && r.model === model);
    document.title = `${doc.name} on ${providerName(provider)}: Open LLM Prices`;

    const offers = doc.offers.map((o) => ({ ...o, open: o.history[o.history.length - 1].to === null }));
    const live = offers.filter((o) => o.open);
    const head = row?.headline ? offers.find((o) => keyOf(o) === keyOf(row.headline)) : null;
    state.sel = state.sel || new Map();
    let selected = offers.find((o) => keyOf(o) === state.sel.get(cacheKey)) || head || live[0] || offers[0];

    const also = (doc.also_on || []).map((a) => state.models.find((r) => r.provider === a.provider && r.model === a.model)).filter(Boolean);

    app.innerHTML = `
      <div class="crumbs"><a href="#/">Prices</a> / ${esc(providerName(provider))}</div>
      <section class="model-head">
        <div>
          <h1>${esc(doc.name)} ${statusBadge(row?.status || doc.status)}</h1>
          <div class="sub">${provBadge(provider)}<span>·</span><code>${esc(doc.model)}</code>${doc.vendor && doc.vendor !== provider ? `<span>·</span><span>by ${esc(doc.vendor)}</span>` : ""}<span>·</span><span>${live.length} live price point${live.length === 1 ? "" : "s"}</span></div>
        </div>
        <div class="filters-inline" id="offer-pickers" aria-label="Choose variant"></div>
      </section>
      <div class="price-tiles" id="tiles"></div>
      <div class="grid-2">
        <section class="card panel">
          <div class="panel-head"><h2>Price history</h2><div class="legend" id="legend"></div></div>
          <div class="chart" id="chart"></div>
          <p class="note" id="chart-note"></p>
        </section>
        <aside class="card panel">
          <h2>Same model elsewhere</h2>
          ${also.length ? `<div class="also-on">${also.map((r) => `<a href="#/model/${esc(r.provider)}/${encodeURIComponent(r.model)}">${provBadge(r.provider)}<span class="price">${r.headline ? `${moneyText(r.headline.prices.input)} / ${moneyText(r.headline.prices.output)}` : "not sold"}</span></a>`).join("")}</div>
          <p class="note">Input / output headline price per 1M tokens.</p>
          <a class="btn-link" href="#/compare/${encodeURIComponent(doc.family)}">Compare every variant across providers →</a>` : `<p class="note">Not found on other tracked providers.</p>`}
        </aside>
      </div>
      <section class="card panel" style="margin-bottom:16px">
        <div class="panel-head"><h2>History of this variant</h2><span class="note" id="variant-label" style="margin:0"></span></div>
        <div class="table-wrap"><table id="history-table"></table></div>
      </section>
      <section class="card panel">
        <div class="panel-head"><h2>All variants</h2><span class="note" style="margin:0">Click a row to chart it.</span></div>
        <div class="table-wrap"><table id="offers-table"></table></div>
      </section>`;

    // Variant pickers: tier / endpoint / region / context, constrained to existing combinations.
    const dims = ["tier", "endpoint", "region", "context"];
    const pickers = document.getElementById("offer-pickers");
    const drawPickers = () => {
      pickers.innerHTML = dims.map((d) => {
        const values = [...new Set(offers.map((o) => o[d] ?? ""))];
        if (values.length < 2) return "";
        return `<select data-dim="${d}" aria-label="${d}">${values.map((v) => `<option value="${esc(v)}" ${String(selected[d] ?? "") === v ? "selected" : ""}>${esc(v || "-")}${d === "context" && v !== "all" ? " context" : ""}</option>`).join("")}</select>`;
      }).join("");
      pickers.querySelectorAll("select").forEach((s) => s.addEventListener("change", () => {
        const want = { ...Object.fromEntries(dims.map((d) => [d, selected[d] ?? ""])), [s.dataset.dim]: s.value };
        // closest match: prefer the changed dimension, then as many others as possible
        const score = (o) => dims.reduce((acc, d, i) => acc + ((o[d] ?? "") === want[d] ? (d === s.dataset.dim ? 100 : 10 - i) : 0), 0) + (o.open ? 1 : 0);
        selected = [...offers].sort((a, b) => score(b) - score(a))[0];
        drawSelected();
      }));
    };

    const drawSelected = () => {
      state.sel.set(cacheKey, keyOf(selected));
      drawPickers();
      const cur = selected.history[selected.history.length - 1];
      document.getElementById("variant-label").textContent = offerLabel(selected) + ctxNote(selected);
      document.getElementById("tiles").innerHTML = FIELDS.filter((f) => cur.prices[f.key] != null).map((f) => {
        const s = SERIES.find((x) => x.key === f.key);
        return `<div class="tile"><div class="label">${s ? `<span class="key" style="--k:${s.color}"></span>` : ""}${esc(f.label)}</div><div class="value">${money(cur.prices[f.key])} <small>/ 1M</small></div></div>`;
      }).join("") + (selected.open ? "" : `<div class="tile"><div class="label">Status</div><div class="value" style="font-size:16px">No longer sold since ${esc(fmtDate(cur.to))}</div></div>`);

      // history table (also the chart's table view)
      const hist = [...selected.history].reverse();
      const shown = FIELDS.filter((f) => selected.history.some((p) => p.prices[f.key] != null));
      document.getElementById("history-table").innerHTML = `
        <thead><tr><th>From</th><th>To</th>${shown.map((f) => `<th class="num">${esc(f.label)}</th>`).join("")}<th>How dated</th><th>Source</th></tr></thead>
        <tbody>${hist.map((p, i) => {
          const prev = hist[i + 1];
          return `<tr><td>${esc(fmtDate(p.from))}</td><td>${p.to ? esc(fmtDate(p.to)) : "<b>current</b>"}</td>
          ${shown.map((f) => {
            const v = p.prices[f.key], pv = prev?.prices[f.key];
            const d = v != null && pv != null && v !== pv ? (v > pv ? ' <span class="delta-up">▲</span>' : ' <span class="delta-down">▼</span>') : "";
            return `<td class="num">${money(v)}${d}</td>`;
          }).join("")}
          <td title="${esc(PRECISION_TEXT[p.precision] || "")}"><span class="badge">${esc(p.precision.replace("_", " "))}</span></td>
          <td><a href="${esc(safeUrl(p.source))}" target="_blank" rel="noopener">source ↗</a></td></tr>`;
        }).join("")}</tbody>`;

      drawChart(selected);

      document.querySelectorAll("#offers-table tbody tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.key === keyOf(selected)));
    };

    // all-variants table
    const offerShown = FIELDS.filter((f) => offers.some((o) => o.history[o.history.length - 1].prices[f.key] != null));
    const sortedOffers = [...offers].sort((a, b) => Number(b.open) - Number(a.open));
    document.getElementById("offers-table").innerHTML = `
      <thead><tr><th>Tier</th><th>Endpoint</th><th>Region</th><th>Context</th>${offerShown.map((f) => `<th class="num">${esc(f.label)}</th>`).join("")}<th>Since</th></tr></thead>
      <tbody>${sortedOffers.map((o) => {
        const cur = o.history[o.history.length - 1];
        return `<tr class="clickable" data-key="${esc(keyOf(o))}" tabindex="0">
          <td>${esc(o.tier)}${o.open ? "" : ' <span class="badge retired">ended</span>'}</td><td>${esc(o.endpoint || "-")}</td><td>${esc(o.region || "-")}</td>
          <td>${esc(o.context)}${esc(ctxNote(o))}</td>
          ${offerShown.map((f) => `<td class="num">${money(cur.prices[f.key])}</td>`).join("")}
          <td>${esc(fmtDate(cur.from))}</td></tr>`;
      }).join("")}</tbody>`;
    document.querySelectorAll("#offers-table tbody tr").forEach((tr) => {
      const pick = () => { selected = offers.find((o) => keyOf(o) === tr.dataset.key); drawSelected(); document.getElementById("chart").scrollIntoView({ behavior: "smooth", block: "center" }); };
      tr.addEventListener("click", pick);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") pick(); });
    });

    drawSelected();
  }

  // ------------------------------------------------------------------ chart
  const SVGNS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs = {}, parent) => {
    const n = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (parent) parent.appendChild(n);
    return n;
  };
  const toTime = (iso) => Date.parse(iso + "T00:00:00Z");

  function niceTicks(max, count = 4) {
    if (max <= 0) return [0];
    const raw = max / count, mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
    const n = Math.max(1, Math.ceil(max / step - 1e-9));
    return Array.from({ length: n + 1 }, (_, i) => +(i * step).toFixed(10));
  }

  function drawChart(offer) {
    const box = document.getElementById("chart");
    const legend = document.getElementById("legend");
    const note = document.getElementById("chart-note");
    box.innerHTML = "";
    const hist = offer.history;
    const series = SERIES.filter((s) => hist.some((p) => p.prices[s.key] != null));
    legend.innerHTML = series.length >= 2 ? series.map((s) => `<span><span class="key" style="--k:${s.color}"></span>${esc(s.label)}</span>`).join("") : "";

    const lastP = hist[hist.length - 1];
    // future-dated periods (announced prices, clock skew) must stay inside the plot
    const end = offer.open ? [today(), lastP.from].sort()[1] : lastP.to;
    let t0 = toTime(hist[0].from), t1 = toTime(end);
    if (hist.length === 1 && t1 - t0 < 864e5) {
      // A single observation from today: nothing to plot over time yet.
      legend.innerHTML = "";
      box.innerHTML = `<div class="chart-empty"><b>History starts ${esc(fmtDate(hist[0].from))}</b><span>This is the first recorded price for this variant. The chart fills in from here, and every change will be listed on the <a href="#/changes">changes page</a>.</span></div>`;
      note.textContent = hist[0].precision === "first_seen" ? "The price may have been in effect before tracking began." : "";
      return;
    }
    if (t1 - t0 < 14 * 864e5) t0 = t1 - 30 * 864e5; // too short to read: show the last 30 days
    const W = box.clientWidth || 600, H = box.clientHeight || 280;
    const m = { l: 52, r: 64, t: 10, b: 26 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const maxV = Math.max(...hist.flatMap((p) => series.map((s) => p.prices[s.key] ?? 0)));
    const yt = niceTicks(maxV * 1.08);
    const yMax = yt[yt.length - 1] || 1;
    const x = (t) => m.l + ((t - t0) / (t1 - t0)) * iw;
    const y = (v) => m.t + ih - (v / yMax) * ih;

    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Price history for ${offerLabel(offer)}` }, box);
    for (const v of yt) {
      el("line", { x1: m.l, x2: m.l + iw, y1: y(v), y2: y(v), class: "gridline" }, svg);
      el("text", { x: m.l - 8, y: y(v) + 4, "text-anchor": "end", class: "axis-label" }, svg).textContent = moneyText(v);
    }
    // x ticks
    const span = t1 - t0, nx = Math.max(2, Math.min(6, Math.floor(iw / 110)));
    for (let i = 0; i <= nx; i++) {
      const t = t0 + (span * i) / nx;
      const d = new Date(t);
      const label = span > 400 * 864e5
        ? d.toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" })
        : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
      el("text", { x: x(t), y: H - 6, "text-anchor": i === 0 ? "start" : i === nx ? "end" : "middle", class: "axis-label" }, svg).textContent = label;
    }

    // step lines
    const ends = [];
    for (const s of series) {
      let d = "", prevEnd = null;
      for (const p of hist) {
        const v = p.prices[s.key];
        if (v == null) { prevEnd = null; continue; }
        const a = Math.max(toTime(p.from), t0), b = toTime(p.to || end);
        if (prevEnd !== null && prevEnd === toTime(p.from)) d += `L${x(a)},${y(v)}`;
        else d += `M${x(a)},${y(v)}`;
        d += `L${x(b)},${y(v)}`;
        prevEnd = b;
      }
      el("path", { d, class: "line", stroke: s.color }, svg);
      const last = [...hist].reverse().find((p) => p.prices[s.key] != null);
      if (last) ends.push({ s, v: last.prices[s.key], cx: x(toTime(last.to || end)), cy: y(last.prices[s.key]) });
    }
    // end dots + end labels (with a small leader when labels would collide)
    const labels = ends.map((e) => ({ ...e, ly: e.cy })).sort((a, b) => a.ly - b.ly);
    for (let i = 1; i < labels.length; i++) if (labels[i].ly - labels[i - 1].ly < 13) labels[i].ly = labels[i - 1].ly + 13;
    for (const e of labels) {
      el("circle", { cx: e.cx, cy: e.cy, r: 4, fill: e.s.color, class: "dot" }, svg);
      if (Math.abs(e.ly - e.cy) > 1) el("line", { x1: e.cx + 5, y1: e.cy, x2: e.cx + 10, y2: e.ly, stroke: "var(--text-muted)", "stroke-width": 1 }, svg);
      el("text", { x: e.cx + 12, y: e.ly + 4, class: "end-label" }, svg).textContent = moneyText(e.v);
    }

    // hover: crosshair + tooltip
    const cross = el("line", { y1: m.t, y2: m.t + ih, class: "crosshair", visibility: "hidden" }, svg);
    const hit = el("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, svg);
    const move = (ev) => {
      const rect = svg.getBoundingClientRect();
      const px = ((ev.clientX - rect.left) / rect.width) * W;
      const t = t0 + ((Math.min(Math.max(px, m.l), m.l + iw) - m.l) / iw) * span;
      const iso = new Date(t).toISOString().slice(0, 10);
      const p = hist.find((h) => h.from <= iso && (h.to === null ? iso <= end : iso < h.to));
      cross.setAttribute("x1", x(t)); cross.setAttribute("x2", x(t)); cross.setAttribute("visibility", "visible");
      showTip(ev, `<div class="t-head">${esc(fmtDate(iso))}</div>` + (p
        ? series.map((s) => `<div class="t-row"><span><span class="key" style="--k:${s.color}"></span>${esc(s.label)}</span><b>${moneyText(p.prices[s.key])}</b></div>`).join("")
        : `<div class="t-row"><span>Not tracked yet</span></div>`));
    };
    hit.addEventListener("mousemove", move);
    hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });

    const changes = hist.length - 1;
    const first = hist[0];
    note.textContent = first.precision === "first_seen"
      ? `Our records start ${fmtDate(first.from)}; the price may have been in effect before that. ${changes ? `${changes} change${changes > 1 ? "s" : ""} recorded since.` : "No changes since then; history builds up as the provider changes prices."}`
      : `${changes ? `${changes} change${changes > 1 ? "s" : ""} recorded.` : "No changes recorded for this variant."} Start date: ${PRECISION_TEXT[first.precision] || first.precision}.`;
  }

  function showTip(ev, html) {
    tooltip.innerHTML = html;
    tooltip.hidden = false;
    const pad = 14, r = tooltip.getBoundingClientRect();
    let left = ev.clientX + pad, top = ev.clientY + pad;
    if (left + r.width > innerWidth - 8) left = ev.clientX - r.width - pad;
    if (top + r.height > innerHeight - 8) top = ev.clientY - r.height - pad;
    tooltip.style.left = left + "px";
    tooltip.style.top = top + "px";
  }
  function hideTip() { tooltip.hidden = true; }

  // ------------------------------------------------------------------ compare views
  const pct = (ratio) => {
    if (ratio == null) return "";
    const d = Math.round((ratio - 1) * 1000) / 10;
    if (Math.abs(d) < 0.5) return '<span class="dash">same</span>';
    return `<span class="${d > 0 ? "delta-up" : "delta-down"}">${d > 0 ? "+" : "−"}${Math.abs(d)}%</span>`;
  };
  const range = (r) => (r ? (r.min === r.max ? moneyText(r.min) : `${moneyText(r.min)} – ${moneyText(r.max)}`) : "-");

  async function loadCompare() {
    if (!state.compare) [state.compare, state.differences] = await Promise.all([fetchJSON("compare.json"), fetchJSON("differences.json")]);
  }

  async function renderCompare() {
    const seq = routeSeq;
    document.title = "Compare providers: Open LLM Prices";
    app.innerHTML = '<p class="loading">Loading…</p>';
    await loadCompare();
    if (seq !== routeSeq) return;
    const diffs = state.differences;
    const mf = state.matrixFilter || (state.matrixFilter = { q: "", mode: "global", tier: "standard" });
    // one line per model + provider; list the tiers/contexts it applies to
    const byPair = new Map();
    for (const g of diffs) {
      const k = `${g.model}|${g.provider}`;
      if (!byPair.has(k)) byPair.set(k, { ...g, variants: [] });
      byPair.get(k).variants.push(g);
    }
    const fieldLabel = Object.fromEntries(FIELDS.map((f) => [f.key, f.label.toLowerCase()]));
    app.innerHTML = `
      <section class="hero"><div><h1>Same model, different provider</h1>
        <p>${state.compare.length} models are sold by more than one provider. Each row is one model; each column is a provider. Click a price to open it, or a model name to compare every variant.</p></div></section>

      <section class="card panel" style="margin-bottom:16px">
        <div class="panel-head"><h2>Price differences</h2><span class="note" style="margin:0">Same model, global endpoint, compared with the maker's own API</span></div>
        ${byPair.size ? [...byPair.values()].map((g) => {
          const v = g.variants[0];
          const lines = Object.entries(v.fields).filter(([f]) => f === "input" || f === "output")
            .map(([f, x]) => `${esc(fieldLabel[f])} ${moneyText(x.maker)} → <b>${moneyText(x.provider)}</b> ${pct(x.ratio)}`).join(" · ");
          return `<a class="diff-row" href="#/compare/${encodeURIComponent(g.family)}">
            <div><b>${esc(g.model)}</b> on ${provBadge(g.provider)} <span class="dash">vs</span> ${provBadge(g.maker)}</div>
            <div class="detail">${lines}</div>
            <div class="dash">${esc(offerLabel(v))}${v.regions.length ? ` · ${esc(v.regions.join(", "))}` : ""}${g.variants.length > 1 ? ` · also differs on ${g.variants.length - 1} other variant${g.variants.length > 2 ? "s" : ""}` : ""}</div></a>`;
        }).join("") : '<p class="note">No differences right now: every model shared across providers costs the same on global endpoints as on the maker\'s own API.</p>'}
        <p class="note">Regional and data-zone endpoints usually add about 10% and are not listed here. They are shown on each model's compare page.</p>
      </section>

      <section class="controls" aria-label="Matrix options">
        <div class="grow"><input id="cq" type="search" placeholder="Filter models…" aria-label="Filter models" value="${esc(mf.q)}"></div>
        <div class="chips" role="group" aria-label="Endpoint">
          ${[["global", "Global endpoints"], ["regional", "Regional & data zone"]].map(([id, n]) => `<button class="chip" data-mode="${id}" aria-pressed="${mf.mode === id}">${n}</button>`).join("")}
        </div>
        <div class="chips" role="group" aria-label="Tier">
          ${[["standard", "Standard"], ["batch", "Batch"]].map(([id, n]) => `<button class="chip" data-mtier="${id}" aria-pressed="${mf.tier === id}">${n}</button>`).join("")}
        </div>
      </section>
      <div class="card"><div class="table-wrap"><table id="compare-table" class="matrix"></table></div></div>
      <p class="note">Each cell: <b>input / output</b> price per 1M tokens (short context). <span class="lowest-key">Highlighted</span>: cheapest in the row on both input and output. Percentages compare with the model maker's own API. ${mf.mode === "regional" ? "First-party APIs have a single price; their data-residency surcharges are not tracked yet." : "Bedrock and Azure prices shown for one region (us-east-1, eastus2); global prices are the same in every region."}</p>`;

    const providerCols = state.providers.map((p) => p.id).filter((id) => state.compare.some((c) => c.providers.includes(id)));
    const makerOrder = (c) => providerCols.indexOf(c.maker);
    const natural = (a, b) => a.localeCompare(b, "en", { numeric: true });

    const cellHtml = (c, prov) => {
      const cell = c.cells?.[prov]?.[mf.tier]?.[mf.mode];
      if (!cell || cell.missing === "not sold") return '<td class="cell empty-cell"><span class="dash" title="Not sold by this provider">–</span></td>';
      if (cell.missing) return `<td class="cell empty-cell"><span class="dash small">${cell.missing === "other endpoints only" ? (mf.mode === "global" ? "regional only" : "global only") : `no ${esc(mf.tier)}`}</span></td>`;
      const { input, output } = cell.prices;
      const isMaker = prov === c.maker;
      const vs = cell.vs_maker;
      const delta = isMaker ? '<span class="badge">maker</span>' : vs ? `${pct(vs.input)}${Math.abs((vs.output ?? 1) - (vs.input ?? 1)) > 0.005 ? ` / ${pct(vs.output)}` : ""}` : "";
      const where = [cell.endpoint, cell.model !== c.family ? cell.model : null].filter(Boolean).join(" · ");
      return `<td class="cell" data-cell="${esc(prov)}|${esc(cell.model)}" data-in="${input ?? ""}" data-out="${output ?? ""}" tabindex="0" title="${esc(providerName(prov))}: ${esc(offerLabel(cell))}">
        <div class="cell-price">${moneyText(input)} <span class="dash">/</span> ${moneyText(output)}</div>
        <div class="cell-meta">${delta}${where ? `<span class="dash small">${esc(where)}</span>` : ""}</div></td>`;
    };

    // providers with a real price under the current filter; the most widely sold models come first
    const priced = (c) => Math.min(3, providerCols.filter((p) => c.cells?.[p]?.[mf.tier]?.[mf.mode]?.prices).length);
    const draw = () => {
      const terms = mf.q.toLowerCase().split(/\s+/).filter(Boolean);
      const rows = state.compare
        .filter((c) => terms.every((t) => `${c.name} ${c.family} ${c.providers.join(" ")}`.toLowerCase().includes(t)))
        .sort((a, b) => priced(b) - priced(a) || makerOrder(a) - makerOrder(b) || natural(b.family, a.family));
      const table = document.getElementById("compare-table");
      table.innerHTML = `
        <thead><tr><th>Model</th>${providerCols.map((p) => `<th>${provBadge(p)}</th>`).join("")}</tr></thead>
        <tbody>${rows.map((c) => `<tr>
          <td><a class="model-cell" href="#/compare/${encodeURIComponent(c.family)}"><span class="name">${esc(c.name)}</span><span class="id">${c.differs_on.length ? c.differs_on.map((x) => `${x.direction === "mixed" ? "differs" : x.direction} on ${esc(providerName(x.provider))}`).join(", ") : "compare variants →"}</span></a></td>
          ${providerCols.map((p) => cellHtml(c, p)).join("")}</tr>`).join("") || `<tr><td colspan="${providerCols.length + 1}" class="empty">No models match.</td></tr>`}</tbody>`;
      // highlight the cell that is cheapest on both input and output (only when one clearly wins)
      table.querySelectorAll("tbody tr").forEach((tr) => {
        const cells = [...tr.querySelectorAll("td[data-in]")].filter((td) => td.dataset.in !== "" && td.dataset.out !== "");
        if (cells.length < 2) return;
        const minIn = Math.min(...cells.map((td) => +td.dataset.in)), minOut = Math.min(...cells.map((td) => +td.dataset.out));
        const maxIn = Math.max(...cells.map((td) => +td.dataset.in)), maxOut = Math.max(...cells.map((td) => +td.dataset.out));
        if (minIn === maxIn && minOut === maxOut) return; // all equal: nothing to highlight
        cells.filter((td) => +td.dataset.in === minIn && +td.dataset.out === minOut).forEach((td) => td.classList.add("cheapest"));
      });
      table.querySelectorAll("td[data-cell]").forEach((td) => {
        const [prov, model] = td.dataset.cell.split("|");
        const go = () => (location.hash = `#/model/${prov}/${encodeURIComponent(model)}`);
        td.addEventListener("click", go);
        td.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
      });
    };
    document.getElementById("cq").addEventListener("input", (e) => { mf.q = e.target.value; draw(); });
    app.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => { mf.mode = b.dataset.mode; renderCompare(); }));
    app.querySelectorAll("[data-mtier]").forEach((b) => b.addEventListener("click", () => { mf.tier = b.dataset.mtier; renderCompare(); }));
    draw();
  }

  async function renderCompareModel(family) {
    const seq = routeSeq;
    const key = `compare:${family}`;
    if (!state.cache.has(key)) {
      app.innerHTML = '<p class="loading">Loading…</p>';
      state.cache.set(key, await fetchJSON(`compare/${encodeURIComponent(family)}.json`));
      if (seq !== routeSeq) return;
    }
    const d = state.cache.get(key);
    document.title = `${d.name}: compare providers · Open LLM Prices`;
    const tiers = [...new Set(d.rows.map((r) => r.tier))];
    // "all" (no context split) and "short" are the same base price; group them so no provider is hidden
    const ctxGroup = (c) => (c === "long" ? "long" : "base");
    const contexts = [...new Set(d.rows.map((r) => ctxGroup(r.context)))];
    const f = state.compareFilter && state.compareFilter.family === family ? state.compareFilter
      : (state.compareFilter = { family, tier: tiers.includes("standard") ? "standard" : tiers[0], context: contexts.includes("base") ? "base" : contexts[0] });

    const rows = d.rows.filter((r) => r.tier === f.tier && ctxGroup(r.context) === f.context);
    const shown = FIELDS.filter((x) => rows.some((r) => r.prices[x.key] != null));
    const lowest = Object.fromEntries(shown.map((x) => [x.key, Math.min(...rows.map((r) => r.prices[x.key] ?? Infinity))]));
    const order = Object.fromEntries(state.providers.map((p, i) => [p.id, i]));
    rows.sort((a, b) => (a.prices.input ?? 1e9) - (b.prices.input ?? 1e9) || (a.prices.output ?? 1e9) - (b.prices.output ?? 1e9) || order[a.provider] - order[b.provider]);
    const multiModel = new Set(d.rows.map((r) => r.model)).size > 1;

    app.innerHTML = `
      <div class="crumbs"><a href="#/compare">Compare</a> / ${esc(d.name)}</div>
      <section class="model-head">
        <div><h1>${esc(d.name)} across providers</h1>
          <div class="sub">${d.providers.map(provBadge).join("<span>·</span>")}${d.maker ? `<span>·</span><span>reference: ${esc(providerName(d.maker))} (model maker)</span>` : ""}</div></div>
        <div class="filters-inline">
          ${tiers.length > 1 ? `<select id="ct" aria-label="Tier">${tiers.map((t) => `<option ${t === f.tier ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>` : ""}
          ${contexts.length > 1 ? `<select id="cc" aria-label="Context">${contexts.map((c) => `<option value="${esc(c)}" ${c === f.context ? "selected" : ""}>${c === "long" ? "long context" : "standard context"}</option>`).join("")}</select>` : ""}
        </div>
      </section>
      <div class="card"><div class="table-wrap"><table>
        <thead><tr><th>Provider</th>${multiModel ? "<th>Version</th>" : ""}<th>Endpoint</th><th>Region</th>${shown.map((x) => `<th class="num">${esc(x.label)}</th>`).join("")}<th class="num">vs maker (in / out)</th><th>Since</th></tr></thead>
        <tbody>${rows.length ? rows.map((r) => `<tr class="clickable" data-href="#/model/${esc(r.provider)}/${encodeURIComponent(r.model)}" tabindex="0">
          <td>${provBadge(r.provider)}</td>${multiModel ? `<td class="mono">${esc(r.model)}</td>` : ""}
          <td>${esc(r.endpoint || (r.provider === d.maker ? "first-party API" : "-"))}</td><td>${esc(r.region || "-")}</td>
          ${shown.map((x) => { const v = r.prices[x.key]; return `<td class="num ${v != null && v === lowest[x.key] && rows.length > 1 ? "lowest" : ""}">${money(v)}</td>`; }).join("")}
          <td class="num">${r.provider === d.maker ? '<span class="badge">reference</span>' : r.vs_maker ? `${pct(r.vs_maker.input)} / ${pct(r.vs_maker.output)}` : `<span class="dash" title="${d.maker ? esc(providerName(d.maker)) + " does not list this exact version" : "No model-maker price to compare with"}">${d.maker ? "other version" : "no reference"}</span>`}</td>
          <td>${esc(fmtDate(r.since))}</td></tr>`).join("") : `<tr><td colspan="9" class="empty">No variants for this tier and context.</td></tr>`}</tbody>
      </table></div></div>
      <p class="note"><span class="lowest-key">Bold</span> marks the lowest price in each column. "vs maker" compares the same model version with ${d.maker ? esc(providerName(d.maker)) + "'s" : "the maker's"} own API at the same tier and context. These are public list prices; credits, commitments, discounts, rate limits and data-residency needs can change which option is cheapest for you.</p>`;

    const sel = (id, k) => { const el = document.getElementById(id); if (el) el.addEventListener("change", () => { f[k] = el.value; renderCompareModel(family); }); };
    sel("ct", "tier"); sel("cc", "context");
    app.querySelectorAll("tr[data-href]").forEach((tr) => {
      tr.addEventListener("click", () => (location.hash = tr.dataset.href));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") location.hash = tr.dataset.href; });
    });
  }

  // ------------------------------------------------------------------ changes view
  async function renderChanges() {
    const seq = routeSeq;
    document.title = "Price changes: Open LLM Prices";
    if (!state.changes) {
      app.innerHTML = '<p class="loading">Loading changes…</p>';
      state.changes = await fetchJSON("changes.json");
      if (seq !== routeSeq) return;
    }
    const f = state.changesFilter || (state.changesFilter = { provider: "all", type: "all" });
    const evs = state.changes.filter((e) => (f.provider === "all" || e.provider === f.provider) && (f.type === "all" || e.type === f.type));
    // group: date -> (provider, model, type) -> events
    const days = new Map();
    for (const e of evs) {
      if (!days.has(e.date)) days.set(e.date, new Map());
      const g = days.get(e.date), k = `${e.provider}|${e.model}|${e.type}`;
      if (!g.has(k)) g.set(k, []);
      g.get(k).push(e);
    }
    const verb = { change: "Price change", added: "New", removed: "Removed" };
    const describe = (e) => {
      if (e.type === "change") return Object.keys({ ...e.old, ...e.new }).filter((k) => e.old[k] !== e.new[k])
        .map((k) => {
          const a = e.old[k], b = e.new[k];
          const cls = a != null && b != null ? (b > a ? "delta-up" : "delta-down") : "";
          return `${esc(k.replace(/_/g, " "))} ${moneyText(a)} → <span class="${cls}">${moneyText(b)}</span>`;
        }).join(", ");
      const p = e.new || e.old || {};
      return `input ${moneyText(p.input)}, output ${moneyText(p.output)}`;
    };
    const trackingNote = state.providers.filter((p) => p.tracking_since).map((p) => `${esc(p.name)} since ${esc(fmtDate(p.history_since && p.history_since < p.tracking_since ? p.history_since : p.tracking_since))}`).join(" · ");
    app.innerHTML = `
      <section class="hero"><div><h1>Price changes</h1>
      <p>Every price change, new model and removal we detect, newest first. Subscribe with the <a href="feed.xml">Atom feed</a> or watch the GitHub repository's releases.</p></div></section>
      <section class="controls">
        <div class="chips" role="group" aria-label="Provider">${[{ id: "all", name: "All providers" }, ...state.providers].map((p) => `<button class="chip" data-cp="${esc(p.id)}" aria-pressed="${f.provider === p.id}">${esc(p.name)}</button>`).join("")}</div>
        <div class="chips" role="group" aria-label="Type">${[["all", "All events"], ["change", "Price changes"], ["added", "New"], ["removed", "Removed"]].map(([id, n]) => `<button class="chip" data-ct="${id}" aria-pressed="${f.type === id}">${n}</button>`).join("")}</div>
      </section>
      <p class="hint">History: ${trackingNote}. Changes before live tracking began are reconstructed from archived price lists, so their dates are approximate (the first archive copy that shows the new price).</p>
      ${days.size ? [...days.entries()].slice(0, 90).map(([day, groups]) => `
        <div class="day"><h3>${esc(fmtDate(day))}</h3><div class="card">
        ${[...groups.values()].map((g) => {
          const e = g[0];
          const items = g.slice(0, 6).map((x) => `<li><span class="badge">${esc(offerLabel(x.offer))}</span> ${describe(x)}</li>`).join("");
          return `<div class="event"><div class="type ${e.type}">${verb[e.type]}</div>
            <div><a href="#/model/${esc(e.provider)}/${encodeURIComponent(e.model)}"><b>${esc(e.name)}</b></a> on ${provBadge(e.provider)}
            <div class="detail"><ul>${items}</ul>${g.length > 6 ? `<span class="dash">+${g.length - 6} more variants</span>` : ""}</div></div></div>`;
        }).join("")}</div></div>`).join("") : `<div class="card"><p class="empty">No changes recorded yet. They appear here as soon as a provider changes a price.</p></div>`}`;
    app.querySelectorAll("[data-cp]").forEach((b) => b.addEventListener("click", () => { f.provider = b.dataset.cp; renderChanges(); }));
    app.querySelectorAll("[data-ct]").forEach((b) => b.addEventListener("click", () => { f.type = b.dataset.ct; renderChanges(); }));
  }

  // ------------------------------------------------------------------ API view
  function renderApi() {
    document.title = "API: Open LLM Prices";
    const base = new URL(".", location.href).href.replace(/#.*$/, "");
    const ep = [
      ["api/v1/models.json", "One row per provider/model with its headline price (standard tier, global, short context)."],
      ["api/v1/prices.json", "Every current price point, flat: provider, model, tier, endpoint, region, context, prices, since, source."],
      ["api/v1/prices.csv", "The same current prices as a CSV file, for spreadsheets."],
      ["api/v1/history.csv", "Every price period ever recorded, as CSV: filter by date to get the price on any day."],
      ["api/v1/models/{provider}/{model}.json", "Full history of one model: every variant, every period, with dates, precision and sources.", "api/v1/models/anthropic/claude-opus-4.5.json"],
      ["api/v1/compare.json", "Models sold by more than one provider, with price ranges and where they differ."],
      ["api/v1/compare/{family}.json", "Every variant of one model across providers, with its ratio to the model maker's own price.", "api/v1/compare/gpt-5.6-sol.json"],
      ["api/v1/differences.json", "Same model, global endpoint, priced differently from the model maker's own API."],
      ["api/v1/changes.json", "Change events (change / added / removed), newest first."],
      ["api/v1/providers.json", "Tracked providers, their sources and tracking start dates."],
      ["api/v1/all.json", "Everything, including all history, in one download."],
      ["api/v1/index.json", "Metadata: generation time, counts, units, licenses."],
      ["feed.xml", "Atom feed of price changes, for feed readers and Slack."],
    ];
    app.innerHTML = `
      <div class="doc">
        <section class="hero"><div><h1>Free JSON API</h1>
        <p>Plain static JSON files. No key, no sign-up, no rate limit to manage. CORS is open, so you can call it from a browser. Prices are USD per 1M tokens.</p></div></section>
        <div class="card" style="margin-bottom:18px">${ep.map(([path, desc, ex]) => `
          <div class="endpoint"><code class="path">GET /${esc(path)}</code><p>${esc(desc)} <a href="${esc(ex || path)}" target="_blank" rel="noopener">open ↗</a></p></div>`).join("")}
        </div>
        <h2>Examples</h2>
<pre>curl -s ${esc(base)}api/v1/prices.json | jq '.[] | select(.model=="claude-opus-4.5")'</pre>
<pre>// JavaScript: what did a model cost on a given day?
const doc = await (await fetch("${esc(base)}api/v1/models/openai/gpt-5.4.json")).json();
const offer = doc.offers.find(o =&gt; o.tier === "standard" &amp;&amp; o.context === "short");
const on = (day) =&gt; offer.history.find(p =&gt; p.from &lt;= day &amp;&amp; (p.to === null || day &lt; p.to));
console.log(on("2026-12-01")?.prices);</pre>
<pre># Python: estimate a workload's cost
import httpx
prices = httpx.get("${esc(base)}api/v1/prices.json").json()
p = next(x for x in prices if x["provider"] == "anthropic" and x["model"] == "claude-sonnet-4.6" and x["tier"] == "standard")
print(2_000_000 * p["prices"]["input"] / 1e6 + 500_000 * p["prices"]["output"] / 1e6)</pre>
        <h2>Data model</h2>
        <p>A <b>model</b> at a <b>provider</b> has <b>variants</b> (tier × endpoint × region × context). Each variant has a <b>history</b> of half-open periods <code>[from, to)</code>; <code>to: null</code> is the current price. <code>precision</code> says how the start date is known: <code>official</code> (stated by the provider), <code>observed</code> (seen by our collector since the previous check), <code>first_seen</code> (already in effect when tracking began; the true start is earlier), or <code>backfill</code> (reconstructed from an archived copy of the price list; the date is the first archive copy showing that price).</p>
        <p>Price fields: <code>input</code>, <code>output</code>, <code>cache_read</code>, <code>cache_write</code> (short TTL: 5m Anthropic / 30m OpenAI), <code>cache_write_long</code> (long TTL: 1h / 12h).</p>
      </div>`;
  }

  // ------------------------------------------------------------------ boot
  (async () => {
    try {
      const [meta, providers, models] = await Promise.all([fetchJSON("index.json"), fetchJSON("providers.json"), fetchJSON("models.json")]);
      Object.assign(state, { meta, providers, models });
      const repo = document.getElementById("repo-link");
      repo.href = meta.repo;
      document.getElementById("generated").textContent = `Updated ${new Date(meta.generated_at).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" })}`;
      window.addEventListener("hashchange", route);
      let rt;
      window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => location.hash.startsWith("#/model/") && route(), 200); });
      route();
    } catch (err) {
      app.innerHTML = `<p class="empty">Could not load the price data (${esc(err.message)}). If you opened index.html from disk, serve the folder over HTTP instead, e.g. <code>python -m http.server</code>.</p>`;
    }
  })();
})();
