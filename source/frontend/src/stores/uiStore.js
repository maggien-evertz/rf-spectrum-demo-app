import { defineStore } from 'pinia'

export const useUiStore = defineStore('ui', {
	state: () => ({
		menuActive: false,
	}),
	actions: {
		toggleMenu() {
			this.menuActive = !this.menuActive;
		},
		openMenu() {
			this.menuActive = true;
		},
		closeMenu() {
			this.menuActive = false;
		}
	}
})