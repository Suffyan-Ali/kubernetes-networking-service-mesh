# Advanced Kubernetes Networking & Service Mesh

[![Networking verification](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/workflows/verify.yml)

**Project 07 of 10 · Suffyan Ali · Kubernetes engineering portfolio**

**A service stops responding. Is the problem DNS, packet filtering, workload identity or the route to a new release?**

Ferry is a small Go service with two releases and an in-cluster test client. This project builds separate Calico and Cilium clusters, sends real requests between workers and changes one control at a time. Each experiment checks what the client sees and whether the intended path recovers.

[Architecture](docs/architecture.md) · [Ubuntu walkthrough](docs/quickstart.md) · [Live test criteria](docs/testing.md) · [Incident runbook](docs/troubleshooting.md) · [CI results](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/workflows/verify.yml)

![Istio gateway routing requests to two releases over mutual TLS](docs/mesh.svg)

## Measured results

The [first complete GitHub Actions run](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/runs/52448389617) tested [commit e20c22a](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/commit/e20c22afd115b5e6ef35521c527ac3958b3201db) on two independent three-node kind clusters. Each job measured one 400-request batch against a 90/10 rule.

| Cluster | v1 responses | v2 responses | v2 share | Invalid responses | After rollback |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Calico](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/runs/52448389617/job/162248157065) | 358 | 42 | 10.50% | 0 | 25/25 v1 |
| [Cilium](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/runs/52448389617/job/162248156781) | 359 | 41 | 10.25% | 0 | 25/25 v1 |

The rollback sample includes five requests with the preview header and 20 ordinary requests per cluster. This checks that the preview override disappears along with the weighted route. Random selection produces different counts on each run. The [acceptance criteria](docs/testing.md#interpreting-a-sample) explain the tolerance.

## Three incidents to investigate

| Symptom | Change and evidence | Engineering decision |
| --- | --- | --- |
| DNS stops resolving a healthy Service | Remove only the DNS egress exception. The authorized client can still reach the ready Pod IP. | Restore the [DNS rule](manifests/dns.yaml) and verify the ClusterIP before restarting anything. |
| A guest keeps working briefly after losing access | Change a Pod label, send fresh requests and inspect Hubble verdicts. The first Cilium run observed successful requests during propagation before access stopped. | Confirm enforcement in the data path before declaring revocation complete. |
| An authenticated caller gets 403 | STRICT rejects direct plaintext. A meshed caller authenticates but loses permission when the [reader policy](manifests/identity.yaml) is applied. | Check the service account, method, path and port before relaxing transport security. |

## How traffic crosses the cluster

![Client workers, service discovery and a remote endpoint on a second worker](docs/network.svg)

Both clusters use VXLAN and retain kube-proxy. Client and backend workloads use different workers. The test compares DNS with the actual Service IP, EndpointSlice readiness with the running Pod, and direct reachability with Service reachability. The Cilium job also queries Hubble Relay for the guest and backend IP pair on TCP 8080.

The [architecture guide](docs/architecture.md) explains how CoreDNS, the network plugin, kube-proxy, Istio and the Gateway API controller divide these responsibilities.

## Run on Ubuntu

Start with a dedicated Linux x86-64 host, local Docker Engine, Go 1.25 or newer, Python 3.12 with venv, Git, curl and a C compiler. Check the [prerequisites and cleanup steps](docs/quickstart.md) before starting. The launcher creates a private kubeconfig and a new kind cluster. No existing cluster or cloud credentials are required.

```bash
git clone https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh.git
cd kubernetes-networking-service-mesh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
bash tools.sh
bash check.sh
python3 -u lab.py up calico
python3 -u lab.py test
cat .lab/results.md
python3 lab.py down
```

For the second run, use `python3 -u lab.py up cilium`, repeat the test and run `python3 lab.py down` when finished. On failure, inspect the [runbook](docs/troubleshooting.md) before teardown. Each test replaces the local results table.

## Code review guide

| Start here | What to inspect |
| --- | --- |
| [main.go](main.go) and [client tests](main_test.go) | Request timeouts, release header and body verification, error classification |
| [topology.py](topology.py) and [contract tests](test_lab.py) | Node placement, selector consistency, workload security and Calico configuration |
| [NetworkPolicy](manifests/segmentation.yaml) and [Cilium values](manifests/cilium.yaml) | Client egress, backend ingress, overlay and observability choices |
| [Gateway](manifests/gateway.yaml), [canary](manifests/canary.yaml) and [stable route](manifests/stable.yaml) | Listener scope, preview matching, weighted backends and rollback |
| [Peer authentication](manifests/strict.yaml) and [authorization](manifests/identity.yaml) | Encrypted backend connections and service account permissions |
| [lab.py](lab.py) and [GitHub Actions](.github/workflows/verify.yml) | Cluster lifecycle, bounded convergence checks, recovery and evidence |

## Scope

This is a disposable networking lab. Each cluster shares one Docker host. The internal gateway accepts HTTP and uses mutual TLS to the backends. The preview header controls routing and carries no authentication guarantee. The tests demonstrate functional behavior on pinned versions. They do not measure production capacity, high availability or relative CNI performance.

[Previous project · Highly Available Kubernetes Cluster from Scratch](https://github.com/Suffyan-Ali/kubernetes-ha-cluster-automation) · [Suffyan Ali on GitHub](https://github.com/Suffyan-Ali)
