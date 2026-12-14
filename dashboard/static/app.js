import { drawChart, gauge, sparkline } from "./charts.js"

const $ = (selector) => document.querySelector(selector)
const main = $("main"),
  dialog = $("dialog")
const esc = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;")
const num = (n) => n.toLocaleString("en-US")
const sum = (rows, key) => rows.reduce((total, row) => total + row[key], 0)
const rate = (row) => (row.sent ? (100 * row.matched) / row.sent : null)
const pct = (n) => (n == null ? "—" : num(+n.toFixed(1)) + "%")
const icon = (name, size = 18) =>
  `<svg class="icon" aria-hidden="true" width="${size}" height="${size}"><use href="/icons.svg#${name}"/></svg>`
const button = (name, action, label) =>
  `<button class="square" data-action="${action}" aria-label="${label}" title="${label}">${icon(name)}</button>`
const dayLabel = (value) =>
  value
    ? new Date(value + "T12:00").toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : "—"
const span = () => `${dayLabel(data.series[0].date)} – ${dayLabel(data.series.at(-1).date)}`
const pages = {
  overview: ["Overview", "layout-grid"],
  domains: ["Domains", "globe"],
  inboxes: ["Inboxes", "inbox"],
  activity: ["Activity log", "activity"],
  plan: ["Warmup plan", "calendar-range"],
  checks: ["Setup checks", "list-checks"],
}
const info = {
  sent: "Original messages in the send log. This excludes automatic replies.",
  replies: "Automatic replies sent during the selected period, including replies to earlier messages.",
  rate: "Share of original sends with a matching reply in the database. This can include recovery replies and does not confirm delivery.",
  active: "Distinct inboxes that sent an original message during the selected period.",
  progress:
    "Average stored ramp day across inboxes with a known day. Each inbox tops out at 28 days. Progress measures time, not sender reputation.",
}
const metrics = [
  ["sent", "Emails sent", "send", "orange"],
  ["replies", "Replies sent", "reply", "purple"],
  ["rate", "Reply rate", "percent", "green"],
  ["active", "Active inboxes", "inbox", "blue"],
]
let data, domains, inboxes, total, loadedAt
let page = "overview",
  days = 14,
  bars = false,
  source = "auto"
let filters, request, toastTimer
const isDemo = () => source === "demo"
const mobile = matchMedia("(max-width: 840px)")
const dark = () => document.documentElement.dataset.theme === "dark"
try {
  document.documentElement.dataset.theme = localStorage.getItem("dw-theme") || "light"
} catch {}

function notify(text) {
  $("#toast").textContent = text
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => ($("#toast").textContent = ""), 3000)
}

function summarize(rows) {
  const sent = sum(rows, "sent"),
    replies = sum(rows, "replies"),
    matched = sum(rows, "matched")
  return { sent, replies, matched, rate: rate({ sent, matched }) }
}

function buildInventory() {
  const byDomain = new Map(data.domains.map((d) => [d.name, { ...d, members: [] }]))
  inboxes = data.inboxes.map((box) => {
    const counts = data.counts[box.email]
    const row = {
      ...box,
      ...counts,
      rate: rate(counts),
      stage: !box.day ? "Unknown" : box.day > data.ramp.length ? "Steady" : "Warming up",
      progress: box.day ? Math.min((box.day / data.ramp.length) * 100, 100) : null,
    }
    if (!byDomain.has(box.domain))
      byDomain.set(box.domain, { name: box.domain, source: "Unlisted", members: [] })
    byDomain.get(box.domain).members.push(row)
    return row
  })
  domains = Array.from(byDomain.values(), (d, index) => {
    const stages = new Set(d.members.map((m) => m.stage))
    const stage = !stages.size ? "No inboxes" : stages.size === 1 ? [...stages][0] : "Mixed"
    return {
      ...d,
      index,
      stage,
      count: d.members.length,
      ...summarize(d.members),
      progress: average(d.members),
    }
  })
  total = { ...summarize(data.series), active: Object.values(data.counts).filter((c) => c.sent).length }
}

function average(rows) {
  const known = rows.filter((row) => row.progress != null)
  return known.length ? Math.round(sum(known, "progress") / known.length) : null
}

