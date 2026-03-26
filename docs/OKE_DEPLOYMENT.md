# Talk2Everything – OKE Deployment Guide

## Overview

This guide explains how to deploy the **Talk2Everything** application to **Oracle Kubernetes Engine (OKE)**.

The deployment includes the following application components:

- **Backend API** – FastAPI service
- **Frontend UI** – Next.js application
- **MCP Agentic Service** – agentic tools service
- **MCP NL2SQL Service** – NL2SQL service

Kubernetes manifests for these components are available in the `k8s/` folder.

---

## Architecture Summary

At a high level, the deployment flow is:

1. Get **Docker registry access** and **OKE cluster access** from OCI.
2. Build Docker images locally.
3. Push Docker images to **Oracle Container Registry (OCIR)**.
4. Update Kubernetes manifest files with the correct image paths and tags.
5. Create the Kubernetes namespace and image pull secret.
6. Deploy the application to OKE using `kubectl`.
7. Verify pods, services, and rollout status.

---

## Prerequisites

Before you begin, make sure you have the following:

### OCI Access
You need access to:
- **Oracle Cloud Infrastructure (OCI)**
- **Oracle Kubernetes Engine (OKE)**
- **Oracle Container Registry (OCIR)**

### Required Tools Installed Locally
Install the following tools on your machine:

- `docker`
- `kubectl`
- `oci` CLI

You should also have permission to:
- log in to OCI
- access the target OKE cluster
- push images to OCIR

---

## Step 1: Get OKE Access from OCI

### 1.1 Get OKE Cluster Access
From the OCI Console:

1. Open your **OKE Cluster**
2. Click **Actions**
3. Select **Access Cluster**
4. Choose **Local Access**
5. Copy and run the generated command on your local machine

This command configures your local `kubectl` to communicate with the OKE cluster.

---

## Step 2: Validate OKE Connectivity

After configuring local cluster access, validate that `kubectl` can connect to OKE.

Example checks:

```bash
kubectl get nodes
kubectl get pods -A
```

If these commands work successfully, your local machine is connected to the OKE cluster.

---

## Step 3: Create OCIR Repositories

Before pushing images, make sure the required repositories exist in **Oracle Container Registry (OCIR)**.

From OCI Console:

1. Go to **Container Registry (OCIR)**
2. Create repositories for the application images

Recommended repositories:
- backend image repository
- frontend image repository
- MCP agentic image repository
- MCP NL2SQL image repository

---

## Step 4: Build Docker Images Locally

The project contains separate Dockerfiles for each service:

- `Dockerfile.backend`
- `Dockerfile.frontend`
- `Dockerfile.mcp_agentic`
- `Dockerfile.mcp_nl2sql`

Build each image locally using the appropriate Dockerfile.

### Recommended approach
Use a consistent image naming and tagging convention such as:
- service name
- environment
- version tag

For example:
- backend image
- frontend image
- MCP agentic image
- MCP NL2SQL image

> **Important:** Use your organization’s OCIR registry path, namespace, and approved version tag.

---

## Step 5: Push Images to OCIR

After building images locally, push them to Oracle Container Registry.

Typical process:

1. Log in to OCIR using Docker
2. Tag each local image with the full OCIR image path
3. Push each image to OCIR

### Backend

```bash
docker build -f Dockerfile.backend -t <region-key>.ocir.io/<tenancy-namespace>/talk2everything-backend:<tag> .
docker push <region-key>.ocir.io/<tenancy-namespace>/talk2everything-backend:<tag>
```

### Frontend

```bash
docker build -f Dockerfile.frontend -t <region-key>.ocir.io/<tenancy-namespace>/talk2everything-frontend:<tag> .
docker push <region-key>.ocir.io/<tenancy-namespace>/talk2everything-frontend:<tag>
```

### MCP Agentic

```bash
docker build -f Dockerfile.mcp_agentic -t <region-key>.ocir.io/<tenancy-namespace>/talk2everything-mcp-agentic-tools:<tag> .
docker push <region-key>.ocir.io/<tenancy-namespace>/talk2everything-mcp-agentic-tools:<tag>
```

### MCP NL2SQL

