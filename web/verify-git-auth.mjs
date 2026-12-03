// Run the real SCM authentication controls with immediate, intercepted Git APIs.
process.env.GIT_AUTH_ONLY = '1'
if (!process.argv[2]) process.argv[2] = new URL('../.tmp/git-auth-recovery', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
await import('./verify-scm-loading.mjs')
