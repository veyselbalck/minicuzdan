# Incident 002: Bad deploy, new version fails to start (planned drill)

**English** | [Türkçe](002-bad-deploy.tr.md)

| | |
|---|---|
| Date | 2026-12-05 (UTC) |
| Environment | minikube, namespace `minicuzdan`, GitOps with Argo CD |
| Type | Planned drill: a misconfigured version was pushed to git |
| Impact | No user impact: all 1855 requests during the bad release returned `200` |
| Detection | First notification after 11 min; notification that the rollout was stuck after ~26 min |
| Rollback | `git revert`; ~3 min from push to cluster, no new pod started |
| Severity | Warning (service up, release pipeline blocked) |

## Summary
A change was pushed that set the `DJANGO_SECRET_KEY` variable to an empty value in the application Deployment. In Kubernetes, a value under `env:` overrides the value of the same name coming from a Secret via `envFrom:`; the new pod saw an empty key, and the application refused to start, as designed (`ImproperlyConfigured`). The pod went into a `CrashLoopBackOff` loop. Because the readiness check never passed and `maxUnavailable` was `0`, the two old pods were not removed and kept serving traffic. The rollout stalled halfway, and Argo CD showed the application as `Synced` but `Degraded`. The previous state was restored with `git revert`.

## Timeline (UTC)
| Time | Event |
|---|---|
| 21:29:05 | User-perspective monitoring started: `GET /accounts/1` once per second (Ingress, HTTPS), results written to a file |
| 21:30:04 | Push: `e4aec48` (empty `DJANGO_SECRET_KEY` in the Deployment), refresh triggered in Argo CD |
| ~21:30:10 | Argo CD sync: the `migrate` Job completed in 3 s; 1 pod started from the new ReplicaSet `755d57fb84` (`maxSurge: 1`) |
| ~21:30:13 | New pod `Error` (exit code 1); shortly after `CrashLoopBackOff`, with a growing retry interval |
| 21:30:36 | Prometheus: `TargetDown`, `KubePodNotReady` PENDING |
| 21:32 | Diagnosis: `logs --previous` → `ImproperlyConfigured: DJANGO_SECRET_KEY ayarlanmamış` ("not set") |
| ~21:40 | Deployment `Progressing=False ProgressDeadlineExceeded` (10 min), Argo CD `Degraded`; `KubeDeploymentRolloutStuck` PENDING |
| 21:41 | Telegram: **TargetDown** (Prometheus cannot scrape 1 of 3 targets) |
| 21:46 | Telegram: **KubePodNotReady** (15 min) |
| 21:47 | Telegram: **KubePodCrashLooping** |
| ~21:56 | Telegram: **KubeDeploymentRolloutStuck** |
| 21:57:23 | Fix: `git revert` → `d2b8fe4`, push, refresh |
| 22:00:44 | Argo CD applied `d2b8fe4`; `rollout status` succeeded, `Synced` `Healthy`; the bad ReplicaSet was scaled to 0 |
| 22:01 | Telegram: **RESOLVED** for TargetDown, RolloutStuck and PodNotReady |

## Symptoms
- Users: none. Between the push and the rollback the monitoring log recorded 1855 requests, none of them other than `200`.
- Cluster: `kubectl get pods` → new pod `0/1 CrashLoopBackOff`, the two old pods `1/1 Running`.
- Deployment: `READY 2/2, UP-TO-DATE 1, AVAILABLE 2`. Argo CD: `Synced` / `Progressing`, `Degraded` after 10 min.

