// Regressão: o feed de sinais do card para o robô tem que ser causal e estável ("opção 2", decidida em 02/12/2026).
// O motor de divergências MOVE a divergência para o próximo pivô enquanto o preço faz novas mínimas: o card final mostra
// sinais que não existiam quando a barra fechou e esconde outros que existiram. O robô só pode agir no que apareceu,
// uma vez por divergência (âncora = direção + primeiro pivô), e nada some depois.
import test from 'node:test'
import assert from 'node:assert/strict'
import { freezeStep, toRows, anchorKey } from '../../scripts/card_signal_feed.mjs'

const map = (d) => d
// sinal do card fictício: entrada no fechamento da barra de confirmação
const buildOne = (d) => ({ isBull: d.dir === 1, entryTime: d.conf_time, entryPrice: 100000 - Number(d.conf_time.replace(':', '')), stopPrice: 99500 })
const div = (dir, f1, f2, conf) => ({ dir, f1_time: f1, f2_time: f2, conf_time: conf })
const newState = () => ({ day: '2026-12-02', seen: [], signals: [] })

test('divergência movida pelo motor não vira nova operação nem apaga a primeira', () => {
  const st = newState()
  const a = freezeStep(st, [div(1, '10:10', '10:40', '10:45')], map, buildOne)
  assert.equal(a.length, 1)
  // o motor move a mesma divergência (mesmo primeiro pivô) para o fundo seguinte
  assert.equal(freezeStep(st, [div(1, '10:10', '11:00', '11:00')], map, buildOne).length, 0)
  assert.equal(freezeStep(st, [div(1, '10:10', '12:00', '12:05')], map, buildOne).length, 0)
  assert.equal(st.signals.length, 1)
  assert.equal(st.signals[0].entryTime, '10:45')      // congelada na primeira emissão
})

test('sinal congelado não some quando o motor deixa de devolver a divergência', () => {
  const st = newState()
  freezeStep(st, [div(1, '16:40', '16:50', '16:50')], map, buildOne)
  assert.equal(freezeStep(st, [], map, buildOne).length, 0)
  assert.equal(st.signals.length, 1)
})

test('âncoras diferentes geram operações diferentes; direção faz parte da âncora', () => {
  const st = newState()
  freezeStep(st, [div(1, '09:55', '10:15', '10:20'), div(-1, '09:55', '10:15', '10:20')], map, buildOne)
  assert.equal(st.signals.length, 2)
  assert.notEqual(anchorKey(div(1, '09:55', 'x', 'y')), anchorKey(div(-1, '09:55', 'x', 'y')))
})

test('known_time = entrada + 5 min e end_known = sinal oposto seguinte', () => {
  const st = newState()
  freezeStep(st, [div(1, '09:55', '10:15', '10:20'), div(-1, '12:00', '13:30', '14:00')], map, buildOne)
  const rows = toRows(st, '2026-12-02').map((r) => r.split(','))
  assert.equal(rows[0][9], '10:25')
  assert.equal(rows[0][10], '14:05')   // a compra termina quando a venda das 14:00 fica conhecida
  assert.equal(rows[1][10], '')
})

test('estado reiniciado (seen persistido) não reemite o que já foi congelado', () => {
  const st = newState()
  freezeStep(st, [div(1, '10:10', '10:40', '10:45')], map, buildOne)
  const restored = JSON.parse(JSON.stringify(st))
  assert.equal(freezeStep(restored, [div(1, '10:10', '10:40', '10:45')], map, buildOne).length, 0)
})
