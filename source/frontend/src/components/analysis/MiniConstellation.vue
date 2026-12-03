<script setup>
// Small I/Q scatter for table rows (used by BlindScanPanel). Props: iq
// (interleaved I,Q), size (px), color. Scaled to the bulk of the points. No
// events, stores or API calls.
import { onMounted, ref, watch } from 'vue'
import { plotScale } from '@/utils/constellation'

const props = defineProps({
	iq: { type: [Array, Float32Array], default: null },
	size: { type: Number, default: 56 },
	color: { type: String, default: '#21b1f3' },
})
const el = ref(null)

function draw() {
	const c = el.value
	if (!c) return
	const dpr = window.devicePixelRatio || 1
	const S = props.size
	c.width = S * dpr
	c.height = S * dpr
	const ctx = c.getContext('2d')
	ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
	ctx.fillStyle = '#101010'
	ctx.fillRect(0, 0, S, S)
	ctx.strokeStyle = 'rgba(160, 160, 160, 0.3)'
	ctx.beginPath()
	ctx.moveTo(S / 2, 0)
	ctx.lineTo(S / 2, S)
	ctx.moveTo(0, S / 2)
	ctx.lineTo(S, S / 2)
	ctx.stroke()
	const iq = props.iq
	if (!iq?.length) return
	const px = (S / 2 - 3) / plotScale([iq])
	ctx.fillStyle = props.color
	ctx.globalAlpha = 0.6
	for (let k = 0; k + 1 < iq.length; k += 2) ctx.fillRect(S / 2 + iq[k] * px - 0.5, S / 2 - iq[k + 1] * px - 0.5, 1, 1)
	ctx.globalAlpha = 1
}
onMounted(draw)
watch(() => [props.iq, props.size, props.color], draw)
</script>

<template>
	<canvas ref="el" :style="{ width: size + 'px', height: size + 'px', display: 'block' }" />
</template>