async function load(nextSource = source, nextDays = days) {
  request?.abort()
  const current = (request = new AbortController())
  document.body.classList.add("loading")
  try {
    const result = await fetch(`/api/snapshot?days=${nextDays}&source=${nextSource}`, {
      signal: current.signal,
    })
    if (!result.ok) throw Error()
    const fresh = await result.json()
    if (current.signal.aborted) return
    data = fresh
    days = nextDays
    loadedAt = Date.now()
    const changed = data.source !== source
    source = data.source
    buildInventory()
    dialog.close()
    if (changed && nextSource !== "auto" && location.hash.includes("?"))
      history.replaceState(null, "", "#" + page)
    render(changed)
  } catch (error) {
    if (current.signal.aborted) return
    console.error(error)
    if (data) {
      notify("Refresh failed. Showing the previous snapshot.")
      render(false)
    } else {
      main.innerHTML = `<section class="card placeholder"><h2>Workspace unavailable</h2>
        <p>Check that the dashboard is running, then try again.</p>
        <button data-action="refresh" class="btn">Try again</button></section>`
    }
  } finally {
    if (request === current) document.body.classList.remove("loading")
  }
}

function updateTime() {
  if (!$("#stamp")) return
  const minutes = Math.floor((Date.now() - loadedAt) / 60000)
  $("#stamp").textContent = "Updated " + (minutes < 1 ? "just now" : minutes + "m ago")
}
setInterval(updateTime, 30000)

function chrome() {
  const issues = data.checks.filter((c) => !c.ok).length
  const badge = { domains: domains.length, inboxes: inboxes.length, checks: issues }
  $("nav").innerHTML = Object.entries(pages)
    .map(
      ([key, [name, symbol]]) =>
        (key === "overview" ? "<h3>Workspace</h3>" : key === "plan" ? "<h3>Tools</h3>" : "") +
        `<a href="#${key}" ${key === page ? 'aria-current="page"' : ""}>${icon(symbol, 19)}${name}
    ${badge[key] ? `<small class="${key}">${badge[key]}</small>` : ""}</a>`,
    )
    .join("")
  $("#workspace").innerHTML = `<button data-action="workspace" aria-haspopup="dialog">
    <span class="ws-icon">${icon(isDemo() ? "layers" : "database", 20)}</span>
    <span>${isDemo() ? "Demo workspace" : "Local workspace"}<small>${isDemo() ? "Sample data" : "Read-only"}</small></span>
    ${icon("chevrons-up-down", 16)}</button>`
  $("#toolbar").innerHTML = `${button(mobile.matches ? "menu" : "panel-left", "menu", "Toggle navigation")}
    <i class="divider"></i>
    <button class="compact-workspace" data-action="workspace"><img src="/mark.svg" alt="" width="23" height="26">
      ${isDemo() ? "Demo" : "Local"}${icon("chevron-down", 13)}</button>
    <button class="search" data-action="search" aria-keyshortcuts="Control+k Meta+k">${icon("search", 17)}
      <span>Search workspace</span> <kbd>Ctrl K</kbd></button>
    <div class="right"><span id="stamp"></span>${button("refresh-cw", "refresh", "Refresh data")}<i class="divider"></i>
    ${button(dark() ? "sun" : "moon", "theme", dark() ? "Use light theme" : "Use dark theme")}
    ${button("circle-question-mark", "help", "Help and shortcuts")}</div>`
  updateTime()
}

function options(items, value) {
  return items
    .map(
      ([v, label]) =>
        `<option value="${esc(v)}" ${String(v) === String(value) ? "selected" : ""}>${esc(label)}</option>`,
    )
    .join("")
}

function heading() {
  const report = !["checks", "plan"].includes(page)
  return `<div class="heading"><h1>${pages[page][0]}</h1>
    ${
      report
        ? `<div class="actions"><label class="btn" title="${span()}">${icon("calendar-days", 16)}
      <select aria-label="Reporting period" id="period">${options(
        [7, 14, 30].map((n) => [n, `Last ${n} days`]),
        days,
      )}</select>${icon("chevron-down", 14)}
    </label><button class="btn primary" data-action="export">${icon("download", 16)}Export CSV</button></div>`
        : `<span class="muted">${icon(isDemo() ? "layers" : "lock-keyhole", 15)}${isDemo() ? "Example settings" : "Read-only"}</span>`
    }</div>`
}

function change(metric) {
  const old = metric === "rate" ? rate(data.previous) : data.previous[metric]
  if (total[metric] == null || old == null || (!old && metric !== "rate"))
    return '<span class="dim">No comparison</span>'
  const delta = +(metric === "rate" ? total.rate - old : (total[metric] / old - 1) * 100).toFixed(1)
  return `<span class="delta ${delta < 0 ? "down" : delta === 0 ? "flat" : ""}">
    ${delta === 0 ? "" : icon(delta < 0 ? "arrow-down-right" : "arrow-up-right", 14)}${Math.abs(delta)}${metric === "rate" ? " pp" : "%"}</span>
    <span class="dim">vs prev. ${days}d</span>`
}