## Detection (layer by layer)
1. **Measure the impact:** the number of non-200 lines in the monitoring log is `0`. Users are not affected; this is not an emergency but a release problem.
2. **ReplicaSets:** `kubectl get rs` → the old `6d5998dd4c` is 2/2 ready, the new `755d57fb84` has 1 pod, 0 ready. The rollout is not progressing.
3. **Pod events:** `kubectl describe pod` → `Exit Code: 1` (the application's own error, not memory; an OOM kill would be 137), readiness `connection refused`, `Back-off restarting failed container`.
4. **Logs:** `kubectl logs --previous` (logs of the previous, crashed attempt). The last lines only showed the outcome: `gunicorn.errors.HaltServer: 'Worker failed to boot.'`. The root cause was further up in the traceback: `grep -m3 -E 'Improperly|Error'` → `ImproperlyConfigured: DJANGO_SECRET_KEY ayarlanmamış (DEBUG kapalıyken zorunlu)` ("not set (required when DEBUG is off)").
5. **The change:** the last commit, `e4aec48`, adds `DJANGO_SECRET_KEY` with an empty value to the Deployment.

## Root cause
`DJANGO_SECRET_KEY: ""` was defined under `env:` in the Deployment manifest (on purpose, for the drill). `env:` overrides the value of the same name coming from the Secret via `envFrom:`. Real-world equivalents: a typo in a variable name, a wrong Secret key, incomplete configuration copied between environments.

The `migrate` Job did not catch the error: it uses the same image but an environment definition independent of the Deployment, and the faulty line was only in the Deployment. The sync hook stops a new version only if the Job itself fails.

## Resolution and verification
- `git revert --no-edit HEAD` → `d2b8fe4`, push. The bad commit was not deleted; its rollback is a separate entry in the history.
- Argo CD applied the new commit. Since the pod template was identical to the old ReplicaSet's, Kubernetes **did not start a new pod**: the bad ReplicaSet was scaled to 0, and the old ReplicaSet was already 2/2 ready.
- `rollout status` succeeded, Argo CD `Synced` / `Healthy`, still no non-200 responses in the monitoring log, alerts RESOLVED.

## What went well
- **Fail-fast:** the application refused to start without its secret key. The error surfaced loudly at release time, instead of the app running silently with a wrong setting and failing in the middle of a customer transaction.
- **Readiness + `maxUnavailable: 0`:** no traffic went to the pod that was not ready, and the old pods were not removed. **`maxSurge: 1`** limited the bad version to at most one pod.
- **Rollback with `git revert`:** Kubernetes keeps old ReplicaSets, so going back did not require a new pod.
- **Alert routing:** kube-prometheus-stack's built-in rules (`TargetDown`, `KubePodNotReady`, `KubePodCrashLooping`, `KubeDeploymentRolloutStuck`) reached Telegram with the `namespace=minicuzdan` label. The minikube control plane alerts firing at the same time (`etcdMembersDown`, `KubeSchedulerInstanceUnreachable`, etc.) did not match the routing rule and did not reach the group.
- **A measured claim:** "there was no outage" is based on monitoring that was started before the incident and verified itself.

## Lessons / surprises
1. **`Synced` does not mean "working".** Argo CD faithfully applied the bad definition from git; health is a separate dimension. GitOps also ships a wrong commit, so the quality gate has to be somewhere else.
2. **The bad release went unreported for 11 minutes.** Users were not affected, so there was no need to wake anyone up (`warning` is the right severity), but the person deploying should have known immediately. The alert that directly says the rollout is stuck arrived after ~26 min (10 min `progressDeadlineSeconds` + 15 min `for`).
3. **The end of a log shows the outcome, the beginning shows the cause.** The lines from `--tail` were gunicorn's "worker failed to boot" message; the actual error was higher up in the traceback.
4. **For asynchronous steps, "the command returned" ≠ "the work is done".** The refresh annotation returns immediately; a `rollout status` run right after it saw the Deployment's old state and exited with "deadline exceeded". The correct approach is to wait until the commit Argo CD has applied (`status.sync.revision`) changes.
5. **Verify the monitoring tool first.** On the first attempt the monitoring loop was started in the wrong terminal (on the server VM); `minikube` was not found, so every line said `000`. Monitoring cannot be trusted until it has shown green on a healthy system.
6. **The built-in rules carry noisy labels.** The `KubePodCrashLooping` notification carries the pod and IP labels of the component that collects the metric (`kube-state-metrics`); the same problem that was fixed in our own rules in 001.

## Follow-ups
- [ ] Argo CD Notifications: an immediate Telegram notification when an app is `Degraded` after a sync (so the person deploying knows within minutes).
- [ ] Lower `progressDeadlineSeconds` to match the application's real startup time (e.g. 120 s), so a stuck rollout shows up earlier.
- [ ] Post-deploy smoke test: an Argo CD `PostSync` hook that checks the new version answers `/health` and a basic request.
- [ ] Automatic rollback: progressive delivery (canary) with Argo Rollouts and automatic rollback based on metric analysis.
- [ ] Disable monitoring of the minikube control plane components that cannot be reached (etcd, scheduler, controller-manager) in the kube-prometheus-stack settings; an alert that fires all the time hides the real ones.
