#!/usr/bin/env node
// Feed of the chart/card signals (WIN) for the demo executor. Reuses the card's own code
// (regime-dashboard/src: cardInputs.js + instagramSignalMetrics.js) so the entries are the ones the page publishes.
//
// Stability rule ("option 2", decided by Breno on 2026-12-02): the divergence engine MOVES a divergence to the next
// pivot while price keeps making new extremes (it keeps only the last one), so the final card shows signals that did not
// exist when the bar closed, and hides ones that did. For trading we need a causal list:
//   - only CLOSED bars are used;
//   - one operation per divergence anchor (direction + first pivot time), at the FIRST emission;
//   - a frozen signal never moves and never disappears, even if the engine later moves or drops the divergence.
// The published card is NOT changed by this script.
//
// Usage:
//   node scripts/card_signal_feed.mjs                      # live: 09:55-17:05 on weekdays, writes the CSV for the executor
//   node scripts/card_signal_feed.mjs --replay etapa1.json # replays a finished day bar by bar (test, no CSV)
//   node scripts/card_signal_feed.mjs --once --out x.csv   # one cycle
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { fileURLToPath, pathToFileURL } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const SRC = path.join(ROOT, 'regime-dashboard', 'src')

export const STRATEGY = 'CARD'
export const CSV_HEADER = 'id,date,time,direction,entry_price,strategy,stop_price,tp_price,time_limit,known_time,end_known'

/** Anchor of a divergence: direction + first pivot time. The engine moves the second pivot, never the first. */
export const anchorKey = (d) => `${d.dir}|${d.f1_time}`

