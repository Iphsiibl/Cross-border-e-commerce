<script setup>
defineProps({ title: String, values: Object })
</script>

<template>
  <div>
    <strong>{{ title }}</strong>
    <dl>
      <div v-for="(value,key) in values" :key="key">
        <dt>{{ key }}</dt>
        <dd>{{ value == null || value === '' ? '未提供' : value }}</dd>
      </div>
    </dl>
  </div>
</template>

<style scoped>
dl { margin: 4px 0; }
dl div { display: flex; gap: 8px; justify-content: space-between; padding: 4px; border-bottom: 1px solid var(--rule); }
dt { color: var(--muted); }
dd { margin: 0; white-space: pre-wrap; }
</style>
