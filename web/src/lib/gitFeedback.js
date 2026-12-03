// Preserve the Git transcript separately from the actionable message.
export function gitFailure(result = {}) {
  const raw = String(result.output || '')
  let message = String(result.message || '')
  let code = String(result.error_code || '')
  // These are Git's own diagnostics, not HTTP status codes from our API.
  const authentication = code === 'git_authentication' || /Authentication failed|could not read (?:Username|Password)|HTTP Basic: Access denied|Permission denied \((?:publickey|password|keyboard-interactive)|remote:.*(?:invalid (?:username|password|credentials)|authentication)/i.test(raw)
  if (authentication) code = 'git_authentication'
  if (!message && /fetch first|non-fast-forward|divergent branches|Not possible to fast-forward/i.test(raw)) {
    message = '本地与远程尚未同步。请获取远程分支，在分支管理中合并远程更新后再推送。'
  }
  if (!message && /CONFLICT|unmerged files|unresolved conflict/i.test(raw)) message = '存在合并冲突。请处理列出的冲突文件后提交，或中止本次合并。'
  if (!message && /would be overwritten|local changes/i.test(raw)) message = '工作区有未提交改动，请先提交或暂存后再操作。'
  if (!message && authentication) message = 'Git 未能通过远程认证。可以先检查连接，再按检查结果恢复登录。'
  if (!message) message = raw || 'Git 操作未完成，请查看原始输出后重试。'
  return Object.assign(new Error(message), { details: raw && raw !== message ? raw : '', code })
}

export function gitSnapshot(status = {}) {
  return {
    ...(status.branch ? { expected_branch: status.branch } : {}),
    ...(Object.hasOwn(status, 'head_sha') || Object.hasOwn(status, 'head') ? { expected_head: status.head_sha || status.head || '' } : {}),
  }
}
