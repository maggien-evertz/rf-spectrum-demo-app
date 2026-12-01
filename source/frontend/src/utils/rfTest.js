// Pure helpers for the RF Equipment Test page: formatting, the analyzer-input
// safety estimate, CSV rows and the printable report. No DOM, no fetch.
import { csvCell } from '@/utils/download'

export const TEST_PHASES = [
	{ key: 'background', label: 'Background', hint: 'Transmitter OFF' },
	{ key: 'waiting', label: 'Key up', hint: 'Start transmitting' },
	{ key: 'measuring', label: 'Measure', hint: 'Keep transmitting' },
	{ key: 'harmonics', label: 'Harmonics', hint: 'Keep transmitting' },
	{ key: 'done', label: 'Done', hint: 'Unkey' },
]

export const LOCATE_PHASES = [
	{ key: 'background', label: 'Background', hint: 'Transmitter OFF' },
	{ key: 'waiting', label: 'Key up', hint: 'Start transmitting' },
	{ key: 'refining', label: 'Zoom in', hint: 'Keep transmitting' },
	{ key: 'done', label: 'Done', hint: 'Unkey' },
]

export const ACTIVE_PHASES = ['background', 'waiting', 'measuring', 'harmonics', 'refining']

/** Common channel bandwidths, offered as suggestions next to a free number. */
export const BANDWIDTH_PRESETS = [
	{ khz: 6.25, label: '6.25 kHz (dPMR / NXDN)' },
	{ khz: 12.5, label: '12.5 kHz (narrowband FM / DMR / P25)' },
	{ khz: 25, label: '25 kHz (wideband FM)' },
	{ khz: 200, label: '200 kHz (FM broadcast)' },
	{ khz: 5000, label: '5 MHz (COFDM video)' },
	{ khz: 20000, label: '20 MHz (Wi-Fi)' },
]

export const CHECK_STATUS = {
	pass: { label: 'Pass', tone: 'ok', icon: 'circle-check' },
	fail: { label: 'Fail', tone: 'bad', icon: 'circle-xmark' },
	marginal: { label: 'Marginal', tone: 'warn', icon: 'triangle-exclamation' },
	inconclusive: { label: 'Not verified', tone: 'warn', icon: 'circle-question' },
	skipped: { label: 'Not checked', tone: 'muted', icon: 'circle-minus' },
}

export function isFiniteNumber(v) {
	return typeof v === 'number' && Number.isFinite(v)
}

export function dbmToWatts(dbm) {
	return isFiniteNumber(dbm) ? 10 ** ((dbm - 30) / 10) : null
}

export function wattsToDbm(w) {
	return isFiniteNumber(w) && w > 0 ? 10 * Math.log10(w) + 30 : null
}

export function formatWatts(w) {
	if (!isFiniteNumber(w)) return '—'
	if (w >= 1) return `${w.toPrecision(3)} W`
	if (w >= 1e-3) return `${(w * 1e3).toPrecision(3)} mW`
	if (w >= 1e-6) return `${(w * 1e6).toPrecision(3)} µW`
	return `${(w * 1e9).toPrecision(3)} nW`
}

export function formatPower(dbm) {
	if (!isFiniteNumber(dbm)) return '—'
	return `${dbm.toFixed(1)} dBm (${formatWatts(dbmToWatts(dbm))})`
}

export function formatMHz(mhz, digits = 6) {
	return isFiniteNumber(mhz) ? `${mhz.toFixed(digits)} MHz` : '—'
}

export function formatHz(hz) {
	if (!isFiniteNumber(hz)) return '—'
	const a = Math.abs(hz)
	const sign = hz > 0 ? '+' : hz < 0 ? '−' : '±'
	if (a >= 1e6) return `${sign}${(a / 1e6).toFixed(3)} MHz`
	if (a >= 1e4) return `${sign}${(a / 1e3).toFixed(2)} kHz`
	return `${sign}${a.toFixed(0)} Hz`
}

