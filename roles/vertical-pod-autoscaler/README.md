# Vertical Pod Autoscaler recommendations

Installs only the recommender of the official
[VPA chart](https://github.com/kubernetes/autoscaler/tree/master/vertical-pod-autoscaler).
It observes container usage and suggests CPU and memory requests. The updater
and admission controller are not installed, so it never restarts, resizes or
rewrites a pod, whatever `updateMode` a manifest contains. See
[ADR 0011](../../docs/adr/0011-recommend-resources-do-not-apply-them.md).

The cluster owner enables it in `deployment/group_vars/all.yml` and deploys:

```yaml
vertical_pod_autoscaler_enabled: true
```

No playbook change is needed; the `project-namespace` role includes this role.
It needs metrics-server, which k3s installs by default. On a shared cluster,
attached startups use the owner's installation. They may set the same variable
to make their deployment fail early when the owner has not enabled it.
Setting it back to `false` does not uninstall the recommender.

Add one resource per service beside its `deployment.yml` and apply it with a
`kubernetes.core.k8s` task:

```yaml
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata:
  name: mailserver
  namespace: "{{ k8s_namespace }}"
spec:
  targetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: mailserver
  updatePolicy:
    updateMode: "Off"
```

After several days of normal load, read the recommendation and decide whether to
change the manifest:

```sh
kubectl describe vpa mailserver
```

`Target` is the suggested request. It is not a limit, and it cannot create
memory the server or the namespace quota does not have.
