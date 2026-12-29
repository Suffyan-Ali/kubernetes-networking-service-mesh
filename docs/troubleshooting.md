# Incident runbook

[Overview](../README.md) · [Ubuntu setup](quickstart.md) · [Architecture](architecture.md) · [Test criteria](testing.md)

Use this runbook for the disposable Ferry environment. Collect evidence before changing the cluster. Begin in the repository root. Define the helper for each new shell.

```bash
source .venv/bin/activate
ferry_k() { python3 lab.py k "$@"; }
ferry_k get nodes -o wide
ferry_k get pods -A -o wide
ferry_k get events -A --sort-by=.metadata.creationTimestamp | tail -40
```

## Choose the next check

| Signal | Next comparison | Likely layer |
| --- | --- | --- |
| Pod pending or container creating | Node labels, scheduling events and CNI DaemonSet | Placement or sandbox setup |
| DNS lookup fails | Ask the same Pod to connect to a known ready endpoint | DNS egress or CoreDNS |
| Pod IP works, Service IP fails | Compare Service selector, target port and EndpointSlice | Service forwarding |
| Guest times out, member works | Compare source labels and both policy directions | NetworkPolicy |
| Direct connection closes under STRICT | Repeat with a meshed client | Peer authentication |
| HTTP 403 | Compare mesh principals and operation | Authorization |
| HTTP 404 at gateway | Compare Host and exact path with listener and route | Route matching |
| HTTP 503 | Inspect destination endpoints, proxy sync and upstream TLS | Upstream health or transport |
| Traffic still reaches v2 | Check current route generation, preview override and actual response | Rollback convergence |

## 1. Nodes or Pods fail to start

```bash
ferry_k get nodes -L ferry.test/side
ferry_k -n kube-system get ds
ferry_k -n kube-system get pods -o wide
ferry_k -n pier describe pod inspector
ferry_k -n lan describe pod member
```

Before the selected CNI starts, NotReady nodes are expected. After setup there should be one network agent per node. Check image pulls, CNI directory errors, node addresses, node kernel support and memory pressure. The app uses `imagePullPolicy: Never`. If it reports `ErrImageNeverPull`, check the image tag and kind load step. A new clean build is safer than changing the policy to fetch an unknown image.

```bash
# Calico only
ferry_k -n kube-system logs ds/calico-node -c calico-node --tail=60
# Cilium only
ferry_k -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status
ferry_k -n kube-system logs deployment/hubble-relay --tail=60
```

For a worker-specific fault, substitute the Pod on that worker for the DaemonSet name. Check the Pod CIDR, host VPN routes and VXLAN reachability. When small requests work but large ones stall, compare underlay MTU with overlay overhead. This lab sends small messages, so a green run cannot rule out a path MTU problem.

## 2. A Service appears down

```bash
ferry_k -n lan get pods -o wide --show-labels
ferry_k -n lan get svc fare -o yaml
ferry_k -n lan get endpointslices -l kubernetes.io/service-name=fare -o yaml
ferry_k -n kube-system get pods -l k8s-app=kube-dns
ferry_k -n lan get networkpolicy -o yaml
ferry_k -n lan exec member -c app -- /ferry lookup fare.lan.svc.cluster.local.
server=$(ferry_k -n lan get pod -l app=fare -o jsonpath='{.items[0].status.podIP}')
vip=$(ferry_k -n lan get svc fare -o jsonpath='{.spec.clusterIP}')
ferry_k -n lan exec member -c app -- /ferry probe "$server:8080" 1
ferry_k -n lan exec member -c app -- /ferry probe "$vip:8080" 1
```

- If both numeric addresses return v1, focus on DNS. Restore the exception with `ferry_k apply -f manifests/dns.yaml` and repeat the lookup.
- If only the Pod address works, verify ready endpoints and port mappings, then inspect kube-proxy on the client node.
- If both fail, verify backend readiness, node placement and network policy before changing DNS.
- If only the guest is denied, the pending label is the intended state. Use the [Hubble exercise](testing.md#2-correlate-a-denial-with-hubble) to check why the packet was dropped.

## 3. An authenticated client is denied

```bash
ferry_k -n pier get pods -o custom-columns='NAME:.metadata.name,ACCOUNT:.spec.serviceAccountName,CONTAINERS:.spec.containers[*].name,INIT:.spec.initContainers[*].name'
ferry_k -n pier get peerauthentication,authorizationpolicy -o yaml
KUBECONFIG="$PWD/.lab/config" .lab/bin/istioctl proxy-status
ferry_k -n pier exec inspector -c app -- /ferry probe fare-v1.pier.svc.cluster.local:8080 1
ferry_k -n pier exec stranger -c app -- /ferry probe fare-v1.pier.svc.cluster.local:8080 1
ferry_k -n shore exec plain -c app -- /ferry probe fare-v1.pier.svc.cluster.local:8080 1
```

Look for `istio-proxy` in the application or init container list. Namespace injection applies when a Pod is created. After the full test, the inspector succeeds, the stranger receives HTTP 403 and plaintext is rejected before an application response. If both authenticated calls fail, inspect the selected labels, trust domain, principal names and destination port. Preserve STRICT during diagnosis.

## 4. Gateway traffic fails or uses the wrong release

```bash
ferry_k -n pier describe gateway.gateway.networking.k8s.io crossing
ferry_k -n pier get httproute fares -o yaml
ferry_k -n pier get svc,endpointslices
ferry_k -n pier get deploy crossing-istio -o jsonpath='{.spec.template.spec.serviceAccountName}'
KUBECONFIG="$PWD/.lab/config" .lab/bin/istioctl analyze -n pier
```

Check that the gateway is programmed. The route must reference `crossing` and listener `web`. Check Accepted and ResolvedRefs against the current generation. Confirm the gateway service account is in the backend's allow list. A valid route status cannot guarantee the upstream has a healthy endpoint.

### Restore the intended end state

If a run was interrupted, use these steps to restore the test policies and v1 routing without changing either Deployment. Apply individual files because the canary and stable files describe alternative states of the same HTTPRoute.

```bash
ferry_k apply -f manifests/segmentation.yaml
ferry_k apply -f manifests/dns.yaml
ferry_k -n lan label pod guest access=pending --overwrite
ferry_k apply -f manifests/strict.yaml
ferry_k apply -f manifests/identity.yaml
ferry_k apply -f manifests/stable.yaml
ferry_k -n pier get httproute fares -o yaml
ferry_k -n shore exec plain -c app -- /ferry probe crossing-istio.pier.svc.cluster.local:80 5 ferry.test preview
ferry_k -n shore exec plain -c app -- /ferry probe crossing-istio.pier.svc.cluster.local:80 20 ferry.test
```

Wait for propagation. Both batches must return v1 only. Recheck the clients from section 3. To repeat every fault and recovery in the lab, run `python3 -u lab.py test`. The test temporarily relaxes the two mesh controls to establish the baseline.

## 5. Cleanup was interrupted

Check `.lab/state.json` for the generated name and compare it with `.lab/bin/kind get clusters`. Confirm the Docker context is the original one, restore access to the daemon and repeat `python3 lab.py down`. Avoid global Docker cleanup. Keep private kubeconfig files, tokens and proxy credentials out of issue reports. Include the commit, CNI, failing stage and sanitized events instead.
