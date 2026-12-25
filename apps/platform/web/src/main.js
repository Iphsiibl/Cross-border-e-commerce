import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import './styles.css'

// Element Plus 与 Vue 都从本地 node_modules 打包，构建产物不含任何外部静态资源地址。
createApp(App).use(ElementPlus).mount('#app')
