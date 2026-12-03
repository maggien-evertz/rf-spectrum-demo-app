<script setup>
// Spectrum trace (top) + waterfall (bottom) on one shared frequency axis, or
// the waterfall alone under a slim axis header. Used by the Waterfall page and
// RecordingPlayer. Props below (rows, quant, view, colour range, overlays,
// markers, compare reference); emits 'update:view' (pan/zoom), 'select'
// ({lo, hi, x, y}) and 'add-marker' (MHz). No stores or API calls.
//
// Rendering: the waterfall is painted once per data/colour change into an
// offscreen canvas (one pixel per column per row, newest row on top) through a
// 256-entry colour LUT, then blitted with smoothing off for the visible
// frequency window. Zoom and pan only change the source rectangle. Hover and
// selection use a third overlay canvas, so the heavy layers never redraw.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
	bandAt, bandsInView, buildLut, clockOf, colAt, formatMhz, niceTicks, toDbm,
} from '@/utils/waterfall'

const props = defineProps({
	rows: { type: Array, required: true },
	quant: { type: Object, required: true },
	view: { type: Object, default: null },          // { lo, hi } MHz
	dbMin: { type: Number, required: true },
	dbMax: { type: Number, required: true },
	palette: { type: String, default: 'turbo' },
	maxHold: { type: Object, default: null },       // Uint8Array on the latest row's grid
	showMaxHold: { type: Boolean, default: true },
	overlays: { type: Array, default: () => [] },   // [{ lo, hi, color, label }]
	showBandPlan: { type: Boolean, default: true },
	markers: { type: Array, default: () => [] },    // [{ id, mhz, color, label }]
	// false = waterfall only: the trace panel shrinks to a header strip (axis,
	// band plan, overlays, marker labels) and the waterfall gets the height.
	showSpectrum: { type: Boolean, default: true },
	showWaterfall: { type: Boolean, default: true }, // false: the spectrum fills the whole height
	specFrac: { type: Number, default: null },      // spectrum share of the height when both show (default 0.38)
	// Hover readout name for the newest row ("Live", or "Now" in playback).
	traceLabel: { type: String, default: 'Live' },
	// Trace compare: a reference (Uint8Array on the latest row's grid; 0 = no data).
	reference: { type: Object, default: null },
	// Extra traces on the latest row's grid: [{ q: Uint8Array (0 = no data), color, label, dash }].
	lines: { type: Array, default: () => [] },
	// Anomaly tags [{ mhz, dbm, text, color }]: a dot on the peak and a label
	// above it. Colliding labels are dropped (the dot stays).
	callouts: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:view', 'select', 'add-marker'])

const GL = 58          // left gutter (dB / time labels)
const GR = 10
const PLAN_H = 16
const AXIS_H = 22
const STRIP_H = 6      // overlay bar in the waterfall-only header
const BG = '#0b0b0b'
// Rows are drawn up to this tall while history is short, then compress so the
// whole buffer fits; a fresh span fills the panel quickly. Time labels keep the
// scale honest.
const MAX_ROW_PX = 6

const root = ref(null)
const specEl = ref(null)
const wfEl = ref(null)
const overEl = ref(null)

let W = 0
let specH = 0
let wfH = 0
let dpr = 1
let off = null
let offDirty = true
let lut = null
let raf = 0
let overRaf = 0
let hover = null        // { x, y }
let drag = null         // { mode: 'select'|'pan', x0, x, view0 }
let ro = null

const latest = () => props.rows[props.rows.length - 1] || null
const wfDrawHeight = () => Math.min(wfH, props.rows.length * MAX_ROW_PX)
const plotW = () => Math.max(1, W - GL - GR)
const view = () => {
	if (props.view) return props.view
	const r = latest()
	return r ? { lo: r.startMhz - r.stepMhz / 2, hi: r.startMhz + r.stepMhz * (r.n - 0.5) } : { lo: 0, hi: 1 }
}
const xOf = (mhz) => { const v = view(); return GL + ((mhz - v.lo) / (v.hi - v.lo)) * plotW() }
const mhzOf = (x) => { const v = view(); return v.lo + ((x - GL) / plotW()) * (v.hi - v.lo) }
const specTop = () => (props.showBandPlan ? PLAN_H : 0) + 4
const specBottom = () => specH - AXIS_H
const yOf = (db) => specTop() + ((props.dbMax - db) / (props.dbMax - props.dbMin || 1)) * (specBottom() - specTop())

function schedule() {
	if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw() })
}
function scheduleOverlay() {
	if (!overRaf) overRaf = requestAnimationFrame(() => { overRaf = 0; drawOverlay() })
}

