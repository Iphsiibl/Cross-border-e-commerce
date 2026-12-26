import { createApp } from 'vue'
import {
  ElAlert, ElButton, ElCard, ElCheckbox, ElCheckboxGroup, ElDialog, ElForm,
  ElFormItem, ElInput, ElOption, ElPagination, ElRadio, ElRadioGroup, ElSelect,
  ElTable, ElTableColumn, ElTag,
} from 'element-plus'
// 使用组件的样式入口，同时加载其依赖的基础样式、图标和浮层。
import 'element-plus/es/components/alert/style/css'
import 'element-plus/es/components/button/style/css'
import 'element-plus/es/components/card/style/css'
import 'element-plus/es/components/checkbox/style/css'
import 'element-plus/es/components/checkbox-group/style/css'
import 'element-plus/es/components/dialog/style/css'
import 'element-plus/es/components/form/style/css'
import 'element-plus/es/components/form-item/style/css'
import 'element-plus/es/components/input/style/css'
import 'element-plus/es/components/option/style/css'
import 'element-plus/es/components/pagination/style/css'
import 'element-plus/es/components/radio/style/css'
import 'element-plus/es/components/radio-group/style/css'
import 'element-plus/es/components/select/style/css'
import 'element-plus/es/components/table/style/css'
import 'element-plus/es/components/table-column/style/css'
import 'element-plus/es/components/tag/style/css'
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import App from './App.vue'
import './styles.css'

const app = createApp(App)
app.use(ElAlert)
app.use(ElButton)
app.use(ElCard)
app.use(ElCheckbox)
app.use(ElCheckboxGroup)
app.use(ElDialog)
app.use(ElForm)
app.use(ElFormItem)
app.use(ElInput)
app.use(ElOption)
app.use(ElPagination)
app.use(ElRadio)
app.use(ElRadioGroup)
app.use(ElSelect)
app.use(ElTable)
app.use(ElTableColumn)
app.use(ElTag)
app.mount('#app')
