<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">社区居家养老管理平台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">社区管家、护理员和健康管理师共同管理老人档案、照护计划与上门服务，确保每一位老人在家就能获得定制化的日常照料。</span>
        <span class="head-user">当前值班：应用开发组</span>
      </header>
      <RouterView />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "老人档案", path: "/elder" }, { label: "健康档案", path: "/health_file" }, { label: "照护计划", path: "/care_plan" }, { label: "上门探访", path: "/home_visit" }, { label: "助餐配送", path: "/meal_deliver" }, { label: "居家清洁", path: "/house_clean" }, { label: "用药提醒", path: "/medicine_rem" }, { label: "康复训练", path: "/rehab_train" }, { label: "定期体检", path: "/health_check" }, { label: "院外报告收件", path: "/health-check-import" }, { label: "紧急救助", path: "/emer_rescue" }, { label: "志愿者调配", path: "/volunteer" }, { label: "文娱活动", path: "/activity_org" }, { label: "辅具管理", path: "/device_mgr" }, { label: "心理关怀", path: "/mental_care" }, { label: "家属通知", path: "/family_notify" }, { label: "服务评价", path: "/service_eval" }, { label: "机构对接", path: "/agency_link" }, { label: "经费使用", path: "/fund_use" }]
</script>