watch(() => [props.palette, props.dbMin, props.dbMax, props.quant], () => { lut = null; offDirty = true; schedule() })
watch(() => props.rows, () => { offDirty = true; schedule(); scheduleOverlay() })
watch(() => [props.view, props.maxHold, props.showMaxHold, props.overlays, props.showBandPlan, props.markers, props.reference, props.lines, props.callouts],
	() => { schedule(); scheduleOverlay() }, { deep: true })
watch(() => [props.showSpectrum, props.showWaterfall, props.showBandPlan, props.specFrac], () => resize())

function buildOffscreen() {
	offDirty = false
	const rows = props.rows
	const last = latest()
	if (!last) { off = null; return }
	if (!lut) lut = buildLut(props.palette, props.dbMin, props.dbMax, props.quant)
	const n = last.n
	const h = rows.length
	if (!off) off = document.createElement('canvas')
	off.width = n
	off.height = h
	const ctx = off.getContext('2d')
	const img = ctx.createImageData(n, h)
	const px = img.data
	for (let r = 0; r < h; r++) {
		const q = rows[h - 1 - r].q
		let o = r * n * 4
		for (let c = 0; c < n; c++, o += 4) {
			const k = q[c] * 4
			px[o] = lut[k]; px[o + 1] = lut[k + 1]; px[o + 2] = lut[k + 2]; px[o + 3] = 255
		}
	}
	ctx.putImageData(img, 0, 0)
}

function ctxOf(el) {
	const ctx = el.getContext('2d')
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	return ctx
}

function draw() {
	if (!W || !specEl.value) return
	if (offDirty) buildOffscreen()
	drawSpectrum()
	drawWaterfall()
}

function traceLine(ctx, q, color, width) {
	const last = latest()
	const v = view()
	const c0 = Math.max(0, colAt(last, v.lo) - 1)
	const c1 = Math.min(last.n - 1, colAt(last, v.hi) + 1)
	ctx.beginPath()
	for (let c = c0; c <= c1; c++) {
		const x = xOf(last.startMhz + c * last.stepMhz)
		const y = Math.min(specBottom(), Math.max(specTop(), yOf(toDbm(q[c], props.quant))))
		if (c === c0) ctx.moveTo(x, y)
		else ctx.lineTo(x, y)
	}
	ctx.strokeStyle = color
	ctx.lineWidth = width
	ctx.stroke()
}

const headerH = () => (props.showBandPlan ? PLAN_H : 0) + STRIP_H + AXIS_H

function drawBandPlan(ctx, v) {
	ctx.textAlign = 'center'
	ctx.textBaseline = 'middle'
	bandsInView(v.lo, v.hi).forEach((b, i) => {
		const x0 = Math.max(GL, xOf(b.lo))
		const x1 = Math.min(W - GR, xOf(b.hi))
		ctx.fillStyle = i % 2 ? 'rgba(148,163,184,0.18)' : 'rgba(148,163,184,0.28)'
		ctx.fillRect(x0, 1, Math.max(1, x1 - x0), PLAN_H - 2)
		const w = ctx.measureText(b.name).width
		if (x1 - x0 > w + 6) {
			ctx.fillStyle = '#e5e7eb'
			ctx.fillText(b.name, (x0 + x1) / 2, PLAN_H / 2)
		}
	})
}

