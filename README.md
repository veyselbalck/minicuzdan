# minicuzdan

**English** | [Türkçe](README.tr.md)

A wallet API for opening accounts, checking balances and transferring money, together with the infrastructure that runs it. The project is a personal lab that covers containerization, deployment to a Linux server, configuration management, backups to AWS S3, CI, Kubernetes, monitoring and incident management end to end.

*minicüzdan* is Turkish for "mini wallet". Some identifiers in the code and screenshots (alert names, log messages) are in Turkish; translations are given where they matter.

![Grafana dashboard](docs/img/grafana-normal.png)

## Scope

### Application
An API built with Django REST Framework and PostgreSQL. Each transfer runs in a single database transaction. Under concurrent requests, consistency is enforced with row locks (`select_for_update`), and because the locks are always taken in a fixed order, transfers cannot deadlock. Amounts are stored as `Decimal`, and a database constraint rejects negative balances. There are 10 tests, including a rollback scenario.

### Container
A multi-stage Dockerfile keeps only runtime dependencies in the final image. The application runs as a non-root user and cannot write to its own code directory. Configuration and secrets are read from environment variables (12-factor); the application refuses to start if the secret key is not set.

### Server
Ubuntu Server 24.04 on Hyper-V, with a static IP on a dedicated NAT network. SSH accepts keys only; password and root login are disabled, and ufw allows only ports 22 and 443. The service runs under systemd as a `deploy` user without sudo rights, behind nginx terminating TLS. The server does not build images: it pulls the image that CI tested and published to `ghcr.io`, tagged with the commit sha. The image digest on the server was checked against the registry and matches.

### Configuration management (Ansible)
An Ubuntu Server 24.04 and a Rocky Linux 9 server are managed by a single Ansible playbook. The `baseline` role applies authorized SSH keys, an sshd configuration that disables password and root login, the firewall, the UTC timezone and automatic security updates. Distribution differences (ufw / firewalld, unattended-upgrades / dnf-automatic, package and service names) are handled through `ansible_os_family`. sshd and Docker configuration files are validated with `sshd -t` and `dockerd --validate` before they are written to disk.

Every change is dry-run first with `--check --diff`. A second run reported `changed=0` on both servers, which confirms the playbook is idempotent. Restarting Docker means application downtime, so when `daemon.json` changes the playbook only warns; the restart needs an explicit opt-in (`-e docker_restart_allowed=true`) and is left to a maintenance window.

### Backups
The database is backed up every night with `pg_dump`, triggered by a systemd timer. The dump is written to a temporary file, verified with `pg_restore --list` and then renamed atomically, so a half-written file can never pass for a valid backup. Backups older than 7 days are deleted. Backups have been tested by restoring them into a separate database.

In the same job, the verified backup is copied to AWS S3 (eu-north-1), so it survives the loss of the server's disk. The server's IAM user has a single permission: writing objects under the bucket's `postgres/` prefix. It cannot list, read or delete backups. Even if the server is compromised, old backups cannot be exfiltrated, and deleting backups, usually the first move of ransomware, is not possible. These limits were verified with negative tests (listing, reading, deleting and uploading over plain HTTP are all denied). Retention is enforced by S3, not by the server: a lifecycle rule deletes backups after 30 days, and versioning keeps an overwritten or deleted object recoverable for 7 more days. The bucket blocks public access, is encrypted at rest and rejects non-HTTPS requests. The bucket and IAM policies are kept in `aws/`.

Restore was tested against a disaster scenario: the latest backup was downloaded from S3 to a different machine using an admin session, loaded into a temporary PostgreSQL of the same major version, and the balances were compared with the server. The temporary database and the downloaded file were deleted afterwards.

If the backup job fails (non-zero exit or the 30-minute timeout), systemd `OnFailure` starts a notification service. It sends the server name, the result and the last log lines of that run to the Telegram group that also receives the Kubernetes alerts. The notifier is a template unit (`minicuzdan-notify@.service`) and can be attached to any other service with one line. The bot token is not passed as an environment variable: the file is owned by root, systemd exposes it through `LoadCredential` in a directory only this service can see, and the token is fed to curl on stdin rather than on the command line, so it never appears in `ps` output. The chain was verified with a drill that broke the S3 bucket name using a temporary drop-in: the local backup was taken, the S3 upload failed with `NoSuchBucket`, and the notification arrived within two seconds. A successful local backup does not silence the alert; a backup without an off-server copy counts as incomplete.

