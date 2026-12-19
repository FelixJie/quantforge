<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div v-if="dialog" class="dlg-overlay" @click.self="_dismiss" @keydown.esc.window="_dismiss">
        <div class="dlg-modal" role="dialog" aria-modal="true">
          <div class="dlg-hdr">
            <div class="dlg-ttl">{{ dialog.title }}</div>
            <button class="dlg-x" @click="_dismiss" aria-label="关闭">×</button>
          </div>
          <div class="dlg-body">
            <p class="dlg-msg">{{ dialog.message }}</p>
          </div>
          <div class="dlg-foot">
            <button v-if="dialog.kind === 'confirm'" class="btn-ghost" @click="_dismiss">
              {{ dialog.cancelText }}
            </button>
            <button :class="['btn-primary', { danger: dialog.danger }]" @click="_accept">
              {{ dialog.confirmText }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { useDialog } from '../composables/useDialog'
const { dialog, _accept, _dismiss } = useDialog()
</script>

<style scoped>
.dlg-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, .5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 3000;
}
.dlg-modal {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  width: min(420px, 92vw);
  box-shadow: 0 24px 64px rgba(0, 0, 0, .3);
  overflow: hidden;
}
.dlg-hdr {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 20px;
  border-bottom: 1px solid var(--border);
}
.dlg-ttl { font-size: 15px; font-weight: 700; color: var(--text-1); }
.dlg-x { background: none; border: none; font-size: 22px; color: var(--text-3); cursor: pointer; line-height: 1; }
.dlg-body { padding: 20px; }
.dlg-msg { font-size: 14px; line-height: 1.6; color: var(--text-2); margin: 0; white-space: pre-wrap; }
.dlg-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 20px;
  border-top: 1px solid var(--border);
}
.dlg-foot .btn-primary.danger { background: var(--danger); border-color: var(--danger); }
.dlg-foot .btn-primary.danger:hover:not(:disabled) { background: #b91c1c; border-color: #b91c1c; }

/* 淡入淡出 */
.dlg-enter-active, .dlg-leave-active { transition: opacity .15s ease; }
.dlg-enter-from, .dlg-leave-to { opacity: 0; }
.dlg-enter-active .dlg-modal, .dlg-leave-active .dlg-modal { transition: transform .15s ease; }
.dlg-enter-from .dlg-modal { transform: translateY(-8px) scale(.98); }
.dlg-leave-to .dlg-modal { transform: translateY(-8px) scale(.98); }
</style>
