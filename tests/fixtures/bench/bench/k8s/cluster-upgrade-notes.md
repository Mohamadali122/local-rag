# Cluster upgrade notes (staging, 2026-10)

## Plan
The staging cluster moves from Kubernetes 1.32 to 1.34 in two steps. Control plane first, then node pools one at a
time with surge upgrades so that no workload loses more than one replica at once. Before each step we take an etcd
snapshot and verify that it restores into a scratch cluster.

## Networking changes
Staging will replace Calico with Cilium as the CNI plugin during the second step, because Cilium's eBPF dataplane
removes the need for kube-proxy and gives us flow logs without extra agents. Production stays on Calico until the
staging migration has run for a full month. In staging, ingress traffic is handled by Traefik rather than the NGINX
ingress controller used in production, and Traefik listens on ports 8080 and 8443 behind the load balancer.

## Rollback
If the CNI migration fails, the node pool is recreated from the previous template, which still has Calico. The etcd
snapshot from before the step is restored only if the control plane itself is damaged.
