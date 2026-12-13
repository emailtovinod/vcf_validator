"""SEC: security and compliance checks that can be answered read-only."""

from __future__ import annotations

from ..adapters.probes import WEAK_CIPHER_MARKERS
from ..errors import NotFound, ValidatorError
from ..helpers import days_until, image_registry, image_tag, images_of, is_system_ns, name_of
from ..model import JSON, Outcome, dig, judge
from ..registry import check
from ..runner import Context

LEVELS = {"privileged": 0, "baseline": 1, "restricted": 2}
ENFORCE = "pod-security.kubernetes.io/enforce"


def _user_namespaces(ctx: Context) -> list[JSON]:
    return [n for n in ctx.k8s.items("/api/v1/namespaces")
            if not is_system_ns(ctx, str(dig(n, "metadata.name", ""))) and dig(n, "metadata.name") != "default"]


@check("SEC-02")
def pod_security_admission(ctx: Context) -> Outcome:
    minimum = str(ctx.t("psa_min_level"))
    allowed, expired = ctx.policy.allowed("privileged_namespaces")
    problems: list[str] = []
    notes: list[str] = list(expired)
    namespaces = _user_namespaces(ctx)
    for ns in namespaces:
        name = str(dig(ns, "metadata.name"))
        level = (dig(ns, "metadata.labels", {}) or {}).get(ENFORCE, "")
        if LEVELS.get(level, -1) >= LEVELS[minimum]:
            continue
        if name in allowed:
            notes.append(f"namespace {name}: enforce '{level or 'unset'}', approved in the allowlist")
        else:
            problems.append(f"namespace {name}: enforce level is '{level or 'unset'}'")
    return judge(problems, f"{len(namespaces)} workload namespace(s) enforce at least '{minimum}'",
                 "{n} namespace(s) below the Pod Security baseline", notes=notes,
                 expected=f"Every non-system namespace enforces at least '{minimum}'")


@check("SEC-03")
def rbac_review(ctx: Context) -> Outcome:
    allowed, expired = ctx.policy.allowed("cluster_admin_subjects")
    problems: list[str] = []
    notes: list[str] = list(expired)
    for binding in ctx.k8s.items("/apis/rbac.authorization.k8s.io/v1/clusterrolebindings"):
        role = dig(binding, "roleRef.name")
        for subject in binding.get("subjects") or []:
            who = f"{subject.get('kind')}:{(subject.get('namespace') + '/') if subject.get('namespace') else ''}{subject.get('name')}"
            if subject.get("name") in ("system:anonymous", "system:unauthenticated") and role == "cluster-admin":
                problems.append(f"binding {dig(binding, 'metadata.name')}: cluster-admin for {subject.get('name')}")
            elif role == "cluster-admin" and subject.get("name") != "system:masters":
                if who in allowed or (subject.get("namespace") and is_system_ns(ctx, subject["namespace"])):
                    notes.append(f"cluster-admin: {who} (approved or platform-owned)")
                else:
                    problems.append(f"binding {dig(binding, 'metadata.name')}: cluster-admin for {who} is not on the approved list")
    wildcard = [dig(r, "metadata.name") for r in ctx.k8s.items("/apis/rbac.authorization.k8s.io/v1/clusterroles")
                if not str(dig(r, "metadata.name", "")).startswith("system:") and dig(r, "metadata.name") != "cluster-admin"
                and any("*" in (rule.get("verbs") or []) and "*" in (rule.get("resources") or []) for rule in r.get("rules") or [])]
    notes += [f"wildcard ClusterRole (review): {name}" for name in wildcard]
    return judge(problems, "No unapproved cluster-admin binding", "{n} unapproved cluster-admin binding(s)", notes=notes)


@check("SEC-06")
def tls_posture(ctx: Context) -> Outcome:
    targets = [(role, e.host, e.port, e.ca_bundle) for role, e in ctx.cfg.endpoints().items()]
    problems: list[str] = []
    notes: list[str] = []
    for role, host, port, ca in targets:
        try:
            result = ctx.probes.tls(host, port, ca)
        except ValidatorError as exc:
            problems.append(f"{role} {host}: {exc.message}")
            continue
        line = f"{role} {host}:{port}: {result['protocol']}, {result['cipher']}"
        weak = result["protocol"] in ("TLSv1", "TLSv1.1", "SSLv3") or any(m in result["cipher"] for m in WEAK_CIPHER_MARKERS)
        (problems if weak else notes).append(line)
        if result["legacy_accepted"]:
            problems.append(f"{role} {host}:{port}: accepts {', '.join(result['legacy_accepted'])}")
        elif result["legacy_accepted"] is None:
            notes.append(f"{role} {host}: legacy protocol test not possible with the local TLS library")
    notes.append("Only the negotiated cipher is judged; for a full cipher list use the manual step.")
    return judge(problems, f"{len(targets)} endpoint(s) negotiate TLS 1.2 or higher", "{n} TLS finding(s)", notes=notes)


