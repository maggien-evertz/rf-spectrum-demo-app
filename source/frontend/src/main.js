// App entry point: creates the Vue app and registers Pinia, the router, icons and charts.
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './assets/styles/base.css'

import App from './App.vue'
import router from './router'
// Only insite-ui's <icon> (Font Awesome Pro, as in eVISR): the full plugin pulls
// in components with undeclared dependencies.
import Icon from 'insite-ui/src/components/application/icon/index.vue'
import '@/assets/styles/custom.scss'

import VueApexCharts from 'vue3-apexcharts'

const app = createApp(App)

app.use(createPinia())
app.use(router)
// <icon> calls this.$set (a Vue 2 API); the full plugin would install it, so provide it directly.
app.config.globalProperties.$set = (obj, key, value) => { obj[key] = value }
app.config.globalProperties.$delete = (obj, key) => { delete obj[key] }
app.component('icon', Icon)
app.component('VueApexCharts', VueApexCharts)
app.mount('#app')
