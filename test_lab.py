"""Offline contract tests for the generated topology and the live acceptance checks."""
import unittest
from unittest.mock import patch
import json

import lab
import topology as t


def manifest(name):
    return t.load_docs(t.CONFIG / (name + ".yaml"))[0]["spec"]


class Contracts(unittest.TestCase):
    def test_kubernetes_network(self):
        config = t.cluster_spec()
        self.assertTrue(config["networking"]["disableDefaultCNI"])
        control, left, right = config["nodes"]
        self.assertEqual(control["role"], "control-plane")
        self.assertNotEqual(left["labels"], right["labels"])
        self.assertFalse(manifest_values()["kubeProxyReplacement"])

    def test_calico(self):
        with self.assertRaises(ValueError):
            t.calico(b"untrusted", t.POOL)
        objects = t.calico((t.LAB / "calico.yaml").read_bytes(), t.POOL)["items"]
        ds = next(d for d in objects if d["kind"] == "DaemonSet" and d["metadata"]["name"] == "calico-node")
        agent = next(c for c in ds["spec"]["template"]["spec"]["containers"] if c["name"] == "calico-node")
        env = {e["name"]: e.get("value") for e in agent["env"]}
        self.assertEqual(env["CALICO_IPV4POOL_CIDR"], t.POOL)
        self.assertEqual(env["CALICO_IPV4POOL_VXLAN"], "Always")
        self.assertEqual(env["CALICO_IPV4POOL_IPIP"], "Never")

    def test_pods(self):
        resources = t.workloads("test")["items"]
        pods = [o["spec"]["template"] if o["kind"] == "Deployment" else o
                for o in resources if o["kind"] in ("Pod", "Deployment")]
        self.assertEqual(len(pods), 8)
        for pod in pods:
            spec = pod["spec"]
            container, = spec["containers"]
            self.assertEqual(spec["nodeSelector"]["ferry.test/side"],
                             "client" if container["args"] == ["idle"] else "server")
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertTrue(container["securityContext"]["runAsNonRoot"])
            self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
            self.assertEqual(container["imagePullPolicy"], "Never")

    def test_service_selectors(self):
        items = t.workloads("local")["items"]
        for svc in (o for o in items if o["kind"] == "Service"):
            matches = [d for d in items if d["kind"] == "Deployment"
                       and d["metadata"]["namespace"] == svc["metadata"]["namespace"]
                       and d["spec"]["template"]["metadata"]["labels"] == svc["spec"]["selector"]]
            self.assertEqual([d["metadata"]["name"] for d in matches], [svc["metadata"]["name"]])

    def test_policy_scope(self):
        self.assertEqual(manifest("segmentation"), {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]})
        dns, = manifest("dns")["egress"]
        self.assertEqual({(p["protocol"], p["port"]) for p in dns["ports"]}, {("TCP", 53), ("UDP", 53)})
        self.assertEqual(set(dns["to"][0]), {"namespaceSelector", "podSelector"})
        self.assertEqual(manifest("strict")["mtls"]["mode"], "STRICT")
        self.assertEqual(manifest("identity")["selector"], manifest("strict")["selector"])
        self.assertEqual(manifest("identity")["rules"][0]["from"][0]["source"]["principals"],
                         ["cluster.local/ns/pier/sa/inspector", "cluster.local/ns/pier/sa/crossing-istio"])

    def test_canary_and_rollback(self):
        preview, split = manifest("canary")["rules"]
        self.assertEqual(preview["matches"][0]["headers"][0]["value"], "preview")
        self.assertEqual(preview["backendRefs"][0]["name"], "fare-v2")
        self.assertEqual([(x["name"], x["weight"]) for x in split["backendRefs"]], [("fare-v1", 90), ("fare-v2", 10)])
        stable, = manifest("stable")["rules"]
        self.assertEqual(stable["matches"], split["matches"])
        self.assertEqual(stable["backendRefs"], [{"name": "fare-v1", "port": 8080, "weight": 100}])

    def test_generation_guard(self):
        conditions = [{"status": "True", "type": key, "observedGeneration": 3}
                      for key in ("Accepted", "ResolvedRefs")]
        parent = {"parentRef": {"name": "crossing"}, "conditions": conditions}
        route = {"metadata": {"generation": 3}, "status": {"parents": [parent]}}
        self.assertTrue(lab.accepted(route))
        conditions[0]["observedGeneration"] = 2
        self.assertFalse(lab.accepted(route))
        conditions.pop(0)
        self.assertFalse(lab.accepted(route))

    def test_sampling(self):
        for v2 in [16, 40, 64]:
            lab.distribution({"v1": 400-v2, "v2": v2})
        for invalid in [{"v1": 360, "v2": 39}, {"v1": 359, "v2": 40, "timeout": 1},
                        {"v1": 385, "v2": 15}, {"v1": 335, "v2": 65}]:
            with self.assertRaises(ValueError):
                lab.distribution(invalid)

    @patch("lab.run")
    def test_hubble_drops(self, run):
        for cause, result in [("NO_ROUTE", "no matching flow"), ("POLICY_DENIED", "POLICY_DENIED")]:
            run.return_value = json.dumps({"flow": {"verdict": "DROPPED", "drop_reason_desc": cause}})
            self.assertEqual(lab.observe("10.0.0.1", "10.0.0.2", "DROPPED"), result)


def manifest_values():
    return t.load_docs(t.CONFIG / "cilium.yaml")[0]