function cards() {
  return `<div class="metrics">${metrics
    .map(
      ([key, name, symbol, color]) =>
        `<button class="card metric ${color} ${total[key] >= 100000 ? "large" : ""}" data-action="info" data-id="${key}" title="${info[key]}">
      <span class="label"><i class="tile">${icon(symbol, 17)}</i>${name}</span>
      <b>${key === "rate" ? pct(total.rate) : num(total[key])}</b>
      <span class="comparison">${change(key)}</span>
      ${sparkline(
        key,
        data.series.map((d) => (key === "rate" ? rate(d) : d[key])),
      )}
    </button>`,
    )
    .join("")}</div>`
}

function plot(label, n) {
  return `<div id="plot" tabindex="0" role="slider" aria-label="${label}, use arrow keys to explore days"
    aria-valuemin="1" aria-valuemax="${n}" aria-valuenow="${n}"></div>`
}

function charts() {
  const unknown = inboxes.filter((row) => !row.day).length
  return `<div class="analytics">
    <section class="card volume">
      <div class="card-head"><h2>Email volume</h2>
        <div class="legend"><span><i class="dot orange"></i>Sent</span><span><i class="dot purple"></i>Replies</span></div>
        <div class="switch">${["chart-spline", "chart-column"]
          .map(
            (name, i) =>
              `<button aria-label="${i ? "Bar" : "Line"} chart" aria-pressed="${bars === !!i}" data-action="chart" data-id="${i}">${icon(name, 16)}</button>`,
          )
          .join("")}</div>
      </div>
      ${total.sent || total.replies ? plot("Email volume", days) : empty("No messages in this period", "Try a longer reporting period.")}
    </section>
    <section class="card progress">
      <div class="card-head"><h2>Warmup progress</h2><button class="subtle" data-action="info" data-id="progress" aria-label="How progress is calculated">${icon("info", 16)}</button></div>
      ${gauge(average(inboxes))}
      <div class="stages">${["Warming up", "Steady", ...(unknown ? ["Unknown"] : [])]
        .map(
          (stage) =>
            `<a href="#inboxes?stage=${encodeURIComponent(stage)}"><i class="dot ${stage === "Steady" ? "green" : stage === "Unknown" ? "gray" : "orange"}"></i>
        ${stage}<b>${inboxes.filter((i) => i.stage === stage).length}</b></a>`,
        )
        .join("")}</div>
    </section>
  </div>`
}

