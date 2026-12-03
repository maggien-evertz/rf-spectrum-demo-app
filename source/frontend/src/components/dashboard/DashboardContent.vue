<script setup>
// Page wrapper: DashboardHeader plus the page body. Prop `title`; slots
// `toolbar` (header) and default (body). Shifts right when uiStore.menuActive.
import DashboardHeader from './DashboardHeader.vue';
import { useUiStore } from "@/stores/uiStore";

const ui = useUiStore();

const props = defineProps({
	title: { type: String, required: true }
});
</script>

<template>
	<div class="wrapper" :class="{ 'menu-pushed': ui.menuActive }">
		<div class="dashboard-container">
			<DashboardHeader :title="props.title">
				<template #toolbar>
					<slot name="toolbar"></slot>
				</template>
			</DashboardHeader>
			<slot></slot>
		</div>
	</div>
</template>

<style scoped>
.wrapper {
	height: 100vh;
	display: flex;
	flex-direction: row;
	align-items: stretch;
	justify-content: flex-start;
	min-height: 100vh;
	padding: 0;
	overflow: hidden;
	background: var(--color-bg-base);
	transition: all 0.34s cubic-bezier(.5, 0, .25, 1);
}

.dashboard-container {
	height: 100%;
	align-items: center;
	width: 100%;
	display: flex;
	flex-direction: column;
	padding: 1rem;
	gap: clamp(1rem, 2vh, 2rem);
	overflow: hidden;
	overflow-y: auto;
	transition: margin-left 0.34s cubic-bezier(.5, 0, .25, 1);
	min-width: 0;
	flex: 1 1 0;
}

.error-screen {
	color: white;
	display: flex;
	flex-direction: column;
	gap: 2rem;
	align-items: center;
	justify-content: center;
	font-size: 1.5rem;
	letter-spacing: 1.2px;
	height: 100%;
}

@media (max-width: 856px) {
	.dashboard-container {
		height: 94vh;
		gap: 0.5rem;
	}
}
</style>
