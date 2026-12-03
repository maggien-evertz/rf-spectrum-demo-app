// Routes for the app's pages; each page is lazy-loaded. '/' redirects to /spectrum.
import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
	history: createWebHistory(import.meta.env.BASE_URL),
	routes: [
		{ path: '/', redirect: '/spectrum' },
		{ path: '/spectrum', component: () => import('@/pages/spectrum/SpectrumMonitor.vue') },
		{ path: '/waterfall', component: () => import('@/pages/spectrum/Waterfall.vue') },
		{ path: '/rf-test', component: () => import('@/pages/spectrum/EquipmentTest.vue') },
		{ path: '/incidents', component: () => import('@/pages/Incidents.vue') },
		{ path: '/recordings', component: () => import('@/pages/Recordings.vue') },
		{ path: '/analysis', component: () => import('@/pages/Analysis.vue') },
		{ path: '/report', component: () => import('@/pages/Report.vue') },
		{ path: '/wall', component: () => import('@/pages/Wall.vue'), meta: { bare: true } },
		{ path: '/settings', component: () => import('@/pages/Settings.vue') },
		{ path: '/:pathMatch(.*)*', redirect: '/spectrum' },
	],
})

export default router
