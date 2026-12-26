<template>
  <div class="brand">
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
      <path fill="#8de5ff" d="M2 9 18 0l16 9-16 9z"/>
      <path fill="#fff" d="m2 12 14.5 8v16L2 28zm17.5 8L34 12v7l-8.5 4.8v5L34 24v4l-14.5 8z"/>
      <path fill="#489bff" d="m8 5.6 5-2.8 16 9-5 2.8z"/>
    </svg>
    <span>博志舸</span>
    <span class="roman" lang="en">Bozhige</span>
  </div>
</template>
<style scoped>
.brand { display:flex; align-items:center; gap:11px; font-size:18px; font-weight:650; color:white; white-space:nowrap; }
.brand svg { width:1.8em; height:1.8em; flex:none; }
.brand > span:first-of-type { font-size:1.16em; letter-spacing:.06em; }
.roman { font-size:.71em; font-weight:600; letter-spacing:.12em; text-transform:uppercase; color:#c6eaff; }
</style>
