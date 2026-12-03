import { ref, shallowRef, watch } from 'vue'

export function useDesignSourceLayout(projectId, selection, code) {
  const nodes = shallowRef([])
  const native = shallowRef(null)
  const visualStyle = shallowRef(null)
  const revision = ref('')
  const loading = ref(false)
  const error = ref('')
  const attempt = ref(0)
  function apply(result) {
    native.value = result?.native || null
    visualStyle.value = result?.visualStyle || null
    nodes.value = Array.isArray(result?.nodes) ? result.nodes : []
    revision.value = result?.revision || ''
  }
  watch([projectId, () => selection.value?.id, () => selection.value?.path, attempt], async ([project, id, path], _, onCleanup) => {
    apply(null)
    error.value = ''
    loading.value = !!id
    if (!id) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    try {
      const layout = await code.designSourceLayout(project, path, id, { signal: controller.signal })
      if (!controller.signal.aborted) apply(layout)
    } catch (reason) {
      if (!controller.signal.aborted) error.value = reason.message || '读取本地布局失败。'
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, { immediate: true })
  return { nodes, native, visualStyle, revision, loading, error, apply, retry: () => { attempt.value++ } }
}