const marks = [
  '<path d="M2 21 12 3l3 5-7 13zm9 0 5-10 6 10z"/>',
  '<path d="M12 0v24M0 12h24M4 4l16 16M4 20 20 4" stroke="currentColor" stroke-width="4"/>',
  '<path d="M2 8 12 2l10 6-10 6zM2 12l3-2 7 4 7-4 3 2-10 6zM2 16l3-2 7 4 7-4 3 2-10 6z"/>',
  '<circle cx="8" cy="12" r="7"/><circle cx="16" cy="12" r="7" opacity=".55"/>',
  '<path d="M12 1 4 12h4L2 20h8v3h4v-3h8l-6-8h4Z"/>',
  '<path d="M2 2h20L12 12H2zm0 12h11L2 24z"/>',
]
function logo(domain) {
  const i = domain.index % marks.length
  return `<i class="tile logo ${["purple", "orange", "blue", "pink", "green", "blue"][i]}">
    <svg viewBox="0 0 24 24" width="17" height="17" fill="currentColor" aria-hidden="true">${marks[i]}</svg></i>`
}
function stageBadge(stage) {
  const color =
    { "Warming up": "orange", Steady: "green", Mixed: "purple", Reply: "purple", Send: "orange" }[stage] ||
    "gray"
  return `<span class="badge ${color}"><i class="dot"></i>${stage}</span>`
}
function bar(n) {
  if (n == null) return "—"
  return `<span class="bar ${n === 100 ? "green" : "orange"}"><i><i style="width:${Math.round(n)}%"></i></i>${Math.round(n)}%</span>`
}
const traffic = [
  ["sent", "Sent"],
  ["matched", "Answered"],
  ["rate", "Reply rate"],
]
const columns = {
  domains: [
    ["name", "Domain"],
    ["stage", "Status"],
    ["count", "Inboxes"],
    ...traffic,
    ["progress", "Progress"],
  ],
  inboxes: [["email", "Inbox"], ["stage", "Status"], ["day", "Day"], ...traffic, ["progress", "Progress"]],
  activity: [
    ["at", "Date and time"],
    ["kind", "Event"],
    ["from", "From"],
    ["to", "To"],
  ],
}
function tableType() {
  return page === "overview" ? "domains" : page
}
const pageSize = 12
function rowsForTable() {
  const type = tableType()
  let rows = { domains, inboxes, activity: data.activity }[type]
  if (page === "overview") return [...rows].sort((a, b) => b.sent - a.sent)
  const { search, stage, domain, kind, key, dir } = filters
  rows = rows.filter(
    (r) =>
      (!stage || r.stage === stage) &&
      (!kind || r.kind === kind) &&
      (!domain || r.domain === domain) &&
      [r.name, r.email, r.from, r.to].some((s) => s?.toLowerCase().includes(search.trim().toLowerCase())),
  )
  if (key)
    rows.sort((a, b) => {
      if (a[key] == null || b[key] == null) return (a[key] == null) - (b[key] == null)
      if (key === "at") return dir * (Date.parse(a.at) - Date.parse(b.at))
      return dir * (typeof a[key] === "string" ? a[key].localeCompare(b[key]) : a[key] - b[key])
    })
  return rows
}
function empty(title, detail) {
  return `<div class="placeholder">${icon("package-open", 30)}<h2>${title}</h2><p>${detail}</p></div>`
}
function cell(key, row) {
  switch (key) {
    case "name":
      return `<button class="row-link" data-action="domain" data-id="${esc(row.name)}">${logo(row)}${esc(row.name)}</button>`
    case "email":
      return `<button class="row-link" data-action="inbox" data-id="${esc(row.email)}">${esc(row.email)}</button>`
    case "stage":
      return stageBadge(row.stage)
    case "kind":
      return stageBadge(row.kind === "send" ? "Send" : "Reply")
    case "progress":
      return bar(row.progress)
    case "rate":
      return pct(row.rate)
    case "at":
      return esc(dayLabel(row.at.slice(0, 10)) + " · " + row.at.slice(11, 19))
    default:
      return esc(row[key] == null ? "—" : num(row[key]))
  }
}
function table() {
  const compact = page === "overview"
  const rows = rowsForTable(),
    type = tableType()
  if (!rows.length) return empty("No results", "Try another filter or reporting period.")
  const limit = compact ? 5 : pageSize
  filters.index = Math.max(0, Math.min(filters.index, Math.ceil(rows.length / limit) - 1))
  const start = filters.index * limit
  const subset = rows.slice(start, start + limit)
  const arrow =
    type === "activity" ? "" : `<td class="end" aria-hidden="true">${icon("chevron-right", 16)}</td>`
  const heads = columns[type]
    .map(([key, label]) => {
      const sorted = filters.key === key
      const dir = filters.dir === 1 ? "ascending" : "descending"
      return `<th class="col-${key}" ${sorted ? 'aria-sort="' + dir + '"' : ""}>${
        compact
          ? label
          : `<button data-action="sort" data-id="${key}">${label}${icon(sorted ? (filters.dir === 1 ? "arrow-up" : "arrow-down") : "arrow-up-down", 12)}</button>`
      }</th>`
    })
    .join("")
  return `<div class="overflow"><table class="${type}"><thead><tr>${heads}${arrow ? '<th role="presentation"></th>' : ""}</tr></thead>
    <tbody>${subset
      .map(
        (row) =>
          `<tr>${columns[type]
            .map(([key, label]) => `<td data-label="${label}" class="col-${key}">${cell(key, row)}</td>`)
            .join("")}${arrow}</tr>`,
      )
      .join("")}</tbody></table></div>
    ${
      compact
        ? ""
        : `<div class="pagination"><span>${start + 1}–${start + subset.length} of ${num(rows.length)}</span>
      <button class="btn" data-action="prev" aria-label="Previous page" ${start ? "" : "disabled"}>${icon("chevron-left", 15)}</button>
      <button class="btn" data-action="next" aria-label="Next page" ${start + limit >= rows.length ? "disabled" : ""}>${icon("chevron-right", 15)}</button></div>`
    }`
}
function filterSelect(name, label, values) {
  return `<label class="btn"><select aria-label="${label}" data-filter="${name}">
    ${options([["", label], ...values.map((v) => [v, name === "kind" ? (v === "send" ? "Send" : "Reply") : v])], filters[name])}
    </select>${icon("chevron-down", 14)}</label>`
}
function inventory() {
  const activity = page === "activity"
  return `<section class="card list">
    ${activity ? '<p class="log-limit">Showing up to the latest 200 events. Filters and exports apply to this selection.</p>' : ""}
    <div class="filters"><label class="input">${icon("search", 16)}
      <input type="search" id="filter" placeholder="Search ${activity ? "addresses" : page}" aria-label="Filter results" value="${esc(filters.search)}"></label>
      ${
        page === "inboxes"
          ? filterSelect(
              "domain",
              "All domains",
              domains.map((d) => d.name),
            )
          : ""
      }
      ${
        activity
          ? filterSelect("kind", "All events", ["send", "reply"])
          : filterSelect("stage", "All statuses", [
              ...new Set(
                [...(page === "domains" ? domains : inboxes).map((r) => r.stage), filters.stage].filter(
                  Boolean,
                ),
              ),
            ])
      }
      <button class="text-btn" data-action="clear">Reset</button>
    </div><div class="mobile-sort">
      <label>Sort by <select id="sort">${options([["", "Default"], ...columns[page]], filters.key)}</select>${icon("chevron-down", 14)}</label>
      <button class="square" data-action="reverse" aria-label="Reverse sort" ${filters.key ? "" : "disabled"}>${icon(filters.dir === 1 ? "arrow-up" : "arrow-down", 15)}</button>
    </div><div id="results">${table()}</div></section>
    <p class="foot">${activity ? "Server local time" : "Answered counts original sends with a matching reply"} · ${span()}</p>`
}