export function formatFreqError(hz, ppm) {
	if (!isFiniteNumber(hz)) return '—'
	return isFiniteNumber(ppm) ? `${formatHz(hz)} (${ppm >= 0 ? '+' : ''}${ppm.toFixed(2)} ppm)` : formatHz(hz)
}

export function toleranceHz(params) {
	const t = Number(params?.tolerance)
	const f = params?.frequency_mhz != null
		? Number(params.frequency_mhz)
		: (Number(params?.band_low_mhz) + Number(params?.band_high_mhz)) / 2
	if (!Number.isFinite(t)) return null
	if (params.tolerance_unit === 'ppm') return Number.isFinite(f) ? t * f : null
	return params.tolerance_unit === 'khz' ? t * 1e3 : t
}

function num(v) {
	return v === '' || v == null ? null : Number(v)
}

/**
 * What the analyzer input will see, from the expected power and the attenuation
 * in between. Mirrors the server's hard rule (validate_test_params) so the form
 * can warn before anyone keys up; the server still enforces it.
 */
export function inputSafety(params, limits) {
	const lim = limits || { max_operating_input_dbm: 5, max_safe_input_dbm: 10, accurate_input_dbm: [-68, -8] }
	const hi = num(params?.power_max_dbm)
	const lo = num(params?.power_min_dbm)
	const worst = Number.isFinite(hi) ? hi : Number.isFinite(lo) ? lo : null
	const loss = num(params?.path_loss_db) ?? 0
	if (worst == null) {
		return { level: null, tone: 'warn', message: 'Set the expected power so the analyzer input can be checked.' }
	}
	const level = worst - loss
	if (level > lim.max_operating_input_dbm) {
		const need = Math.ceil(worst - lim.max_operating_input_dbm + 10)
		return {
			level, tone: 'bad',
			message: `${level.toFixed(1)} dBm at the analyzer would exceed its ${lim.max_operating_input_dbm} dBm limit `
				+ `(damage above +${lim.max_safe_input_dbm} dBm). Use at least ${need} dB of attenuation.`,
		}
	}
	const [accLo, accHi] = lim.accurate_input_dbm
	if (level > accHi) {
		return { level, tone: 'warn', message: `${level.toFixed(1)} dBm at the analyzer — above the ${accHi} dBm accuracy range. More attenuation is better.` }
	}
	if (Number.isFinite(lo) && lo - loss < accLo) {
		return { level, tone: 'warn', message: `As low as ${(lo - loss).toFixed(1)} dBm at the analyzer — below the ${accLo} dBm accuracy range.` }
	}
	return { level, tone: 'ok', message: `${level.toFixed(1)} dBm at the analyzer — within its accuracy range.` }
}

/** Seconds until an ISO stamp, floored at zero. */
export function secondsUntil(iso, nowMs) {
	if (!iso) return null
	return Math.max(0, Math.ceil((new Date(iso).getTime() - nowMs) / 1000))
}

export function phaseIndex(phases, phase) {
	if (phase === 'cancelled' || phase === 'error') return -1
	return phases.findIndex((p) => p.key === phase)
}

// ---------------------------------------------------------------- CSV

const CSV_HEADER = [
	'Started (UTC)', 'Verdict', 'Needs attention', 'Equipment', 'Serial', 'Preset', 'Operator',
	'Signal type', 'Band low (MHz)', 'Band high (MHz)', 'Channels seen', 'Target (MHz)', 'Measured (MHz)', 'Error (Hz)', 'Error (ppm)', 'Power (dBm)', 'OBW (kHz)',
	'Failed checks', 'Summary', 'Test ID',
]

