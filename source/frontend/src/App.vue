<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import SideMenu from '@/components/SideMenu.vue'
import { useIncidentsStore } from '@/stores/incidentsStore'

// Polled app-wide so the side menu's badge counts new incidents on every page.
useIncidentsStore().startPolling()
const route = useRoute()
// The wall display takes the whole screen.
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