function overview() {
  const unlisted = Object.keys(data.counts).length > inboxes.length
  return `${cards()}${charts()}
    <section class="card top"><div class="card-head"><h2>Top domains</h2>
      <a class="text-btn" href="#domains">View all ${icon("arrow-right", 15)}</a></div>${table()}</section>
    <p class="foot">${span()} · Server local time${unlisted ? " · Totals include senders outside the current inventory." : ""}</p>`
}

function plan() {
  const p = data.plan
  const hour = (h) => String(h).padStart(2, "0") + ":00"
  const stats = [
    [
      "clock-3",
      "Weekday window",
      p.start == null || p.end == null ? "—" : hour(p.start) + " – " + hour(p.end),
    ],
    ["mail", "Daily cap", p.cap == null ? "—" : p.cap + " / inbox"],
    ["refresh-cw", "Poll step", p.poll == null ? "—" : p.poll + " min"],
    [
      "reply",
      "Reply delay",
      p.min_reply == null || p.max_reply == null ? "—" : p.min_reply + " – " + p.max_reply + " min",
    ],
  ]
  return `<div class="metrics plan">${stats
    .map(
      ([symbol, label, value]) =>
        `<div class="card metric orange"><span class="label"><i class="tile">${icon(symbol, 17)}</i>${label}</span><b>${value}</b></div>`,
    )
    .join("")}</div>
    <section class="card volume plan"><div class="card-head"><h2>Daily sends per inbox</h2><span class="muted">28-day baseline</span></div>
      ${p.cap ? plot("Baseline quota", data.ramp.length) : empty("No baseline", "Check the daily cap in your configuration.")}
      <p class="foot">Warmup day · Weekends advance the day count even when original sends pause.</p></section>
    <section class="card details"><h2>How the schedule works</h2>
      <p>The baseline applies the global cap to each ramp day. The planner defaults to 18 sends when the cap is unset. Cohorts can override the plan, and the sender still checks an explicit global cap.</p>
      <p>After day 28 the uncapped baseline stays at 35. Replies run separately and can continue outside the send window. All times follow the worker’s local clock.</p>
      <a class="text-btn" href="#checks">Review setup checks ${icon("arrow-right", 15)}</a></section>`
}

function checks() {
  const issues = data.checks.filter((row) => !row.ok).length
  return `<section class="card"><div class="card-head"><h2>${isDemo() ? "Example checks" : "Local configuration"}</h2>
    <span class="badge ${issues ? "orange" : "green"}">${data.checks.length - issues} of ${data.checks.length} passed</span></div>
    ${data.checks
      .map(
        (
          row,
        ) => `<div class="check ${row.ok ? "green" : "orange"}"><i class="tile">${icon(row.ok ? "circle-check" : "triangle-exclamation-point")}</i>
      <div><b>${esc(row.title)}</b><p>${esc(row.detail)}</p></div><span class="badge ${row.ok ? "green" : "orange"}">${row.ok ? "Passed" : "Review"}</span></div>`,
      )
      .join("")}
    </section><section class="card details"><h2>${isDemo() ? "About this sample" : "What these checks cover"}</h2>
    <p>${
      isDemo()
        ? "These are illustrative results. The demo uses synthetic records and never reads your local configuration."
        : "These checks read local settings and look for required values. They don’t test authentication, routing, delivery or whether the worker is running."
    }</p>
    ${
      isDemo()
        ? '<button data-action="workspace" class="text-btn">Workspace options ' +
          icon("arrow-right", 15) +
          "</button>"
        : "<p>Review config.yaml, .env and your catch-all credentials in the project directory. Refresh this page after editing. Restart any running worker for changes to take effect.</p>"
    }</section>`
}

