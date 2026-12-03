<script setup>
// Small canvas spectrum plot shared by the Analysis Tools panels: any number of
// traces ({start_mhz, step_mhz, dbm[]}), shaded frequency regions, limit
// polylines, markers and a hover readout. Props below; with `selectable`, a
// drag emits 'select' {lo, hi}. No stores or API calls.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { niceTicks, formatMhz } from '@/utils/waterfall'

const props = defineProps({
	traces: { type: Array, default: () => [] },     // [{ trace: {start_mhz, step_mhz, dbm}, color, label, width }]
	regions: { type: Array, default: () => [] },    // [{ lo, hi, color, label, alpha }]
	lines: { type: Array, default: () => [] },      // [{ points: [[mhz, dbm]], color, label, dash }]
	markers: { type: Array, default: () => [] },    // [{ mhz, color, label }]
	yMin: { type: Number, default: null },
	yMax: { type: Number, default: null },
	height: { type: Number, default: 280 },
	selectable: { type: Boolean, default: false },
	compact: { type: Boolean, default: false },
})
const emit = defineEmits(['select'])

const root = ref(null)
const canvas = ref(null)
let W = 0
let dpr = 1
let hover = null
let drag = null
let ro = null
let raf = 0

const GL = () => (props.compact ? 34 : 50)
const GR = 10
const GT = () => (props.compact ? 6 : 10)
const GB = () => (props.compact ? 18 : 24)

function extent() {
	let lo = Infinity
	let hi = -Infinity
	for (const t of props.traces) {
		const tr = t.trace
		if (!tr?.dbm?.length) continue
		lo = Math.min(lo, tr.start_mhz)
		hi = Math.max(hi, tr.start_mhz + tr.step_mhz * (tr.dbm.length - 1))
	}
	for (const l of props.lines) for (const p of l.points || []) { lo = Math.min(lo, p[0]); hi = Math.max(hi, p[0]) }
	if (!Number.isFinite(lo)) return { lo: 0, hi: 1 }
	return { lo, hi: hi > lo ? hi : lo + 1 }
}

function yRange() {
	if (props.yMin != null && props.yMax != null) return { lo: props.yMin, hi: props.yMax }
	const vals = []
	for (const t of props.traces) {
		const d = t.trace?.dbm
		if (!d) continue
		for (let i = 0; i < d.length; i += Math.max(1, Math.floor(d.length / 400))) vals.push(d[i])
		vals.push(Math.max(...d))
	}
	for (const l of props.lines) for (const p of l.points || []) vals.push(p[1])
	if (!vals.length) return { lo: -110, hi: -20 }
	vals.sort((a, b) => a - b)
	const floor = vals[Math.floor(vals.length * 0.05)]
	const top = vals[vals.length - 1]
	const lo = props.yMin ?? Math.floor((floor - 8) / 5) * 5
	const hi = props.yMax ?? Math.ceil((Math.max(top + 5, lo + 30)) / 5) * 5
	return { lo, hi }
}