```bash
docker build -f Dockerfile.mcp_nl2sql -t <region-key>.ocir.io/<tenancy-namespace>/talk2everything-mcp-nl2sql:<tag> .
docker push <region-key>.ocir.io/<tenancy-namespace>/talk2everything-mcp-nl2sql:<tag>
```


At the end of this step, all application images should be available in your OCI container registry.

---

## Step 6: Update Kubernetes Manifests

Before deployment, review the manifest files under the `k8s/` folder.

Key files include:

- `k8s/backend-deployment.yaml`
- `k8s/backend-service.yaml`
- `k8s/frontend-deployment.yaml`
- `k8s/frontend-service.yaml`
- `k8s/mcp-agentic-deployment.yaml`
- `k8s/mcp-agentic-service.yaml`
- `k8s/mcp-nl2sql-deployment.yaml`
- `k8s/mcp-nl2sql-service.yaml`

Update the following where required:

### 6.1 Image References
Replace image values with your final OCIR image paths and tags.

### 6.2 Namespace
Ensure the namespace is correct:

- `talk2everything-ns`

### 6.3 Image Pull Secret
Ensure the deployment files refer to the correct image pull secret:

- `ocirsecret`

### 6.4 Environment Variables
Review service-level configuration such as:
- frontend API URL
- backend service URL
- any required runtime settings

---

## Step 7: Create Namespace

Creating a dedicated namespace is not strictly mandatory, but it is strongly recommended as a business and operational best practice.

Benefits include:
- isolation from other workloads
- easier administration
- cleaner monitoring and troubleshooting
- safer release management

Create the namespace once before deployment:

```bash
kubectl create namespace talk2everything-ns
```

---

## Step 8: Create the OCIR Image Pull Secret

Because the images are stored in **Oracle Container Registry**, Kubernetes needs a pull secret to download them.

Create a Docker registry secret in the same namespace used by the application.

The deployment manifests currently expect:
- **Secret name:** `ocirsecret`
- **Namespace:** `talk2everything-ns`

```bash
kubectl create secret docker-registry ocirsecret \
  -n talk2everything-ns \
  --docker-server=<region-key>.ocir.io \
  --docker-username='<tenancy-namespace>/<oci-username>' \
  --docker-password='<oci-auth-token>' \
  --docker-email='<your-email>'
```

After creation, verify it exists:

```bash
kubectl get secret -n talk2everything-ns
```

> **Important:** The secret name in Kubernetes must match the `imagePullSecrets` value used in the deployment YAML files.

---

## Step 9: Deploy the Application

Once the namespace, pull secret, and image references are ready, deploy the manifests using `kubectl`.

You can deploy the complete folder:

```bash
kubectl apply -f k8s/
```

Or apply the files individually in a controlled order:

1. namespace
2. backend deployment and service
3. frontend deployment and service
4. MCP agentic deployment and service
5. MCP NL2SQL deployment and service

---

## Step 10: Verify the Deployment

After deployment, validate that all resources were created successfully.

### Check Pods
```bash
kubectl get pods -n talk2everything-ns
```

### Check Services
```bash
kubectl get svc -n talk2everything-ns
```

### Check Rollout Status
```bash
kubectl rollout status deployment/talk2everything-backend -n talk2everything-ns
kubectl rollout status deployment/talk2everything-frontend -n talk2everything-ns
kubectl rollout status deployment/talk2everything-mcp-agentic -n talk2everything-ns
kubectl rollout status deployment/talk2everything-mcp-nl2sql -n talk2everything-ns
```

If all deployments complete successfully, the application is running in OKE.

---

## Step 11: Troubleshooting Basics

If something does not work as expected, start with the following checks.

### View Pod Details
```bash
kubectl describe pod <pod-name> -n talk2everything-ns
```

### View Logs
```bash
kubectl logs deployment/talk2everything-backend -n talk2everything-ns
kubectl logs deployment/talk2everything-frontend -n talk2everything-ns
kubectl logs deployment/talk2everything-mcp-agentic -n talk2everything-ns
kubectl logs deployment/talk2everything-mcp-nl2sql -n talk2everything-ns
```

### Common Issues
- Incorrect OCIR image path
- Wrong image tag
- Missing image pull secret
- Namespace mismatch
- Cluster access not configured correctly
- Environment variable mismatch between services