![Backup failure notification](docs/img/telegram-backup-failed.png)

### CI
On every push, GitHub Actions runs the tests against a real PostgreSQL service and audits the security settings with `manage.py check --deploy`. If the tests pass, an image is built and published to `ghcr.io`, tagged with the commit sha. Only the image job has permission to write packages.

### CD (GitOps)
The application on Kubernetes is managed by Argo CD. Argo CD watches the `k8s/` folder on GitHub and keeps the cluster in sync with it: releasing a version is a commit that changes the image tag, and rolling back is a `git revert`. Manual changes in the cluster (e.g. `kubectl scale`) are reverted to the state in git within seconds. The migration runs as a sync hook on every sync, after the database and before the application; if it fails, the new version is not rolled out. Release, rollback and self-healing were each tested; during rolling updates the number of ready pods never dropped below 2.

Two more Applications run next to the app: the monitoring manifests (ServiceMonitor, alert rules, Telegram routing, Grafana dashboard) and cert-manager's internal CA chain. Changing an alert threshold is therefore also a commit. Automatic deletion (`prune`) is deliberately disabled for the CA chain: an issuer removed from git is not deleted but shown as `OutOfSync`, and the decision is left to a human.

![Argo CD: minicuzdan application tree](docs/img/argocd-app-tree.png)
*Argo CD reports `Synced` and `Healthy` against the commit on `main` (7087ddf). The tree shows the resources from git and the objects Kubernetes created from them (ReplicaSets, pods, PVC); the `migrate` Job with the anchor icon is the sync hook. Old ReplicaSets are kept for `kubectl rollout undo`.*

### Kubernetes
The application runs on minikube with 2 replicas and CPU and memory limits. The readiness probe checks database access through `/health`; the liveness probe only checks that the process is alive. PostgreSQL runs as a StatefulSet with a persistent volume and migrations run as a separate Job; configuration comes from a ConfigMap and a Secret, and external access goes through an Ingress. Rolling updates and rollback with `kubectl rollout undo` were tested.

The Ingress serves HTTPS only; HTTP requests are redirected with a 308. cert-manager signs the certificate with the cluster's own root CA. The application certificate is valid for 90 days and renews itself 30 days before expiry. Clients verify it by trusting only the root certificate, without `-k`.

Certificates are covered by two alerts: 14 days left until expiry (which means renewal has been failing for two weeks) and the certificate not being ready. The alert chain was verified all the way to Telegram with a temporary test rule that raised the threshold to 100 days; the test rule was removed afterwards.

![Certificate alert test](docs/img/telegram-cert-test.png)

### Monitoring
The application exposes Prometheus metrics for request counts, a latency histogram and transfer outcomes; metrics from gunicorn's multiple workers are aggregated. Prometheus and Grafana are installed with kube-prometheus-stack (Helm). Alerts are sent through Alertmanager to a Telegram team group, with a separate resolved notification when the problem clears. The ServiceMonitor, alert rules, notification routing and Grafana dashboard are kept in the repository as code; the bot token exists only in a Kubernetes Secret.

## Architecture

```
                    ┌──────────── GitHub ────────────┐
   git push ──────► │ Actions: test (Postgres) ─► build ─► ghcr.io/veyselbalck/minicuzdan:sha-xxxxxxx
                    └────────────────────────────────┘                         │ image pull
        k8s/*.yaml (git) ◄── watches ── Argo CD ── syncs ──┐                   ▼
 Kubernetes (minikube)                                     ▼
   Ingress (nginx, :443 TLS) ─► Service app ─► Deployment app ×2 ─► Service db ─► StatefulSet db-0 ─► PVC 1Gi
                                          ▲ :9100/metrics (cluster-internal only)
                     Prometheus ──────────┘ ─► Grafana dashboard
                         │ alert rules
                         ▼
                     Alertmanager ─► Telegram (team group: FIRING / RESOLVED)

 Server (Hyper-V VM, 192.168.50.10)
   ufw 22/443 ─► nginx :443 TLS ─► app (gunicorn) ─► postgres (volume)   ← systemd: minicuzdan.service
                                                    └─ nightly pg_dump   ← systemd: minicuzdan-backup.timer
                                                         │ local copy kept 7 days
                                                         ▼ HTTPS, s3:PutObject only
                                                    AWS S3 (eu-north-1): versioning, lifecycle 30 days

 Ansible (WSL) ── SSH ──► Ubuntu VM (192.168.50.10) + Rocky Linux VM (192.168.50.11)
                          baseline: sshd, ufw | firewalld, automatic security updates, UTC
                          docker_host (Ubuntu VM only): daemon.json address pools
```

