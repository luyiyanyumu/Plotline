<script setup>
defineProps({
  disabled: Boolean,
  pending: { type: String, default: '' },
  checked: Boolean,
  interactiveSupported: Boolean,
})
const emit = defineEmits(['check', 'open-terminal'])
</script>

<template>
  <div class="git-connection-recovery" aria-label="恢复 Git 连接" :aria-busy="!!pending">
    <div class="connection-actions">
      <button type="button" :disabled="disabled || !!pending" @click="emit('check', false)">{{ pending === 'check' ? '检查中…' : '检查连接' }}</button>
      <button v-if="checked && interactiveSupported" type="button" :disabled="disabled || !!pending" @click="emit('check', true)">{{ pending === 'login' ? '等待登录并检查…' : '登录并检查' }}</button>
      <button v-if="checked" type="button" :disabled="disabled || !!pending" @click="emit('open-terminal')">打开项目终端</button>
    </div>
    <p v-if="pending === 'login'" role="status">正在等待系统 Git 凭据管理器；需要登录时会打开登录窗口。</p>
    <p v-else-if="checked && !interactiveSupported">当前环境未提供交互登录，可在项目终端恢复 Git 认证后再次检查。</p>
    <p>检查仅验证远程读取权限，不代表推送权限。请重新执行原操作。</p>
  </div>
</template>

<style scoped>
.git-connection-recovery { margin-top: 10px; min-width: 0; }
.connection-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.connection-actions button { min-height: 30px; padding: 4px 10px; border: 1px solid var(--border); border-radius: 6px; background: var(--panel, #fff); color: var(--text, #243047); font-size: 12px; white-space: normal; overflow-wrap: anywhere; }
.connection-actions button:disabled { opacity: .6; cursor: wait; }
.git-connection-recovery p { margin: 7px 0 0; color: var(--text-2); font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
</style>
