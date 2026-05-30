# Talk2Everything Deployment Guide (OCI OKE + OCI VM)

**Last updated:** 2026-03-22  
**Applies to:** `talk2everything-app`

This guide provides two deployment paths:

1. **Deployment in OCI OKE** (Kubernetes)
2. **Deployment of all components in a VM** (Oracle Linux 9 + Podman + podman-compose)

The application stack includes:

- `web` (Next.js frontend)
- `app` (FastAPI backend)
- `mcp-nl2sql` (NL2SQL MCP server)
- `mcp-agentic` (Agentic tools MCP server)

---

## 0. Before You Start

1. Keep secrets out of Git. Use OCI Vault, Kubernetes Secrets, or secure VM-local files.
2. Use dedicated DB users for:
   - app persistence (`ORACLE_DB_*`)
   - NL2SQL operations (`ORACLE_NL2SQL_*`)
3. Confirm required OCI resources are ready:
   - OCI tenancy + compartment
   - Generative AI access/quota in region
   - Oracle DB + wallet
4. Use absolute paths for wallet and `.oci` files in VM deployments.

---

## 1. Deployment in OCI OKE

### 1.1 Prerequisites

1. OCI account access with permissions for OKE, OCIR, networking, load balancers, and secrets.
2. Existing OKE cluster + node pool.
3. Local tools installed on your admin machine:

```bash
# OCI CLI
oci --version

# kubectl
kubectl version --client

# Helm
helm version

# Docker or Podman (for image builds)
docker --version
```

4. OCIR repo(s) created (or permission to auto-create).

---

### 1.2 Step 1: Clone Source and Prepare Branch

```bash
git clone <YOUR_REPO_URL> talk2everything-app
cd talk2everything-app
git checkout <branch-or-tag>
```

---

### 1.3 Step 2: Build and Push Container Images to OCIR

Set your registry variables:

```bash
export REGION=<oci-region-key>                  # e.g. us-ashburn-1
export TENANCY_NS=<tenancy-namespace>
export REPO_PREFIX=<repo-prefix>                # e.g. talk2everything
export TAG=<release-tag>                        # e.g. v1.0.0

export OCIR_BASE="${REGION}.ocir.io/${TENANCY_NS}/${REPO_PREFIX}"
```

Login to OCIR:

```bash
docker login ${REGION}.ocir.io
# username format: <tenancy-namespace>/<username>
# password: auth token
```

Build and push all images:

```bash
# Backend
docker build -f Dockerfile.backend -t ${OCIR_BASE}/app:${TAG} .
docker push ${OCIR_BASE}/app:${TAG}

# NL2SQL MCP
docker build -f Dockerfile.mcp_nl2sql -t ${OCIR_BASE}/mcp-nl2sql:${TAG} .
docker push ${OCIR_BASE}/mcp-nl2sql:${TAG}

# Agentic MCP
docker build -f Dockerfile.mcp_agentic -t ${OCIR_BASE}/mcp-agentic:${TAG} .
docker push ${OCIR_BASE}/mcp-agentic:${TAG}

# Web
docker build -f web/Dockerfile -t ${OCIR_BASE}/web:${TAG} ./web
docker push ${OCIR_BASE}/web:${TAG}
```

---

### 1.4 Step 3: Configure kubectl Access to OKE

```bash
# Generate/update kubeconfig (example)
oci ce cluster create-kubeconfig \
  --cluster-id <OKE_CLUSTER_OCID> \
  --file $HOME/.kube/config \
  --region <oci-region> \
  --token-version 2.0.0 \
  --kube-endpoint PUBLIC_ENDPOINT

kubectl config current-context
kubectl get nodes
```

---

### 1.5 Step 4: Create Namespace and Image Pull Secret

```bash
kubectl create namespace t2e

kubectl create secret docker-registry ocir-pull-secret \
  -n t2e \
  --docker-server=${REGION}.ocir.io \
  --docker-username='<TENANCY_NS>/<OCI_USERNAME>' \
  --docker-password='<OCI_AUTH_TOKEN>' \
  --docker-email='<EMAIL>'
```