function draw() {
	raf = 0
	const el = canvas.value
	if (!el || !W) return
	const H = props.height
	const ctx = el.getContext('2d')
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	ctx.fillStyle = '#0b0b0b'
	ctx.fillRect(0, 0, W, H)
	const x = extent()
	const y = yRange()
	const pw = Math.max(1, W - GL() - GR)
	const ph = Math.max(1, H - GT() - GB())
	const X = (mhz) => GL() + ((mhz - x.lo) / (x.hi - x.lo)) * pw
	const Y = (db) => GT() + ((y.hi - db) / (y.hi - y.lo)) * ph
	ctx.font = `${props.compact ? 10 : 11}px Barlow, Segoe UI, sans-serif`

	ctx.textAlign = 'right'
	ctx.textBaseline = 'middle'
	for (const db of niceTicks(y.lo, y.hi, props.compact ? 4 : 6)) {
		ctx.strokeStyle = 'rgba(80,80,80,0.5)'
		ctx.beginPath(); ctx.moveTo(GL(), Y(db)); ctx.lineTo(W - GR, Y(db)); ctx.stroke()
		ctx.fillStyle = '#9ca3af'
		ctx.fillText(String(db), GL() - 5, Y(db))
	}
	ctx.textAlign = 'center'
	ctx.textBaseline = 'top'
	for (const f of niceTicks(x.lo, x.hi, Math.max(3, Math.floor(pw / 100)))) {
		ctx.strokeStyle = 'rgba(80,80,80,0.3)'
		ctx.beginPath(); ctx.moveTo(X(f), GT()); ctx.lineTo(X(f), GT() + ph); ctx.stroke()
		ctx.fillStyle = '#9ca3af'
		ctx.fillText(formatMhz(f, x.hi - x.lo), X(f), GT() + ph + 4)
	}

	ctx.save()
	ctx.beginPath(); ctx.rect(GL(), GT(), pw, ph); ctx.clip()
	for (const r of props.regions) {
		ctx.globalAlpha = r.alpha ?? 0.16
		ctx.fillStyle = r.color
		ctx.fillRect(X(r.lo), GT(), Math.max(1, X(r.hi) - X(r.lo)), ph)
		ctx.globalAlpha = 1
		if (r.label && !props.compact) {
			ctx.fillStyle = r.color
			ctx.textAlign = 'left'
			ctx.textBaseline = 'top'
			ctx.fillText(r.label, X(r.lo) + 3, GT() + 2)
		}
	}
	for (const t of props.traces) {
		const tr = t.trace
		if (!tr?.dbm?.length) continue
		ctx.beginPath()
		// At most ~2 points per pixel: max over each pixel's bins keeps peaks.
		const n = tr.dbm.length
		const per = Math.max(1, Math.floor(n / (pw * 2)))
		for (let i = 0; i < n; i += per) {
			let v = tr.dbm[i]
			for (let k = 1; k < per && i + k < n; k++) v = Math.max(v, tr.dbm[i + k])
			const px = X(tr.start_mhz + (i + (per - 1) / 2) * tr.step_mhz)
			if (i === 0) ctx.moveTo(px, Y(v))
			else ctx.lineTo(px, Y(v))
		}
		ctx.strokeStyle = t.color || '#21b1f3'
		ctx.lineWidth = t.width || 1.2
		ctx.stroke()
	}
	for (const l of props.lines) {
		if (!l.points?.length) continue
		ctx.beginPath()
		l.points.forEach((p, i) => (i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1]))))
		ctx.strokeStyle = l.color || '#ef4444'
		ctx.lineWidth = 1.5
		ctx.setLineDash(l.dash ? [6, 4] : [])
		ctx.stroke()
		ctx.setLineDash([])
	}
	for (const m of props.markers) {
		ctx.strokeStyle = m.color || '#fff'
		ctx.setLineDash([3, 3])
		ctx.beginPath(); ctx.moveTo(X(m.mhz), GT()); ctx.lineTo(X(m.mhz), GT() + ph); ctx.stroke()
		ctx.setLineDash([])
		if (m.label) {
			ctx.fillStyle = m.color || '#fff'
			ctx.textAlign = 'left'
			ctx.textBaseline = 'top'
			ctx.fillText(m.label, X(m.mhz) + 3, GT() + 14)
		}
	}
	if (drag) {
		const a = Math.min(drag.x0, drag.x)
		const b = Math.max(drag.x0, drag.x)
		ctx.fillStyle = 'rgba(33,177,243,0.18)'
		ctx.fillRect(a, GT(), b - a, ph)
	}
	ctx.restore()

	if (hover && hover.x >= GL() && hover.x <= W - GR && !props.compact) {
		const mhz = x.lo + ((hover.x - GL()) / pw) * (x.hi - x.lo)
		ctx.strokeStyle = 'rgba(255,255,255,0.5)'
		ctx.beginPath(); ctx.moveTo(hover.x + 0.5, GT()); ctx.lineTo(hover.x + 0.5, GT() + ph); ctx.stroke()
		const lines = [`${formatMhz(mhz, (x.hi - x.lo) / 20)} MHz`]
		for (const t of props.traces) {
			const tr = t.trace
			if (!tr?.dbm?.length) continue
			const i = Math.round((mhz - tr.start_mhz) / tr.step_mhz)
			if (i >= 0 && i < tr.dbm.length) lines.push(`${t.label || 'trace'}: ${tr.dbm[i].toFixed(1)} dBm`)
		}
		ctx.font = '12px Barlow, Segoe UI, sans-serif'
		const w = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 12
		const h = lines.length * 15 + 8
		let bx = hover.x + 12
		if (bx + w > W) bx = hover.x - w - 12
		const by = Math.min(Math.max(GT(), hover.y - h / 2), H - h - 2)
		ctx.fillStyle = 'rgba(20,20,20,0.92)'
		ctx.strokeStyle = '#444'
		ctx.fillRect(bx, by, w, h)
		ctx.strokeRect(bx + 0.5, by + 0.5, w, h)
		ctx.fillStyle = '#e5e7eb'
		ctx.textAlign = 'left'
		ctx.textBaseline = 'top'
		lines.forEach((l, i) => ctx.fillText(l, bx + 6, by + 4 + i * 15))
	}
}

function schedule() {
	if (!raf) raf = requestAnimationFrame(draw)
}

function resize() {
	const el = canvas.value
	if (!el || !root.value) return
	W = root.value.clientWidth
	dpr = window.devicePixelRatio || 1
	el.width = Math.round(W * dpr)
	el.height = Math.round(props.height * dpr)
	el.style.width = `${W}px`
	el.style.height = `${props.height}px`
	schedule()
}

function pos(e) {
	const r = canvas.value.getBoundingClientRect()
	return { x: e.clientX - r.left, y: e.clientY - r.top }
}
function mhzAt(px) {
	const x = extent()
	return x.lo + ((px - GL()) / Math.max(1, W - GL() - GR)) * (x.hi - x.lo)
}
function onMove(e) {
	hover = pos(e)
	if (drag) drag.x = hover.x
	schedule()
}
function onLeave() {
	hover = null
	schedule()
}
function onDown(e) {
	if (!props.selectable) return
	const p = pos(e)
	drag = { x0: p.x, x: p.x }
	canvas.value.setPointerCapture(e.pointerId)
}
function onUp() {
	if (!drag) return
	const d = drag
	drag = null
	if (Math.abs(d.x - d.x0) > 4) {
		const a = mhzAt(Math.min(d.x0, d.x))
		const b = mhzAt(Math.max(d.x0, d.x))
		emit('select', { lo: a, hi: b })
	}
	schedule()
}

watch(() => [props.traces, props.regions, props.lines, props.markers, props.yMin, props.yMax], schedule, { deep: true })
watch(() => props.height, resize)
onMounted(() => {
	ro = new ResizeObserver(resize)
	ro.observe(root.value)
	resize()
})
onBeforeUnmount(() => {
	ro?.disconnect()
	if (raf) cancelAnimationFrame(raf)
})
</script>

<template>
	<div ref="root" class="trace-plot">
		<canvas
			ref="canvas"
			:style="{ cursor: selectable ? 'crosshair' : 'default' }"
			@pointermove="onMove"
			@pointerleave="onLeave"
			@pointerdown="onDown"
			@pointerup="onUp"
		/>
	</div>
</template>

<style scoped>
.trace-plot { width: 100%; border: 1px solid #383838; border-radius: 4px; overflow: hidden; touch-action: none; }
canvas { display: block; }
</style>
