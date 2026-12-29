"""Create, exercise and retire a single disposable Ferry cluster."""
import json
import os
import re
import secrets
import subprocess
import sys
import time

from topology import CNIS, LAB, ROOT, render, require

STATE = LAB / "state.json"
CONFIG = LAB / "config"
NODE = "kindest/node:v1.35.8@sha256:07b2536e30b803ed61d1677a79df6115f798ce64c80f9e22f6ed45afd09323c0"
DNS = "fare.lan.svc.cluster.local."
BACKEND = "fare-v1.pier.svc.cluster.local:8080"
EDGE = "crossing-istio.pier.svc.cluster.local:80"
RESULTS = LAB / "results.md"


def run(*args, capture=False, timeout=480):
    if not capture:
        print("+", *args, flush=True)
    return subprocess.run(args, text=True, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout


def state():
    data = json.loads(STATE.read_text())
    cni, name = data["cni"], data["name"]
    require(cni in CNIS and re.fullmatch(f"ferry-{cni}-[0-9a-f]{{10}}", name), "Invalid lab name")
    return cni, name


def k(*args, **opts):
    return run("kubectl", "--kubeconfig", CONFIG, "--context", "kind-" + state()[1], *args, **opts)


def get(*args):
    return json.loads(k("get", *args, "-o", "json", capture=True, timeout=30))


def deploy(filename):
    k("apply", "-f", "manifests/" + filename + ".yaml")


def remove(filename):
    k("delete", "--ignore-not-found", "-f", "manifests/" + filename + ".yaml")


def ready(ns, resource):
    k("-n", ns, "rollout", "status", resource, "--timeout=400s")


def up(cni):
    require(cni in CNIS, "Select calico or cilium")
    require(not STATE.exists() and not CONFIG.exists(), "Existing lab found. Run down first.")
    name = "ferry-" + cni + "-" + secrets.token_hex(5)
    image = "ferry.local/ferry:" + name
    render(image)
    run("env", "CGO_ENABLED=0", "go", "build", "-trimpath", "-o", LAB / "ferry", ".")
    run("docker", "info", capture=True)
    with STATE.open("x") as out:
        json.dump({"name": name, "cni": cni}, out)
    run("docker", "build", "-t", image, ".")
    run("kind", "create", "cluster", "--name", name, "--kubeconfig", CONFIG,
        "--image", NODE, "--config", LAB / "kind.json", timeout=620)
    run("kind", "load", "docker-image", image, "--name", name)
    if cni == "calico":
        k("apply", "--server-side", "-f", LAB / "calico.json")
        ready("kube-system", "ds/calico-node")
    else:
        run("helm", "install", "cilium", LAB / "cilium.tgz", "-n", "kube-system",
            "-f", "manifests/cilium.yaml", "--kubeconfig", CONFIG)
        ready("kube-system", "ds/cilium")
        ready("kube-system", "deployment/hubble-relay")
    k("wait", "nodes", "--all", "--for=condition=Ready", "--timeout=180s")
    ready("kube-system", "deployment/coredns")
    k("apply", "--server-side", "-f", LAB / "gateway.yaml")
    for kind in ("gateways", "httproutes"):
        k("wait", "crd/" + kind + ".gateway.networking.k8s.io", "--for=condition=Established", "--timeout=90s")
    run("istioctl", "install", "-y", "--set", "profile=minimal", "--readiness-timeout=300s",
        "--kubeconfig", CONFIG)
    ready("istio-system", "deployment/istiod")
    for f in ("namespaces", "segmentation", "dns"):
        deploy(f)
    k("apply", "-f", LAB / "workloads.json")
    deploy("gateway")
    deploy("stable")
    k("-n", "pier", "wait", "gateway.gateway.networking.k8s.io/crossing",
      "--for=condition=Programmed", "--timeout=300s")
    for ns, name in (("lan", "fare"), ("pier", "fare-v1"), ("pier", "fare-v2"), ("pier", "crossing-istio")):
        ready(ns, "deployment/" + name)
    for ns in ("lan", "pier", "shore"):
        k("-n", ns, "wait", "pods", "--all", "--for=condition=Ready", "--timeout=240s")
    k("get", "pods", "-A", "-o", "wide")


def down():
    if not STATE.exists():
        return
    _, name = state()
    run("kind", "delete", "cluster", "--name", name, "--kubeconfig", CONFIG)
    image = "ferry.local/ferry:" + name
    if run("docker", "image", "ls", "-q", image, capture=True).strip():
        run("docker", "image", "rm", image)
    CONFIG.unlink(missing_ok=True)
    STATE.unlink()


def record(label, value):
    print("PASS", label, value, flush=True)
    with RESULTS.open("a") as out:
        out.write(f"| {label} | {value} |\n")


def expect(label, fn, want, seconds=90):
    deadline = time.monotonic() + seconds
    while True:
        actual = fn()
        if actual == want:
            record(label, actual)
            return
        require(time.monotonic() < deadline, f"{label}: expected {want}, received {actual}")
        print("Waiting for", label, "saw", actual, flush=True)
        time.sleep(2)


def client(ns, pod, *args):
    return json.loads(k("-n", ns, "exec", pod, "-c", "app", "--", "/ferry", *args,
                        capture=True, timeout=150))


def probe(ns, pod, target, n=1, *headers):
    return client(ns, pod, "probe", target, str(n), *headers)


def observe(src, dst, verdict):
    raw = run("hubble", "observe", "--port-forward", "--port-forward-port", "0",
              "--from-ip", src, "--to-ip", dst, "--to-port", "8080", "--protocol", "tcp",
              "--since", "3m", "--verdict", verdict, "-o", "json", capture=True, timeout=30)
    for line in raw.splitlines():
        flow = json.loads(line).get("flow", {})
        if flow.get("verdict") == verdict:
            if verdict == "FORWARDED":
                return verdict
            reason = flow.get("drop_reason_desc", flow.get("dropReasonDesc"))
            if reason == "POLICY_DENIED":
                return reason
    return "no matching flow"


def network(cni):
    pods = get("-n", "lan", "pods")["items"]
    server, = [p for p in pods if p["metadata"]["labels"]["app"] == "fare"]
    clients = {p["metadata"]["name"]: p for p in pods if p is not server}
    node = server["spec"]["nodeName"]
    ip = server["status"]["podIP"]
    target = ip + ":8080"
    require(all(clients[p]["spec"]["nodeName"] != node for p in ("member", "guest")), "Same node")
    service = get("-n", "lan", "svc", "fare")["spec"]["clusterIP"]
    slices = get("-n", "lan", "endpointslices", "-l", "kubernetes.io/service-name=fare")["items"]
    endpoints = [a for s in slices for e in s["endpoints"] if e["conditions"].get("ready")
                 for a in e["addresses"]]
    require(endpoints == [ip], f"Unexpected ready endpoints {endpoints}")
    record("Cross-node path and ready endpoint", f"{service} → {ip}")

    def lookup():
        return client("lan", "member", "lookup", DNS)

    resolved = {"result": "ok", "addresses": [service]}
    expect("CoreDNS returns ClusterIP", lookup, resolved)
    expect("Member via Pod IP", lambda: probe("lan", "member", target), {"v1": 1})
    expect("Member via Service", lambda: probe("lan", "member", DNS + ":8080"), {"v1": 1})

    def guest():
        return probe("lan", "guest", target)

    expect("Guest denied", guest, {"timeout": 1})
    try:
        k("-n", "lan", "label", "pod/guest", "access=approved", "--overwrite")
        expect("Guest approved", guest, {"v1": 1})
    finally:
        k("-n", "lan", "label", "pod/guest", "access=pending", "--overwrite")
    expect("Guest revoked", guest, {"timeout": 1})
    if cni == "cilium":
        src = clients["guest"]["status"]["podIP"]
        for verdict, want in (("DROPPED", "POLICY_DENIED"), ("FORWARDED", "FORWARDED")):
            expect(f"Hubble {src} → {target}", lambda: observe(src, ip, verdict), want, 35)
    try:
        remove("dns")
        expect("DNS egress withdrawn", lookup, {"result": "dns-error"})
        expect("Direct path during DNS outage", lambda: probe("lan", "member", target), {"v1": 1})
    finally:
        deploy("dns")
    expect("DNS restored", lookup, resolved)


def accepted(route):
    generation = route["metadata"]["generation"]
    for parent in route["status"].get("parents", []):
        if parent["parentRef"]["name"] == "crossing":
            good = {x["type"] for x in parent["conditions"]
                    if x["status"] == "True" and x.get("observedGeneration") == generation}
            if good >= {"Accepted", "ResolvedRefs"}:
                return True
    return False


def distribution(hist):
    require(set(hist) == {"v1", "v2"} and sum(hist.values()) == 400, f"Incomplete batch: {hist}")
    require(16 <= hist["v2"] <= 64, f"Outside 4–16% acceptance window: {hist}")
    return f'v1 = {hist["v1"]}, v2 = {hist["v2"]} ({hist["v2"]/4:.2f}% v2)'


def gateway(n, header="", host="ferry.test"):
    return probe("shore", "plain", EDGE, n, host, header)


def routed():
    route = get("-n", "pier", "httproute", "fares")
    return "status" in route and accepted(route)


def mesh():
    require(get("-n", "pier", "svc", "crossing-istio")["spec"]["type"] == "ClusterIP", "Unexpected gateway type")
    spec = get("-n", "pier", "deployment", "crossing-istio")["spec"]["template"]["spec"]
    require(spec["serviceAccountName"] == "crossing-istio", "Unexpected gateway identity")
    remove("identity")
    remove("strict")
    deploy("stable")
    expect("Plain client before STRICT", lambda: probe("shore", "plain", BACKEND), {"v1": 1})
    deploy("strict")
    expect("Plain client after STRICT", lambda: probe("shore", "plain", BACKEND), {"reset": 1})
    expect("Stranger before ALLOW policy", lambda: probe("pier", "stranger", BACKEND), {"v1": 1})
    deploy("identity")
    expect("Stranger after ALLOW policy", lambda: probe("pier", "stranger", BACKEND), {"http-403": 1})
    expect("Authorized inspector", lambda: probe("pier", "inspector", BACKEND), {"v1": 1})
    expect("Stable gateway", lambda: gateway(3), {"v1": 3})
    try:
        deploy("canary")
        expect("Canary accepted and references resolved", routed, True)
        expect("Preview override", lambda: gateway(5, "preview"), {"v2": 5})
        expect("Wrong hostname", lambda: gateway(1, host="other.test"), {"http-404": 1})
        record("90/10 route · 400 requests", distribution(gateway(400)))
    finally:
        deploy("stable")
    expect("Rollback accepted and references resolved", routed, True)
    expect("Rollback removes preview", lambda: gateway(5, "preview"), {"v1": 5})
    expect("Ordinary traffic after rollback", lambda: gateway(20), {"v1": 20}, 0)


def test():
    cni, name = state()
    nodes = {n["metadata"]["name"] for n in get("nodes")["items"]}
    require(nodes == {name + suffix for suffix in ("-control-plane", "-worker", "-worker2")}, "Wrong node set")
    RESULTS.write_text(f"## Ferry · {cni.title()}\n\n| Check | Observed |\n|---|---|\n")
    network(cni)
    mesh()
    print("All checks passed on", cni)


if __name__ == "__main__":
    os.chdir(ROOT)
    os.umask(0o077)
    os.environ["KUBECONFIG"] = str(CONFIG)
    os.environ["PATH"] = str(LAB / "bin") + os.pathsep + os.environ["PATH"]
    match sys.argv[1:]:
        case ["up", cni]:
            up(cni)
        case ["test"]:
            test()
        case ["down"]:
            down()
        case ["k", *args]:
            k(*args)
        case _:
            sys.exit("usage: python3 lab.py up calico|cilium / test / down / k KUBECTL_ARGS")