## Failure drill: database outage

The database was stopped on purpose. Pods that failed their readiness check were taken out of rotation without being restarted, and the alert fired in about a minute. When the database came back, the service recovered with no data loss.

Timeline, root cause and follow-ups: [`docs/incidents/001-db-down.md`](docs/incidents/001-db-down.md)

### Grafana: dashboard during the outage
Ready pods dropped to 0, the 5xx rate rose and transfer traffic stopped. Pod memory stayed flat; the pods were not restarted.

![Grafana dashboard during the outage](docs/img/grafana-db-down.png)

### Prometheus: alert state
- **`MinicuzdanHazirPodYok` ("no ready pod"), FIRING (red):** fired because no app pod had been ready for more than 1 minute.
- **`MinicuzdanYuksek5xx` ("high 5xx rate"), PENDING (yellow):** the 5xx rate crossed the 5% threshold; the 5-minute pending period was running before it would fire.

![Prometheus alert state](docs/img/prometheus-alert-firing.png)

### Recovery: the whole outage
The database was stopped at 02:27 and started again at 02:37 (times in UTC+3; the incident report uses UTC). Ready pods went 2 → 0 → 2, `/health` responses went from 503 back to 200, and the 5xx rate returned to 0%. The memory series of the app pods is continuous, so the pods were not restarted; the gap in the `db-0` series shows how long the database was down. Balances were checked after the outage and no data was lost.

![Grafana dashboard after recovery](docs/img/grafana-recovery.png)

### Notification: Alertmanager → Telegram
The drill was repeated twice after Alertmanager was set up.

**The first run** revealed two problems:
- The notification carried the labels of the component that collects the metric (`pod=kps-kube-state-metrics-…`, `instance=10.244.0.4:8080`). This could send the on-call engineer to the monitoring stack instead of the failing service.
- The 5xx alert fired about two minutes after the database had recovered. All the errors came from kubelet's `/health` readiness checks; there was no user traffic. The 5-minute `rate` window still contained those errors after the outage ended, so the alert fired late.

The rules were fixed: the ready-pod alert now carries only the `namespace` and `deployment` labels, and the 5xx rate is computed from requests other than `/health`. Health is already covered by the ready-pod alert.

**The second run** confirmed the fix. The database was stopped at 15:53 and the notification arrived at 15:54; it was started again at 15:55 and the resolved notification arrived at 15:59. The 5xx alert did not fire.

| Firing | Resolved |
|---|---|
| ![Telegram FIRING notification](docs/img/telegram-firing.png) | ![Telegram RESOLVED notification](docs/img/telegram-resolved.png) |

The resolved notification shows two entries: the upper one carries the old labels of the alert raised before the rule was fixed, the lower one is the new, clean version. Alertmanager identifies an alert by its label set, so changing the labels created a new alert identity. The delay of the resolved notification comes from `groupInterval: 5m`; this setting keeps the on-call engineer from receiving dozens of messages when a fault keeps flapping.

## Failure drill: bad deploy

A Deployment change that set the application's secret key to an empty value was pushed to git and rolled out by Argo CD. The new pod refused to start, as designed (`ImproperlyConfigured`), and went into `CrashLoopBackOff`. Because it never passed its readiness check and `maxUnavailable` was `0`, the two old pods were not removed; the rollout stalled halfway, and Argo CD showed the application as `Synced` but `Degraded`. All 1855 user requests, sent once per second during the incident, returned `200`. The root cause was found with `kubectl logs --previous` and reverted with `git revert`; since Kubernetes had kept the old ReplicaSet, no new pod was started on the way back.

The drill also exposed a gap: users were not affected, but nobody was told about the bad release for 11 minutes, and the alert saying the rollout was stuck arrived after ~26 minutes. An immediate post-deploy notification and a smoke test are on the to-do list.

