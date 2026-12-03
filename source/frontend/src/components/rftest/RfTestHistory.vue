<script setup>
// Every stored test, newest first: a maintenance record per radio. Filter by
// any text (equipment, serial, preset, operator) to see one unit's history.
// Exports CSV. Emits 'open' (test id). Uses rfTestStore and prefsStore.
import { computed, ref } from 'vue'
import { useRfTestStore } from '@/stores/rfTestStore'
import { usePrefsStore } from '@/stores/prefsStore'
import { CSV_BOM, CSV_MIME, downloadText, toCsv } from '@/utils/download'
import { formatHz, formatMHz, isFiniteNumber, resultsCsvRows } from '@/utils/rfTest'

const emit = defineEmits(['open'])
const store = useRfTestStore()
const query = ref('')
const verdict = ref('all')
const error = ref('')

const rows = computed(() => {
	const q = query.value.trim().toLowerCase()
	return store.results.filter((r) => {
		if (verdict.value !== 'all' && r.verdict !== verdict.value) return false
		if (!q) return true
		return [r.equipment_name, r.serial, r.profile_name, r.requested_by, String(r.frequency_mhz ?? '')]
			.some((v) => String(v || '').toLowerCase().includes(q))
	})
})

const counts = computed(() => ({
	pass: rows.value.filter((r) => r.verdict === 'pass').length,
	fail: rows.value.filter((r) => r.verdict === 'fail').length,
}))

const prefs = usePrefsStore()
function when(iso) {
	return prefs.formatTime(iso)
}

function exportCsv() {
	const stamp = new Date().toISOString().slice(0, 10)
	downloadText(`rf-equipment-tests-${stamp}.csv`, CSV_MIME, CSV_BOM + toCsv(resultsCsvRows(rows.value)))
}

async function remove(r) {
	if (!window.confirm(`Delete the ${r.verdict.toUpperCase()} test of ${r.equipment_name || 'this equipment'} from ${when(r.started_at)}? This cannot be undone.`)) return
	error.value = ''
	try {
		await store.deleteResult(r.id)
	} catch (e) {
		error.value = e.message
	}
}
</script>

<template>
	<div class="history">
		<div class="bar">
			<input v-model="query" type="search" placeholder="Filter by equipment, serial, preset, operator…" />
			<select v-model="verdict">
				<option value="all">All</option>
				<option value="pass">Pass</option>
				<option value="fail">Fail</option>
			</select>
			<span class="counts"><b class="ok">{{ counts.pass }}</b> Pass · <b class="bad">{{ counts.fail }}</b> Fail</span>
			<button class="isr-btn" :disabled="!rows.length" @click="exportCsv"><icon list="fas" name="file-csv" /> CSV</button>
		</div>
		<p v-if="error" class="error">{{ error }}</p>
		<div class="scroll">
			<table v-if="rows.length">
				<thead>
					<tr>
						<th>When</th><th>Result</th><th>Equipment</th><th>Serial</th><th>Assigned</th>
						<th>Error</th><th>Power</th><th>Operator</th><th></th>
					</tr>
				</thead>
				<tbody>
					<tr v-for="r in rows" :key="r.id" @click="emit('open', r.id)">
						<td>{{ when(r.started_at) }}</td>
						<td>
							<span class="tag" :class="r.verdict === 'pass' ? 'ok' : 'bad'">{{ r.verdict.toUpperCase() }}</span>
							<icon v-if="r.attention" list="fas" name="triangle-exclamation" class="warn" title="Some checks need attention" />
						</td>
						<td :title="r.profile_name ? `Preset: ${r.profile_name}` : ''">{{ r.equipment_name || '—' }}</td>
						<td>{{ r.serial || '—' }}</td>
						<template v-if="r.signal_type === 'hopping'">
							<td>{{ r.band_low_mhz }}–{{ r.band_high_mhz }} MHz <span class="hop">Hopping</span></td>
							<td>{{ r.channels_seen != null ? `${r.channels_seen} ch` : '—' }}</td>
						</template>
						<template v-else>
							<td>{{ formatMHz(r.frequency_mhz, 4) }}</td>
							<td>{{ formatHz(r.freq_error_hz) }}</td>
						</template>
						<td>{{ isFiniteNumber(r.power_dbm) ? `${r.power_dbm.toFixed(1)} dBm` : '—' }}</td>
						<td>{{ r.requested_by || '—' }}</td>
						<td class="del">
							<button class="icon-btn" title="Delete" @click.stop="remove(r)"><icon list="fas" name="trash" /></button>
						</td>
					</tr>
				</tbody>
			</table>
			<p v-else class="empty">{{ store.results.length ? 'No tests match the filter.' : 'No tests recorded yet.' }}</p>
		</div>
	</div>
</template>

<style scoped>
.history {
	display: flex;
	flex-direction: column;
	min-height: 0;
	flex: 1;
}

.bar {
	display: flex;
	gap: 0.45rem;
	align-items: center;
	padding: 0.5rem 0.75rem;
	flex-wrap: wrap;
}
.bar input { flex: 1; min-width: 180px; }
input, select {
	background: var(--color-bg-sunken);
	color: var(--color-text-primary);
	border: 1px solid var(--color-border);
	border-radius: 6px;
	padding: 0.3rem 0.5rem;
	font-size: 0.9rem;
}
.counts { font-size: 0.85rem; color: var(--color-text-muted); white-space: nowrap; }

.scroll { flex: 1; overflow: auto; min-height: 0; }

table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
th {
	position: sticky;
	top: 0;
	background: #1b1b1b;
	color: var(--color-text-muted);
	font-weight: 500;
	text-align: left;
	padding: 0.35rem 0.75rem;
}
td {
	padding: 0.4rem 0.75rem;
	border-bottom: 1px solid rgba(133, 133, 133, 0.08);
	color: var(--color-text-secondary);
	white-space: nowrap;
	font-variant-numeric: tabular-nums;
}
tbody tr { cursor: pointer; }
tbody tr:hover td { background: rgba(33, 177, 243, 0.05); }
.del { width: 1%; }
.hop { font-size: 0.72rem; color: var(--color-accent); margin-left: 0.25rem; }

.tag {
	font-size: 0.78rem;
	font-weight: 700;
	padding: 0.05rem 0.45rem;
	border: 1px solid currentColor;
	border-radius: 4px;
	margin-right: 0.3rem;
}
.ok { color: var(--color-success); }
.bad { color: var(--color-error); }
.warn { color: var(--color-warning); }

.empty, .error { margin: 0; padding: 0.75rem; color: var(--color-text-muted); }
.error { color: var(--color-error); }

.icon-btn {
	background: transparent;
	border: none;
	color: var(--color-text-muted);
	cursor: pointer;
	padding: 0.15rem 0.35rem;
}
.icon-btn:hover { color: var(--color-error); }

.isr-btn {
	padding: 4px 12px;
	color: #fff;
	border: 1px solid #5a5a5a;
	border-radius: 8px;
	font-weight: 600;
	cursor: pointer;
	background: rgba(64, 64, 64, 0.8);
	display: inline-flex;
	align-items: center;
	gap: 0.4rem;
}
.isr-btn:hover:not(:disabled) { border-color: var(--color-accent); }
.isr-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
