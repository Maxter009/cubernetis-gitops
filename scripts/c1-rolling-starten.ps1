# Szenario C: Rolling Update v10 -> v11 mit WebSocket-Drain.
# Neue Pods starten neben den alten. Erst wenn alle bereit sind, laufen die alten aus
# (laufende Sitzungen bleiben bis zu ihrem regulaeren Ende, max. 2 min).
. "$PSScriptRoot\common.ps1"
Update-RepoFile 'gitops/env-rolling/deployment.yaml' 'image: cubernetis/ws-app:\d+' 'image: cubernetis/ws-app:11'
Publish-GitChange 'env-rolling: Rolling Update auf v11'
Sync-ArgoApp env-rolling
Write-Host "Dashboard http://localhost:8083 beobachten. Status: .\scripts\c-status.ps1"
