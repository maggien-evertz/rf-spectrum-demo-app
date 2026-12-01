// Pure helpers for the signal analyzer (the 7881SA's DVB-S/S2 demodulator):
// I/Q decoding, plot scaling, modulation lists and the settings a selection on
// the waterfall implies. No DOM, no fetch.

/** Server I/Q ([i0, q0, i1, q1, ...]) -> Float32Array in the same layout. */
export function decodeIq(flat) {
	return Float32Array.from(Array.isArray(flat) ? flat : [])
}

/**
 * Plot half-width that fits the constellation: the 99.5th percentile of
 * max(|i|, |q|) across the batches, plus a margin. A percentile, not the max,
 * so one wild symbol can't shrink everything else to a dot.
 */
export function plotScale(batches, margin = 1.15) {
	const mags = []
	for (const b of batches || []) {
		for (let k = 0; k + 1 < b.length; k += 2) mags.push(Math.max(Math.abs(b[k]), Math.abs(b[k + 1])))
	}
	if (!mags.length) return 1
	mags.sort((a, b) => a - b)
	const p = mags[Math.min(mags.length - 1, Math.floor(mags.length * 0.995))]
	return p > 0 ? p * margin : 1
}

/** RMS magnitude of one batch: the ring an ideal PSK constellation sits on. */
export function rmsRadius(iq) {
	const n = Math.floor((iq?.length || 0) / 2)
	if (!n) return null
	let s = 0
	for (let k = 0; k < n * 2; k += 2) s += iq[k] * iq[k] + iq[k + 1] * iq[k + 1]
	return Math.sqrt(s / n)
}

/** Codings offered for a standard; DVB-S2X has none of its own and uses DVB-S2's. */
export function modcodsFor(standard, codings = []) {
	const own = codings.filter((m) => m.split(' ', 1)[0] === standard)
	if (!own.length && String(standard).startsWith('DVB-S2')) return codings.filter((m) => m.split(' ', 1)[0] === 'DVB-S2')
	return own
}

/** Points in the ideal constellation of a coding ("DVB-S2 16APSK-3/4" -> 16), or null. */
export function constellationOrder(modcod) {
	const m = /(\d*)(QPSK|PSK|APSK)/.exec(String(modcod || ''))
	if (!m) return null
	if (m[2] === 'QPSK') return 4
	const n = Number(m[1])
	return Number.isFinite(n) && n > 0 ? n : null
}

/**
 * Symbol rate a carrier of this occupied width implies: a DVB-S/S2 carrier
 * occupies symbol rate x (1 + roll-off). Clamped to what the unit accepts.
 */
export function estimateSymbolRateMsps(widthMhz, rollOffPct = 35, maxMsps = 45) {
	if (!(widthMhz > 0)) return null
	const sr = widthMhz / (1 + Number(rollOffPct) / 100)
	return Math.round(Math.min(maxMsps, Math.max(1, sr)) * 1000) / 1000
}

/** Key-order-independent equality for two settings objects. */
export function sameSettings(a, b) {
	if (!a || !b) return false
	const ka = Object.keys(a).sort()
	const kb = Object.keys(b).sort()
	return ka.length === kb.length && ka.every((k, i) => k === kb[i] && String(a[k]) === String(b[k]))
}

export function formatFreqError(hz) {
	if (hz == null || !Number.isFinite(hz)) return '—'
	const s = hz < 0 ? '−' : '+'
	const a = Math.abs(hz)
	return a >= 1e6 ? `${s}${(a / 1e6).toFixed(3)} MHz` : a >= 1e3 ? `${s}${(a / 1e3).toFixed(2)} kHz` : `${s}${a.toFixed(0)} Hz`
}

/**
 * How much to trust a result. The unit reports lock even on plain noise
 * (seen live: ~4.4 dB "SNR" with no carrier), so lock alone means nothing;
 * a steady SNR well clear of that is what a real demodulation looks like.
 */
export function signalQuality(latest, series = []) {
	if (!latest || latest.snr_db == null) return { tone: 'muted', text: 'No result yet' }
	const recent = series.slice(-5).map((m) => m.snr_db).filter((v) => v != null)
	const spread = recent.length >= 3 ? Math.max(...recent) - Math.min(...recent) : 0
	if (!latest.lock) return { tone: 'bad', text: 'Not locked' }
	if (latest.snr_db < 6) return { tone: 'warn', text: 'Locked, but the SNR is what noise alone gives — probably no carrier at these settings' }
	if (spread > 3) return { tone: 'warn', text: 'Locked, SNR unsteady' }
	return { tone: 'ok', text: 'Locked' }
}