---

### 1.6 Step 5: Create Application Secrets and Config

Create `k8s/app-secrets.yaml` (example):

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: t2e-secrets
  namespace: t2e
type: Opaque
stringData:
  OCI_CONFIG_FILE: /root/.oci/config
  OCI_PROFILE: DEFAULT
  COMPARTMENT_ID: <COMPARTMENT_OCID>
  ORACLE_DB_DSN: <APP_DB_DSN>
  ORACLE_DB_USER: <APP_DB_USER>
  ORACLE_DB_PASSWORD: <APP_DB_PASSWORD>
  ORACLE_WALLET_PASSWORD: <APP_WALLET_PASSWORD>
  ORACLE_NL2SQL_DSN: <NL2SQL_DSN>
  ORACLE_NL2SQL_USER: <NL2SQL_USER>
  ORACLE_NL2SQL_PASSWORD: <NL2SQL_PASSWORD>
  ORACLE_NL2SQL_WALLET_PASSWORD: <NL2SQL_WALLET_PASSWORD>
```

Create `k8s/app-config.yaml` (example):

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: t2e-config
  namespace: t2e
data:
  REGION: us-chicago-1
  BACKEND_URL: https://<api-domain>
  CORS_ORIGINS: https://<web-domain>
  ORACLE_WALLET_PATH: /wallet
  ORACLE_NL2SQL_WALLET_PATH: /wallet
```

MCP endpoints are configured in Settings -> MCP Servers after deployment. For
in-cluster services, use URLs such as `http://mcp-nl2sql:8082/sse` and
`http://mcp-agentic:8081/sse`.

Apply:

```bash
kubectl apply -f k8s/app-secrets.yaml
kubectl apply -f k8s/app-config.yaml
```

---

### 1.7 Step 6: Provide OCI Config and Wallet to Pods

Use one of these patterns:

1. **Recommended (enterprise):** Workload Identity / resource principals + wallet from secrets/CSI.
2. **File-based compatibility path:** mount `.oci/config`, `.pem`, and wallet into pods.

For file-based compatibility, mount as volumes:

- `.oci` -> `/root/.oci`
- wallet -> `/wallet`

Also ensure OCI config `key_file` path points to container path (for example `/root/.oci/key.pem`).

---

### 1.8 Step 7: Deploy MCP Services, Backend, and Web

Apply in this order:

1. `mcp-nl2sql` Deployment + Service (`8082`)
2. `mcp-agentic` Deployment + Service (`8081`)
3. `app` Deployment + Service (`8000`)
4. `web` Deployment + Service (`3000`)
5. Ingress/LoadBalancer for web (and API if split-host)

Minimal command pattern:

```bash
kubectl apply -f k8s/mcp-nl2sql.yaml
kubectl apply -f k8s/mcp-agentic.yaml
kubectl apply -f k8s/app.yaml
kubectl apply -f k8s/web.yaml
kubectl apply -f k8s/ingress.yaml
```

Watch rollout:

```bash
kubectl get pods -n t2e -w
kubectl rollout status deployment/mcp-nl2sql -n t2e
kubectl rollout status deployment/mcp-agentic -n t2e
kubectl rollout status deployment/app -n t2e
kubectl rollout status deployment/web -n t2e
```

---

### 1.9 Step 8: Validate Deployment

1. Health checks:

```bash
kubectl port-forward svc/app -n t2e 8000:8000
curl http://127.0.0.1:8000/
```

2. Frontend availability via ingress/load balancer URL.
3. Confirm MCP tools are visible in Settings -> MCP Servers -> Refresh Tools.
4. Send a sample chat with/without web search.

---

### 1.10 Post-Deployment Configuration (OKE)

After services are up:

1. Open `https://<web-domain>/settings`.
2. In **Application** tab:
   - verify `system_prompt`
   - set `execution_details_enabled`, `sql_sandbox_enabled`, `dashboards_enabled`
3. In **MCP Servers** tab:
   - verify NL2SQL and Agentic MCP entries
   - click **Refresh Tools**
