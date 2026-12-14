// Render only measured values. Curves flatten at local extrema to avoid overshoots.
const number = new Intl.NumberFormat("en-US")
const date = (value, full = false) =>
  new Date(value + "T12:00").toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(full ? { weekday: "short" } : {}),
  })

function curve(points) {
  const slopes = points.map(([, y], i) => {
    const a = y - (points[i - 1]?.[1] ?? y)
    const b = (points[i + 1]?.[1] ?? y) - y
    return a * b > 0 ? (2 * a * b) / (a + b) : 0
  })
  return points.reduce((path, [x, y], i) => {
    if (!i) return `M${x},${y}`
    const [px, py] = points[i - 1]
    const c = (x - px) / 3
    return path + ` C${px + c},${py + slopes[i - 1] / 3} ${x - c},${y - slopes[i] / 3} ${x},${y}`
  }, "")
}

function trace(id, points, base, color, spark = false) {
  const d = curve(points)
  return `<defs><linearGradient id="${id}" x2="0" y2="1">
    <stop stop-color="${color}" stop-opacity="${spark ? 0.22 : 0.17}"/>
    <stop offset="1" stop-color="${color}" stop-opacity="0"/>
  </linearGradient></defs>
  <path d="${d} L${points.at(-1)[0]},${base} H${points[0][0]} Z" fill="url(#${id})"/>
  <path d="${d}" stroke="${color}" stroke-width="${spark ? 1.9 : 2.6}" stroke-linecap="round" fill="none"/>`
}

export function sparkline(id, values) {
  // Break the line where the daily rate has no denominator.
  const valid = values.filter((n) => n != null)
  if (valid.length < 2) return ""
  const min = Math.min(...valid)
  const span = Math.max(1, Math.max(...valid) - min)
  let path = "",
    run = []
  values.concat(null).forEach((n, i) => {
    if (n == null) {
      if (run.length > 1) path += trace(id + i, run, 44, "currentColor", true)
      run = []
    } else run.push([2 + (i * 96) / (values.length - 1), 34 - (29 * (n - min)) / span])
  })
  return `<svg class="spark" viewBox="0 0 100 44" aria-hidden="true">${path}</svg>`
}

export function gauge(percent) {
  const ticks = Array.from({ length: 56 }, (_, i) => {
    const color = i < Math.round(percent * 0.56) ? `hsl(${37 - i * 0.55} 100% 56%)` : "var(--rail)"
    return `<path transform="rotate(${(i * 180) / 55} 126 126)" d="M5 126h25" stroke="${color}"/>`
  })
  return `<div class="gauge">
    <svg viewBox="0 0 252 132" stroke-width="3.7" stroke-linecap="round" aria-hidden="true">${ticks.join("")}</svg>
    <div><b>${percent == null ? "—" : percent + "%"}</b><span>Avg. progress</span></div>
  </div>`
}

function scale(peak) {
  const interval = Math.max(1, peak / 4)
  const unit = 10 ** Math.floor(Math.log10(interval))
  return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((v) => Math.ceil(v * unit)).find((v) => v >= interval)
}

// Re-measure the plot when the sidebar or viewport changes size.
let observer
export function drawChart(host, series, bars, plan = false) {
  observer?.disconnect()
  if (!host) return
  const tracks = plan
    ? [["quota", "Baseline", "var(--orange)"]]
    : [
        ["sent", "Sent", "var(--orange)"],
        ["replies", "Replies", "var(--purple)"],
      ]
  const tick = scale(Math.max(...series.flatMap((row) => tracks.map(([key]) => row[key]))))
  observer = new ResizeObserver(() => {
    const { clientWidth: width, clientHeight: height } = host
    if (!width || !height) return
    const base = height - 31
    const left = 18 + number.format(4 * tick).length * 7
    const right = width - 19
    const step = (right - left) / (series.length - (bars ? 0 : 1))
    const x = (i) => left + (i + (bars ? 0.5 : 0)) * step
    const y = (value) => base - ((base - 12) * value) / (4 * tick)
    let svg = ""
    for (let i = 0; i <= 4; i++) {
      const h = y(i * tick)
      svg += `<text x="${left - 12}" y="${h + 4}" text-anchor="end">${number.format(i * tick)}</text>
        <path d="M${left} ${h}H${right}" stroke="var(--line)" stroke-dasharray="${i ? "4 4" : "none"}"/>`
    }
    const gap = Math.ceil((plan ? 40 : 56) / step)
    series.forEach((row, i) => {
      const last = series.length - 1
      if (i !== last && (i % gap || i > last - gap)) return
      svg += `<text x="${x(i)}" y="${height - 4}" text-anchor="middle">${plan ? i + 1 : date(row.date)}</text>`
    })
    tracks.forEach(([key, , color], index) => {
      const coords = series.map((d, i) => [x(i), y(d[key])])
      if (!bars) svg += trace("fill-" + key, coords, base, color)
      else {
        const w = Math.min(27, (step * 0.72) / tracks.length)
        coords.forEach(([cx, cy]) => {
          const dx = cx + (index - tracks.length / 2) * w
          svg += `<rect x="${dx}" y="${cy}" width="${Math.max(w - 1, 1)}" height="${base - cy}" rx="${Math.min(4, w / 4)}" fill="${color}"/>`
        })
      }
    })
    host.innerHTML = `<svg width="${width}" height="${height}" aria-hidden="true">${svg}<g class="marker"></g></svg><div class="tooltip" hidden></div>`
    const tip = host.lastElementChild
    const marker = host.querySelector(".marker")
    let index = series.length - 1
    function show(i) {
      index = Math.max(0, Math.min(series.length - 1, i))
      const row = series[index]
      marker.innerHTML =
        `<path d="M${x(index)} 8V${base}" stroke="var(--sub)" stroke-dasharray="3 3"/>` +
        tracks
          .map(([key, , color]) =>
            bars
              ? ""
              : `<circle cx="${x(index)}" cy="${y(row[key])}" r="5" fill="${color}" stroke="var(--panel)" stroke-width="2"/>`,
          )
          .join("")
      tip.hidden = false
      tip.innerHTML =
        `<b>${plan ? "Day " + (index + 1) : date(row.date, true)}</b>` +
        tracks
          .map(
            ([key, label, color]) =>
              `<span><i class="dot" style="background:${color}"></i>${label}<strong>${number.format(row[key])}</strong></span>`,
          )
          .join("")
      tip.style.left =
        Math.max(0, x(index) + (x(index) + tip.offsetWidth + 14 > width ? -tip.offsetWidth - 12 : 12)) + "px"
      host.setAttribute("aria-valuenow", index + 1)
      host.setAttribute("aria-valuetext", tip.innerText)
    }
    function hide() {
      tip.hidden = true
      marker.innerHTML = ""
    }
    host.onpointermove = host.onpointerdown = (e) =>
      show(Math.round((e.clientX - host.getBoundingClientRect().left - x(0)) / step))
    host.onpointerleave = host.onblur = hide
    host.onfocus = () => show(index)
    host.onkeydown = (e) => {
      const keys = {
        ArrowRight: index + 1,
        ArrowUp: index + 1,
        ArrowLeft: index - 1,
        ArrowDown: index - 1,
        Home: 0,
        End: series.length - 1,
      }
      if (e.key in keys) {
        e.preventDefault()
        show(keys[e.key])
      }
      if (e.key === "Escape") hide()
    }
  })
  observer.observe(host)
}