Timeline, diagnosis and follow-ups: [`docs/incidents/002-bad-deploy.md`](docs/incidents/002-bad-deploy.md)

## Design decisions

- **Liveness does not depend on the database.** During a database outage the pods do not enter a restart loop; readiness only takes them out of rotation. In the drill the pods never restarted (RESTARTS 0).
- **Migrations run as a separate job** (a service in Compose, a Job in Kubernetes). Replicas never try to change the schema at the same time.
- **The image tag is the commit sha, not `latest`.** The running version is traceable and can be rolled back.
- **Metric labels use the URL pattern, not the URL** (`accounts/<int:pk>`). This avoids one time series per account (high cardinality).
- **Migration order is enforced with sync waves.** Database (wave 0) → migration Job (wave 1) → application (wave 2); each wave waits until the previous one is healthy, so the new schema is in place before the new code. A `PreSync` hook was deliberately not used: on an empty cluster it would run before the database exists and the installation would hang.
- **Manual changes are reverted (self-heal).** Even an emergency scale-out goes through git; the proper solution is to let an HPA own the replica count and have Argo CD ignore that field (the project has no HPA).
- **Build once, deploy many.** The server and Kubernetes run the same CI image. On the server, releasing and rolling back are the same operation: change `APP_IMAGE_TAG` in `.env`, then run `docker compose pull app migrate && docker compose up -d`. Compose refuses to start if the tag is not set.
- **Ports published by Docker bypass ufw** (iptables DNAT). That is why the server publishes only 443 and never exposes the database port.
- **Docker's internal networks use a non-conflicting range.** The default `172.17–172.18.0.0/16` ranges often clash with corporate networks and VPNs; on the server, `bip` and `default-address-pools` are set to `10.199.0.0/24` and `10.200.0.0/16`.
- **Servers run in UTC.** Logs from different servers can be compared on the same clock; local time is used only for display (Grafana).
- **Only required services in the firewall.** `cockpit` and `dhcpv6-client`, which Rocky Linux allows by default, are closed. Unused services are not installed, and the firewall still blocks them in case they ever are (defense in depth).
- **Internal CA and short-lived certificates in Kubernetes.** The root certificate is valid for 5 years, the application certificate for 90 days. If an application key leaks, the exposure is short; frequent renewal is only sustainable with automation. A `.local` domain cannot be validated on the internet, so Let's Encrypt is not an option. In a corporate environment the root key would not live in the cluster: it would be kept in Vault or an HSM, and the cluster would only hold an intermediate CA.
- **The identity that writes backups cannot read them (separation of duties).** The server only uploads. Restoring is a rare and critical operation, so it is a human decision made with a separate, more privileged identity.
- **Secrets are not kept in environment variables.** The server's notifier receives the Telegram token as a systemd credential; environment variables are inherited by child processes and can be read through `/proc`. The backup job's time limit is also deliberate: `oneshot` services have no timeout by default, and a hung backup would look "running" forever without raising an alert.
- **No long-lived access keys for administration.** Admin work uses short-lived, auto-refreshing credentials from `aws login`. The only long-lived key belongs to the server's upload user. It was transferred to the server over SSH at creation time without being printed to the screen, and it sits in a file readable only by the `deploy` user.
- **Metrics on a separate port (9100).** `/metrics` returns 404 on the application port (8000). nginx and the Ingress forward only to 8000, so metrics are not reachable from outside; Prometheus connects to the pod directly. A test guards this behavior.

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/accounts` | Opens an account: `{"owner": "Ayse", "balance": "500.00"}` |
| `GET` | `/accounts/<id>` | Account and balance |
| `POST` | `/transfers` | Transfer: `{"from_account": 1, "to_account": 2, "amount": "120.00"}`. Returns 400 on insufficient balance. |
| `GET` | `/health` | Database check. Returns 503 if the database is unreachable. |
| `GET` | `/metrics` | Prometheus metrics. Only on port 9100; 404 on the application port. |

## Running

<details>
<summary>Tests (SQLite)</summary>

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
DJANGO_DEBUG=1 python manage.py test
```
</details>