@check("SEC-07")
def image_policy(ctx: Context) -> Outcome:
    approved = list(ctx.cfg.registry.approved_prefixes) if ctx.cfg.registry else []
    if ctx.cfg.registry and not approved:
        approved = [ctx.cfg.registry.host]
    problems: dict[str, str] = {}
    count = 0
    for pod in ctx.k8s.items("/api/v1/pods"):
        system = is_system_ns(ctx, str(dig(pod, "metadata.namespace", "")))
        for image in images_of(pod):
            count += 1
            if approved and not any(image.startswith(prefix) for prefix in approved) and not system:
                problems[image] = f"{image}: registry {image_registry(image)} is not approved (pod {name_of(pod)})"
            elif image_tag(image) in ("", "latest"):
                problems[image] = f"{image}: no fixed tag (pod {name_of(pod)})"
    notes = [] if approved else ["no approved registry configured (registry.approved_prefixes): only tags were checked"]
    notes.append("Platform namespaces are exempt from the registry rule, not from the tag rule.")
    return judge(sorted(problems.values()), f"{count} container image(s) comply", "{n} image(s) violate the policy", notes=notes)


@check("SEC-08")
def risky_pods(ctx: Context) -> Outcome:
    allowed, expired = ctx.policy.allowed("risky_pods")
    problems: list[str] = []
    notes: list[str] = list(expired)
    for pod in ctx.k8s.items("/api/v1/pods"):
        namespace = str(dig(pod, "metadata.namespace", ""))
        spec = pod.get("spec", {})
        flags = [flag for flag, on in (
            ("privileged", any(dig(c, "securityContext.privileged") for c in spec.get("containers", []))),
            ("hostNetwork", spec.get("hostNetwork")), ("hostPID", spec.get("hostPID")),
            ("hostPath", any("hostPath" in v for v in spec.get("volumes", []) or [])),
        ) if on]
        if not flags or is_system_ns(ctx, namespace):
            continue
        owner = dig(pod, "metadata.ownerReferences.0.name", dig(pod, "metadata.name"))
        key = f"{namespace}/{owner}"
        if any(key.startswith(entry) for entry in allowed):
            notes.append(f"{key}: {', '.join(flags)} (approved in the allowlist)")
        else:
            problems.append(f"pod {name_of(pod)}: {', '.join(flags)}")
    return judge(problems, "No unapproved privileged or host-access pod outside platform namespaces",
                 "{n} unapproved risky pod(s)", notes=notes)


@check("SEC-09")
def segmentation(ctx: Context) -> Outcome:
    deny = set()
    for policy in ctx.k8s.items("/apis/networking.k8s.io/v1/networkpolicies"):
        spec = policy.get("spec", {})
        if not spec.get("podSelector") and "Ingress" in (spec.get("policyTypes") or ["Ingress"]) and not spec.get("ingress"):
            deny.add(dig(policy, "metadata.namespace"))
    namespaces = _user_namespaces(ctx)
    problems = [f"namespace {dig(n, 'metadata.name')}: no default-deny ingress NetworkPolicy"
                for n in namespaces if dig(n, "metadata.name") not in deny]
    notes = ["The NSX distributed firewall baseline is judged in NSX-09."]
    return judge(
        problems,
        f"{len(namespaces)} workload namespace(s) have default deny", "{n} namespace(s) without default deny",
        notes=notes,
    )


@check("SEC-11")
def accounts_and_credentials(ctx: Context) -> Outcome:
    minimum = int(ctx.t("password_min_days"))
    problems: list[str] = []
    notes: list[str] = []
    for name in ctx.vc.get("/api/appliance/local-accounts"):
        account = ctx.vc.get(f"/api/appliance/local-accounts/{name}")
        if not account.get("enabled", True):
            continue
        left = days_until(account.get("password_expires_at"), ctx.now)
        if left is None:
            notes.append(f"vCenter account {name}: password does not expire")
        elif left < minimum:
            problems.append(f"vCenter account {name}: password expires in {left} days")
        else:
            notes.append(f"vCenter account {name}: password valid for {left} days")
    if ctx.has("nsx"):
        try:
            for user in ctx.nsx.items("/api/v1/node/users"):
                frequency, changed = int(user.get("password_change_frequency", 0)), int(user.get("last_password_change", 0))
                if frequency and frequency - changed < minimum:
                    problems.append(f"NSX account {user.get('username')}: password expires in {frequency - changed} days")
        except (NotFound, ValidatorError) as exc:
            notes.append(f"NSX local accounts not readable with this role: {exc.message}")
    notes.append("Default passwords are not tested; that needs the security team's consent.")
    return judge(problems, "No appliance password expiring soon", "{n} password(s) expiring", notes=notes,
                 expected=f"No enabled local account password expiring within {minimum} days")


@check("SEC-12")
def least_privilege(ctx: Context) -> Outcome:
    tests = [("create", "pods", ""), ("delete", "nodes", ""), ("create", "clusterrolebindings", "rbac.authorization.k8s.io"),
             ("get", "secrets", "")]
    allowed = [f"{verb} {resource}" for verb, resource, group in tests if ctx.k8s.can_i(verb, resource, group)]
    writes = [a for a in allowed if not a.startswith("get")]
    notes = ["vCenter, NSX and Avi roles of the validator account: confirm Read-only / Auditor by hand."]
    if "get secrets" in allowed:
        notes.append("the identity can read Secrets; the read-only role in deploy/k8s does not need that")
    if "T0" in ctx.cfg.run.tiers and set(ctx.cfg.run.tiers) == {"T0"}:
        return judge([f"the validator identity may {w}" for w in writes], "The validator identity is read-only in this cluster",
                     "{n} write permission(s) held by the validator identity", notes=notes)
    return judge([], "Write permissions are expected because tiers above T0 are selected", notes=notes + writes)
