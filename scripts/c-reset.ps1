# Szenario C: zurueck auf v10. Das ist ebenfalls ein Rolling Update mit Drain.
. "$PSScriptRoot\common.ps1"
Update-RepoFile 'gitops/env-rolling/deployment.yaml' 'image: cubernetis/ws-app:\d+' 'image: cubernetis/ws-app:10'
Publish-GitChange 'env-rolling: zurueck auf v10'
Sync-ArgoApp env-rolling
