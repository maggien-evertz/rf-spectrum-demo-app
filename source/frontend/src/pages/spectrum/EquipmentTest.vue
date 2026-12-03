<script setup>
// Equipment test: set up and run an RF test of a radio, with live readout, result
// and history. Uses rfTestStore (test API) and prefsStore (display options; no
// page-specific localStorage).
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import RfTestHistory from '@/components/rftest/RfTestHistory.vue'
import RfTestLive from '@/components/rftest/RfTestLive.vue'
import RfTestResult from '@/components/rftest/RfTestResult.vue'
import RfTestSetup from '@/components/rftest/RfTestSetup.vue'
import { useRfTestStore } from '@/stores/rfTestStore'
import { usePrefsStore } from '@/stores/prefsStore'

const store = useRfTestStore()
const prefs = usePrefsStore()
const setup = ref(null)
const detail = ref(null)
const detailError = ref('')
const detailLoading = ref(false)

const route = useRoute()

onMounted(async () => {
	await store.startPolling()
	// "Test equipment here" from the Waterfall passes ?freq=<MHz>.
	const freq = Number(route.query.freq)
	if (Number.isFinite(freq) && freq > 0) {
		await nextTick()
		setup.value?.load({ params: { frequency_mhz: freq } })
	}
})
onBeforeUnmount(() => store.stopPolling())

const status = computed(() => {
	if (!store.monitorOnline) return { label: 'Monitor offline', tone: 'bad' }
	if (store.analyzerError) return { label: 'Analyzer unreachable', tone: 'bad' }
	if (store.running) return { label: store.test?.mode === 'locate' ? 'Locating' : 'Test running', tone: 'info' }
	return { label: 'Ready', tone: 'ok' }
})

async function openResult(id) {
	detailError.value = ''
	detailLoading.value = true
	detail.value = { id }
	try {
		detail.value = await store.fetchResult(id)
	} catch (e) {
		detailError.value = e.message
	} finally {
		detailLoading.value = false
	}
}

async function rerun(result) {
	detail.value = null
	await nextTick()
	setup.value?.load({ params: result.params, equipment: result.equipment, profile: result.profile })
}

function useFrequency(mhz) {
	setup.value?.load({ params: { frequency_mhz: mhz } })
}
</script>

<template>
	<DashboardContent title="RF Equipment Test">
		<template #toolbar>
			<span class="status-pill" :class="status.tone"><span class="dot"></span>{{ status.label }}</span>
		</template>

		<div class="rftest-page">
			<div v-if="!store.monitorOnline && !store.loading" class="banner bad">
				<icon list="fas" name="circle-exclamation" />
				<span>
					The spectrum monitor service isn't running, and it is the only thing allowed to drive the analyzer.
					Close this app and start it again with <code>START.bat</code>.
				</span>
			</div>
			<div v-else-if="store.analyzerError" class="banner bad">
				<icon list="fas" name="plug-circle-xmark" /><span>{{ store.analyzerError }}</span>
			</div>
			<div v-if="store.pendingResults" class="banner warn">
				<icon list="fas" name="clock-rotate-left" />
				<span>{{ store.pendingResults }} finished test result(s) waiting to be saved — the monitor will keep retrying.</span>
			</div>

			<div class="layout">
				<div class="panel setup-panel">
					<h2>Test setup</h2>
					<div class="scroll">
						<RfTestSetup ref="setup" />
					</div>
				</div>

				<div class="right">
					<div class="panel live-panel">
						<h2>Live</h2>
						<div class="scroll">
							<RfTestLive @rerun="rerun" @use-frequency="useFrequency" />
						</div>
					</div>
					<div class="panel history-panel">
						<h2>Test history</h2>
						<RfTestHistory @open="openResult" />
					</div>
				</div>
			</div>

			<div v-if="detail" class="overlay" @click.self="detail = null">
				<div class="dialog" role="dialog" aria-modal="true">
					<header>
						<h2>
							{{ detail.equipment?.name || 'Test result' }}
							<small v-if="detail.equipment?.serial">#{{ detail.equipment.serial }}</small>
							<small v-if="detail.started_at">· {{ prefs.formatTime(detail.started_at) }}</small>
						</h2>
						<button class="icon-btn" aria-label="Close" @click="detail = null"><icon list="far" name="times" /></button>
					</header>
					<div class="dialog-body">
						<p v-if="detailLoading" class="muted">Loading…</p>
						<p v-else-if="detailError" class="bad">{{ detailError }}</p>
						<RfTestResult v-else-if="detail.checks" :result="detail" @rerun="rerun" />
					</div>
				</div>
			</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.rftest-page {
	position: relative;
	width: 100%;
	flex: 1;
	min-height: 0;
	display: flex;
	flex-direction: column;
	gap: 0.75rem;
}