const addMinutes = (hhmm, n) => {
  const [h, m] = hhmm.split(':').map(Number)
  const t = h * 60 + m + n
  return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`
}

/**
 * Pure step of the stable list. `state` = { day, seen: string[], signals: [] } is mutated and also returned.
 * `engineList`: divergences as returned by the engine (dir, f1_time, f2_time, conf_time...).
 * `buildOne(mappedDivergence)`: returns the card's resolved signal for that single divergence (or null).
 * Returns the signals created in this step.
 */
export function freezeStep(state, engineList, mapDivergence, buildOne) {
  const created = []
  const seen = new Set(state.seen)
  for (const d of engineList || []) {
    const key = anchorKey(d)
    if (seen.has(key)) continue
    const sig = buildOne(mapDivergence(d))
    if (!sig) continue
    seen.add(key)
    const frozen = {
      id: `WIN_${sig.entryTime}_${STRATEGY}_${sig.isBull ? 'C' : 'V'}_${d.f1_time}`,
      anchor: key,
      dir: sig.isBull ? 1 : -1,
      entryTime: sig.entryTime,
      knownTime: addMinutes(sig.entryTime, 5),
      entryPrice: sig.entryPrice,
      stopPrice: sig.stopPrice,
      f2Time: d.f2_time,
    }
    state.signals.push(frozen)
    created.push(frozen)
  }
  state.seen = [...seen]
  state.signals.sort((a, b) => a.entryTime.localeCompare(b.entryTime))
  return created
}

/** CSV rows. `end_known` = known time of the next opposite signal: the card's window for a signal ends there. */
export function toRows(state, date) {
  return state.signals.map((s, i) => {
    const opp = state.signals.slice(i + 1).find((o) => o.dir !== s.dir && o.entryTime > s.entryTime)
    return [s.id, date, s.entryTime, s.dir === 1 ? 'COMPRA' : 'VENDA', s.entryPrice, STRATEGY, s.stopPrice, '', '', s.knownTime, opp ? opp.knownTime : ''].join(',')
  })
}

function writeCsv(file, rows) {
  const tmp = `${file}.tmp`
  fs.writeFileSync(tmp, [CSV_HEADER, ...rows].join('\r\n') + '\r\n')
  fs.renameSync(tmp, file)
}

// ---- access to the ks4 engine (read only, through SSH + podman exec)
const SSH = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'ControlMaster=auto', '-o', 'ControlPath=~/.ssh/cm-cardfeed-%r@%h:%p', '-o', 'ControlPersist=600']
const GET_PY = "import sys,urllib.request;sys.stdout.buffer.write(urllib.request.urlopen('http://127.0.0.1:8080'+sys.argv[1],timeout=20).read())"
const POST_PY = "import sys,urllib.request;r=urllib.request.Request('http://127.0.0.1:8080'+sys.argv[1],data=sys.stdin.buffer.read(),headers={'Content-Type':'application/json'});sys.stdout.buffer.write(urllib.request.urlopen(r,timeout=30).read())"

function remote(host, container, py, urlPath, body) {
  const out = execFileSync('ssh', [...SSH, host, `podman exec -i ${container} python3 -c "${py}" '${urlPath}'`],
    { input: body ?? '', maxBuffer: 1 << 26, timeout: 45000 })
  return JSON.parse(out.toString())
}

async function loadCard() {
  // Regra antiga congelada só para a demo (ver scripts/demo_feed_rule/); as telas já usam o motor único.
  const RULE = path.join(ROOT, 'scripts', 'demo_feed_rule')
  const inputs = await import(pathToFileURL(path.join(RULE, 'cardInputs.js')))
  const metrics = await import(pathToFileURL(path.join(RULE, 'instagramSignalMetrics.js')))
  return { ...inputs, buildInstagramSignals: metrics.buildInstagramSignals }
}

/** Divergences the engine returns for the given CLOSED bars (same request the card builds). */
function engineList(card, base, closedBars, post) {
  const request = card.buildEngineRequest({ ...base, bars: closedBars, signalsLog: [] })
  const reply = post(request)
  if (!reply || !reply.ok || !Array.isArray(reply.divergences)) throw new Error('engine reply without divergences')
  return reply.divergences
}

const closedOnly = (bars) => bars.filter((b) => b.is_bar_closed !== false)

function stepOnce(card, state, base, post) {
  const bars = closedOnly(base.bars)
  if (bars.length < card.MIN_BARS) return { created: [], list: [] }
  const list = engineList(card, base, bars, post)
  const created = freezeStep(state, list, (d) => card.mapEngineDivergences([d])[0],
    (dv) => card.buildInstagramSignals(bars, [dv], 'WIN').activeSignals[0] || null)
  return { created, list }
}

async function replay(file, post) {
  const card = await loadCard()
  const etapa1 = JSON.parse(fs.readFileSync(file, 'utf8'))
  const full = card.extractCardBase(etapa1.WIN, 'WIN')
  const state = { day: full.sessionDate, seen: [], signals: [] }
  const closed = closedOnly(full.bars)
  for (let n = 5; n <= closed.length; n += 1) {
    const base = { ...full, bars: closed.slice(0, n) }
    const { created } = stepOnce(card, state, base, post)
    for (const s of created) console.log(`${closed[n - 1].time} barra fechada -> NOVO ${s.id} ${s.dir === 1 ? 'COMPRA' : 'VENDA'} @ ${s.entryPrice} stop ${s.stopPrice} (ciente ${s.knownTime}, divergência movida depois: ${s.f2Time})`)
  }
  console.log(`\n${state.signals.length} operações no dia (regra opção 2):`)
  toRows(state, full.sessionDate).forEach((r) => console.log(' ', r))
  return state
}

async function live(opts) {
  const card = await loadCard()
  const logDir = path.join(os.homedir(), '.cache', 'mw-live')
  fs.mkdirSync(logDir, { recursive: true })
  const stamp = () => new Date().toLocaleString('sv-SE').replace(' ', ' ')
  const log = (m) => {
    const line = `${stamp()} ${m}`
    console.log(line)
    if (!opts.once) fs.appendFileSync(path.join(logDir, `card-feed-${new Date().toLocaleDateString('sv-SE')}.log`), `${line}\n`)
  }
  const post = (body) => remote(opts.host, opts.container, POST_PY, '/api/compass/divergencias_motor', JSON.stringify(body))
  const stateFile = (day) => path.join(logDir, `card-state-${day}.json`)
  let state = null
  let lastListKey = ''
  let lastBarKey = ''
  let wrote = false
  for (;;) {
    const now = new Date()
    const hm = now.toTimeString().slice(0, 5)
    if (!opts.once) {
      if (now.getDay() === 0 || now.getDay() === 6 || hm > opts.end) { log('fora da janela, encerrando'); return }
      if (hm < opts.start) { await new Promise((r) => setTimeout(r, 20000)); continue }
    }
    const t0 = Date.now()
    try {
      const payload = remote(opts.host, opts.container, GET_PY, '/api/compass/etapa1')
      const base = card.extractCardBase(payload.WIN, 'WIN')
      const day = base.sessionDate
      if (!state || state.day !== day) {
        state = fs.existsSync(stateFile(day)) ? JSON.parse(fs.readFileSync(stateFile(day), 'utf8')) : { day, seen: [], signals: [] }
      }
      const closed = closedOnly(base.bars)
      const barKey = `${day}|${closed.length}|${closed.length ? closed[closed.length - 1].time : ''}`
      if (barKey === lastBarKey && !opts.once) {   // o motor só muda quando entra uma barra fechada nova
        await new Promise((r) => setTimeout(r, Math.max(500, opts.interval * 1000 - (Date.now() - t0))))
        continue
      }
      const { created, list } = stepOnce(card, state, base, post)
      lastBarKey = barKey
      const listKey = JSON.stringify(list.map((d) => [d.dir, d.f1_time, d.f2_time, d.conf_time]))
      if (listKey !== lastListKey) {   // raw engine output, only when it changes: lets us recompute other rules later
        fs.appendFileSync(path.join(logDir, `card-stream-${day}.jsonl`), JSON.stringify({ t: now.toISOString(), bars: closedOnly(base.bars).length, list }) + '\n')
        lastListKey = listKey
      }
      if (created.length) {
        fs.writeFileSync(stateFile(day), JSON.stringify(state))
        writeCsv(opts.out, toRows(state, day))
        for (const s of created) {
          const [h, m] = s.knownTime.split(':').map(Number)
          const lag = (now.getHours() * 3600 + now.getMinutes() * 60 + now.getSeconds()) - (h * 3600 + m * 60)
          log(`NOVO ${s.id} ${s.dir === 1 ? 'COMPRA' : 'VENDA'} @ ${s.entryPrice} stop ${s.stopPrice} (ciente ${s.knownTime}, visto ${lag}s depois)`)
        }
      }
      if (!wrote) {   // primeira passada do processo: troca o CSV do dia anterior pelo estado atual
        writeCsv(opts.out, toRows(state, day))
        wrote = true
      }
    } catch (err) {
      log(`ERRO: ${String(err.message || err).slice(0, 200)}`)
      if (opts.once) process.exitCode = 1
    }
    if (opts.once) return
    await new Promise((r) => setTimeout(r, Math.max(500, opts.interval * 1000 - (Date.now() - t0))))
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const arg = (name, def) => { const i = process.argv.indexOf(name); return i >= 0 ? process.argv[i + 1] : def }
  const opts = {
    host: process.env.DEPLOY_HOST || 'app@ks4', container: arg('--container', 'mt5-a'),
    out: arg('--out', '/home/brenoperucchi/VMs/mt5-wine-lab/prefix-jumba-dois/drive_c/MT5-jumba-dois/MQL5/Files/mw_esp_signals.csv'),
    interval: Number(arg('--interval', '6')), start: arg('--start', '09:55'), end: arg('--end', '17:05'), once: process.argv.includes('--once'),
  }
  const replayFile = arg('--replay', null)
  if (replayFile) {
    const post = (body) => remote(opts.host, opts.container, POST_PY, '/api/compass/divergencias_motor', JSON.stringify(body))
    await replay(replayFile, post)
  } else {
    await live(opts)
  }
}