4. In **Admin** tab:
   - configure model matrix (`model_id`, capabilities, web search support)
5. In **Agent** tab:
   - choose `react` or `supervisor`
   - configure supervisor prompt/workers if using supervisor mode

---

### 1.11 OKE Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `ImagePullBackOff` | Missing/invalid OCIR pull secret | Recreate `ocir-pull-secret`; verify image path/tag |
| `ConfigFileNotFound: /root/.oci/config` | OCI file not mounted or wrong path | Mount `.oci` correctly or use workload identity |
| `InvalidKeyFilePath` | `key_file` in config points to host path | Update to container path `/root/.oci/<key>.pem` |
| Backend starts but no tools | MCP server registry URL/auth mismatch | Verify Settings -> MCP Servers entries, include flags, auth, and service ports |
| CORS failures | Incorrect `CORS_ORIGINS` | Update config map and restart backend |
| Web loads but chat fails | API route/proxy mismatch | Verify ingress routing and backend service DNS |
| DB connection errors | wallet/password/DSN mismatch | Validate wallet mount, DSN, user/password in secrets |

Useful commands:

```bash
kubectl logs deploy/app -n t2e --tail=200
kubectl logs deploy/mcp-nl2sql -n t2e --tail=200
kubectl logs deploy/mcp-agentic -n t2e --tail=200
kubectl describe pod <pod-name> -n t2e
```

---

## 2. Deployment of All Components in a VM (Oracle Linux 9 + Podman)

This path runs all 4 components on one VM using `podman-compose`.

### 2.1 Prerequisites

1. OCI VM running Oracle Linux 9 (public IP + SSH access).
2. Required network access open in OCI security list/NSG:
   - `3000/tcp` (web)
   - `8000/tcp` (backend API)
3. Oracle wallet files available on VM.
4. OCI API config + key available on VM.

---

### 2.2 Step 1: Install Dependencies (Git + Podman Compose)

Oracle Linux 9 includes Podman by default. Install Git and `podman-compose`:

```bash
sudo dnf update -y
sudo dnf install -y git python3-pip podman podman-plugins
sudo pip3 install podman-compose

podman version
podman-compose version
git --version
```

---

### 2.3 Step 2: Clone Repository

```bash
git clone <YOUR_REPO_URL> talk2everything-app
cd talk2everything-app
git checkout <branch-or-tag>
```

---

### 2.4 Step 3: Copy OCI Config and Key to VM

```bash
mkdir -p ~/talk2everything-app/.oci
```

From your local machine:

```bash
scp ~/.oci/config opc@<VM_IP>:~/talk2everything-app/.oci/config
scp ~/.oci/<private-key>.pem opc@<VM_IP>:~/talk2everything-app/.oci/
```

Set permissions on VM:

```bash
chmod 600 ~/talk2everything-app/.oci/config
chmod 600 ~/talk2everything-app/.oci/*.pem
```

Update `key_file` path in `~/talk2everything-app/.oci/config` to container path:

```ini
[DEFAULT]
...
key_file=/root/.oci/<private-key>.pem
```

---

### 2.5 Step 4: Prepare Oracle Wallet

```bash
mkdir -p ~/wallet
# copy wallet files into ~/wallet
```

Use absolute path in env files (host path), for example `/home/opc/wallet`.

---

### 2.6 Step 5: Configure Environment Files

Create/update `.env` in project root:

```env
OCI_CONFIG_FILE=/root/.oci/config
OCI_PROFILE=DEFAULT
COMPARTMENT_ID=<COMPARTMENT_OCID>

BACKEND_URL=http://<VM_IP>:8000
CORS_ORIGINS=http://localhost:3000,http://<VM_IP>:3000

ORACLE_DB_DSN=<APP_DB_DSN>
ORACLE_DB_USER=<APP_DB_USER>
ORACLE_DB_PASSWORD=<APP_DB_PASSWORD>
ORACLE_WALLET_PATH=/wallet
ORACLE_WALLET_PASSWORD=<APP_WALLET_PASSWORD>
```

