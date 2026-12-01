import { ref, watch } from 'vue'
import { defineStore } from 'pinia'

// Per-browser preferences, edited on the Settings page and read by the pages.
// Each group keeps its own localStorage key (the waterfall's predates this
// store, so existing choices carry over). Settings that must be the same for
// every viewer (analyzer, detection, smoothing, test defaults) live on the
// server instead.

export const WATERFALL_DEFAULTS = {
	palette: 'turbo', dbMin: -110, dbMax: -30, showMaxHold: true, showBandPlan: true,
	showAnomalies: true, showIgnored: true, showSpectrum: true, panel: 'waterfall',
}
export const APP_DEFAULTS = {
	clock: '24h',		// '24h' | '12h'
	freqUnits: 'mhz',	// 'mhz' | 'auto' (GHz from 1000 MHz up)
}
export const INCIDENT_DEFAULTS = {
	refreshS: 3,		// how often the incident list (and the menu badge) refreshes
	sound: false,		// beep when a new incident is registered
}

function persisted(key, defaults) {
	let initial = { ...defaults }
	try {
		initial = { ...defaults, ...JSON.parse(localStorage.getItem(key) || '{}') }
	} catch {
		// private window / storage blocked / bad JSON: defaults
	}
	const r = ref(initial)
	watch(r, (v) => {
		try { localStorage.setItem(key, JSON.stringify(v)) } catch { /* private window */ }
	}, { deep: true })
	return r
}

export const usePrefsStore = defineStore('prefs', () => {
	const waterfall = persisted('rfdemo.waterfall.prefs', WATERFALL_DEFAULTS)
	const app = persisted('rfdemo.app.prefs', APP_DEFAULTS)
	const incidents = persisted('rfdemo.incidents.prefs', INCIDENT_DEFAULTS)

	/** Date + time in the chosen clock format; '—' for nothing. */
	function formatTime(value) {
		if (!value) return '—'
		const d = value instanceof Date ? value : new Date(value)
		if (Number.isNaN(d.getTime())) return String(value)
		return d.toLocaleString(undefined, { hour12: app.value.clock === '12h' })
	}

	/** "915.000 MHz", or "2.4415 GHz" from 1000 MHz up when units are 'auto'. */
	function formatFreq(mhz, digits = 3) {
		if (mhz == null || !Number.isFinite(mhz)) return '—'
		if (app.value.freqUnits === 'auto' && Math.abs(mhz) >= 1000) return `${(mhz / 1000).toFixed(digits + 1)} GHz`
		return `${mhz.toFixed(digits)} MHz`
	}

	/** A band: "902.0–928.0 MHz" / "2.40–2.48 GHz". */
	function formatBand(lo, hi, digits = 1) {
		if (lo == null || hi == null) return '—'
		if (app.value.freqUnits === 'auto' && Math.abs(hi) >= 1000) {
			return `${(lo / 1000).toFixed(digits + 2)}–${(hi / 1000).toFixed(digits + 2)} GHz`
		}
		return `${lo.toFixed(digits)}–${hi.toFixed(digits)} MHz`
	}

	function reset(group) {
		const defaults = { waterfall: WATERFALL_DEFAULTS, app: APP_DEFAULTS, incidents: INCIDENT_DEFAULTS }[group]
		const target = { waterfall, app, incidents }[group]
		if (defaults && target) target.value = { ...defaults }
	}

	return { waterfall, app, incidents, formatTime, formatFreq, formatBand, reset }
})
