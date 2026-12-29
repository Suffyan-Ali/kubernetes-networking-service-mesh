# Architecture and design decisions

[Overview](../README.md) · [Ubuntu setup](quickstart.md) · [Test criteria](testing.md) · [Troubleshooting](troubleshooting.md)

The application answers a single question. Which release handled `GET /fare`? The Go server sends the release in the response body and in `X-Ferry-Release`. A second mode of the same binary runs inside client Pods and reports a result histogram. This keeps the HTTP behavior constant while the experiment changes networking or policy.

## Cluster boundaries

Each GitHub job runs an isolated three-node kind cluster. [topology.py](../topology.py) turns one definition into node labels, service accounts, Pods, Deployments and Services. The test reads the scheduled node names. A local path between two Pods on one worker would miss the overlay between workers.

| Namespace | Clients | Destinations | Policy under test |
| --- | --- | --- | --- |
| `lan` | `member` and `guest` | `fare` | Standard Kubernetes NetworkPolicy and CoreDNS access |
| `shore` | `plain` without a proxy | Gateway and direct mesh backend in `pier` | Unauthenticated traffic control |
| `pier` | `inspector` and `stranger`, each with its own service account | `crossing-istio`, `fare-v1` and `fare-v2` | Istio transport, identity and HTTP routing |
| `kube-system` | Infrastructure | CoreDNS, kube-proxy and selected CNI | Cluster connectivity and discovery |
| `istio-system` | Control plane | Istiod | Proxy discovery, route configuration and workload certificates |

`lan` and `shore` enforce the restricted Pod Security Standard. `pier` uses namespace injection and allows Istio's networking initialization. The app image runs as UID 10001 in a scratch filesystem, drops capabilities and has no writable root filesystem. The application does not need a Kubernetes API token. Injected proxies use their own projected credentials for workload identity.

## From a name to an endpoint

![CoreDNS lookup, EndpointSlice updates, kube-proxy rules and the cross-node VXLAN path](network.svg)

1. The member looks up `fare.lan.svc.cluster.local.`. The trailing dot makes this an absolute name. CoreDNS returns the virtual Service address.
2. The endpoint controller tracks the Service selector and Pod readiness in EndpointSlices. The test compares the only ready endpoint to the actual server Pod IP.
3. kube-proxy watches Services and EndpointSlices and programs forwarding rules. The client connects to port 8080 on the Service address. Rules on the node translate the destination to a ready endpoint.
4. The networking plugin carries the packet across the worker boundary. VXLAN encapsulates the inner packet for delivery on the host network. NetworkPolicy must allow both the source's egress and the destination's ingress.
5. The backend answers with v1. A second probe goes straight to the Pod IP to remove name resolution and Service translation from the experiment.

The diagram separates configuration from traffic. The API provides endpoint data. HTTP requests do not pass through the Kubernetes API or CoreDNS.

### What changes between runs

The container runtime invokes the configured CNI plugin when a Pod sandbox needs network connectivity. The plugin arranges interfaces, addressing and routes. Node agents maintain forwarding and policy as workloads and labels change. kind's default plugin is disabled in both environments.

| Decision | Calico run | Cilium run |
| --- | --- | --- |
| Installation | Verified upstream manifest transformed by [topology.py](../topology.py) | Verified Helm chart with [values](../manifests/cilium.yaml) |
| Address assignment | Calico IP pool within `10.244.0.0/16` | Kubernetes IPAM using node Pod CIDRs |
| Overlay | VXLAN enabled, IP-in-IP disabled, BGP checks removed | VXLAN tunnel mode |
| Service forwarding | kube-proxy | kube-proxy retained |
| Policy evidence | Client requests before, during and after label change | Same requests plus Hubble flow verdicts for the tested IP pair and port |
| HTTP routing | Istio Envoy | Istio Envoy with Cilium L7 proxy disabled |

Keeping kube-proxy and the overlay type fixed reduces the number of differences. This comparison tests behavior. It cannot establish which implementation is faster, how a native routing design would perform or how kube-proxy replacement would change the path.

### Why the guest can resolve a name and still time out

