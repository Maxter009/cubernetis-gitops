# cubernetis-gitops: Release-Wechsel mit GitOps simulieren

Zwei Umgebungen in einem lokalen Kubernetes-Cluster (Docker Desktop). Beide starten mit **v10 (blau)** und bekommen dann **v11 (grün)**:

| Umgebung | Werkzeuge | Strategie | Dashboard |
|---|---|---|---|
| `env-argocd` | GitOps + ArgoCD | Blue/Green: harter Switch per Service-Selector | http://localhost:8081 |
| `env-rollouts` | GitOps + ArgoCD + Argo Rollouts | Canary: 10 % → 30 % → 60 % → 100 % | http://localhost:8082 |

Die ArgoCD-Oberfläche liegt unter https://localhost:8443. Der Benutzer ist `admin`, das Passwort zeigt `scripts/setup.ps1` an.

In jeder Umgebung läuft ein **Geräte-Simulator** mit 20 Geräten. Jedes Gerät hält eine Verbindung zur App und baut sie alle 10 s neu auf. Wird ein Pod beendet, verbindet sich das Gerät sofort neu. Das Dashboard zeigt pro Gerät die Version, die ihm gerade antwortet, außerdem die antwortenden Pods und ein Log der Versionswechsel.

## Aufbau

```
app/            Demo-App (Python). Version und Farbe werden beim Image-Build eingebacken.
simulator/      Geräte-Simulator mit Dashboard
gitops/         Das, was ArgoCD synchronisiert (die "Wahrheit")
  env-argocd/     deployment-blue, deployment-green, service (Selector = Schalter)
  env-rollouts/   rollout (Canary-Schritte), service
argocd/         ArgoCD-Applications und UI-Service
scripts/        Setup und Szenario-Schritte (ändern Git, committen, pushen)
```

## Szenario A: Blue/Green mit ArgoCD (harter Switch)

```powershell
.\scripts\a1-green-bereitstellen.ps1   # v11 im Green-Slot starten, Traffic bleibt auf Blue
.\scripts\a2-umschalten-green.ps1      # Selector blue -> green: alle Geräte gleichzeitig auf v11
.\scripts\a3-blue-abbauen.ps1          # optional: alten Blue-Slot auf 0 skalieren
.\scripts\a-rollback-blue.ps1          # Rollback: hart zurück auf Blue (v10)
.\scripts\a-reset.ps1                  # Startzustand
```

## Szenario B: Canary mit Argo Rollouts (schrittweise)

```powershell
.\scripts\b1-canary-starten.ps1   # Image-Tag v11 in Git: Rollout geht auf 10 % (1 von 10 Pods) und pausiert
.\scripts\b-status.ps1            # Phase, Schritt, Gewicht und Pods anzeigen
.\scripts\b2-freigeben.ps1        # nächste Stufe: 30 %, dann 60 %, dann 100 %
.\scripts\b-abbrechen.ps1         # Abbruch: alle Geräte sofort zurück auf v10
.\scripts\b-reset.ps1             # Startzustand (Git auf v10)
```

Freigeben geht auch in der ArgoCD-UI: App `env-rollouts` öffnen, auf den Rollout `device-app` klicken, im Menü (⋮) **Resume** wählen. Mit **Promote-Full** springt der Rollout direkt auf 100 %, mit **Abort** wird er abgebrochen.

## Szenario C: Rolling Update mit WebSocket-Drain (nur ArgoCD)

Umgebung `env-rolling`, Dashboard unter http://localhost:8083. Die App `ws-app` hält WebSocket-Sitzungen von 20 Geräten. Jede Sitzung dauert höchstens 2 Minuten.

Die Geräte verbinden sich wie in echt über einen Ingress: Gerät → Traefik (`ws://…:8090/ws`) → Service `ws-app` → Pods. Traefik wird per ArgoCD aus dem offiziellen Helm-Chart installiert (`argocd/traefik.yaml`). Es hat keinen Lese-Timeout, damit WebSockets bis zu 2 Minuten offen bleiben können. Bei einem eigenen Neustart lässt Traefik offene Verbindungen bis zu 140 s auslaufen. Von außen ist der Ingress unter http://localhost:8090/ws erreichbar.

```powershell
.\scripts\c1-rolling-starten.ps1   # Image-Tag v11: neue Pods neben den alten, Wechsel erst wenn alle bereit sind
.\scripts\c-status.ps1             # Pods, Terminating-Zustand und Drain-Meldungen der alten Pods
.\scripts\c-reset.ps1              # zurück auf v10 (ebenfalls unterbrechungsfrei)
```

So greift der Ablauf ineinander:

| Baustein | Einstellung | Wirkung |
|---|---|---|
| `maxSurge: 100%`, `maxUnavailable: 0` | Deployment | Alle neuen Pods starten zusätzlich. Die alten bleiben aktiv, bis alle neuen bereit sind. |
| `readinessProbe` + `minReadySeconds: 5` | Deployment | Ein neuer Pod zählt erst als bereit, wenn er wirklich antwortet. |
| Pod wird `Terminating` | Kubernetes | Der Pod fällt sofort aus den Service-Endpoints. Neue Verbindungen gehen nur an v11, bestehende bleiben bestehen. |
| `preStop: sleep 10s` | Deployment | Zeit, bis alle Nodes die Endpoint-Änderung kennen, bevor die App SIGTERM bekommt. |
| SIGTERM-Handler | App | Die App nimmt nichts Neues an und wartet, bis alle Sitzungen regulär enden (max. 120 s). Dann beendet sie sich. |
| `terminationGracePeriodSeconds: 150` | Deployment | 10 s preStop + 130 s Drain + Reserve. Erst danach würde Kubernetes hart beenden. |

Der Nachweis steht im Dashboard: Die Kachel „Abbrüche durch Deployment“ muss während des Updates bei **0** bleiben. Ein alter Pod wird als „läuft aus (Drain)“ angezeigt, bis seine letzte Sitzung endet.

## Kernunterschied

- **ArgoCD allein** kennt nur Soll und Ist. Ein Commit wird vollständig angewendet. Blue/Green ist hier ein Umschalten des Selectors: Alle Geräte wechseln im selben Moment, und das Risiko trifft alle gleichzeitig.
- **Argo Rollouts** ersetzt das Deployment durch einen `Rollout` mit Schritten. Derselbe Git-Commit (neues Image-Tag) startet einen kontrollierten Ablauf: Erst bekommt ein kleiner Teil der Geräte v11, und zwischen den Stufen kann geprüft, freigegeben oder abgebrochen werden.

## Neu aufsetzen

Voraussetzung ist Docker Desktop mit aktiviertem Kubernetes (kubeadm). Danach:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

Das Skript baut die Images lokal (`imagePullPolicy: Never`, keine Registry nötig) und installiert ArgoCD und Argo Rollouts. Danach legt es beide Applications an. ArgoCD prüft Git alle 30 s, und die Skripte stoßen nach jedem Push zusätzlich einen sofortigen Refresh an.
