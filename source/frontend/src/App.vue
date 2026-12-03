<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import SideMenu from '@/components/SideMenu.vue'
import { useIncidentsStore } from '@/stores/incidentsStore'

// Root layout: side menu plus the routed page. Incidents are polled app-wide so
// the menu badge counts new incidents on every page.
useIncidentsStore().startPolling()
const route = useRoute()
// The wall display is full-screen (no menu).
const bare = computed(() => !!route.meta.bare)
</script>

<template>
	<div class="dashboard-layout">
		<SideMenu v-if="!bare" />
		<main>
			<router-view />
		</main>
	</div>
</template>

<style scoped>
.dashboard-layout {
	display: flex;
	flex-direction: row;
	height: 100vh;
	width: 100vw;
}

main {
	flex: 1 1 0;
	min-width: 0;
	height: 100vh;
	overflow: hidden;
}

@media (max-width: 856px) {
	.dashboard-layout {
		flex-direction: column;
	}

	main {
		height: 100vh;
		width: 100vw;
		margin-top: 55px;
	}
}
</style>