function noDatabase() {
  const error = data.state === "unavailable"
  return `<section class="card placeholder">${icon(error ? "circle-exclamation-point" : "database", 36)}
    <h2>${error ? "Couldn’t read warmup.db" : "No inboxes yet"}</h2>
    <p>${
      error
        ? "Check that the database is readable and has the expected tables. Then refresh the workspace."
        : "Review your local settings, then run python setup.py to create the inbox inventory."
    }</p>
    <a href="#checks" class="btn primary">Setup checks ${icon("arrow-right", 15)}</a>
    <button class="btn" data-action="workspace">Workspace options</button></section>`
}

function render(reset = true) {
  const [key, params] = location.hash.slice(1).split("?")
  page = Object.hasOwn(pages, key) ? key : "overview"
  const query = new URLSearchParams(params)
  if (reset || !filters) {
    const domain = query.get("domain"),
      stage = query.get("stage")
    filters = {
      search: "",
      kind: "",
      key: "",
      dir: 1,
      index: 0,
      stage: page === "inboxes" && ["Warming up", "Steady", "Unknown"].includes(stage) ? stage : "",
      domain: page === "inboxes" && domains.some((d) => d.name === domain) ? domain : "",
    }
  }
  document.title = pages[page][0] + " · darkzwarmer"
  chrome()
  const unavailable = !inboxes.length && data.activity.length === 0
  const content =
    page === "plan"
      ? plan()
      : page === "checks"
        ? checks()
        : unavailable
          ? noDatabase()
          : page === "overview"
            ? overview()
            : inventory()
  const stale = inboxes.filter((i) => !i.day || i.reset !== data.series.at(-1).date).length
  const reminder =
    stale && ["overview", "inboxes", "domains"].includes(page)
      ? `<p class="notice">${icon("clock-3", 16)}Warmup state is missing or out of date for ${stale} ${stale === 1 ? "inbox" : "inboxes"}. Progress uses the last stored day.</p>`
      : ""
  main.innerHTML = heading() + reminder + content
  if (unavailable && $('[data-action="export"]')) $('[data-action="export"]').disabled = true
  drawChart(
    $("#plot"),
    page === "plan" ? data.ramp.map((n) => ({ quota: Math.min(n, data.plan.cap) })) : data.series,
    bars || page === "plan",
    page === "plan",
  )
}

function modal(title, body, mode = "") {
  dialog.className = mode
  dialog.innerHTML = `<div class="dialog-head"><h2 id="dialog-title">${esc(title)}</h2>${button("x", "close", "Close")}</div>${body}`
  if (!dialog.open) dialog.showModal()
  dialog.scrollTop = 0
}
function workspace() {
  const option = (key, symbol, name, description) =>
    `<button class="option" data-action="switch" data-id="${key}">${icon(symbol, 22)}
      <span><b>${name}</b><small>${description}</small></span>${key === source ? icon("check") : ""}</button>`
  modal(
    "Workspace",
    option(
      "demo",
      "layers",
      "Demo workspace",
      isDemo()
        ? "Sample data through " + dayLabel(data.series.at(-1).date)
        : "Explore a synthetic fleet in memory",
    ) +
      (data.demoOnly
        ? "<p>Demo-only mode is on. Run python -m dashboard without --demo for access to the local workspace.</p>"
        : option("local", "database", "Local workspace", "Read warmup.db and check local setup")) +
      "<p>This dashboard can’t send mail or change worker settings.</p>",
  )
}
function detail(key, name) {
  const group = key === "domain"
  const row = group ? domains.find((d) => d.name === name) : inboxes.find((i) => i.email === name)
  if (!row) return
  const domain = group ? row : domains.find((d) => d.name === row.domain)
  const stats = [
    ["Status", stageBadge(row.stage)],
    ["Receiving method", domain.source],
    ...(group
      ? [["Inboxes", row.count]]
      : [
          ["Ramp day", esc(row.day ?? "—")],
          ["Created", esc(dayLabel(row.created))],
          ["Last reset", esc(dayLabel(row.reset))],
        ]),
    ["Warmup progress", bar(row.progress)],
    ["Emails sent", num(row.sent)],
    ["Answered", num(row.matched)],
    ["Reply rate", pct(row.rate)],
    ["Replies sent", num(row.replies)],
  ]
  modal(
    name,
    `<p>${span()}</p><dl>${stats.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
    ${
      group
        ? `<div class="dialog-head"><h2>Inboxes</h2>
      <a class="text-btn" href="#inboxes?domain=${encodeURIComponent(name)}">View all ${icon("arrow-right", 14)}</a></div>
      ${row.members
        .slice(0, 8)
        .map(
          (m) =>
            `<button data-action="inbox" data-id="${esc(m.email)}" class="option">${icon("inbox")}<span>${esc(m.email)}</span>${icon("chevron-right", 16)}</button>`,
        )
        .join("")}`
        : `<button class="option" data-action="domain" data-id="${esc(domain.name)}">${logo(domain)}<span>${esc(domain.name)}</span>${icon("chevron-right")}</button>`
    }
    <p>Progress reflects the last stored day. Activity is attributed to the sending inbox.</p>`,
    "drawer",
  )
  dialog.querySelector("button").focus()
}

