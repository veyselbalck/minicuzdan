# Incident 001: Database unreachable (planned drill)

**English** | [Türkçe](001-db-down.tr.md)

| | |
|---|---|
| Date | 2026-11-30 (UTC) |
| Environment | minikube, namespace `minicuzdan` |
| Type | Planned failure drill (database stopped on purpose) |
| Impact | All requests returned `503` for ~9.5 min (23:27:32 → ~23:37) |
| Data loss | None (verified) |
| Severity | Critical (service completely unavailable) |

## Summary
The Postgres StatefulSet was scaled to 0 replicas. The application pods failed their readiness check and were taken out of rotation; users got `503` from the Ingress. The `MinicuzdanHazirPodYok` ("no ready pod") alert fired within ~1 minute. When the database came back, the pods returned to service without being restarted; the data had been kept on the persistent volume (PVC).

## Timeline (UTC)
| Time | Event |
|---|---|
| 23:27:32 | `kubectl -n minicuzdan scale statefulset db --replicas=0` |
| 23:28:02 | `/health` through the Ingress → `503`. App pods `0/1 Running`, **RESTARTS 0** |
| ~23:28:30 | `MinicuzdanHazirPodYok` **PENDING** (rule has `for: 1m`) |
| ~23:29:30 | `MinicuzdanHazirPodYok` **FIRING**; `MinicuzdanYuksek5xx` ("high 5xx rate") PENDING |
| 23:36:49 | Fix: `scale statefulset db --replicas=1` |
| 23:36:52 | `db-0` and both app pods Ready. A request sent in the same second **still got 503** (see below) |
| 23:47:15 | `/health` → `{"status":"ok","db":"ok"}`, alerts INACTIVE, data verified |

## Symptoms
- Users: nginx's `503 Service Temporarily Unavailable` page on every request.
- Grafana: "Ready pods" at **0**, a `health 503` series appeared.

![Grafana with the database down](../img/grafana-db-down.png)

![Prometheus alert](../img/prometheus-alert-firing.png)

## Detection (layer by layer)
1. **Confirm the impact:** `curl` from outside → `503`. The problem is real and visible to users.
2. **Pod status:** `kubectl get pods` → app pods `Running` but `0/1` (not Ready), RESTARTS 0. The process is up and reports itself as "not ready" → the problem is in a dependency of the application.
3. **Logs:** `kubectl logs deploy/app` →
   `health: veritabanina ulasilamiyor: failed to resolve host 'db': [Errno -2] Name or service not known`
   ("database unreachable"). Not "connection refused" but **DNS resolution failed**: there is no pod behind the `db` headless Service.
4. **Check the dependency:** `db-0` is missing from `kubectl get pods`; the StatefulSet is at 0 replicas.

## Root cause
The `db` StatefulSet was scaled to 0 replicas (on purpose, for the drill). Real-world equivalents: the database pod crashing, a node failure, a wrong `scale` or deploy.

## Resolution and verification
- `kubectl -n minicuzdan scale statefulset db --replicas=1`, then `kubectl wait --for=condition=ready`.
- Data: 265 rows in the `wallet_transfer` table; balances Ayse 116.00 + Ali 384.00 = **500.00**, the same total as at the start (no money was created or lost).
- The alerts went back to INACTIVE on their own, and Grafana showed 2 ready pods again.

## What went well
- **The liveness probe does not depend on the database** (TCP 8000 only). Because of this, the app pods did not enter a restart loop (CrashLoop) while the database was gone, and became ready on their own within seconds once it returned.
- Thanks to the readiness probe, no traffic was sent to broken pods.
- `/health` no longer swallows the error; it logs the cause, and the root cause was visible in a single line.
- The alert fired after one minute, as set by `for: 1m`.
- Thanks to the PVC, deleting the pod caused no data loss.

## Lessons / surprises
1. **The pod was Ready, but the first request still got 503.** There is a delay of a few seconds between Kubernetes marking a pod "ready" and ingress-nginx learning the new addresses (*eventual consistency* in distributed systems). Verification should rely on checks repeated a few seconds apart, not on a single request.
2. **Application metrics do not fully show the error users see.** During the outage, user requests never reached the app; the Ingress returned the 503 itself. The 17.3% 5xx rate on the dashboard came only from readiness probes. A user-facing error rate needs metrics at the Ingress level as well.
3. `EndpointSlice` also lists the addresses of pods that are not ready (marked `ready: false`). Before treating a command's output as evidence, you need to know exactly what it shows.
4. The "transfers in the last hour" value computed with `increase()` is close to the real number but not exact; the database is the source of truth for exact counts. Metrics are for trends and alerting, not for accounting.

## Follow-ups
- [x] Enable Alertmanager and connect it to a notification channel. At the time of the drill the alert was only visible in the Prometheus UI; nobody would have been told at night. **Done (2026-12-04):** Alertmanager → Telegram team group, verified by repeating the drill (README, "Notification" section).
- [ ] A direct alert for the database: `kube_statefulset_status_replicas_ready{statefulset="db"} < 1`.
- [ ] A runbook link (this document) in the alert description.
- [ ] Collect ingress-nginx metrics and add the user-facing 5xx rate to the dashboard.
- [ ] In production, a redundant setup (replica or managed database) instead of a single Postgres pod, and RBAC limits on `scale` in the prod namespace.