// Waterfall-only header: band plan, a thin bar per overlay (anomaly, ignored,
// test), then the frequency axis with marker labels (all but the trace).
function drawHeader() {
	const ctx = ctxOf(specEl.value)
	const v = view()
	const span = v.hi - v.lo
	ctx.fillStyle = BG
	ctx.fillRect(0, 0, W, specH)
	ctx.font = '11px Barlow, Segoe UI, sans-serif'
	const stripTop = props.showBandPlan ? PLAN_H : 0
	const axisTop = stripTop + STRIP_H

	ctx.textAlign = 'center'
	ctx.textBaseline = 'top'
	for (const f of niceTicks(v.lo, v.hi, Math.max(3, Math.floor(plotW() / 95)))) {
		const x = xOf(f)
		ctx.fillStyle = '#6b7280'
		ctx.fillRect(Math.round(x), specH - 4, 1, 4)
		ctx.fillStyle = '#9ca3af'
		ctx.fillText(formatMhz(f, span), x, axisTop + 4)
	}

	ctx.save()
	ctx.beginPath()
	ctx.rect(GL, 0, plotW(), specH)
	ctx.clip()
	if (props.showBandPlan) drawBandPlan(ctx, v)
	for (const o of props.overlays) {
		const x0 = xOf(o.lo)
		const x1 = Math.max(x0 + 2, xOf(o.hi))
		ctx.fillStyle = o.color
		ctx.globalAlpha = Math.min(1, (o.alpha ?? 0.18) * 4)
		ctx.fillRect(x0, stripTop + 1, x1 - x0, STRIP_H - 2)
		ctx.globalAlpha = 1
	}
	for (const m of props.markers) {
		const x = xOf(m.mhz)
		ctx.fillStyle = m.color
		ctx.fillRect(Math.round(x), axisTop, 1, specH - axisTop)
		ctx.textAlign = 'left'
		ctx.textBaseline = 'bottom'
		ctx.fillText(m.label, x + 3, specH - 1)
	}
	ctx.restore()
}

function drawSpectrum() {
	if (!props.showSpectrum) { drawHeader(); return }
	const ctx = ctxOf(specEl.value)
	const v = view()
	const span = v.hi - v.lo
	ctx.fillStyle = BG
	ctx.fillRect(0, 0, W, specH)
	ctx.font = '11px Barlow, Segoe UI, sans-serif'

	// dB grid
	ctx.textAlign = 'right'
	ctx.textBaseline = 'middle'
	for (const db of niceTicks(props.dbMin, props.dbMax, 6)) {
		const y = yOf(db)
		ctx.strokeStyle = 'rgba(80,80,80,0.5)'
		ctx.lineWidth = 1
		ctx.beginPath(); ctx.moveTo(GL, y); ctx.lineTo(W - GR, y); ctx.stroke()
		ctx.fillStyle = '#9ca3af'
		ctx.fillText(`${db}`, GL - 6, y)
	}
	ctx.save()
	ctx.translate(12, (specTop() + specBottom()) / 2)
	ctx.rotate(-Math.PI / 2)
	ctx.textAlign = 'center'
	ctx.fillText('dBm', 0, 0)
	ctx.restore()

	// frequency axis
	ctx.textAlign = 'center'
	ctx.textBaseline = 'top'
	for (const f of niceTicks(v.lo, v.hi, Math.max(3, Math.floor(plotW() / 95)))) {
		const x = xOf(f)
		ctx.strokeStyle = 'rgba(80,80,80,0.35)'
		ctx.beginPath(); ctx.moveTo(x, specTop()); ctx.lineTo(x, specBottom()); ctx.stroke()
		ctx.fillStyle = '#9ca3af'
		ctx.fillText(formatMhz(f, span), x, specBottom() + 5)
	}

	ctx.save()
	ctx.beginPath()
	ctx.rect(GL, 0, plotW(), specH)
	ctx.clip()

	if (props.showBandPlan) drawBandPlan(ctx, v)

	for (const o of props.overlays) {
		const x0 = xOf(o.lo)
		const x1 = Math.max(x0 + 2, xOf(o.hi))
		ctx.fillStyle = o.color
		ctx.globalAlpha = o.alpha ?? 0.18
		ctx.fillRect(x0, specTop(), x1 - x0, specBottom() - specTop())
		ctx.globalAlpha = 1
		if (o.label) {
			ctx.fillStyle = o.color
			ctx.textAlign = 'left'
			ctx.textBaseline = 'top'
			ctx.fillText(o.label, x0 + 3, specTop() + 2)
		}
	}

	const last = latest()
	if (last) {
		for (const l of props.lines) {
			if (!l.q || l.q.length !== last.n) continue
			ctx.setLineDash(l.dash ? [6, 4] : [])
			traceLine(ctx, l.q, l.color, l.width || 1.25)
			ctx.setLineDash([])
		}
		if (props.reference) {
			ctx.setLineDash([5, 3])
			traceLine(ctx, props.reference, 'rgba(203,213,225,0.75)', 1)
			ctx.setLineDash([])
		}
		if (props.showMaxHold && props.maxHold) traceLine(ctx, props.maxHold, 'rgba(245,158,11,0.85)', 1)
		traceLine(ctx, last.q, '#21b1f3', 1.25)
	}

	for (const m of props.markers) drawMarkerLine(ctx, m, specTop(), specBottom(), true)
	drawCallouts(ctx)
	ctx.restore()
}

