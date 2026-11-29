# Szenario C: Pods mit Version und Zustand (Terminating = laeuft gerade aus),
# dazu die letzten Drain-Meldungen der auslaufenden Pods.
kubectl -n env-rolling get pods -l app=ws-app -o custom-columns='POD:.metadata.name,IMAGE:.spec.containers[0].image,BEREIT:.status.containerStatuses[0].ready,ABBAU_SEIT:.metadata.deletionTimestamp'
$old = kubectl -n env-rolling get pods -l app=ws-app -o jsonpath='{range .items[?(@.metadata.deletionTimestamp)]}{.metadata.name}{"\n"}{end}'
foreach ($p in ($old -split "`n" | Where-Object { $_ })) {
    Write-Host "`n--- $p (Drain) ---" -ForegroundColor Yellow
    kubectl -n env-rolling logs $p --tail=3
}