.status-pill {
	display: inline-flex;
	align-items: center;
	gap: 0.4rem;
	padding: 0.15rem 0.7rem;
	border-radius: 999px;
	font-size: 0.9rem;
	font-weight: 600;
	border: 1px solid currentColor;
	white-space: nowrap;
}
.status-pill .dot { width: 0.55rem; height: 0.55rem; border-radius: 50%; background: currentColor; }
.ok { color: var(--color-success); }
.info { color: var(--color-accent); }
.bad { color: var(--color-error); }
.warn { color: var(--color-warning); }
.muted { color: var(--color-text-muted); }

.banner {
	display: flex;
	align-items: center;
	gap: 0.6rem;
	padding: 0.6rem 0.9rem;
	border: 1px solid currentColor;
	background: rgba(239, 68, 68, 0.08);
	border-radius: 6px;
}
.banner.warn { background: rgba(245, 158, 11, 0.08); }
.banner span { color: var(--color-text-secondary); }
.banner code { color: var(--color-text-primary); }

.layout {
	flex: 1;
	min-height: 0;
	display: grid;
	grid-template-columns: minmax(340px, 430px) 1fr;
	gap: 0.75rem;
}

.right {
	display: flex;
	flex-direction: column;
	gap: 0.75rem;
	min-height: 0;
	min-width: 0;
}

.panel {
	border: 2px solid #383838;
	background: linear-gradient(180deg, rgb(25, 25, 25) 0%, rgb(20, 20, 20) 100%);
	display: flex;
	flex-direction: column;
	min-height: 0;
	min-width: 0;
}
.panel h2 {
	margin: 0;
	padding: 0.5rem 0.75rem;
	font-size: 0.95rem;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	color: var(--color-text-muted);
	border-bottom: 1px solid #383838;
}
.scroll { flex: 1; overflow-y: auto; min-height: 0; }

.live-panel { flex: 3 1 0; min-height: 320px; }
.history-panel { flex: 2 1 0; min-height: 200px; }

.overlay {
	position: absolute;
	inset: 0;
	background: rgba(0, 0, 0, 0.55);
	display: flex;
	align-items: flex-start;
	justify-content: center;
	padding: 2rem 1rem;
	z-index: 10;
}
.dialog {
	width: min(860px, 100%);
	max-height: 100%;
	display: flex;
	flex-direction: column;
	background: var(--color-bg-elevated);
	border: 1px solid var(--color-border-subtle);
	border-radius: 8px;
	box-shadow: 0 12px 40px var(--color-shadow);
}
.dialog header {
	display: flex;
	align-items: center;
	padding: 0.6rem 1rem;
	border-bottom: 1px solid var(--color-border-subtle);
}
.dialog h2 { flex: 1; margin: 0; font-size: 1.05rem; color: var(--color-text-primary); }
.dialog h2 small { color: var(--color-text-muted); font-weight: 400; margin-left: 0.3rem; }
.dialog-body { padding: 0.75rem 1rem 1rem; overflow-y: auto; }

.icon-btn {
	background: transparent;
	border: none;
	color: var(--color-text-muted);
	padding: 0.25rem 0.5rem;
	cursor: pointer;
}
.icon-btn:hover { color: var(--color-text-primary); }

@media (max-width: 1100px) {
	.layout { grid-template-columns: 1fr; }
	.setup-panel { max-height: none; }
}
</style>
