<script setup>
// Analysis tools: one page with a tab per tool (?tab=). Other pages link with
// ?tab=measure&lo=&hi= to open a measurement on a band. Data comes from each
// panel's own store. Saves the last tab in localStorage (rfdemo.analysis.tab).
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DashboardContent from '@/components/dashboard/DashboardContent.vue'
import MeasurePanel from '@/components/analysis/MeasurePanel.vue'
import CarriersPanel from '@/components/analysis/CarriersPanel.vue'
import MasksPanel from '@/components/analysis/MasksPanel.vue'
import OccupancyPanel from '@/components/analysis/OccupancyPanel.vue'
import LabPanel from '@/components/analysis/LabPanel.vue'
import HealthPanel from '@/components/analysis/HealthPanel.vue'
import BlindScanPanel from '@/components/analysis/BlindScanPanel.vue'
import '@/assets/styles/tools.css'

const route = useRoute()
const router = useRouter()

const TABS = [
	{ id: 'measure', label: 'Measure', icon: 'ruler-horizontal', component: MeasurePanel },
	{ id: 'carriers', label: 'Carriers', icon: 'satellite-dish', component: CarriersPanel },
	{ id: 'blindscan', label: 'Blind Scan', icon: 'magnifying-glass-chart', component: BlindScanPanel },
	{ id: 'masks', label: 'Limit Masks', icon: 'chart-line', component: MasksPanel },
	{ id: 'occupancy', label: 'Occupancy', icon: 'table-cells', component: OccupancyPanel },
	{ id: 'lab', label: 'Analyzer Lab', icon: 'flask', component: LabPanel },
	{ id: 'health', label: 'Health', icon: 'heart-pulse', component: HealthPanel },
]
const KEY = 'rfdemo.analysis.tab'
function savedTab() { try { return localStorage.getItem(KEY) } catch { return null } }
const tab = computed(() => {
	const q = route.query.tab || savedTab()
	return TABS.some((t) => t.id === q) ? q : 'measure'
})
watch(tab, (t) => { try { localStorage.setItem(KEY, t) } catch { /* not remembered */ } }, { immediate: true })
function go(id) { router.replace({ query: { tab: id } }) }

const measureInitial = ref(null)
function readBand() {
	const lo = Number(route.query.lo)
	const hi = Number(route.query.hi)
	if (route.query.lo !== undefined && Number.isFinite(lo) && Number.isFinite(hi)) measureInitial.value = { lo: Math.min(lo, hi), hi: Math.max(lo, hi) }
}
readBand()
watch(() => [route.query.lo, route.query.hi], readBand)
function toMeasure(band) {
	router.replace({ query: { tab: 'measure', lo: band.lo.toFixed(4), hi: band.hi.toFixed(4) } })
}
const current = computed(() => TABS.find((t) => t.id === tab.value))
</script>

<template>
	<DashboardContent title="Analysis Tools">
		<div class="tools analysis">
			<nav class="tabs">
				<button v-for="t in TABS" :key="t.id" :class="{ on: tab === t.id }" @click="go(t.id)">
					<icon list="fas" :name="t.icon" /> {{ t.label }}
				</button>
			</nav>
			<div class="body">
				<KeepAlive :include="['MasksPanel', 'CarriersPanel', 'BlindScanPanel']">
					<component :is="current.component" :key="current.id" v-bind="current.id === 'measure' ? { initial: measureInitial } : {}" @measure="toMeasure" />
				</KeepAlive>
			</div>
		</div>
	</DashboardContent>
</template>

<style scoped>
.analysis { display: flex; flex-direction: column; gap: 0.8rem; flex: 1; min-height: 0; width: 100%; }
.tabs { display: flex; gap: 0.3rem; flex-wrap: wrap; border-bottom: 1px solid var(--color-border-subtle); padding-bottom: 0.5rem; }
.tabs button {
	display: inline-flex; align-items: center; gap: 0.45rem;
	padding: 0.45rem 0.85rem; border-radius: 8px; border: 1px solid transparent;
	background: none; color: var(--color-text-secondary); font-weight: 600; cursor: pointer;
}
.tabs button:hover { background: rgba(33, 177, 243, 0.05); }
.tabs button.on { background: #142431; color: #21b1f3; border-color: #21b1f328; }
.body { flex: 1; min-height: 0; overflow-y: auto; padding-bottom: 1rem; }
</style>
