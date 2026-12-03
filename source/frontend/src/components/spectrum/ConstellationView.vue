<script setup>
// I/Q scatter of the signal analyzer's symbols, used by SignalAnalyzer and
// BlindScanPanel. Each analysis is one batch of ~4096 points; the last
// `persistence` batches are drawn, older ones fainter, so drift or smearing
// shows. Redrawn only when data, settings or size change (a batch every ~5 s).
// Props: batches, persistence, pointSize, color, showRms, ideal. No events,
// stores or API calls; exposes a PNG export for Save image.
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { plotScale, rmsRadius } from '@/utils/constellation'

const props = defineProps({
	batches: { type: Array, default: () => [] },
	persistence: { type: Number, default: 2 },
	pointSize: { type: Number, default: 1.6 },
	color: { type: String, default: '#21b1f3' },
	showRms: { type: Boolean, default: true },
	ideal: { type: Array, default: null },    // [[i, q]] ideal symbol positions in plot units
})

const wrap = ref(null)
const canvas = ref(null)
let ro = null
let size = 0

function shown() {
	return props.batches.slice(-Math.max(1, props.persistence))
}

function draw() {
	const c = canvas.value
	if (!c || !size) return
	const dpr = window.devicePixelRatio || 1
	const ctx = c.getContext('2d')
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	const S = size
	const pad = 28
	const plot = S - pad * 2
	const cx = pad + plot / 2
	const cy = pad + plot / 2
	ctx.fillStyle = '#101010'
	ctx.fillRect(0, 0, S, S)

	const batches = shown()
	const iqs = batches.map((b) => b.iq)
	const scale = plotScale(iqs)
	const px = plot / 2 / scale

	// Grid: quarters of the scale, plus the axes
	ctx.strokeStyle = 'rgba(120, 120, 120, 0.22)'
	ctx.lineWidth = 1
	ctx.beginPath()
	for (let k = -4; k <= 4; k++) {
		const o = (k / 4) * (plot / 2)
		ctx.moveTo(cx + o, pad)
		ctx.lineTo(cx + o, pad + plot)
		ctx.moveTo(pad, cy + o)
		ctx.lineTo(pad + plot, cy + o)
	}
	ctx.stroke()
	ctx.strokeStyle = 'rgba(180, 180, 180, 0.45)'
	ctx.beginPath()
	ctx.moveTo(cx, pad)
	ctx.lineTo(cx, pad + plot)
	ctx.moveTo(pad, cy)
	ctx.lineTo(pad + plot, cy)
	ctx.stroke()

	ctx.fillStyle = '#9ca3af'
	ctx.font = '12px Barlow, Segoe UI, sans-serif'
	ctx.textAlign = 'center'
	ctx.textBaseline = 'top'
	ctx.fillText('I', pad + plot - 6, cy + 4)
	ctx.textAlign = 'left'
	ctx.textBaseline = 'top'
	ctx.fillText('Q', cx + 6, pad + 2)
	ctx.textAlign = 'right'
	ctx.textBaseline = 'bottom'
	ctx.fillText(scale.toFixed(2), pad + plot, pad + plot + 18)

	if (!batches.length) {
		ctx.textAlign = 'center'
		ctx.textBaseline = 'middle'
		ctx.fillStyle = '#6b7280'
		ctx.fillText('No symbols yet', cx, cy - 16)
		return
	}

	// Older batches first and fainter, so the newest sits on top.
	const r = props.pointSize
	batches.forEach((b, idx) => {
		const age = batches.length - 1 - idx
		ctx.globalAlpha = Math.max(0.12, 0.7 * 0.55 ** age)
		ctx.fillStyle = props.color
		const iq = b.iq
		for (let k = 0; k + 1 < iq.length; k += 2) {
			ctx.fillRect(cx + iq[k] * px - r / 2, cy - iq[k + 1] * px - r / 2, r, r)
		}
	})
	ctx.globalAlpha = 1

	if (props.showRms) {
		const rr = rmsRadius(batches[batches.length - 1].iq)
		if (rr) {
			ctx.setLineDash([4, 4])
			ctx.strokeStyle = 'rgba(245, 158, 11, 0.7)'
			ctx.beginPath()
			ctx.arc(cx, cy, rr * px, 0, Math.PI * 2)
			ctx.stroke()
			ctx.setLineDash([])
		}
	}

	if (props.ideal?.length) {
		ctx.strokeStyle = '#ef4444'
		ctx.lineWidth = 1.5
		ctx.beginPath()
		const a = 5
		for (const [i, q] of props.ideal) {
			const x = cx + i * px
			const y = cy - q * px
			ctx.moveTo(x - a, y)
			ctx.lineTo(x + a, y)
			ctx.moveTo(x, y - a)
			ctx.lineTo(x, y + a)
		}
		ctx.stroke()
		ctx.lineWidth = 1
	}
}

function resize() {
	const w = wrap.value
	const c = canvas.value
	if (!w || !c) return
	size = Math.max(160, Math.floor(Math.min(w.clientWidth, w.clientHeight)))
	const dpr = window.devicePixelRatio || 1
	c.width = size * dpr
	c.height = size * dpr
	c.style.width = `${size}px`
	c.style.height = `${size}px`
	draw()
}

watch(() => [props.batches, props.persistence, props.pointSize, props.color, props.showRms, props.ideal], draw)

onMounted(() => {
	ro = new ResizeObserver(resize)
	ro.observe(wrap.value)
	resize()
})
onBeforeUnmount(() => ro?.disconnect())

/** PNG of the current plot, for the page's Save image. */
function snapshot() {
	return canvas.value
}
defineExpose({ snapshot })
</script>

<template>
	<div ref="wrap" class="const-wrap">
		<canvas ref="canvas"></canvas>
	</div>
</template>

<style scoped>
.const-wrap {
	width: 100%;
	height: 100%;
	min-height: 0;
	display: flex;
	align-items: center;
	justify-content: center;
	overflow: hidden;
}
canvas { display: block; }
</style>
