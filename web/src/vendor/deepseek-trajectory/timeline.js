/*!
 * Adapted from DeepSeek Harness dsh-v0.2.1-rc.1 ui-trajectory/timeline.ts.
 * Copyright (c) 2026 DeepSeek. MIT; see rc.1/LICENSE and rc.1/UPSTREAM.json.
 * TypeScript/locale dependencies are removed; the three-lane projection and
 * equal-width/recorded-time interval semantics are retained. Vue owns the UI.
 *
 * @license MIT License
 * Copyright (c) 2026 DeepSeek
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
const laneFor = kind => kind === 'tool' || kind === 'subtool' ? 2 : kind === 'message' || kind === 'compacted' ? 1 : 0
const finite = value => typeof value === 'number' && Number.isFinite(value)

export function deriveTrajectoryTimeline(turns, mode = 'sequence') {
  if (mode === 'sequence') {
    const spans = [], turnBoundaries = []
    for (const turn of turns) {
      const cells = turn.groups.flatMap(group => group.cells.filter(cell => cell.requestOnly !== true))
      if (!cells.length) continue
      if (turn.turn !== null) turnBoundaries.push({ turn: turn.turn, time: spans.length })
      const offset = spans.length
      spans.push(...cells.map((cell, index) => ({ start: offset + index, end: offset + index + 1,
        index: cell.index, isError: cell.isError === true, kind: cell.kind, label: cell.text, lane: laneFor(cell.kind) })))
    }
    return spans.length ? { start: 0, end: spans.length, spans, turnBoundaries } : null
  }
  const timedTurns = turns.flatMap(turn => {
    const rawSpans = turn.groups.flatMap(group => group.cells.flatMap(cell => {
      if (cell.requestOnly === true || !finite(cell.startedAt)) return []
      return [{ start: cell.startedAt, end: cell.startedAt + (finite(cell.timeSeconds) ? Math.max(0, cell.timeSeconds * 1000) : 0),
        index: cell.index, isError: cell.isError === true, kind: cell.kind, label: cell.text, lane: laneFor(cell.kind) }]
    }))
    return rawSpans.length ? [{ turn: turn.turn, rawSpans }] : []
  })
  const rawSpans = timedTurns.flatMap(turn => turn.rawSpans)
  if (!rawSpans.length) return null
  const removedIdleBySpan = new Map()
  let removedIdle = 0, coveredUntil = null
  for (const span of [...rawSpans].sort((left, right) => left.start - right.start || left.end - right.end)) {
    if (mode === 'duration' && coveredUntil !== null && span.start > coveredUntil) removedIdle += span.start - coveredUntil
    removedIdleBySpan.set(span, removedIdle)
    coveredUntil = coveredUntil === null ? span.end : Math.max(coveredUntil, span.end)
  }
  const spans = [], turnBoundaries = []
  for (const turn of timedTurns) {
    const projected = turn.rawSpans.map(span => {
      const offset = removedIdleBySpan.get(span) ?? 0
      return { ...span, start: span.start - offset, end: (mode === 'duration' || mode === 'actual' ? span.end : span.start) - offset }
    })
    spans.push(...projected)
    if (turn.turn !== null) turnBoundaries.push({ turn: turn.turn, time: Math.min(...projected.map(span => span.start)) })
  }
  return { start: Math.min(...spans.map(span => span.start)), end: Math.max(...spans.map(span => span.end)), spans, turnBoundaries }
}
