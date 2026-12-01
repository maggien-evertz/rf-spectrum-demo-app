<script setup>
import { ref, onMounted, onUnmounted } from 'vue';

const props = defineProps({
	title: {type: String, required: true},
});

const isMobile = ref(false);
const headerRef = ref(null);
// Measured distance from the very top of the page down to the header's own
// bottom edge (where the blue stripe sits). Drives the fixed-position darker
// band behind the header -- a plain CSS % is impossible here since the band
// has to escape dashboard-container's overflow:hidden/padding to reach full
// page width, and position:fixed positions relative to the viewport, not
// this component's own box.
const bandHeight = ref(0);

const checkMobile = () => {
	isMobile.value = window.innerWidth < 857;
};

function measureBand() {
	bandHeight.value = headerRef.value
		? Math.round(headerRef.value.getBoundingClientRect().bottom)
		: 0;
}

onMounted(() => {
	checkMobile();
	measureBand();
	window.addEventListener('resize', checkMobile);
	window.addEventListener('resize', measureBand);
});

onUnmounted(() => {
	window.removeEventListener('resize', checkMobile);
	window.removeEventListener('resize', measureBand);
});
</script>

<template>
	<!-- Teleport title to side menu on mobile -->
	<Teleport to="#mobile-page-title" :disabled="!isMobile">
		<div class="mobile-header">
			<h1 class="dashboard-title mobile-title">
				{{ props.title }}
			</h1>
			<span class="mobile-logo brand">7881SA</span>
		</div>
	</Teleport>

	<div
		class="dashboard-header"
		:style="{ '--band-h': bandHeight + 'px' }"
		ref="headerRef"
	>
		<div class="header-title-row d-flex flex-row align-items-center gap-2">
			<h1 class="dashboard-title desktop-title">
				{{ props.title }}
			</h1>
			<slot name="toolbar">

			</slot>
		</div>
		<span class="desktop-logo brand">7881SA <small>RF Spectrum</small></span>
	</div>
</template>

<style scoped>
.mobile-header {
	display: flex;
	flex-direction: row;
	align-items: center;
	justify-content: space-between;
	width: 100%;
	gap: 1rem;
}

.dashboard-header {
	display: flex;
	justify-content: space-between;
	align-items: center;
	flex-direction: row;
	flex-shrink: 0;
	height: 60px;
	margin-top: -1.75rem;
	width: 100%;
	position: relative;
	padding-bottom: 0.35rem;
	box-shadow: 0 0 6px 2px rgba(0,0,0,0.25);
}

.dashboard-header::after {
	content: '';
	position: absolute;
	bottom: 0;
	left: -20px;
	width: 105%;
	height: 2px;
	background: #21b1f3;
	background: linear-gradient(90deg, #21b1f3 70%, #21b1f300);
	border-radius: 1px;
}
.dashboard-header::before {
	content: '';
	position: fixed;
	top: 0;
	left: 0;
	right: 0;
	height: var(--band-h, 0px);
	background: #1c1c1c;
	pointer-events: none;
}

.header-title-row,
.desktop-logo {
	position: relative;
}

.dashboard-title {
	user-select: none;
  font-size: 2.5rem;
  line-height: 1;
	margin: 0;
	margin-bottom: 3px;
	margin-left: 0.5rem;
  white-space: nowrap;
  color: transparent;
  background: linear-gradient(180deg, rgb(255,255,255) 50%, rgb(214,214,214));
  background-clip: text;
  -webkit-background-clip: text;
  font-weight: 700;
  letter-spacing: 3px;
  text-transform: uppercase;
	padding-right: 1.25rem;
  overflow: hidden;
	border-right: 1px solid #383838;
	margin-right: 1rem;
}

.mobile-title {
	display: none;
}

.brand {
	user-select: none;
	white-space: nowrap;
	font-weight: 700;
	font-size: 1.35rem;
	letter-spacing: 2px;
	color: #21b1f3;
	margin-right: 0.5rem;
}

.brand small {
	font-size: 0.8rem;
	font-weight: 500;
	letter-spacing: 1px;
	color: #bfbfbf;
	text-transform: uppercase;
}

.mobile-logo {
	display: none;
}

img {
	height: 100%;
	transform: scale(1.25) translateY(2px);
	width: auto;
	margin-right: 0.3rem;
	max-height: 40px;
}

@media (max-width: 1001px) {
  img {
    max-height: 36px;
    transform: scale(1.2);
  }
  .menu-btn {
    transform: scale(0.9);
  }
}


@media (max-width: 856px) {
  .desktop-title {
		display: none;
  }

	.desktop-logo {
		display: none;
	}

	.dashboard-header::before {
		display: none;
	}

	.mobile-title {
		display: block;
		font-size: 2.25rem;
		letter-spacing: 2px;
		margin: 0;
		margin-left: 0.75rem;
		padding: 0;
		border: none;
		flex: 1;
		min-width: 0;
	}

	.mobile-logo {
		display: block;
		max-height: 42px;
		margin-right: 0;
		flex-shrink: 0;
	}

	.mobile-header {
		padding: 0 0.25rem;
	}

	.dashboard-header {
		padding: 0;
		margin: 0;
		margin-top: 0.5rem;
		/* border-bottom: 1px solid red; */
	}
  .dashboard-header::after {
    display: none;
  }
}

@media (max-width: 470px) {
	.mobile-title {
		font-size: 1.75rem;
		letter-spacing: 1.5px;
		margin-left: 4px;
	}

	.mobile-logo {
		margin-top: 4px;
		/* margin: 0; */
		/* padding: 0; */
		max-height: 35px;
		/* transform: scale(1); */
	}
}

@media (max-width: 390px) {

	.mobile-title {
		font-size: 1.5rem;
		letter-spacing: 1px;
		margin-left: 0.25rem;
	}

	.mobile-logo {
		max-height: 30px;
		margin-top: 2px;
	}
}
</style>
