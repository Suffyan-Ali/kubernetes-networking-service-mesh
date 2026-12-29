#!/usr/bin/env bash
# Linux amd64 binaries for validation. Nothing is installed system-wide.
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -sm)" == "Linux x86_64" ]] || { echo "Linux amd64 required"; exit 1; }
umask 077
mkdir -p .lab/bin
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
get() {
  curl -fsSL --retry 3 --max-time 200 "$1" -o "$tmp/$2"
  echo "$3  $tmp/$2" | sha256sum -c -
}
get https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64 kind \
  aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
get https://dl.k8s.io/release/v1.35.8/bin/linux/amd64/kubectl kubectl \
  874d5e72dbb819f43cff16bcd1e4f8bac5b7f2361fe1e55049b0a6c676fb0cbf
get https://get.helm.sh/helm-v3.19.2-linux-amd64.tar.gz helm.tgz \
  2114c9dea2844dce6d0ee2d792a9aae846be8cf53d5b19dc2988b5a0e8fec26e
get https://github.com/istio/istio/releases/download/1.32.2/istioctl-1.32.2-linux-amd64.tar.gz istio.tgz \
  c227513cc33f90c84c303d50642eee987c3a9081a1a07ed8a989625503abc9e1
get https://github.com/cilium/hubble/releases/download/v1.20.6/hubble-linux-amd64.tar.gz hubble.tgz \
  58859137eee2064053d4d24adb73b16093f09c605ce9460f065b734bfe79aca2
get https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.7.1/standard-install.yaml gateway.yaml \
  cf9ea2a1d53aec68bacc6cc47985cdd8143b6fb217ef6e6944693555acb67f54
get https://raw.githubusercontent.com/projectcalico/calico/v3.33.1/manifests/calico.yaml calico.yaml \
  3368e62807b949438842e31f46c9b6df741731b4c755d0a622dd062b2cb20495
get https://helm.cilium.io/cilium-1.20.6.tgz cilium.tgz \
  f7039072dc5b78e038aa6327deb37f6e74f9a0a659b9a2113e9616aab750d46a
install -m 0700 "$tmp"/{kind,kubectl} .lab/bin/
install -m 0600 "$tmp"/{calico.yaml,gateway.yaml,cilium.tgz} .lab/
tar xzf "$tmp/helm.tgz" -C .lab/bin --strip-components=1 linux-amd64/helm
tar xzf "$tmp/istio.tgz" -C .lab/bin istioctl
tar xzf "$tmp/hubble.tgz" -C .lab/bin hubble
echo "Verified downloads installed under .lab/"
