import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './assets/styles/base.css'

import App from './App.vue'
import router from './router'
// Only insite-ui's <icon> (Font Awesome Pro, the same icons as eVISR): the full
// insite-ui plugin drags in components whose dependencies it doesn't declare.
import Icon from 'insite-ui/src/components/application/icon/index.vue'
import '@/assets/styles/custom.scss'

import VueApexCharts from 'vue3-apexcharts'

const app = createApp(App)

app.use(createPinia())
app.use(router)
// The icon component calls this.$set (a Vue 2 API). The full insite-ui plugin
// installs these helpers; since only <icon> is used here, provide them directly.
app.config.globalProperties.$set = (obj, key, value) => { obj[key] = value }
app.config.globalProperties.$delete = (obj, key) => { delete obj[key] }
app.component('icon', Icon)
app.component('VueApexCharts', VueApexCharts)
app.mount('#app')
