<script setup>
import { useRoute } from 'vue-router';
import { useUiStore } from '@/stores/uiStore'
import { useIncidentsStore } from '@/stores/incidentsStore'
import { ref, onMounted, onBeforeUnmount } from "vue";

const ui = useUiStore();	// Keeps track of the menuActive state
const incidents = useIncidentsStore();
const sideMenuRef = ref(null);
const route = useRoute();

const links = [
	{ to: '/incidents', label: 'Incidents', icon: 'bell', badge: true },
	{ to: '/spectrum', label: 'RF Spectrum', icon: 'wave-square' },
	{ to: '/waterfall', label: 'Waterfall & Analyzer', icon: 'water' },
	{ to: '/rf-test', label: 'Equipment Test', icon: 'tower-broadcast' },
	{ to: '/recordings', label: 'Band Recorder', icon: 'circle-dot' },
	{ to: '/analysis', label: 'Analysis Tools', icon: 'microscope' },
	{ to: '/report', label: 'Shift Report', icon: 'file-lines' },
];

function handleOutsideClick(event) {
	// Close the menu if the user clicks outside of it
	if (!ui.menuActive) return
	if (sideMenuRef.value && !sideMenuRef.value.contains(event.target)) {
		ui.closeMenu();
	}
}

onMounted(() => {
	document.addEventListener('click', handleOutsideClick)
})
onBeforeUnmount(() => {
	document.removeEventListener('click', handleOutsideClick)
})
</script>

<template>
	<nav ref="sideMenuRef" class="side-menu" :class="{ 'menu-active': ui.menuActive }">
		<ul class="menu-header">
			<button class="menu-btn" @click="ui.toggleMenu()">
				<icon v-if="!ui.menuActive" list="far" name="bars" size="xl"></icon>
				<icon v-else list="far" name="times" size="xl"></icon>
			</button>
			<div id="mobile-page-title"></div>
		</ul>

		<ul class="menu-section">
			<p class="section-title">RF Monitoring</p>
			<li v-for="l in links" :key="l.to">
				<RouterLink
					class="menu-link"
					:class="{ active: route.path.startsWith(l.to) }"
					:to="l.to"
					:title="!ui.menuActive ? l.label : ''"
				>
					<span class="icon-wrap">
						<icon class="menu-icon" list="fa" :name="l.icon" :size="(!ui.menuActive ? 'xl' : '')"></icon>
						<span v-if="l.badge && incidents.activeCount" class="badge-count">{{ incidents.activeCount }}</span>
					</span>
					<span v-show="ui.menuActive">{{ l.label }}</span>
				</RouterLink>
			</li>
		</ul>

		<ul class="menu-section menu-footer">
			<li>
				<RouterLink
					class="menu-link"
					to="/wall"
					:title="!ui.menuActive ? 'Wall display' : ''"
				>
					<span class="icon-wrap">
						<icon class="menu-icon" list="fa" name="tv" :size="(!ui.menuActive ? 'xl' : '')"></icon>
					</span>
					<span v-show="ui.menuActive">Wall display</span>
				</RouterLink>
			</li>
			<li>
				<RouterLink
					class="menu-link"
					:class="{ active: route.path.startsWith('/settings') }"
					to="/settings"
					:title="!ui.menuActive ? 'Settings' : ''"
				>
					<span class="icon-wrap">
						<icon class="menu-icon" list="fa" name="gear" :size="(!ui.menuActive ? 'xl' : '')"></icon>
					</span>
					<span v-show="ui.menuActive">Settings</span>
				</RouterLink>
			</li>
		</ul>
	</nav>
</template>

<style scoped>
	.icon-wrap {
		position: relative;
		display: inline-flex;
	}
	.badge-count {
		position: absolute;
		top: -8px;
		right: -10px;
		min-width: 18px;
		height: 18px;
		padding: 0 4px;
		border-radius: 9px;
		background: #ff2f20;
		color: #fff;
		font-size: 0.7rem;
		font-weight: 700;
		line-height: 18px;
		text-align: center;
	}
</style>