function drawCallouts(ctx) {
	if (!props.callouts.length) return
	ctx.font = '600 12px Barlow, Segoe UI, sans-serif'
	const placed = []
	for (const c of props.callouts) {
		const x = xOf(c.mhz)
		if (x < GL || x > W - GR) continue
		const y = Math.min(specBottom(), Math.max(specTop() + 22, yOf(c.dbm)))
		ctx.fillStyle = c.color
		ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill()
		const w = ctx.measureText(c.text).width + 12
		const bx = Math.min(Math.max(GL, x - w / 2), W - GR - w)
		const by = Math.max(specTop(), y - 26)
		if (placed.some((p) => bx < p.x1 + 4 && bx + w > p.x0 - 4 && Math.abs(by - p.y) < 20)) continue
		placed.push({ x0: bx, x1: bx + w, y: by })
		ctx.globalAlpha = 0.9
		ctx.beginPath()
		if (ctx.roundRect) ctx.roundRect(bx, by, w, 18, 9)
		else ctx.rect(bx, by, w, 18)
		ctx.fill()
		ctx.globalAlpha = 1
		ctx.fillStyle = '#fff'
		ctx.textAlign = 'center'
		ctx.textBaseline = 'middle'
		ctx.fillText(c.text, bx + w / 2, by + 9.5)
	}
}

function drawMarkerLine(ctx, m, y0, y1, label) {
	const x = xOf(m.mhz)
	ctx.strokeStyle = m.color
	ctx.lineWidth = 1
	ctx.setLineDash([4, 3])
	ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y1); ctx.stroke()
	ctx.setLineDash([])
	if (label) {
		ctx.fillStyle = m.color
		ctx.textAlign = 'center'
		ctx.textBaseline = 'bottom'
		ctx.fillText(m.label, x, y0 + 12)
	}
}

function drawWaterfall() {
	if (wfH <= 0) return
	const ctx = ctxOf(wfEl.value)
	ctx.fillStyle = BG
	ctx.fillRect(0, 0, W, wfH)
	const last = latest()
	if (!off || !last) {
		ctx.fillStyle = '#6b7280'
		ctx.font = '13px Barlow, Segoe UI, sans-serif'
		ctx.textAlign = 'center'
		ctx.fillText('Waiting for sweeps…', GL + plotW() / 2, wfH / 2)
		return
	}
	const v = view()
	const rows = props.rows
	const dh = wfDrawHeight()
	const sx = (v.lo - last.startMhz) / last.stepMhz + 0.5
	const sw = (v.hi - v.lo) / last.stepMhz
	ctx.imageSmoothingEnabled = false
	ctx.drawImage(off, sx, 0, sw, rows.length, GL, 0, plotW(), dh)

	// time axis: newest at the top
	ctx.font = '11px Barlow, Segoe UI, sans-serif'
	ctx.textAlign = 'right'
	ctx.textBaseline = 'middle'
	ctx.fillStyle = '#9ca3af'
	const rowPx = dh / rows.length
	for (let y = 6; y < dh; y += 56) {
		const r = Math.min(rows.length - 1, Math.floor(y / rowPx))
		ctx.fillText(clockOf(rows[rows.length - 1 - r].t), GL - 6, y)
		ctx.fillRect(GL - 3, y, 3, 1)
	}

	ctx.save()
	ctx.beginPath()
	ctx.rect(GL, 0, plotW(), wfH)
	ctx.clip()
	for (const m of props.markers) drawMarkerLine(ctx, m, 0, wfH, false)
	ctx.restore()
}

// ----------------------------------------------------------------- overlay

function rowAtY(y) {
	const rows = props.rows
	if (!rows.length) return null
	const dh = wfDrawHeight()
	if (y < 0 || y > dh) return null
	return rows[rows.length - 1 - Math.min(rows.length - 1, Math.floor(y / (dh / rows.length)))]
}

