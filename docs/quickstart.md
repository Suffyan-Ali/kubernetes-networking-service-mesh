# Reproduce the lab on Ubuntu

[Overview](../README.md) · [Architecture](architecture.md) · [Test criteria](testing.md) · [Troubleshooting](troubleshooting.md)

Use the same checkout for both runs, one cluster at a time. A complete run briefly changes policy, withdraws DNS access for two test clients, and replaces the demo HTTPRoute. Use a disposable Linux host. Keep other workloads off the host during the test.

## 1. Prepare the machine

The CI target is Ubuntu 24.04 on x86-64 with a local Docker daemon. For a laptop, start with 4 CPU cores, 12 GiB of available memory and 25 GiB free on the Docker volume. These are planning estimates. Nodes are privileged Docker containers sharing the host kernel. Cilium requires a kernel with eBPF support. Use a regular Linux Docker Engine and the default Ubuntu kernel for the first run.

Install [Docker Engine](https://docs.docker.com/engine/install/ubuntu/) and [Go](https://go.dev/doc/install) from their official distributions. The module requires Go 1.25 or newer. CI pins Go 1.27.5. Use an account already authorized to run Docker locally.

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates python3-venv build-essential
uname -sm
python3 --version
go version
docker context show
docker info --format '{{.ServerVersion}}'
df -h .
```

Expect `Linux x86_64`, Python 3.12 on Ubuntu 24.04, and a Docker server version. Confirm the context points to your test host. Check for conflicting VPN routes to `10.244.0.0/16` and `10.96.0.0/16`. The download and image pull steps need outbound HTTPS to vendor sites, GitHub, PyPI and container registries. No cloud account, public DNS record or registry push credential is required.

## 2. Prepare an isolated checkout

```bash
git clone https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh.git
cd kubernetes-networking-service-mesh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
bash tools.sh
bash check.sh
```

[tools.sh](../tools.sh) compares downloaded files to pinned SHA-256 values before installing under `.lab/`. [check.sh](../check.sh) runs the Go race detector, Python tests, a Helm render and Istio validation. A checksum mismatch is a stop condition. Check the source and the project release before updating a digest.

| Component | Pin | Role |
| --- | --- | --- |
| kind and Kubernetes | 0.33.0 and 1.35.8 | Disposable nodes, exact image digest in [lab.py](../lab.py) |
| kubectl and Helm | 1.35.8 and 3.19.2 | Kubernetes operations and Cilium installation |
| Calico | 3.33.1 | VXLAN with the Kubernetes datastore |
| Cilium and Hubble CLI | 1.20.6 | VXLAN, eBPF policy and flow observations |
| Istio | 1.32.2 | Minimal control plane and injected proxies |
| Gateway API | 1.7.1 | Standard CRDs, Gateway and HTTPRoute v1 |

## 3. Deploy Calico

```bash
python3 -u lab.py up calico
python3 lab.py k get nodes -L ferry.test/side
python3 lab.py k get pods -A -o wide
python3 lab.py k -n pier get gateway.gateway.networking.k8s.io,httproute
```

The launcher creates a randomly named kind cluster and writes its client credentials to `.lab/config`. The `k` command runs kubectl with the recorded context. Keep this directory private and never commit it. Run these commands from the repository root with the virtual environment active.

Watch for three Ready nodes, one worker labeled `client` and one labeled `server`. The gateway should be programmed. The lab starts with v1 receiving all gateway traffic. The two mesh security policies take effect during the verification step.

## 4. Exercise the data path

```bash
python3 -u lab.py test
cat .lab/results.md
cp .lab/results.md .lab/calico-results.md
```

Each PASS line records an observation. A purposeful timeout for the guest is a successful denial when the authorized client reaches the same endpoint. Read the [test criteria](testing.md) for the other controls. A failed test leaves the local cluster available for inspection. Check the exit status and the final success line before treating the table as complete.

## 5. Inspect the protected service

After a successful run, the guest lacks approval, DNS works, STRICT and the reader policy remain active, and the route points only to v1. Compare the two identities using exactly the same destination.

```bash
python3 lab.py k -n pier exec inspector -c app -- /ferry probe fare-v1.pier.svc.cluster.local:8080 1
python3 lab.py k -n pier exec stranger -c app -- /ferry probe fare-v1.pier.svc.cluster.local:8080 1
```

Expect `{"v1":1}` for the inspector and `{"http-403":1}` for the stranger. The [manual exercises](testing.md#manual-exercises) cover DNS isolation, Hubble queries and canary rollback.

## 6. Replace the cluster and compare

```bash
python3 lab.py down
python3 -u lab.py up cilium
python3 -u lab.py test
cp .lab/results.md .lab/cilium-results.md
diff -u .lab/calico-results.md .lab/cilium-results.md || true
```

Expect different IPs and request totals per release. Cilium adds policy and forwarding evidence from Hubble. Compare the success and denial behavior row by row. The `diff` command is for inspection only. The test command determines success.

## 7. Clean up

```bash
python3 lab.py down
.lab/bin/kind get clusters
deactivate
```

The cleanup command targets the recorded kind name and its locally built application tag. It removes the generated kubeconfig and state. It preserves downloads, observations, the Python environment and shared Docker caches. Run it after a partial setup as well. If the terminal closed, return to this directory and use `.venv/bin/python lab.py down`. Keep the state file until cleanup completes.
