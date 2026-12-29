#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$PWD/.lab/bin:$PATH"
test -z "$(gofmt -l ./*.go)"
go vet ./...
go test -count=1 -race -v ./...
python3 -m unittest -v
helm template cilium .lab/cilium.tgz -n kube-system --kube-version 1.35.8 -f manifests/cilium.yaml > /dev/null
istioctl validate -f manifests/identity.yaml -f manifests/strict.yaml
