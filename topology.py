"""Small, reviewable workload generator shared by the two networking environments."""
import hashlib
import json
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent
LAB = ROOT / ".lab"
CONFIG = ROOT / "manifests"
POOL = "10.244.0.0/16"
DIGEST = "3368e62807b949438842e31f46c9b6df741731b4c755d0a622dd062b2cb20495"
CNIS = ("calico", "cilium")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cluster_spec():
    return {"kind": "Cluster", "apiVersion": "kind.x-k8s.io/v1alpha4",
            "networking": {"disableDefaultCNI": True, "podSubnet": POOL},
            "nodes": [{"role": "control-plane"}] + [
                {"role": "worker", "labels": {"ferry.test/side": side}} for side in ("client", "server")]}


def obj(kind, name, ns, **fields):
    return {"kind": kind, "apiVersion": "apps/v1" if kind == "Deployment" else "v1",
            "metadata": {"name": name, "namespace": ns}, **fields}


def podspec(image, args, account, side):
    app = {"name": "app", "image": image, "imagePullPolicy": "Never", "args": args,
           "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                         "limits": {"cpu": "500m", "memory": "96Mi"}},
           "securityContext": {"allowPrivilegeEscalation": False, "runAsNonRoot": True,
                               "readOnlyRootFilesystem": True, "capabilities": {"drop": ["ALL"]},
                               "seccompProfile": {"type": "RuntimeDefault"}}}
    if args[0] == "serve":
        app["ports"] = [{"name": "http", "containerPort": 8080}]
        app["readinessProbe"] = {"httpGet": {"path": "/ready", "port": 8080}, "periodSeconds": 2}
    return {"automountServiceAccountToken": False, "serviceAccountName": account,
            "nodeSelector": {"ferry.test/side": side}, "containers": [app]}


def workloads(image):
    resources = []
    for ns, name in [("lan", "member"), ("lan", "guest"), ("shore", "plain"),
                     ("pier", "inspector"), ("pier", "stranger")]:
        resources.append(obj("ServiceAccount", name, ns, automountServiceAccountToken=False))
        p = obj("Pod", name, ns, spec=podspec(image, ["idle"], name, "client"))
        p["metadata"]["labels"] = {"app": name, "role": "client",
                                    "access": "approved" if name == "member" else "pending"}
        resources.append(p)
    for ns, name, release in [("lan", "fare", "v1"), ("pier", "fare-v1", "v1"), ("pier", "fare-v2", "v2")]:
        labels = {"app": "fare", "version": release}
        resources.append(obj("ServiceAccount", name, ns, automountServiceAccountToken=False))
        spec = podspec(image, ["serve", release], name, "server")
        resources.append(obj("Deployment", name, ns, spec={"replicas": 1, "selector": {"matchLabels": labels},
                             "template": {"metadata": {"labels": labels}, "spec": spec}}))
        resources.append(obj("Service", name, ns, spec={"selector": labels, "ports": [
            {"name": "http", "port": 8080, "targetPort": 8080, "appProtocol": "http"}]}))
    return {"apiVersion": "v1", "kind": "List", "items": resources}


def load_docs(path):
    return [x for x in yaml.load_all(Path(path).read_bytes(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if x]


def calico(data, pool):
    require(hashlib.sha256(data).hexdigest() == DIGEST, "Calico manifest checksum mismatch")
    docs = [obj for obj in yaml.load_all(data, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) if obj]
    for obj in docs:
        obj.pop("status", None)  # status belongs to the API server
    index = {(m["kind"], m["metadata"]["name"]): m for m in docs}
    index["ConfigMap", "calico-config"]["data"]["calico_backend"] = "vxlan"
    containers = index["DaemonSet", "calico-node"]["spec"]["template"]["spec"]["containers"]
    node = next(c for c in containers if c["name"] == "calico-node")
    overrides = {"IP_AUTODETECTION_METHOD": "kubernetes-internal-ip", "CLUSTER_TYPE": "k8s",
                 "CALICO_IPV4POOL_CIDR": pool, "CALICO_IPV4POOL_IPIP": "Never", "CALICO_IPV4POOL_VXLAN": "Always"}
    node["env"] = [e for e in node["env"] if e["name"] not in overrides]
    node["env"].extend({"name": k, "value": val} for k, val in overrides.items())
    for probe in ("livenessProbe", "readinessProbe"):
        check = node[probe]["exec"]
        check["command"] = [arg for arg in check["command"] if not arg.startswith("--bird-")]
    return {"apiVersion": "v1", "kind": "List", "items": docs}


def render(image):
    LAB.mkdir(mode=0o700, exist_ok=True)
    (LAB / "kind.json").write_text(json.dumps(cluster_spec(), indent=2))
    (LAB / "workloads.json").write_text(json.dumps(workloads(image), indent=2))
    (LAB / "calico.json").write_text(json.dumps(calico((LAB / "calico.yaml").read_bytes(), POOL)))


if __name__ == "__main__":
    render("ferry.local/ferry:preview")