/** History index entries -> CSV rows (header first). */
export function resultsCsvRows(results) {
	const text = (v) => csvCell(v, { guardFormula: true })
	return [
		CSV_HEADER.map((h) => csvCell(h)),
		...results.map((r) => [
			csvCell(r.started_at),
			csvCell(r.verdict),
			csvCell(r.attention ? 'yes' : 'no'),
			text(r.equipment_name),
			text(r.serial),
			text(r.profile_name),
			text(r.requested_by),
			csvCell(r.signal_type || 'carrier'),
			csvCell(r.band_low_mhz),
			csvCell(r.band_high_mhz),
			csvCell(r.channels_seen),
			csvCell(r.frequency_mhz),
			csvCell(r.measured_mhz),
			csvCell(r.freq_error_hz),
			csvCell(r.freq_error_ppm),
			csvCell(r.power_dbm),
			csvCell(r.obw_khz),
			text((r.failed_checks || []).join('; ')),
			text(r.summary),
			csvCell(r.id),
		]),
	]
}

// ------------------------------------------------------------- report

export function escapeHtml(value) {
	return String(value ?? '')
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&#39;')
}

/** A self-contained SVG of a stored result's spectrum (light, for paper). */
export function spectrumSvg(spectrum, { width = 720, height = 240, targetMhz = null, toleranceHz: tolHz = null, band = null } = {}) {
	if (!spectrum?.average?.length) return ''
	const pad = { l: 46, r: 10, t: 10, b: 28 }
	const series = [
		{ values: spectrum.background, color: '#9ca3af', dash: '3 3' },
		{ values: spectrum.maxhold, color: '#f59e0b', dash: '' },
		{ values: spectrum.average, color: '#1d4ed8', dash: '' },
	].filter((s) => s.values?.length)
	const all = series.flatMap((s) => s.values).filter(isFiniteNumber)
	const yMin = Math.floor(Math.min(...all) / 10) * 10
	const yMax = Math.ceil(Math.max(...all) / 10) * 10 + 5
	const n = spectrum.average.length
	const x0 = spectrum.start_mhz
	const x1 = spectrum.start_mhz + spectrum.step_mhz * (n - 1)
	const sx = (mhz) => pad.l + ((mhz - x0) / (x1 - x0 || 1)) * (width - pad.l - pad.r)
	const sy = (db) => pad.t + ((yMax - db) / (yMax - yMin || 1)) * (height - pad.t - pad.b)
	const paths = series.map((s) => {
		const d = s.values.map((v, i) => `${i ? 'L' : 'M'}${sx(x0 + i * spectrum.step_mhz).toFixed(1)},${sy(v).toFixed(1)}`).join('')
		return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="1.2" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''}/>`
	})
	const grid = []
	for (let db = yMin; db <= yMax; db += 10) {
		grid.push(`<line x1="${pad.l}" x2="${width - pad.r}" y1="${sy(db)}" y2="${sy(db)}" stroke="#e5e7eb"/>`
			+ `<text x="${pad.l - 4}" y="${sy(db) + 3}" text-anchor="end" font-size="9" fill="#6b7280">${db}</text>`)
	}
	for (let i = 0; i <= 4; i++) {
		const mhz = x0 + ((x1 - x0) * i) / 4
		grid.push(`<text x="${sx(mhz)}" y="${height - 12}" text-anchor="middle" font-size="9" fill="#6b7280">${mhz.toFixed(4)}</text>`)
	}
	let marks = ''
	if (band && isFiniteNumber(band[0]) && isFiniteNumber(band[1])) {
		const a = sx(band[0])
		const b = sx(band[1])
		marks += `<rect x="${a}" y="${pad.t}" width="${b - a}" height="${height - pad.t - pad.b}" fill="#16a34a" opacity="0.1"/>`
		for (const x of [a, b]) marks += `<line x1="${x}" x2="${x}" y1="${pad.t}" y2="${height - pad.b}" stroke="#16a34a" stroke-dasharray="4 3"/>`
	} else if (isFiniteNumber(targetMhz)) {
		if (isFiniteNumber(tolHz) && tolHz > 0) {
			const a = sx(targetMhz - tolHz / 1e6)
			const b = sx(targetMhz + tolHz / 1e6)
			marks += `<rect x="${Math.min(a, b)}" y="${pad.t}" width="${Math.abs(b - a)}" height="${height - pad.t - pad.b}" fill="#16a34a" opacity="0.12"/>`
		}
		marks += `<line x1="${sx(targetMhz)}" x2="${sx(targetMhz)}" y1="${pad.t}" y2="${height - pad.b}" stroke="#16a34a" stroke-dasharray="4 3"/>`
	}
	return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="sans-serif">`
		+ `${grid.join('')}${marks}${paths.join('')}`
		+ `<text x="${width / 2}" y="${height - 1}" text-anchor="middle" font-size="9" fill="#6b7280">MHz · blue average, amber max-hold, grey background · dBm</text></svg>`
}

function row(label, value) {
	return `<tr><th>${escapeHtml(label)}</th><td>${escapeHtml(value)}</td></tr>`
}

/** A printable, standalone HTML test report (opened in a new window and printed). */
export function reportHtml(result) {
	const m = result.measurements || {}
	const p = result.params || {}
	const eq = result.equipment || {}
	const verdict = String(result.verdict || '').toUpperCase()
	const checks = (result.checks || []).map((c) => {
		const st = CHECK_STATUS[c.status] || { label: c.status }
		return `<tr class="${escapeHtml(c.status)}"><td>${escapeHtml(c.label)}</td><td class="st">${escapeHtml(st.label)}</td>`
			+ `<td>${escapeHtml(c.detail)}</td></tr>`
	}).join('')
	const harmonics = (m.harmonics || []).map((h) => row(`Harmonic ${h.n} (${formatMHz(h.freq_mhz, 3)})`,
		isFiniteNumber(h.dbc) ? `${h.dbc.toFixed(1)} dBc` : `not detected${isFiniteNumber(h.floor_dbc) ? ` (< ${h.floor_dbc.toFixed(0)} dBc)` : ''}`)).join('')
	const notes = (result.notes || []).map((n) => `<li>${escapeHtml(n)}</li>`).join('')
	const tol = toleranceHz(p)
	return `<!doctype html><html><head><meta charset="utf-8"><title>RF test ${escapeHtml(eq.name || '')} ${escapeHtml(eq.serial || '')}</title>
<style>
body{font-family:Segoe UI,Arial,sans-serif;color:#111;margin:24px;max-width:820px}
h1{font-size:20px;margin:0 0 4px} h2{font-size:14px;margin:20px 0 6px;text-transform:uppercase;letter-spacing:.5px;color:#374151}
.verdict{display:inline-block;padding:4px 14px;border-radius:4px;font-weight:700;font-size:18px;color:#fff;background:${result.verdict === 'pass' ? '#15803d' : '#b91c1c'}}
.sub{color:#4b5563;font-size:12px} table{border-collapse:collapse;width:100%;font-size:12px}
th,td{text-align:left;padding:4px 6px;border-bottom:1px solid #e5e7eb;vertical-align:top} th{width:40%;color:#374151;font-weight:600}
.checks td.st{font-weight:700;white-space:nowrap} tr.fail td.st{color:#b91c1c} tr.pass td.st{color:#15803d}
tr.marginal td.st,tr.inconclusive td.st{color:#b45309} .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}
ul{font-size:12px;color:#374151} @media print{body{margin:0}}
</style></head><body>
<h1>RF Equipment Test Report</h1>
<div class="sub">7881SA spectrum analyzer ${escapeHtml(result.analyzer?.host || '')} · test ${escapeHtml(result.id)}</div>
<p><span class="verdict">${escapeHtml(verdict)}</span> &nbsp;${escapeHtml(result.summary)}</p>
<div class="grid"><div><h2>Equipment</h2><table>
${row('Equipment', eq.name || '—')}${row('Serial', eq.serial || '—')}${row('Preset', result.profile?.name || '—')}
${row('Operator', result.requested_by || '—')}${row('Started', new Date(result.started_at).toLocaleString())}
${row('Finished', new Date(result.finished_at).toLocaleString())}${eq.notes ? row('Notes', eq.notes) : ''}
</table></div><div><h2>Test setup</h2><table>
${p.signal_type === 'hopping'
		? row('Signal', `Frequency hopping, band ${p.band_low_mhz}–${p.band_high_mhz} MHz`) + row('Hop channel width', `${p.channel_bw_khz} kHz`)
		: row('Assigned frequency', formatMHz(p.frequency_mhz))}${row(p.signal_type === 'hopping' ? 'Allowed past band edges' : 'Tolerance', `±${p.tolerance} ${p.tolerance_unit === 'ppm' ? 'ppm' : p.tolerance_unit === 'khz' ? 'kHz' : 'Hz'}${isFiniteNumber(tol) ? ` (±${tol.toFixed(0)} Hz)` : ''}`)}
${row('Channel bandwidth', `${p.channel_bw_khz} kHz`)}${row('Path loss (attenuator + cable)', `${p.path_loss_db} dB`)}
${row('Power limits', `${p.power_min_dbm ?? '—'} to ${p.power_max_dbm ?? '—'} dBm`)}${row('Measured for', `${p.duration_s} s`)}
${row('Frequency reference', result.analyzer?.reference_external ? 'External 10 MHz' : 'Internal')}
</table></div></div>
<h2>Checks</h2><table class="checks"><tbody>${checks}</tbody></table>
<h2>Measurements</h2><table>
${p.signal_type === 'hopping'
		? row('Hops seen between', isFiniteNumber(m.band_edge_low_mhz) ? `${formatMHz(m.band_edge_low_mhz, 4)} and ${formatMHz(m.band_edge_high_mhz, 4)}` : '—')
			+ row('Distinct channels', m.channels_seen ?? '—')
		: row('Measured frequency', formatMHz(m.frequency_mhz, 7)) + row('Frequency error', formatFreqError(m.freq_error_hz, m.freq_error_ppm))
			+ row('Error range during test', isFiniteNumber(m.freq_error_min_hz) ? `${formatHz(m.freq_error_min_hz)} to ${formatHz(m.freq_error_max_hz)}` : '—')}
${row('Measurement uncertainty', isFiniteNumber(m.uncertainty_hz) ? `±${m.uncertainty_hz.toFixed(0)} Hz` : '—')}
${row('Output power', formatPower(m.power_dbm))}${row('Level at analyzer', isFiniteNumber(m.power_at_analyzer_dbm) ? `${m.power_at_analyzer_dbm.toFixed(1)} dBm` : '—')}
${row('Power variation (5–95 %)', isFiniteNumber(m.power_spread_db) ? `${m.power_spread_db.toFixed(1)} dB` : '—')}
${row(p.signal_type === 'hopping' ? 'Hop channel width (99 %)' : 'Occupied bandwidth (99 %)', isFiniteNumber(m.obw_khz) ? `${m.obw_khz.toFixed(2)} kHz` : '—')}
${row('Carrier present', isFiniteNumber(m.presence_pct) ? `${m.presence_pct.toFixed(0)} % of ${m.sweeps} sweeps` : '—')}
${m.spurious ? row('Worst in-span spurious', `${m.spurious.dbc} dBc at ${formatMHz(m.spurious.freq_mhz)}`) : ''}${harmonics}
</table>
${result.spectrum ? `<h2>Spectrum</h2>${spectrumSvg(result.spectrum, { targetMhz: p.frequency_mhz, toleranceHz: tol, band: p.signal_type === 'hopping' ? [p.band_low_mhz, p.band_high_mhz] : null })}` : ''}
${notes ? `<h2>Notes</h2><ul>${notes}</ul>` : ''}
<p class="sub">Frequency accuracy ±${escapeHtml(result.analyzer?.accuracy_ppm ?? 2.6)} ppm (${result.analyzer?.reference_external ? 'external' : 'internal'} reference); amplitude ±0.5 dB between −68 and −8 dBm at the analyzer input.</p>
</body></html>`
}
