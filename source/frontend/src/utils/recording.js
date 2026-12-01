// Pure helpers for band recordings: playhead -> row lookup, row chunking and
// the labels the Recordings page shows. No DOM, no fetch.

export const CHUNK_ROWS = 200

/** Index of the last row at or before `t` (epoch s); -1 before the first. */
export function indexAtTime(times, t) {
	let lo = 0
	let hi = times.length - 1
	if (hi < 0 || t < times[0]) return -1
	while (lo < hi) {
		const mid = (lo + hi + 1) >> 1
		if (times[mid] <= t) lo = mid
		else hi = mid - 1
	}
	return lo
}

export const chunkOf = (index, size = CHUNK_ROWS) => Math.floor(index / size)

/** Chunk numbers holding rows [first, last]. */
export function chunksFor(first, last, size = CHUNK_ROWS) {
	const out = []
	for (let c = chunkOf(Math.max(0, first), size); c <= chunkOf(last, size); c++) out.push(c)
	return out
}

/**
 * The loaded rows of [first, last] that lead without a hole up to `last`
 * (chunks: Map chunk -> rows array), oldest first. Empty if `last` itself
 * isn't loaded. Shorter than the range while older chunks are still loading.
 */
export function gatherTail(chunks, first, last, size = CHUNK_ROWS) {
	const out = []
	for (let i = last; i >= Math.max(0, first); i--) {
		const rows = chunks.get(chunkOf(i, size))
		const row = rows && rows[i - chunkOf(i, size) * size]
		if (!row) break
		out.push(row)
	}
	return out.reverse()
}

/** "1:02:03" or "4:05" (never negative). */
export function formatDuration(s) {
	if (s == null || !Number.isFinite(s)) return '—'
	const total = Math.max(0, Math.floor(s))
	const h = Math.floor(total / 3600)
	const m = Math.floor((total % 3600) / 60)
	const sec = String(total % 60).padStart(2, '0')
	return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

export function formatBytes(b) {
	if (b == null || !Number.isFinite(b)) return '—'
	if (b < 1024) return `${b} B`
	if (b < 1024 ** 2) return `${(b / 1024).toFixed(0)} KB`
	if (b < 1024 ** 3) return `${(b / 1024 ** 2).toFixed(1)} MB`
	return `${(b / 1024 ** 3).toFixed(2)} GB`
}

/**
 * Sweeps per second and file size for the start form. "As fast as possible"
 * is taken as ~4 sweeps/s (a narrow sweep plus the monitoring sweep every
 * couple of seconds); the live view shows the real figures once it runs.
 */
export function estimate({ points, intervalS, maxMinutes, fastRate = 4 }) {
	const rate = intervalS > 0 ? Math.min(fastRate, 1 / intervalS) : fastRate
	const rows = rate * maxMinutes * 60
	return { rate, rows: Math.round(rows), bytes: Math.round(rows * (8 + 2 * points)) }
}

/** Default name for a band, e.g. "902-928 MHz". */
export function bandName(lo, hi) {
	const f = (v) => String(Number(Number(v).toFixed(6)))
	return `${f(lo)}-${f(hi)} MHz`
}