function search() {
  modal(
    "Search workspace",
    `<label class="input">${icon("search")}<input type="search" id="query" placeholder="Find a page, domain or inbox" aria-label="Search workspace"></label><div id="matches"></div>`,
  )
  const input = $("#query")
  input.focus()
  const results = [
    ...Object.entries(pages).map(([key, [name, symbol]]) => ({ key, name, symbol })),
    ...domains.map((d) => ({ name: d.name, kind: "domain", symbol: "globe" })),
    ...inboxes.map((i) => ({ name: i.email, kind: "inbox", symbol: "inbox" })),
  ]
  input.oninput = () => {
    const hits = results
      .filter((r) => r.name.toLowerCase().includes(input.value.trim().toLowerCase()))
      .slice(0, 10)
    $("#matches").innerHTML =
      hits
        .map((r) => {
          const label = icon(r.symbol) + "<span>" + esc(r.name) + "</span>" + icon("chevron-right", 15)
          return r.key
            ? `<a class="option" href="#${r.key}">${label}</a>`
            : `<button class="option" data-action="${r.kind}" data-id="${esc(r.name)}">${label}</button>`
        })
        .join("") || "<p>No matches. Try a shorter name.</p>"
  }
  input.oninput()
}
function help() {
  modal(
    "Help and shortcuts",
    `<p>${isDemo() ? "You’re viewing synthetic data through " + dayLabel(data.series.at(-1).date) + "." : "Local data comes from warmup.db and configuration files."}
    Use the workspace menu at the bottom of the sidebar to see your options.</p>
    <h3>Explore the report</h3><p>Click any metric for its definition. Select a domain or inbox to inspect its history. Exports include all filtered rows across pages. Overview exports daily totals.</p>
    <dl><div><dt>Search workspace</dt><dd><kbd>Ctrl K</kbd></dd></div>
      <div><dt>Explore a focused chart</dt><dd><kbd>←</kbd> <kbd>→</kbd></dd></div>
      <div><dt>Close a panel</dt><dd><kbd>Esc</kbd></dd></div></dl>
    <p>Only logged events are counted. The dashboard can’t determine delivery, inbox placement or worker uptime.</p>`,
  )
}
function explain(key) {
  const label = metrics.find((m) => m[0] === key)?.[1] || "Warmup progress"
  modal(
    label,
    `<p>${info[key]}</p>` +
      (key === "progress"
        ? '<p>Inboxes on days 1–28 are warming up. They move to steady on day 29. If the worker is stopped, the stored day can be stale.</p><a class="text-btn" href="#plan">View warmup plan ' +
          icon("arrow-right", 15) +
          "</a>"
        : `<p>${span()} · Compared to the previous ${days} calendar days. ${key === "rate" ? "Changes are in percentage points (pp). Days with no sends have no rate." : "Changes are relative to the previous total."}</p>
    <p>The small chart shows daily values. Its scale adjusts to the range of this metric.</p>`),
  )
}

function exportCSV() {
  const overview = page === "overview"
  const rows = overview ? data.series.map((d) => ({ ...d, rate: rate(d) })) : rowsForTable()
  if (!rows.length) return notify("No rows to export.")
  const fields = overview
    ? [["date", "Date"], ...traffic, ["replies", "Replies sent"], ["active", "Active inboxes"]]
    : [
        ...columns[page],
        ...(page === "domains" ? [["source", "Receiving method"]] : []),
        ...(page === "activity" ? [] : [["replies", "Replies sent"]]),
      ]
  function quote(value) {
    let text = String(value ?? "")
    if (/^[\s]*[=+@-]/.test(text)) text = "'" + text
    return '"' + text.replaceAll('"', '""') + '"'
  }
  const records = [
    fields.map(([, label]) => label),
    ...rows.map((row) =>
      fields.map(([key]) =>
        ["rate", "progress"].includes(key) && row[key] != null ? pct(row[key]) : row[key],
      ),
    ),
  ]
  const csv = records.map((r) => r.map(quote).join(",")).join("\r\n")
  const link = document.createElement("a")
  link.href = URL.createObjectURL(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }))
  link.download = `darkzwarmer-${source}-${page}-${data.series[0].date}-${data.series.at(-1).date}.csv`
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