function drawOverlay() {
	const el = overEl.value
	if (!el || !W) return
	const ctx = ctxOf(el)
	ctx.clearRect(0, 0, W, specH + wfH)
	const v = view()

	if (drag?.mode === 'select') {
		const x0 = Math.min(drag.x0, drag.x)
		const x1 = Math.max(drag.x0, drag.x)
		ctx.fillStyle = 'rgba(33,177,243,0.18)'
		ctx.fillRect(x0, 0, x1 - x0, specH + wfH)
		ctx.strokeStyle = '#21b1f3'
		ctx.strokeRect(x0 + 0.5, 0.5, x1 - x0, specH + wfH - 1)
	}

	const last = latest()
	if (!hover || !last || hover.x < GL || hover.x > W - GR) return
	const { x, y } = hover
	const mhz = mhzOf(x)
	ctx.strokeStyle = 'rgba(255,255,255,0.55)'
	ctx.lineWidth = 1
	ctx.beginPath(); ctx.moveTo(x + 0.5, 0); ctx.lineTo(x + 0.5, specH + wfH); ctx.stroke()

	const col = colAt(last, mhz)
	const lines = [`${formatMhz(mhz, (v.hi - v.lo) / 20)} MHz`, `${props.traceLabel} ${toDbm(last.q[col], props.quant).toFixed(1)} dBm`]
	if (props.maxHold && props.showSpectrum) lines.push(`Max ${toDbm(props.maxHold[col], props.quant).toFixed(1)} dBm`)
	for (const l of props.lines) {
		if (l.q && l.q.length === last.n && l.q[col]) lines.push(`${l.label} ${toDbm(l.q[col], props.quant).toFixed(1)} dBm`)
	}
	if (props.reference && props.reference[col]) {
		const d = (last.q[col] - props.reference[col]) * props.quant.step_db
		lines.push(`Ref ${toDbm(props.reference[col], props.quant).toFixed(1)} dBm (Δ ${d >= 0 ? '+' : ''}${d.toFixed(1)} dB)`)
	}
	const inWf = y > specH
	if (inWf) {
		const row = rowAtY(y - specH)
		if (row) {
			ctx.beginPath(); ctx.moveTo(GL, y + 0.5); ctx.lineTo(W - GR, y + 0.5); ctx.stroke()
			lines.push(`${clockOf(row.t)}  ${toDbm(row.q[col], props.quant).toFixed(1)} dBm`)
		}
	}
	const band = bandAt(mhz)
	if (band) lines.push(band.name)

	ctx.font = '12px Barlow, Segoe UI, sans-serif'
	const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 12
	const h = lines.length * 15 + 8
	let bx = x + 12
	let by = y + 12
	if (bx + w > W - GR) bx = x - w - 12
	if (by + h > specH + wfH) by = y - h - 12
	ctx.fillStyle = 'rgba(15,15,15,0.88)'
	ctx.fillRect(bx, by, w, h)
	ctx.strokeStyle = '#4b5563'
	ctx.strokeRect(bx + 0.5, by + 0.5, w, h)
	ctx.fillStyle = '#f3f4f6'
	ctx.textAlign = 'left'
	ctx.textBaseline = 'top'
	lines.forEach((l, i) => ctx.fillText(l, bx + 6, by + 5 + i * 15))
}

function pos(e) {
	const r = overEl.value.getBoundingClientRect()
	return { x: e.clientX - r.left, y: e.clientY - r.top }
}

function onMove(e) {
	hover = pos(e)
	if (drag) {
		drag.x = Math.max(GL, Math.min(W - GR, hover.x))
		if (drag.mode === 'pan') {
			const dMhz = ((drag.x0 - drag.x) / plotW()) * (drag.view0.hi - drag.view0.lo)
			emit('update:view', { lo: drag.view0.lo + dMhz, hi: drag.view0.hi + dMhz })
		}
	}
	scheduleOverlay()
}

function onDown(e) {
	if (e.button !== 0 || !latest()) return
	const p = pos(e)
	if (p.x < GL) return
	overEl.value.setPointerCapture(e.pointerId)
	drag = { mode: e.shiftKey ? 'pan' : 'select', x0: p.x, x: p.x, view0: { ...view() } }
}