Create/update `.env.nl2sql`:

```env
ORACLE_NL2SQL_DSN=<NL2SQL_DSN>
ORACLE_NL2SQL_USER=<NL2SQL_USER>
ORACLE_NL2SQL_PASSWORD=<NL2SQL_PASSWORD>
ORACLE_NL2SQL_WALLET_PATH=/wallet
ORACLE_NL2SQL_WALLET_PASSWORD=<NL2SQL_WALLET_PASSWORD>

OCI_CONFIG_FILE=/root/.oci/config
OCI_PROFILE=DEFAULT
COMPARTMENT_ID=<COMPARTMENT_OCID>
```

`.env.agentic_tools` can remain minimal unless additional API keys are needed.

---

### 2.7 Step 6: SELinux and Firewall Configuration

Relabel mounted directories for container access:

```bash
sudo chcon -Rt svirt_sandbox_file_t ~/talk2everything-app/.oci
sudo chcon -Rt svirt_sandbox_file_t ~/wallet
```

Open VM firewall ports:

```bash
sudo firewall-cmd --permanent --add-port=3000/tcp
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload
```

---

### 2.8 Step 7: Start All Components with Podman Compose

```bash
cd ~/talk2everything-app
podman-compose down
podman-compose up -d --build
```

Check status:

```bash
podman-compose ps
podman-compose logs -f
```

---

### 2.9 Step 8: Verify Running Services

1. Backend health:

```bash
curl http://127.0.0.1:8000/
```

2. Open app:

- `http://<VM_IP>:3000`

3. In Settings, refresh MCP tools and validate NL2SQL + Agentic tools are visible.

---

### 2.10 Post-Deployment Configuration (VM)

After first successful startup:

1. Open `http://<VM_IP>:3000/settings`.
2. Configure **Application** toggles and system prompt.
3. Configure **MCP Servers** and refresh tools.
4. Configure **Admin** model matrix.
5. Configure **Agent** mode, supervisor prompt, and workers if needed.
6. Run a smoke test:
   - normal chat
   - one tool-based query
   - one SQL/NL2SQL flow

---

### 2.11 Updating an Existing VM Deployment

```bash
cd ~/talk2everything-app
git pull origin <branch>

# Rebuild everything
podman-compose up -d --build

# Or rebuild single service
podman-compose up -d --build app
podman-compose up -d --build web
podman-compose up -d --build mcp-nl2sql
podman-compose up -d --build mcp-agentic
```

---

### 2.12 VM Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `ConfigFileNotFound: /root/.oci/config` | `.oci` mount/path mismatch | Ensure volume mount and `OCI_CONFIG_FILE=/root/.oci/config` |
| `InvalidKeyFilePath` | `key_file` in OCI config points to host path | Set `key_file=/root/.oci/<key>.pem` |
| MCP tools not loading | MCP container not healthy or bad URL override | Check `podman-compose logs mcp-*` and backend env URLs |
| DB wallet errors | Wallet not mounted/readable in container | Verify mount path + SELinux labels + wallet password |
| CORS error in browser | VM URL missing from `CORS_ORIGINS` | Add `http://<VM_IP>:3000` and restart `app` |
| Frontend up but API failing | Backend not reachable on 8000 | Check `podman-compose ps`, backend logs |
| Port unreachable externally | OCI NSG/Security List/firewalld blocked | Open `3000` and `8000` in OCI + firewalld |

Useful commands:

```bash
podman-compose ps
podman-compose logs -f app
podman-compose logs -f web
podman-compose logs -f mcp-nl2sql
podman-compose logs -f mcp-agentic
podman ps -a
```

---

## 3. Recommended Production Hardening (Both Paths)

1. Use OCI Vault (or equivalent) for all secrets.
2. Enforce TLS for all public endpoints.
3. Restrict CORS to exact domains.
4. Add rate limiting at ingress/API layer.
5. Enable centralized logging and metrics.
6. Define backup/restore for app persistence DB.
7. Rotate OCI/API/DB credentials regularly.
