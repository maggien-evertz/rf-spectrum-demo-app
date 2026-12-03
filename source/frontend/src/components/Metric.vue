<script setup>
// Dashboard stat tile: icon, title and value. Props in (title, value, size,
// iconName, iconList); no events, stores or API calls.

const props = defineProps({
	title: {type: String, required: true},
	value: {type: [Number, String], required: false},
	size: {type: [Number, String], default: 1},
	iconName: {type: String, required: false},
	iconList: {type: String, required: false}
})

const iconProps = {}
if (props.iconName) iconProps.name = props.iconName;
if (props.iconList) iconProps.name = props.iconList;

</script>

<template>
	<div class="metric" :style="{ '--metric-scale': props.size }">
		<div class="metric-header">
			<icon class="metric-icon" v-if="props.iconName" v-bind="{ name: props.iconName, list: props.iconList }" />
			<p class="metric-title">{{ props.title }}</p>
		</div>
		<div class="metric-value">
			<slot name="value">{{ props.value }}</slot>
		</div>
		<div v-if="$slots.subtitle" class="metric-subtitle">
			<span class="subtitle">
				<slot name="subtitle"></slot>
			</span>
		</div>
	</div>
</template>

<style scoped>
.metric {
	display: flex;
	flex: 1 1 auto;
	flex-direction: column;
	--metric-scale: 1;
	justify-content: space-between;
	align-items: center;
	padding: 0.6rem;
	gap: 0.5rem;
	background: #2a2a2a;
	box-shadow: 0 2px 8px 0 rgba(0, 0, 0, 0.09);
	border: 3px solid #383838;
}

.metric-header {
	display: flex;
	align-items: center;
	gap: 0.35rem;
	color: #9ca3af;
	width: 100%;
}

.metric-subtitle {
	min-height: auto;
	color: #c8cbcf;
	width: 100%;
}

.metric-icon {
	display: inline-block;
	vertical-align: middle;
	margin: 0 2px 0 0;
	font-size: calc(1rem * var(--metric-scale));
}

.metric-title {
	font-size: calc(1rem * var(--metric-scale));
	line-height: 1;
	margin: 0;
	text-transform: uppercase;
	letter-spacing: 0.5px;
	font-weight: 500;
	white-space: normal;
	overflow-wrap: break-word;
	text-overflow: ellipsis;	
}

.subtitle {
	font-size: calc(0.9rem * var(--metric-scale));
	line-height: 1;
	margin: 0;
	font-weight: 500;
	display: block;
}

.metric-value {
	font-size: calc(1.75rem * var(--metric-scale));
	line-height: 1;
	color: #ffffff;
	font-weight: 600;
	text-overflow: ellipsis;
	text-shadow: 1px 1px 2px rgba(0, 0, 0, 0.8);
	width: 100%;
}
.incident-table:deep(td), .incident-table:deep(th) {
  vertical-align: middle !important;
}
.incident-table:deep(tr),
.incident-table:deep(td),
.incident-table:deep(th) {
  background: transparent !important;
  background-color: transparent !important;
}


</style>