function updateTable() {
  $("#results").innerHTML = table()
  $("#sort").value = filters.key
  const reverse = $('[data-action="reverse"]')
  reverse.disabled = !filters.key
  reverse.innerHTML = icon(filters.dir === 1 ? "arrow-up" : "arrow-down", 15)
}
function closeNav() {
  document.body.classList.remove("open")
  $("#sidebar").inert = mobile.matches
  $("#shell").inert = false
}
function toggleNav() {
  if (!mobile.matches) {
    document.body.classList.toggle("collapsed")
  } else if (document.body.classList.contains("open")) {
    closeNav()
    $('[data-action="menu"].square').focus()
  } else {
    document.body.classList.add("open")
    $("#sidebar").inert = false
    $("#shell").inert = true
    $("nav a").focus()
  }
}

const actions = {
  menu: toggleNav,
  search,
  help,
  workspace,
  info: explain,
  export: exportCSV,
  refresh: () => load(),
  switch: (id) => {
    closeNav()
    dialog.close()
    load(id)
  },
  close: () => dialog.close(),
  theme: () => {
    document.documentElement.dataset.theme = dark() ? "light" : "dark"
    try {
      localStorage.setItem("dw-theme", document.documentElement.dataset.theme)
    } catch {}
    chrome()
  },
  domain: (id) => detail("domain", id),
  inbox: (id) => detail("inbox", id),
  chart: (id) => {
    bars = id === "1"
    document
      .querySelectorAll(".switch button")
      .forEach((b) => b.setAttribute("aria-pressed", b.dataset.id === id))
    drawChart($("#plot"), data.series, bars)
  },
  clear: () => {
    history.replaceState(null, "", "#" + page)
    render()
  },
  prev: () => {
    filters.index--
    updateTable()
    main.scrollIntoView()
  },
  next: () => {
    filters.index++
    updateTable()
    main.scrollIntoView()
  },
  reverse: () => {
    filters.dir *= -1
    filters.index = 0
    updateTable()
  },
  sort: (key) => {
    filters.dir =
      filters.key === key
        ? -filters.dir
        : ["name", "email", "stage", "from", "to", "kind"].includes(key)
          ? 1
          : -1
    filters.index = 0
    filters.key = key
    updateTable()
    const heading = $(`[data-action="sort"][data-id="${key}"]`)
    if (heading?.offsetWidth) heading.focus()
  },
}
document.addEventListener("click", (e) => {
  const target = e.target
  if (target === dialog) {
    const r = dialog.getBoundingClientRect()
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close()
  }
  const link = target.closest("a")
  if (link?.classList.contains("skip")) {
    e.preventDefault()
    main.focus()
    return
  }
  if (link) {
    dialog.close()
    closeNav()
    if (link.hash === location.hash && data) render()
    return
  }
  const control = target.closest("[data-action]") || target.closest("tbody tr")?.querySelector(".row-link")
  if (control) actions[control.dataset.action](control.dataset.id)
})
document.addEventListener("input", (e) => {
  if (e.target.id !== "filter") return
  filters.search = e.target.value
  filters.index = 0
  updateTable()
})
document.addEventListener("change", (e) => {
  if (e.target.id === "period") load(source, Number(e.target.value))
  if (e.target.id === "sort") actions.sort(e.target.value)
  if (e.target.dataset.filter) {
    filters[e.target.dataset.filter] = e.target.value
    filters.index = 0
    updateTable()
  }
})
document.addEventListener("keydown", (e) => {
  if (!data) return
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault()
    closeNav()
    search()
  }
  if (e.key === "Escape" && !dialog.open && document.body.classList.contains("open")) toggleNav()
  if ($("#matches")) {
    const items = [$("#query"), ...document.querySelectorAll("#matches .option")]
    const index = items.indexOf(document.activeElement)
    if (e.key === "Enter" && index === 0) {
      e.preventDefault()
      items[1]?.click()
    }
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault()
      items[(index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus()
    }
  }
})
dialog.addEventListener("close", () => {
  if (!dialog.open) dialog.replaceChildren()
})
mobile.addEventListener("change", () => {
  closeNav()
  if (data) chrome()
})
window.addEventListener("hashchange", () => {
  if (data) render()
  window.scrollTo(0, 0)
  main.focus({ preventScroll: true })
})
closeNav()
load()
