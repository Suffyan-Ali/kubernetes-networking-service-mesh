# Verification and manual exercises

[Overview](../README.md) · [Ubuntu setup](quickstart.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

## How to read the evidence

Open the [verification workflow](https://github.com/Suffyan-Ali/kubernetes-networking-service-mesh/actions/workflows/verify.yml) and select a completed run. Check the commit and both job conclusions. The run summary contains one table per CNI. Each table is written progressively, so a partial table is useful when debugging a failure. Only green jobs count as passes.

[CI](../.github/workflows/verify.yml) runs on pushes to main, pull requests and manual dispatch. It uses read-only repository permissions and separate Ubuntu runners for Calico and Cilium. One job can finish even if the other fails. A newer commit on the same branch supersedes an older run. The job attempts cleanup even after failure.

### Before cluster creation

| Check | Defect it can catch |
| --- | --- |
| [Go tests](../main_test.go) with the race detector and `go vet` | Wrong Host handling, misleading 200 responses, incorrect release or failure classification |
| [Python tests](../test_lab.py) | Overlapping selectors, broken policy scope, modified Calico source, stale route status, bad samples and unrelated Hubble drops |
| Helm rendering and `istioctl validate` | Invalid Cilium values that prevent rendering or invalid Istio security policy |
| Digest checks in [tools.sh](../tools.sh) | Download corruption and unexpected changes to the pinned inputs |

### Live acceptance criteria

[lab.py](../lab.py) invokes the client inside the running Pods. The test fails if kubectl cannot execute it. The client returns JSON even for a deliberate rejection. A failed exec is never counted as a policy denial.

| Stage | Change | Required observation |
| --- | --- | --- |
| Placement | Inspect actual Pods and EndpointSlices | Both clients are on a different node from the backend. Its IP is the only ready endpoint. |
| Discovery | Resolve the absolute Service name | Exact match to the current ClusterIP |
| Connectivity | Call the ready endpoint, then the Service name | Both return v1 |
| Isolation | Change only the guest's access label | Timeout, v1 while approved, timeout after revocation |
| Hubble, Cilium only | Filter by guest IP, server IP, TCP and 8080 | Both a policy denial and a forwarded flow |
| DNS incident | Remove the DNS egress exception | Lookup fails while the same client's direct Pod request still returns v1. Restore DNS and check the original ClusterIP. |
| Authentication | Turn on STRICT at both backends | The direct plaintext call changes from v1 to a closed connection. A meshed stranger still reaches v1. |
| Authorization | Add the reader policy | Stranger gets HTTP 403 and inspector gets v1 |
| Listener | Check the gateway Service, identity and hostname | ClusterIP, expected account, valid Host works and an unmatched Host gets HTTP 404 |
| Preview | Add the canary and wait for the current route generation | Five preview requests reach v2 |
| Ordinary traffic | Send one batch of 400 requests | Exactly 400 valid responses and 16–64 for v2 |
| Recovery | Replace the same route with stable | Current status, five preview calls and 20 ordinary calls all point to v1 |

### Interpreting a sample

The [Go client](../main.go) sends sequential requests on fresh connections. It declines redirects and uses a three-second request timeout. Each success requires an HTTP 200 with a release header matching the body. `v2 percentage = v2 count / 400 × 100`. A healthy 10% configuration has an expected count of 40. Under independent random selection, the standard deviation is six requests. The 16–64 window is a practical check for gross misrouting.

A 400-request sample can miss smaller weight errors. It measures neither latency nor throughput. The verifier waits for the preview path to converge, then takes the ordinary batch **once**. A missing response, extra status or failed request fails the batch. Review a failure before starting another run. No assertion requires an exact 360/40 split.

## Manual exercises

Start with a successful [lab run](quickstart.md#4-exercise-the-data-path). Keep the virtual environment active. These commands use the lab's recorded context. Avoid running the automation and manual changes at the same time.

### 1. Separate discovery from packet delivery

```bash
ferry_k() { python3 lab.py k "$@"; }
server=$(ferry_k -n lan get pod -l app=fare -o jsonpath='{.items[0].status.podIP}')
ferry_k -n lan get svc fare
ferry_k -n lan get endpointslice -l kubernetes.io/service-name=fare -o wide
ferry_k -n lan exec member -c app -- /ferry lookup fare.lan.svc.cluster.local.
ferry_k -n lan exec member -c app -- /ferry probe "$server:8080" 1
```

Compare the lookup with the Service address and compare `server` with the endpoint. The two addresses serve different purposes. To demonstrate the outage, use a subshell so the cleanup trap also runs on an early exit.

```bash
(
  set -e
  trap 'ferry_k apply -f manifests/dns.yaml' EXIT
  ferry_k delete -f manifests/dns.yaml
  ferry_k -n lan exec member -c app -- /ferry lookup fare.lan.svc.cluster.local.
  ferry_k -n lan exec member -c app -- /ferry probe "$server:8080" 1
)
ferry_k -n lan exec member -c app -- /ferry lookup fare.lan.svc.cluster.local.
```

Policy updates are asynchronous. Repeat the lookup if it races the update. A fresh client process avoids reusing an existing connection.

### 2. Correlate a denial with Hubble

On Cilium, run this immediately after changing the guest label. The relay retains a finite flow history. Rerun the block to generate fresh traffic if the original events have expired.

```bash
ferry_k() { python3 lab.py k "$@"; }
server=$(ferry_k -n lan get pod -l app=fare -o jsonpath='{.items[0].status.podIP}')
guest=$(ferry_k -n lan get pod guest -o jsonpath='{.status.podIP}')
(
  set -e
  trap 'ferry_k -n lan label pod guest access=pending --overwrite' EXIT
  ferry_k -n lan exec guest -c app -- /ferry probe "$server:8080" 1
  ferry_k -n lan label pod guest access=approved --overwrite
  for attempt in {1..20}; do
    result=$(ferry_k -n lan exec guest -c app -- /ferry probe "$server:8080" 1)
    echo "$result"
    if [[ "$result" == '{"v1":1}' ]]; then break; fi
    sleep 2
  done
  test "$result" = '{"v1":1}'
)
KUBECONFIG="$PWD/.lab/config" .lab/bin/hubble observe --port-forward --port-forward-port 0 \
  --from-ip "$guest" --to-ip "$server" --protocol tcp --to-port 8080 --since 3m
```

The first Cilium run recorded several successful requests immediately after revocation, then a timeout. A label update returns before every node has necessarily applied the change. Wait for a fresh denial before treating access as revoked. Look for a policy drop at the receiving side. A forwarding event on the sending node alone cannot establish delivery. The successful application response while approved is essential. The automation polls through label propagation and requires a specific policy reason.

### 3. Rehearse an HTTPRoute rollback

```bash
ferry_k() { python3 lab.py k "$@"; }
ferry_gateway() {
  ferry_k -n shore exec plain -c app -- /ferry probe crossing-istio.pier.svc.cluster.local:80 "$@"
}
(
  set -e
  trap 'ferry_k apply -f manifests/stable.yaml' EXIT
  ferry_k apply -f manifests/canary.yaml
  ferry_k -n pier describe httproute fares
  for attempt in {1..30}; do
    result=$(ferry_gateway 5 ferry.test preview)
    echo "$result"
    if [[ "$result" == '{"v2":5}' ]]; then break; fi
    sleep 2
  done
  test "$result" = '{"v2":5}'
  ferry_gateway 100 ferry.test
)
ferry_k -n pier describe httproute fares
ferry_gateway 5 ferry.test preview
ferry_gateway 20 ferry.test
```

Watch the observed generation and repeat probes if the proxy is still updating. The preview should move from v2 back to v1. The 100-request example is for exploration. Use the automated test for the fixed-size acceptance check. Both versions remain deployed throughout the rollback.
