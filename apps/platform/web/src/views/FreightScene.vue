<script setup>
// 斜投影货柜。相邻两排共用投影系数，按远近顺序绘制。
const colors = [
  ['#e9f7ff','#acdafa','#6097e5'],
  ['#77e9f6','#23bfe2','#078ebe'],
  ['#69abff','#3278ee','#164ebb'],
  ['#ffd791','#ffac52','#ec7e36'],
]
const stacks = [
  [0, 1, 2, 1, 3], [2, 0, 1, 0, 2], [1, 2, 3, 1, 0], [2, 1, 0, 2, 1],
]
const boxes = stacks.flatMap((row, z) => row.flatMap((tone, x) =>
  Array.from({length: [2, 3, 2, 2, 1][x]}, (_, level) => ({
    transform: 'translate(' + (257 + x*55 - z*21.6) + ' ' + (299 + x*19.8 + z*12 - level*30) + ')',
    palette: colors[(tone + level) % colors.length],
  }))
))
</script>

<template>
  <svg class="freight" viewBox="0 0 680 550" aria-hidden="true" fill="none">
    <defs>
      <linearGradient id="sea" x2="0" y2="1">
        <stop stop-color="#6bdfff" stop-opacity=".55" /><stop offset="1" stop-color="#60a9ff" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="hull">
        <stop stop-color="#194699"/><stop offset="1" stop-color="#0b276f"/>
      </linearGradient>
      <radialGradient id="globe" cx=".38" cy=".2" r=".8">
        <stop stop-color="#adffff" stop-opacity=".21"/><stop offset="1" stop-color="#99dfff" stop-opacity=".02"/>
      </radialGradient>
      <g id="destination">
        <ellipse rx="25" ry="8" fill="#91edff" opacity=".25"/>
        <ellipse rx="12" ry="4" stroke="#acfbff"/>
        <path fill="#fff" fill-rule="evenodd" d="M0-3C-4-10-17-20-17-30a17 17 0 0 1 34 0C17-20 4-10 0-3Zm0-20a7 7 0 1 0 0-14 7 7 0 1 0 0 14Z"/>
      </g>
    </defs>
    <g transform="translate(342 257) rotate(-16)" stroke="#c2f5ff" stroke-opacity=".27">
      <circle r="212" fill="url(#globe)"/>
      <ellipse v-for="r in [63,123,173,201]" :key="r" :rx="r" ry="212"/>
      <path v-for="n in [-3,-2,-1,0,1,2,3]" :key="n"
        :d="'M'+(-Math.sqrt(212**2-(n*55)**2))+' '+n*55+'q'+ Math.sqrt(212**2-(n*55)**2)+' '+ (92-6*n*n)+' '+2*Math.sqrt(212**2-(n*55)**2)+' 0'"/>
    </g>
    <g stroke="white" stroke-width="2" stroke-linecap="round" stroke-dasharray="3 8" opacity=".85">
      <path d="M93 262Q178 51 384 116M236 340Q497 67 583 237"/>
      <path d="M112 265Q10 345 165 372M572 244Q733 342 481 399"/>
    </g>
    <use href="#destination" transform="translate(100 265) scale(.84)"/>
    <use href="#destination" x="580" y="242"/>
    <g transform="translate(413 119) rotate(17)">
      <path fill="#fff" d="M-59-9l9-1 14 8 20-2-21-37 12-1L9-5l31 1Q65 0 40 5L9 6l-34 36-12-1 21-36-21-2-14 9-9-1 7-11Z"/>
      <path fill="#a9d6ff" d="M-16 5 9 6l-34 36-12-1zM-16-4l-21-37 7 1L-2-5Z"/>
    </g>
    <path fill="url(#sea)" d="M27 323 224 259l442 155-203 120z"/>
    <path stroke="#98ebff" opacity=".75" stroke-width="2" stroke-linecap="round" d="m75 352 185 67m-89-17 121 43m31 11 59 22m90 9 115-45M55 308l98 34m377 4 94 33M358 496l27 9m-155-43 44 16m269-2 43-16"/>
    <path d="M55 315 214 290 602 401Q568 461 405 480L70 339Z" fill="#013cbb" opacity=".32"/>
    <path d="M108 309 417 421Q500 433 592 389L555 441Q475 478 406 462L123 358Z" fill="url(#hull)"/>
    <path d="M417 421Q500 433 592 389L555 441Q475 478 406 462Z" fill="#102364"/>
    <path d="M108 309 196 260 492 366Q548 381 592 389Q500 444 417 421Z" fill="#d9f5ff"/>
    <path d="M121 309 197 265 491 371 578 391Q499 434 417 416Z" fill="#6196d4"/>
    <path d="m120 349 287 105q72 16 156-23l-8 10q-80 37-149 21L123 358Z" fill="#ff9a55"/>
    <path d="m109 314 305 111q80 20 173-29" stroke="#fff" stroke-width="4"/>
    <path d="M147 307v-89l47-25 43 17v85l-46 28z" fill="#fff"/>
    <path d="M191 323v-90l46-23v85z" fill="#85b4ee"/>
    <path d="M166 219v-50l18-9 17 6v50z" fill="#142e7c"/>
    <path d="m166 169 18-9 17 6-18 9z" fill="#4784ed"/>
    <path d="m166 186 17 6 18-9v10l-18 9-17-6z" fill="#ffb75d"/>
    <path d="M135 198 190 169l58 21v27l-55 29-58-21z" fill="#f2fbff"/>
    <path d="m135 198 55-29 58 21-55 29z" fill="#b8e2ff"/>
    <path d="m193 219 55-29v27l-55 29z" fill="#85b4ee"/>
    <path d="m137 207 56 20 53-28" stroke="#163a8b" stroke-width="8" stroke-dasharray="9 3"/>
    <path d="m155 243 28 10m-28 5 28 10m-28 5 28 10" stroke="#3776d3" stroke-width="5" stroke-dasharray="6 5"/>
    <path d="M209 193v-55m-12 17h24" stroke="#fff" stroke-width="3"/>
    <g v-for="(box,i) of boxes" :key="i" :transform="box.transform">
      <path d="m0-29 53 19-20 11-53-19z" :fill="box.palette[0]"/>
      <path d="m-20-18 53 19v29l-53-19z" :fill="box.palette[1]"/>
      <path d="m33 1 20-11v29L33 30z" :fill="box.palette[2]"/>
      <path d="M-14-12v22m7-19v22M0-7v22M7-4v22M14-2v22M21 1v22M28 3v22M39 2v21m8-26v21" stroke="#0c409e" stroke-opacity=".26" stroke-width="2.4"/>
    </g>
    <path d="M145 341 387 429" stroke="#cceaff" stroke-width="4" stroke-dasharray="7 10"/>
    <path d="m401 472 19 5q75 12 146-28" stroke="#ceffff" stroke-width="3" stroke-linecap="round"/>
  </svg>
</template>