[Segmentation](../manifests/segmentation.yaml) isolates every `lan` Pod for ingress and egress. A second rule permits client egress to `app=fare` on TCP 8080. The backend admits only clients with both `role=client` and `access=approved`. Policies are additive. The guest starts with egress permission but fails the backend's ingress selector.

[DNS egress](../manifests/dns.yaml) is separate. Its single peer requires the kube-system namespace **and** the kube-dns Pod label. Splitting those selectors into separate peers would broaden the allowed set. Both UDP and TCP port 53 are allowed. Withdrawing this policy affects the selected clients only. CoreDNS continues serving the rest of the cluster.

Labels model a decision made by a trusted operator. In a shared environment, restrict who may modify workload labels, service accounts and namespace policy. A client that can approve itself invalidates this trust model.

## Two independent mesh decisions

![HTTP from shore to the gateway, authenticated upstream connections, two releases and rollback](mesh.svg)

The lab installs Gateway API CRDs before starting Istiod. The `istio` GatewayClass reconciles [crossing](../manifests/gateway.yaml) into a deployment and a ClusterIP Service. The listener accepts routes from the same namespace and matches `ferry.test`. The client connects using the Service DNS name and sends that hostname in the HTTP Host header. No external load balancer is provisioned.

[PeerAuthentication](../manifests/strict.yaml) selects only the two fare workloads in `pier`. In STRICT mode their inbound proxies require mutual TLS. The plaintext control reaches the same backend before enforcement and fails afterward. The two meshed clients can authenticate with different service accounts.

[AuthorizationPolicy](../manifests/identity.yaml) then restricts calls to `GET /fare` on port 8080 from the inspector or gateway principal. A valid mesh certificate can still yield HTTP 403. The gateway's principal identifies the proxy that calls the backend. This design does not authenticate the original caller at the listener.

```mermaid
sequenceDiagram
    participant P as Plain client
    participant G as Gateway
    participant E as Fare proxy
    participant A as Fare app
    P->>E: Direct HTTP under STRICT
    E--xP: Connection closed
    P->>G: HTTP GET /fare
    G->>G: Match Host, path and header
    G->>E: mTLS to selected version
    E->>E: Verify principal and operation
    E->>A: GET /fare
    A-->>E: Version header and body
    E-->>G: Authenticated response
    G-->>P: Observed version
```

## Promotion and rollback

The [canary](../manifests/canary.yaml) and [stable](../manifests/stable.yaml) manifests have the same name, namespace and parent. Apply one at a time. The canary adds a more specific match for the preview header and a weighted rule for ordinary traffic. The preview header is a routing signal anyone reaching the listener could set. It provides no access control.

The verifier checks both controller status and data-plane behavior. It waits for Accepted and ResolvedRefs on the current generation, sends explicit preview requests, then measures a single batch of ordinary requests. A stale status alone cannot pass. Replacing the route removes the override and directs ordinary requests to v1. Both Deployments stay available, so routing can change without waiting for a new image.

## Operating limits

This is an IPv4, single-host lab. All nodes share one kernel. It exercises one replica per release and a local trust domain. Production planning must address failure domains, redundant replicas, ingress TLS and identity, certificate lifecycle, network MTU, capacity, persistent telemetry, resource budgets, upgrade sequencing and rollback criteria tied to service objectives.

## Upstream design references

- Kubernetes [DNS](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/), [EndpointSlices](https://kubernetes.io/docs/concepts/services-networking/endpoint-slices/) and [NetworkPolicy](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
- [Calico overlays](https://docs.tigera.io/calico/latest/networking/configuring/vxlan-ipip), [Cilium with Istio](https://docs.cilium.io/en/stable/network/servicemesh/istio/) and [Hubble Relay](https://docs.cilium.io/en/stable/observability/hubble/setup/)
- Istio [PeerAuthentication](https://istio.io/latest/docs/reference/config/security/peer_authentication/), [AuthorizationPolicy](https://istio.io/latest/docs/reference/config/security/authorization-policy/) and [Gateway API](https://istio.io/latest/docs/tasks/traffic-management/ingress/gateway-api/)
- Gateway API [traffic splitting](https://gateway-api.sigs.k8s.io/guides/user-guides/traffic-splitting/)
