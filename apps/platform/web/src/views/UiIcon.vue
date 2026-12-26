<script setup>
defineProps({ name: String })
const paths = {
  home: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  sync: 'M4 10a8 8 0 0 1 14-4l2 2m0-5v5h-5M20 14A8 8 0 0 1 6 18l-2-2m0 5v-5h5',
  duties: 'M4 20v-2a5 5 0 0 1 5-5h2m2-6a4 4 0 1 1-8 0 4 4 0 0 1 8 0Zm5 5 4 2v3q0 3-4 5-4-2-4-5v-3z',
  operations: 'M2 12h5l3-9 4 18 3-9h5',
  maintenance: 'M14 4a5 5 0 0 0-5 7l-6 6a2.8 2.8 0 0 0 4 4l6-6a6 6 0 0 0 8-7l-4 4-4-1-1-4 4-4z',
  exit: 'M10 4H4v16h6M9 12h12m-5-5 5 5-5 5',
  market: 'M16 10a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Zm-2 5 6 6M7 11l2-2 2 1 2-2',
  supply: 'm3 7 9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
  campaigns: 'M3 10v5h5l12 5V4L8 10zM8 10v5m-3 0 2 6h3l-1.5-6',
  care: 'M3 14v-2a9 9 0 0 1 18 0v5a4 4 0 0 1-4 4h-5M3 12h4v6H5a2 2 0 0 1-2-2zm18 0h-4v6h3',
  period: 'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18M8 14h1m5 0h1m-7 3h1',
  imports: 'M4 15v5h16v-5M12 16V3m-5 5 5-5 5 5',
  quality: 'm12 2 8 3v6q0 7-8 11-8-4-8-11V5zM8 12l3 3 5-6',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2',
  menu: 'M3 6h18M3 12h18M3 18h18',
  account: 'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 7 0 0 1 16 0',
  shop: 'M4 12v9h16v-9M5 3h14l3 7a3.3 3.3 0 0 1-6.6 0 3.4 3.4 0 0 1-6.8 0A3.3 3.3 0 0 1 2 10zM9 21v-5h6v5',
  recent: 'M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h3',
  incomplete: 'M6 4h12l3 10v6H3v-6zM3 14h5l2 2h4l2-2h5M12 7v5m-2-2 2 2 2-2',
  failures: 'M12 3 2 20h20zM12 9v4m0 3v.5',
  notifications: 'M5 10a7 7 0 0 1 14 0v4l2 3H3l2-3zm5 10q2 3 4 0',
  plus: 'M5 12h14M12 5v14',
}
</script>

<template>
  <svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="paths[name] || paths.supply" />
  </svg>
</template>