<style scoped>
  .side-menu {
    display: flex;
    flex-direction: column;
		align-items: center;
    width: 55px;
    overflow-x: hidden;
    text-wrap: nowrap;
    overflow-y: auto;
    border-right: 1px solid #383838;
    box-shadow: 0 0 6px 2px rgba(0,0,0,0.25);
    z-index: 20;
    top: 0;
    height: 100vh;
    padding: 0.25rem;
    backdrop-filter: blur(18px);
    /* background-color: rgba(25, 25, 25, 0.3); */
		background: var(--color-bg-sunken);
  }
  .side-menu.menu-active {
    border-right: 1px solid #383838;
		align-items: flex-start;
    box-shadow: 4px 0 16px 0 rgba(0, 0, 0, 0.18);
    width: 284px;
    left: 0;
  }
  .side-menu ul {
    list-style: none;
		padding: 0 0.75rem;
    padding-bottom: 1rem !important; 
    width: 100%;
		border-bottom: 1px solid #383838;
  }
	.side-menu ul:last-child {
		border-bottom: none;
		padding-bottom: 0.5rem !important;
	}
	.side-menu:not(.menu-active) ul {
    list-style: none;
    padding: 0.05rem 0.15rem;
    width: 100%;
  }
	.side-menu li {
		color: white;
		margin: 0.1rem 0;
		list-style: none;
	}
  .section-title {
    color: rgb(200, 200, 200);
    font-weight: 600;
    font-size: 0.85rem;
    margin-bottom: 0.5rem;
    margin-top: 0.5rem;
    line-height: 1;
  }
	.side-menu .menu-link {
		color: white;
		padding: 5px 10px;
		font-size: 1rem;
		font-weight: 500;
		border-radius: 8px;
		cursor: pointer;
		display: flex;
		align-items: center;
		justify-content: flex-start;
		gap: 0.5rem;
		/* letter-spacing: 0.025em; */
		text-decoration: none;
		border: 1px solid transparent;
		width: 100%;

	}
	.side-menu .menu-link.active {
		background: #142431;
		color: #21b1f3;
		border: 1px solid #21b1f328;
	}
	
	.side-menu .menu-link:not(.active):hover {
		background: rgba(33, 177, 243, 0.05);
	}
	.side-menu .menu-link:not(.active) .menu-icon {
		color: #BFBFBF;
	}
	
  .side-menu .menu-btn {
    height: 3rem;
    width: 3rem;
    max-width: 3rem;
    max-height: 3rem;

  }

	.menu-header {
		display: flex;
		flex-direction: column;
		align-items: center;
		border-bottom: 1px solid #383838;
		padding: 0 !important;
		padding-bottom: 0.5rem !important;
		padding-top: 0.35rem !important;
	}
	
	#mobile-page-title {
		display: none;
	}
	
  .menu-footer {
    margin-top: auto !important;
		margin-bottom: 0;
		padding-top: 0.25rem !important;
    border-top: 1px solid #383838;
  }

	.side-menu.menu-active .menu-header {
		margin-bottom: -1rem;
		border-bottom: none;
		align-items: flex-end;
	}

  .side-menu:not(.menu-active) .menu-link,
  .side-menu:not(.menu-active) li a {
    justify-content: center;
    min-height: 2.5rem;
    width: 100%;
  }
  .side-menu:not(.menu-active) .section-title {
    display: none;
  }
	
	/* Overlay mode only when active at 1240px */
	@media (max-width: 1240px) {
		.side-menu.menu-active {
			background: rgba(32, 32, 32, 0.95);
			position: fixed;
			left: 0;
			width: 284px;
		}
	}
	
	@media (max-width: 800px) {
		.side-menu.menu-active {
			width: 50%;
		}
	}
	
  @media (max-width: 856px) {
    .side-menu:not(.menu-active) {
      width: 100%;
      height: 55px;
      min-height: 55px;
      flex-direction: row;
      border-right: none;
			/* background: var(--color-bg-base); */
      border-bottom: 2px solid #383838;
      left: 0;
      top: 0;
			overflow: hidden;
      padding: 0;
			position: fixed;
    }
    .side-menu:not(.menu-active) .menu-section,
    .side-menu:not(.menu-active) .menu-footer {
      display: none;
    }
    
    .side-menu:not(.menu-active) .menu-header {
      border-bottom: none;
			display: flex;
			flex-direction: row;
			align-items: center;
			justify-content: flex-start;
      width: 100%;
			margin: 0;
      padding: 0 0.5rem !important;
      height: 55px;
			gap: 0;
    }
		
		#mobile-page-title {
			display: flex;
			align-items: center;
			flex: 1;
		}
		
		.side-menu.menu-active {
      width: 100%;
      height: 100vh;
      flex-direction: column;
      left: 0;
      top: 0;
      padding: 0.25rem;
			position: fixed;
		}
		
		.side-menu.menu-active #mobile-page-title {
			display: none;
		}
    
    .section-title {
      font-size: 1rem;
      margin-bottom: 0.75rem;
      margin-top: 0.75rem;
    }
		
		/* Larger touch-friendly menu items on mobile */
		.side-menu.menu-active .menu-link {
			padding: 12px 16px;
			font-size: 1.15rem;
			gap: 0.75rem;
			min-height: 50px;
		}
		
		.side-menu.menu-active .menu-icon {
			font-size: 1.25rem;
		}
		
		.side-menu.menu-active li {
			margin: 0.35rem 0;
		}
		
		.side-menu.menu-active ul {
			padding: 0 1rem;
			padding-bottom: 1.25rem !important;
		}
  }
	
	@media (max-width: 576px) {
		/* Even larger on smaller screens */
		.side-menu.menu-active .menu-link {
			padding: 14px 18px;
			font-size: 1.25rem;
			gap: 0.85rem;
			min-height: 54px;
		}
		
		.side-menu.menu-active .menu-icon {
			font-size: 1.35rem;
		}
		
		.side-menu.menu-active li {
			margin: 0.4rem 0;
		}
		
		.section-title {
			font-size: 1.05rem;
			margin-bottom: 0.85rem;
			margin-top: 0.85rem;
		}
		
		.side-menu.menu-active ul {
			padding: 0 1.15rem;
			padding-bottom: 1.35rem !important;
		}
	}
	
	@media (max-width: 390px) {
		/* Maximum touch target size for very small screens */
		.side-menu.menu-active .menu-link {
			padding: 16px 20px;
			font-size: 1.3rem;
			gap: 1rem;
			min-height: 56px;
		}
		
		.side-menu.menu-active .menu-icon {
			font-size: 1.4rem;
		}
		
		.side-menu.menu-active li {
			margin: 0.45rem 0;
		}
		
		.section-title {
			font-size: 1.1rem;
			margin-bottom: 0.9rem;
			margin-top: 0.9rem;
		}
	}
</style>