function onUp(e) {
	if (!drag) return
	const d = drag
	drag = null
	overEl.value.releasePointerCapture?.(e.pointerId)
	if (d.mode === 'select' && Math.abs(d.x - d.x0) > 5) {
		const a = mhzOf(Math.min(d.x0, d.x))
		const b = mhzOf(Math.max(d.x0, d.x))
		emit('select', { lo: a, hi: b, x: Math.max(d.x0, d.x), y: hover?.y ?? 0 })
	}
	scheduleOverlay()
}

function onLeave() {
	if (!drag) hover = null
	scheduleOverlay()
}

function onDblClick(e) {
	const p = pos(e)
	if (p.x >= GL && latest()) emit('add-marker', mhzOf(p.x))
}

function onWheel(e) {
	if (!latest()) return
	e.preventDefault()
	const p = pos(e)
	const v = view()
	const at = mhzOf(Math.max(GL, Math.min(W - GR, p.x)))
	const k = e.deltaY > 0 ? 1.25 : 0.8
	emit('update:view', { lo: at - (at - v.lo) * k, hi: at + (v.hi - at) * k })
}

// ------------------------------------------------------------------ sizing

function resize() {
	const el = root.value
	if (!el) return
	dpr = window.devicePixelRatio || 1
	W = el.clientWidth
	const H = el.clientHeight
	if (props.showSpectrum && !props.showWaterfall) {
		specH = Math.max(150, H)
		wfH = 0
	} else if (props.showSpectrum && props.specFrac != null) {
		specH = Math.max(100, Math.min(H - 60, Math.round(H * props.specFrac)))
		wfH = Math.max(60, H - specH)
	} else {
		specH = props.showSpectrum ? Math.max(150, Math.round(H * 0.38)) : headerH()
		wfH = Math.max(60, H - specH)
	}
	for (const [c, h, top] of [[specEl.value, specH, 0], [wfEl.value, wfH, specH], [overEl.value, specH + wfH, 0]]) {
		c.width = Math.round(W * dpr)
		c.height = Math.round(h * dpr)
		c.style.width = `${W}px`
		c.style.height = `${h}px`
		c.style.top = `${top}px`
	}
	draw()
	drawOverlay()
}

onMounted(() => {
	ro = new ResizeObserver(resize)
	ro.observe(root.value)
	overEl.value.addEventListener('wheel', onWheel, { passive: false })
	resize()
})
onBeforeUnmount(() => {
	ro?.disconnect()
	overEl.value?.removeEventListener('wheel', onWheel)
	cancelAnimationFrame(raf)
	cancelAnimationFrame(overRaf)
})

/** Both layers stacked into one canvas with a caption, for "Save image". */
function snapshot(caption) {
	const head = 26
	const c = document.createElement('canvas')
	c.width = Math.round(W * dpr)
	c.height = Math.round((specH + wfH + head) * dpr)
	const ctx = c.getContext('2d')
	ctx.fillStyle = BG
	ctx.fillRect(0, 0, c.width, c.height)
	ctx.drawImage(specEl.value, 0, head * dpr)
	if (wfH > 0) ctx.drawImage(wfEl.value, 0, (head + specH) * dpr)
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	ctx.fillStyle = '#e5e7eb'
	ctx.font = '13px Barlow, Segoe UI, sans-serif'
	ctx.textBaseline = 'middle'
	ctx.fillText(caption, 10, head / 2)
	return c
}
defineExpose({ snapshot })
</script>

<template>
	<div ref="root" class="wf">
		<canvas ref="specEl" class="layer"></canvas>
		<canvas ref="wfEl" class="layer"></canvas>
		<canvas
			ref="overEl"
			class="layer over"
			@pointermove="onMove"
			@pointerdown="onDown"
			@pointerup="onUp"
			@pointerleave="onLeave"
			@dblclick="onDblClick"
		></canvas>
	</div>
</template>

<style scoped>
.wf {
	position: relative;
	width: 100%;
	height: 100%;
	min-height: 320px;
	overflow: hidden;
	background: #0b0b0b;
	user-select: none;
}
.layer {
	position: absolute;
	left: 0;
	display: block;
}
.over {
	cursor: crosshair;
	touch-action: none;
}
</style>