<details>
<summary>Docker Compose (http://localhost:8080)</summary>

```bash
cp .env.example .env    # fill in the "degistir-beni" ("change me") values
docker compose up -d --build
curl -sS http://localhost:8080/health
```
</details>

<details>
<summary>Releasing / rolling back on the server</summary>

```bash
# as the deploy user, in /opt/minicuzdan (a git checkout)
git pull
sed -i 's/^APP_IMAGE_TAG=.*/APP_IMAGE_TAG=sha-xxxxxxx/' .env
docker compose pull app migrate && docker compose up -d
curl -k https://minicuzdan.local/health
```
</details>

<details>
<summary>Off-site backup (AWS S3)</summary>

```bash
# On the admin machine, with short-lived credentials: aws login
BUCKET=minicuzdan-backup-xxxxxx
aws s3api create-bucket --bucket "$BUCKET" --region eu-north-1 --create-bucket-configuration LocationConstraint=eu-north-1
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration file://aws/s3-lifecycle.json
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "$(sed "s/__BUCKET__/$BUCKET/g" aws/s3-bucket-policy.json)"
aws iam create-user --user-name minicuzdan-backup-uploader
# policy name "s3-sadece-yukle" = "s3 upload only"
aws iam put-user-policy --user-name minicuzdan-backup-uploader --policy-name s3-sadece-yukle \
  --policy-document "$(sed "s/__BUCKET__/$BUCKET/g" aws/iam-backup-uploader-policy.json)"
# The key goes straight to the server without being printed; there it becomes /home/deploy/.aws/credentials (600)
aws iam create-access-key --user-name minicuzdan-backup-uploader \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text | ssh <server> '...'
# On the server: add S3_BUCKET=$BUCKET to .env, then
sudo systemctl start minicuzdan-backup.service && journalctl -u minicuzdan-backup.service -n 5
```
</details>

<details>
<summary>Backup failure notification (Telegram)</summary>

```bash
# On the server, as root. The token file is owned by root with mode 600; chat_id is in a separate file (not in the repo)
install -d -m 755 /etc/minicuzdan
install -m 600 -o root -g root <token-file> /etc/minicuzdan/telegram-token
echo 'TELEGRAM_CHAT_ID=<group-id>' > /etc/minicuzdan/notify.env
install -m 644 deploy/minicuzdan-notify@.service deploy/minicuzdan-backup.service /etc/systemd/system/
systemctl daemon-reload

# Drill: break the S3 name with a temporary drop-in (/run is cleared on reboot), wait for the notification, revert
mkdir -p /run/systemd/system/minicuzdan-backup.service.d
printf '[Service]\nEnvironment=S3_BUCKET=nonexistent-bucket\n' > /run/systemd/system/minicuzdan-backup.service.d/drill.conf
systemctl daemon-reload && systemctl start minicuzdan-backup.service
journalctl -u 'minicuzdan-notify@*' -n 5
rm -r /run/systemd/system/minicuzdan-backup.service.d && systemctl daemon-reload
```
</details>

<details>
<summary>Server configuration (Ansible)</summary>

```bash
cd ansible
# Dedicated Ansible key; the passphrase is asked once per session
eval "$(ssh-agent -s)" && ssh-add ~/.ssh/ansible_ed25519
ansible servers -m ping
ansible-playbook site.yml --check --diff -K    # dry run: shows what would change
ansible-playbook site.yml --diff -K
```
</details>

<details>
<summary>Kubernetes (minikube)</summary>

```bash
# 5.5 GB: kube-prometheus-stack + cert-manager + Argo CD do not fit into 4 GB together
minikube start --driver=docker --cpus=2 --memory=5632
minikube addons enable ingress
kubectl apply -f k8s/00-namespace.yaml
# Secrets are not in git; Argo CD does not touch this Secret:
kubectl -n minicuzdan create secret generic minicuzdan-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
  --from-literal=DJANGO_SECRET_KEY="$(openssl rand -base64 48)"
```
</details>

<details>
<summary>cert-manager and the internal CA</summary>

```bash
helm repo add jetstack https://charts.jetstack.io
helm upgrade --install cert-manager jetstack/cert-manager --version v1.21.3 \
  -n cert-manager --create-namespace -f k8s/cert-manager/values.yaml --wait
```
</details>

<details>
<summary>Argo CD and the application</summary>

```bash
helm repo add argo https://argoproj.github.io/argo-helm
helm upgrade --install argocd argo/argo-cd --version 10.20.4 \
  -n argocd --create-namespace -f k8s/argocd/values.yaml --wait
# From here on Argo CD applies the manifests: the internal CA chain and k8s/*.yaml (db → migrate → app, Ingress)
kubectl apply -f k8s/argocd/app-cert-manager-issuers.yaml -f k8s/argocd/app-minicuzdan.yaml
kubectl -n argocd wait --for=jsonpath='{.status.health.status}'=Healthy application/minicuzdan --timeout=300s
kubectl -n minicuzdan wait --for=condition=Ready certificate/minicuzdan-tls --timeout=60s
sleep 10   # ingress-nginx needs a few seconds to load the new Secret
# The root certificate clients will trust (public part only):
kubectl -n cert-manager get secret minicuzdan-ca -o jsonpath='{.data.ca\.crt}' | base64 -d > ~/minicuzdan-ca.crt
curl -sS --resolve minicuzdan.k8s.local:443:$(minikube ip) --cacert ~/minicuzdan-ca.crt \
  https://minicuzdan.k8s.local/health
```

New version: change the image tag in `k8s/30-migrate-job.yaml` and `k8s/40-app.yaml` and push. Rollback: `git revert`. Argo CD polls git about every 3 minutes; to trigger a check immediately:
`kubectl -n argocd annotate application minicuzdan argocd.argoproj.io/refresh=normal --overwrite`
</details>

<details>
<summary>Monitoring (Prometheus + Grafana)</summary>

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f k8s/monitoring/values.yaml --wait
# The Telegram bot token (from BotFather) is not kept in the repo:
kubectl -n minicuzdan create secret generic telegram-bot --from-literal=token="$TELEGRAM_BOT_TOKEN"
# ServiceMonitor, alert rules, Telegram routing and the dashboard via Argo CD (except values.yaml):
kubectl apply -f k8s/argocd/app-monitoring.yaml
kubectl -n monitoring port-forward svc/kps-grafana 3000:80    # http://localhost:3000
```
</details>

## Problems and solutions

| Problem | Diagnosis | Solution |
|---|---|---|
| Port 443 was reachable from outside even though it was closed in ufw. | `iptables -t nat -L DOCKER` showed Docker's DNAT rules being evaluated before ufw. | Only the required port is published; the database port is never published. |
| The Hyper-V VM's IP address changed on every reboot. | The Default Switch hands out addresses over DHCP. | An internal switch with NAT was set up, and the VM got a static IP through netplan. |
| After a `reboot` the VM looked frozen, and SSH dropped right after the password prompt. | Heartbeat and `uptime` showed the VM was not frozen; the shutdown had stalled halfway. | Controlled restart and a checkpoint; later reboots were clean. |
| gunicorn would not start in the container as a non-root user. | gunicorn wanted to create a control socket in the user's home directory. | The user is created with a home directory; the code directory is still read-only. |
| The first CI run failed. | `check --deploy` raised `mail.E001` for an unused e-mail setting. | The unnecessary setting was removed and the pipeline turned green. |
| `kubectl apply` failed with `etcdserver: request timed out`. | The cluster had just started; `kubectl get svc` showed the Service had been updated anyway. A timeout did not mean the operation had not happened. | Since `apply` is idempotent it was run again and confirmed with `unchanged`. |
| Requests still returned 503 right after the database came back. | The pod was ready, but updating the Ingress endpoint list took a few seconds. | Recovery, the readiness transition and the return of traffic were verified and reported separately. |
| While setting up Alertmanager it turned out the 5xx alert would never become a notification. | A plain `sum()` in the rule dropped every label. An alert without a `namespace` label does not match Alertmanager's namespace matcher and is sent to nobody. | `sum by (namespace)` keeps the label; in the first drill the 5xx alert reached Telegram. |
| Right after cert-manager reported the certificate as ready, curl failed with `self-signed certificate`. | `openssl s_client` showed the served certificate; a few seconds later the issuer was `minicuzdan Root CA`. ingress-nginx had served its own default certificate until it loaded the new Secret. | No code change needed; a short wait was added to the verification steps. Deleting and regenerating the Secret changed the serial number while the service kept responding without interruption. |
| When moving to Argo CD, the migration Job was found to be on an older image (`sha-ffb263e`) than the application. | The Job was managed by hand and, being immutable, had been skipped during image updates; a new migration would never have run on Kubernetes. | The Job was moved to the same image and turned into an Argo CD hook that runs on every sync. |
| Before installing Argo CD, `free` inside minikube showed 7.8 GB and Kubernetes showed memory requests at 16%. | `docker stats` showed the real limit was 4 GiB and usage was 89%: `free` inside a container reports the host, not the cgroup limit. Per-pod measurement showed Grafana using 655 MiB without a limit. | The minikube container's limit was raised to 5.5 GiB with `docker update`; Argo CD was installed with requests/limits for every component. |
| The 5xx alert fired after the outage was over. | The errors came from kubelet's `/health` checks, and the 5-minute `rate` window still contained them after the outage. | The 5xx rate now excludes `/health`; verified by repeating the drill. |
| SSH from the Ansible control machine (WSL) to the Ubuntu server timed out, while the Rocky server on the same network was reachable. | First, Windows was not forwarding packets between the two virtual networks (`Forwarding: Disabled`); forwarding was enabled on those two interfaces only. Ubuntu was still unreachable, and `ip route get 172.18.144.1` on the server showed replies going to the Docker bridge instead of `eth0`: the Compose network (`172.18.0.0/16`) overlapped the WSL network (`172.18.144.0/20`). | Docker's address pool was moved to `10.200.0.0/16` in `daemon.json`, and the networks were recreated during a short planned outage. The setting was added to the Ansible template; on the first run it matched the file on the server exactly (`ok`). |
| After adding the S3 step to the backup script, `git diff` showed one more change besides the content: `old mode 100755 → new mode 100644`. | The file had been edited from Windows (through the WSL file system) and lost its execute bit. Deployed like that, systemd could not have run the script (`203/EXEC`) and the nightly backup would not have been taken. | The bit was restored with `chmod +x` and `git diff --summary` came back empty. A concrete example of why diffs are read before committing. |

## Known gaps

- Writing the new image tag to git is a manual commit (CI does not do it). Deployment on the server (VM) is manual.
- The Helm-installed tools themselves (kube-prometheus-stack, cert-manager, Argo CD) are not managed by Argo CD; upgrades are done with `helm upgrade`. The repository's manifests for these tools (monitoring, internal CA) are managed by Argo CD.
- minikube's memory limit (5.5 GiB) is 87% used; capacity must be increased before adding another component.
- A from-scratch installation of an empty cluster through Argo CD has not been tested end to end.
- The certificate on the server (VM) is a hand-made self-signed certificate; renewal is manual and its expiry is not monitored.
- A single PostgreSQL instance with a daily `pg_dump`: the recovery point objective (RPO) is 24 hours. Production would need WAL archiving for point-in-time recovery (PITR) and a replica. The time to restore onto a fresh server (RTO) has not been measured end to end.
- The server (VM) is not monitored at the metrics level (CPU, memory, disk usage).
- The backup alert is event-based: it only fires on a failed run. If the server is down or the timer never fires, no alert is sent, and there is no recovery notification. A dead man's switch that checks the age of the last successful backup from outside the server (e.g. a ping to a monitoring service on every successful backup, or an alert on the age of the newest object in S3) does not exist yet.
- The S3 upload user's access key is long-lived and rotated by hand. The Telegram bot token is stored in two places (a Kubernetes Secret and the server), and both must be updated by hand when it changes. The server is outside AWS, so a role could not be used; certificate-based short-lived credentials through IAM Roles Anywhere were not evaluated. Backups are not made immutable (WORM) with Object Lock.
- Ansible manages the servers' baseline settings and the Docker daemon configuration. Installing Docker and the AWS CLI, the `deploy` user, the application service, the backup timer and the notification service were set up by hand and are not in the playbook yet; building an empty server end to end with Ansible has not been tested.
- Automatic security updates do not reboot the server after a kernel update. Tracking whether a reboot is required (`/var/run/reboot-required`, `dnf needs-restarting -r`) and planned reboots are not in place yet.
- The forwarding setting between WSL and the server network on Windows is not persistent; it may need to be enabled again after Windows restarts.
- A bad release does not affect users, but the person deploying it is not notified immediately (Argo CD Notifications is disabled); there is no post-deploy smoke test and no automatic rollback.

**Roadmap:** a disk-full drill, server monitoring and a backup freshness check (dead man's switch), building the server end to end with Ansible and measuring the restore time (RTO).
