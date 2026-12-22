"""Policy gate for the AWS MVP Terraform (spec: docs/specs/aws-mvp-deployment.md).

Source mode (CI, no AWS credentials): parse every ``.tf`` file under the given roots
and enforce INF-1..INF-6 and INF-10..INF-12 on the configuration itself. Rules are written so that a
variable cannot hide a violation (for example, ingress may not use CIDR blocks at all).

Plan mode (``scripts/tf_safe.sh``): read ``terraform show -json <plan>`` and enforce
INF-7 (no replace or delete of a stateful resource unless ``--allow-replace`` names
it) plus checks on resolved values. It lists the changes a reviewer must read first.
Exit 0 when clean, 1 on any violation, 2 on usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import hcl2

# tf_safe.sh and check_terraform.sh start this file by its path, from any directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import terraform_iam_rules as iam  # noqa: E402

# INF-1: 1st-party AWS resource types this deployment may create. Anything else fails
# closed until it is reviewed and added here (NAT, EIP, load balancers, RDS,
# Route 53, Marketplace, launch templates, and Secrets Manager are deliberately absent).
ALLOWED_RESOURCE_TYPES = frozenset(
    {
        "aws_budgets_budget",
        "aws_cloudfront_distribution",
        "aws_cloudfront_function",  # #129: the /lf-otel/* relay check
        "aws_cloudfront_key_value_store",  # #129: holds the relay secret (set outside state)
        "aws_cloudfront_origin_access_control",
        "aws_cloudfront_vpc_origin",
        "aws_cloudwatch_log_group",
        "aws_cognito_user_group",
        "aws_cognito_user_pool",
        "aws_cognito_user_pool_client",
        "aws_cognito_user_pool_domain",
        "aws_default_security_group",
        "aws_ecr_lifecycle_policy",
        "aws_ecr_repository",
        "aws_ecs_cluster",
        "aws_ecs_service",
        "aws_ecs_task_definition",
        "aws_egress_only_internet_gateway",
        "aws_iam_instance_profile",
        "aws_iam_openid_connect_provider",
        "aws_iam_policy",
        "aws_iam_role",
        "aws_iam_role_policy",
        "aws_iam_role_policy_attachment",
        "aws_instance",
        "aws_internet_gateway",
        "aws_route",
        "aws_route_table",
        "aws_route_table_association",
        "aws_s3_bucket",
        "aws_s3_bucket_lifecycle_configuration",
        "aws_s3_bucket_ownership_controls",
        "aws_s3_bucket_policy",
        "aws_s3_bucket_public_access_block",
        "aws_s3_bucket_server_side_encryption_configuration",
        "aws_s3_bucket_versioning",
        "aws_s3_object",
        "aws_scheduler_schedule",
        "aws_security_group",
        "aws_ssm_parameter",
        "aws_subnet",
        "aws_vpc",
        "aws_vpc_security_group_egress_rule",
        "aws_vpc_security_group_ingress_rule",
        "terraform_data",
        # hashicorp/random: random_id for name suffixes; random_password only per INF-5.
        "random_id",
        "random_password",
        # #139: Grafana Cloud as code (deploy/terraform/grafana); no AWS resource.
        "grafana_contact_point",  # #163
        "grafana_dashboard",
        "grafana_folder",
        "grafana_rule_group",  # #163
    }
)

# INF-7: resources whose replace or delete loses data, identity, or a stable URL.
STATEFUL_RESOURCE_TYPES = frozenset(
    {
        "aws_cloudfront_distribution",
        "aws_cognito_user_pool",
        "aws_ebs_volume",
        "aws_ecr_repository",
        "aws_instance",
        "aws_s3_bucket",
        "aws_ssm_parameter",
    }
)

# INF-5 exception (owner, 2026-11-17): CloudFront keeps custom origin header values in the
# distribution config, so the X-Origin-Verify value is in state whatever Terraform does.
STATE_SECRET_EXCEPTIONS = frozenset({"random_password.origin_verify"})

# INF-10: what a root may contain. A data source, a provisioner, a module or a provider can run
# a program on the runner while it holds the credentials, before anyone has read the plan.
ALLOWED_BLOCKS = frozenset(
    {"terraform", "provider", "variable", "locals", "data", "resource", "output", "ephemeral"}
)
ALLOWED_PROVIDERS = frozenset({"hashicorp/aws", "hashicorp/random", "grafana/grafana"})
ALLOWED_DATA_TYPES = frozenset(
    {
        "aws_cloudfront_cache_policy",
        "aws_cloudfront_origin_request_policy",
        "aws_ec2_managed_prefix_list",
        "aws_iam_policy_document",
        "aws_ssm_parameter",
    }
)
ALLOWED_EPHEMERAL_TYPES = frozenset({"random_password"})

# INF-12: the host paths Alloy reads (ADR-0033).
ALLOWED_HOST_PATHS = frozenset({"/proc", "/sys"})

# A person reads these changes first: they decide who can do what, and what runs.
REVIEW_FIRST = (
    "aws_iam_",
    "aws_security_group",
    "aws_vpc_security_group",
    "aws_s3_bucket_policy",
    "aws_ecs_task_definition",
    "aws_instance",
)

ECS_AMI_PARAMETER_PREFIX = "/aws/service/ecs/optimized-ami/"
STOP_INSTANCES_TARGET = "arn:aws:scheduler:::aws-sdk:ec2:stopInstances"
OPEN_CIDRS = frozenset({"0.0.0.0/0", "::/0"})
PUBLIC_ACCESS_FLAGS = (
    "block_public_acls",
    "block_public_policy",
    "ignore_public_acls",
    "restrict_public_buckets",
)


@dataclass(frozen=True)
class Violation:
    rule: str
    address: str
    message: str

    def __str__(self) -> str:
        return f"{self.rule} {self.address}: {self.message}"


@dataclass(frozen=True)
class Resource:
    type: str
    name: str
    body: dict[str, Any]

    @property
    def address(self) -> str:
        return f"{self.type}.{self.name}"


@dataclass
class Config:
    resources: list[Resource]
    data: list[Resource]
    aws_providers: list[dict[str, Any]] = field(default_factory=list)
    variable_defaults: dict[str, Any] = field(default_factory=dict)
    structure: list[Violation] = field(default_factory=list)  # INF-10, found while loading

    def of_type(self, resource_type: str) -> list[Resource]:
        return [r for r in self.resources if r.type == resource_type]

    def data_of_type(self, data_type: str) -> list[Resource]:
        return [d for d in self.data if d.type == data_type]


# ---------------------------------------------------------------- loading


def _blocks(value: Any) -> list[dict[str, Any]]:
    """Nested HCL blocks parse as a list of dicts (or one dict); normalize to a list."""
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _labelled(entries: Any) -> Iterator[Resource]:
    for entry in _blocks(entries):
        for resource_type, named in entry.items():
            for name, body in (named or {}).items():
                yield Resource(resource_type, name, body if isinstance(body, dict) else {})


def load_source(roots: Iterable[Path]) -> Config:
    options = hcl2.SerializationOptions(
        strip_string_quotes=True, with_comments=False, explicit_blocks=False
    )
    resources: list[Resource] = []
    data: list[Resource] = []
    providers: list[dict[str, Any]] = []
    defaults: dict[str, Any] = {}
    structure: list[Violation] = []
    for root in roots:
        for path in sorted(root.rglob("*.tf.json")):
            if ".terraform" not in path.parts:
                structure.append(
                    Violation("INF-10", path.name, "write .tf files; JSON is not read")
                )
        files = sorted(root.rglob("*.tf"))
        if not files:
            raise FileNotFoundError(f"no .tf files under {root}")
        for path in files:
            if ".terraform" in path.parts:
                continue
            with path.open(encoding="utf-8") as handle:
                parsed = hcl2.load(handle, serialization_options=options)
            structure += _inf10_blocks(path.name, parsed)
            resources.extend(_labelled(parsed.get("resource")))
            data.extend(_labelled(parsed.get("data")))
            for entry in _blocks(parsed.get("provider")):
                providers.extend(_blocks(entry.get("aws")))
            for entry in _blocks(parsed.get("variable")):
                for name, body in entry.items():
                    if isinstance(body, dict) and "default" in body:
                        defaults[name] = body["default"]
    return Config(resources, data, providers, defaults, structure)


def _inf10_blocks(name: str, parsed: dict[str, Any]) -> list[Violation]:
    found = [
        f"block {block} is not allowed"
        for block in sorted(parsed)
        if not block.startswith("__") and block not in ALLOWED_BLOCKS
    ]
    for settings in _blocks(parsed.get("terraform")):
        for required in _blocks(settings.get("required_providers")):
            for label, provider in required.items():
                source = provider.get("source") if isinstance(provider, dict) else None
                if not label.startswith("__") and source not in ALLOWED_PROVIDERS:
                    found.append(f"provider {label} ({source}) is not reviewed")
    for ephemeral in _labelled(parsed.get("ephemeral")):
        if ephemeral.type not in ALLOWED_EPHEMERAL_TYPES:
            found.append(f"ephemeral {ephemeral.address} is not reviewed")
    return [Violation("INF-10", name, message) for message in found]


def _find(value: Any, key: str) -> Iterator[Any]:
    """Every value of `key`, at any depth (also inside a dynamic block)."""
    if isinstance(value, dict):
        for name, item in value.items():
            if name == key:
                yield item
            yield from _find(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _find(item, key)


def _ref(value: Any, kind: str) -> str | None:
    """Return `name` when value is an interpolation like `${aws_s3_bucket.name.id}`."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("${") and text.endswith("}"):
        text = text[2:-1]
    prefix = f"{kind}."
    if not text.startswith(prefix):
        return None
    return text[len(prefix) :].split(".", 1)[0].split("[", 1)[0]


def _resolve(value: Any, defaults: dict[str, Any] | None) -> Any:
    """Resolve a plain `${var.name}` to its declared default; anything else is unchanged."""
    name = _ref(value, "var")
    if name is not None and defaults is not None and name in defaults:
        return defaults[name]
    return value


def _ports_include(rule: dict[str, Any], port: int, defaults: dict[str, Any] | None = None) -> bool:
    if str(rule.get("protocol", "")) == "-1":
        return True
    try:
        low = int(_resolve(rule.get("from_port", -1), defaults))
        high = int(_resolve(rule.get("to_port", low), defaults))
    except TypeError, ValueError:
        return True  # unresolved port: treat as possibly 22 (fail closed)
    return low <= port <= high


# ---------------------------------------------------------------- source rules


def check_source(config: Config) -> list[Violation]:
    violations: list[Violation] = []
    violations += _inf1_types_and_ami(config)
    violations += _inf2_ingress(config)
    violations += _inf3_encryption_and_buckets(config)
    violations += _inf4_imds(config)
    violations += _inf5_secrets(config)
    violations += _inf6_nightly_stop(config)
    violations += _inf7_account_pinned(config)
    violations += _inf10_nothing_runs(config)
    violations += _inf11_iam(config)
    violations += _inf12_containers(config)
    return violations


def _inf10_nothing_runs(config: Config) -> list[Violation]:
    out = list(config.structure)
    for data in config.data:
        if data.type not in ALLOWED_DATA_TYPES:
            out.append(Violation("INF-10", f"data.{data.address}", "data source is not reviewed"))
    for resource in config.resources:
        if any(True for _ in _find(resource.body, "provisioner")):
            out.append(Violation("INF-10", resource.address, "a provisioner runs a program"))
    return out


def _inf11_iam(config: Config) -> list[Violation]:
    out: list[Violation] = []
    documents = {d.name: d for d in config.data_of_type("aws_iam_policy_document")}
    trusted = {
        _ref(role.body.get("assume_role_policy"), "data.aws_iam_policy_document")
        for role in config.of_type("aws_iam_role")
    }
    for name, document in documents.items():
        address = f"data.{document.address}"
        for key in ("dynamic", "source_policy_documents", "override_policy_documents"):
            if key in document.body:
                out.append(Violation("INF-11", address, f"{key} hides statements; write them out"))
        for problem in iam.problems(iam.from_document(document.body), trust=name in trusted):
            out.append(Violation("INF-11", address, problem))
    for kind, attribute in (
        ("aws_iam_role", "assume_role_policy"),
        ("aws_iam_role_policy", "policy"),
        ("aws_iam_policy", "policy"),
        ("aws_s3_bucket_policy", "policy"),
    ):
        for resource in config.of_type(kind):
            if _ref(resource.body.get(attribute), "data.aws_iam_policy_document") not in documents:
                message = f"{attribute} must be an aws_iam_policy_document in the same check"
                out.append(Violation("INF-11", resource.address, message))
    for role in config.of_type("aws_iam_role"):
        for key in ("inline_policy", "managed_policy_arns", "dynamic"):
            if key in role.body:
                out.append(Violation("INF-11", role.address, f"{key}: use a policy resource"))
    for attachment in config.of_type("aws_iam_role_policy_attachment"):
        if attachment.body.get("policy_arn") not in iam.MANAGED_POLICIES:
            out.append(Violation("INF-11", attachment.address, "managed policy is not reviewed"))
    return out


def _inf12_containers(config: Config) -> list[Violation]:
    return [
        Violation("INF-12", task.address, f"host path {path} is not reviewed")
        for task in config.of_type("aws_ecs_task_definition")
        for path in _find(task.body, "host_path")
        if path not in ALLOWED_HOST_PATHS
    ]


def _inf7_account_pinned(config: Config) -> list[Violation]:
    """Every AWS provider pins allowed_account_ids, so a plan cannot target another account.

    A root without AWS resources (the Grafana root, #139) needs no AWS provider.
    """
    uses_aws = any(r.type.startswith("aws_") for r in [*config.resources, *config.data])
    if uses_aws and not config.aws_providers:
        return [Violation("INF-7", 'provider "aws"', "an aws provider block is required")]
    return [
        Violation("INF-7", 'provider "aws"', "must set allowed_account_ids")
        for provider in config.aws_providers
        if not provider.get("allowed_account_ids")
    ]


def _inf1_types_and_ami(config: Config) -> list[Violation]:
    out = [
        Violation("INF-1", r.address, "resource type is not on the 1st-party allowlist")
        for r in config.resources
        if r.type not in ALLOWED_RESOURCE_TYPES
    ]
    ssm = {d.name: str(d.body.get("name", "")) for d in config.data_of_type("aws_ssm_parameter")}
    for inst in config.of_type("aws_instance"):
        name = _ref(inst.body.get("ami"), "data.aws_ssm_parameter")
        if name is None or not ssm.get(name, "").startswith(ECS_AMI_PARAMETER_PREFIX):
            out.append(
                Violation(
                    "INF-1",
                    inst.address,
                    f"ami must come from an SSM parameter under {ECS_AMI_PARAMETER_PREFIX}",
                )
            )
    return out


def _ingress_rules(config: Config) -> Iterator[tuple[str, dict[str, Any]]]:
    for sg in config.of_type("aws_security_group"):
        for rule in _blocks(sg.body.get("ingress")):
            yield sg.address, rule
    for standalone in config.of_type("aws_vpc_security_group_ingress_rule"):
        body = dict(standalone.body)
        body.setdefault("cidr_blocks", body.get("cidr_ipv4"))
        body.setdefault("ipv6_cidr_blocks", body.get("cidr_ipv6"))
        body.setdefault("protocol", body.get("ip_protocol", ""))
        yield standalone.address, body
    for sg in config.of_type("aws_default_security_group"):
        for rule in _blocks(sg.body.get("ingress")):
            yield sg.address, rule


def _inf2_ingress(config: Config) -> list[Violation]:
    out: list[Violation] = []
    for address, rule in _ingress_rules(config):
        if rule.get("cidr_blocks") or rule.get("ipv6_cidr_blocks"):
            out.append(
                Violation("INF-2", address, "ingress may not use CIDR blocks; use a prefix list")
            )
        if rule.get("self") is True:
            out.append(Violation("INF-2", address, "ingress may not use self"))
        if _ports_include(rule, 22, config.variable_defaults):
            out.append(Violation("INF-2", address, "ingress may not include port 22"))
        if not (rule.get("prefix_list_ids") or rule.get("prefix_list_id")) and not (
            rule.get("security_groups") or rule.get("referenced_security_group_id")
        ):
            out.append(
                Violation("INF-2", address, "ingress must come from a prefix list or a group")
            )
    for inst in config.of_type("aws_instance"):
        if inst.body.get("associate_public_ip_address") is True:
            out.append(Violation("INF-2", inst.address, "instance may not take a public IPv4"))
    return out


def _bucket_refs(config: Config, resource_type: str) -> dict[str, Resource]:
    refs: dict[str, Resource] = {}
    for res in config.of_type(resource_type):
        name = _ref(res.body.get("bucket"), "aws_s3_bucket")
        if name:
            refs[name] = res
    return refs


def _inf3_encryption_and_buckets(config: Config) -> list[Violation]:
    out: list[Violation] = []
    for inst in config.of_type("aws_instance"):
        roots = _blocks(inst.body.get("root_block_device"))
        if not roots or not all(r.get("encrypted") is True for r in roots):
            out.append(Violation("INF-3", inst.address, "root volume must set encrypted = true"))
        for ebs in _blocks(inst.body.get("ebs_block_device")):
            if ebs.get("encrypted") is not True:
                out.append(Violation("INF-3", inst.address, "EBS block device not encrypted"))
    pab = _bucket_refs(config, "aws_s3_bucket_public_access_block")
    sse = _bucket_refs(config, "aws_s3_bucket_server_side_encryption_configuration")
    for bucket in config.of_type("aws_s3_bucket"):
        block = pab.get(bucket.name)
        if block is None or not all(block.body.get(f) is True for f in PUBLIC_ACCESS_FLAGS):
            out.append(
                Violation("INF-3", bucket.address, "needs a public access block with all 4 = true")
            )
        if bucket.name not in sse:
            out.append(Violation("INF-3", bucket.address, "needs server-side encryption config"))
    out += _bucket_policies_cloudfront_only(config)
    return out


def _bucket_policies_cloudfront_only(config: Config) -> list[Violation]:
    """A bucket policy may only grant the CloudFront service, scoped by AWS:SourceArn."""
    documents = {d.name: d for d in config.data_of_type("aws_iam_policy_document")}
    out: list[Violation] = []
    for policy in config.of_type("aws_s3_bucket_policy"):
        doc_name = _ref(policy.body.get("policy"), "data.aws_iam_policy_document")
        doc = documents.get(doc_name or "")
        if doc is None:
            out.append(
                Violation("INF-3", policy.address, "policy must be an aws_iam_policy_document")
            )
            continue
        for statement in _blocks(doc.body.get("statement")):
            if statement.get("effect", "Allow") != "Allow":
                continue
            principals = _blocks(statement.get("principals"))
            services_only = principals and all(
                p.get("type") == "Service" and p.get("identifiers") == ["cloudfront.amazonaws.com"]
                for p in principals
            )
            scoped = any(
                c.get("variable") == "AWS:SourceArn" for c in _blocks(statement.get("condition"))
            )
            if not (services_only and scoped):
                out.append(
                    Violation(
                        "INF-3",
                        policy.address,
                        "Allow must be CloudFront only, with an AWS:SourceArn condition",
                    )
                )
    return out


def _inf4_imds(config: Config) -> list[Violation]:
    out: list[Violation] = []
    for inst in config.of_type("aws_instance"):
        meta = _blocks(inst.body.get("metadata_options"))
        ok = len(meta) == 1 and (
            meta[0].get("http_tokens") == "required"
            and meta[0].get("http_put_response_hop_limit") == 1
        )
        if not ok:
            out.append(
                Violation("INF-4", inst.address, "metadata_options must require IMDSv2, hop 1")
            )
    return out


def _inf5_secrets(config: Config) -> list[Violation]:
    out: list[Violation] = []
    for param in config.of_type("aws_ssm_parameter"):
        if param.body.get("type") == "SecureString" and (
            "value" in param.body or "insecure_value" in param.body
        ):
            out.append(
                Violation("INF-5", param.address, "SecureString must use value_wo, not value")
            )
    for res in config.resources:
        if res.type in {"random_password", "random_string", "tls_private_key"} and (
            res.address not in STATE_SECRET_EXCEPTIONS
        ):
            out.append(Violation("INF-5", res.address, "stores a secret in state; use ephemeral"))
    return out


def _inf6_nightly_stop(config: Config) -> list[Violation]:
    if not config.of_type("aws_instance"):
        return []
    for schedule in config.of_type("aws_scheduler_schedule"):
        targets = _blocks(schedule.body.get("target"))
        if (
            any(t.get("arn") == STOP_INSTANCES_TARGET for t in targets)
            and schedule.body.get("schedule_expression_timezone")
            and str(schedule.body.get("state", "ENABLED")) == "ENABLED"
        ):
            return []
    return [
        Violation(
            "INF-6",
            "aws_scheduler_schedule",
            "an enabled ec2:stopInstances schedule with a timezone is required",
        )
    ]


# ---------------------------------------------------------------- plan rules


def check_plan(
    plan: dict[str, Any], allow_replace: set[str], destroy_plan: bool = False
) -> tuple[list[Violation], Counter]:
    """destroy_plan: deletes are the purpose (cleanup), but anything else fails (INF-7)."""
    violations: list[Violation] = []
    summary: Counter = Counter()
    for change in plan.get("resource_changes", []):
        actions = change.get("change", {}).get("actions", [])
        address = change.get("address", "?")
        resource_type = change.get("type", "")
        mode = change.get("mode", "managed")
        if mode == "data" and resource_type not in ALLOWED_DATA_TYPES:
            violations.append(Violation("INF-10", address, "data source is not reviewed"))
        if mode != "managed" or actions in (["no-op"], ["read"]):
            continue
        kind = "replace" if {"create", "delete"} <= set(actions) else "/".join(actions)
        summary[kind] += 1
        if destroy_plan:
            if actions != ["delete"]:
                violations.append(Violation("INF-7", address, f"destroy plan contains {kind}"))
            continue
        if resource_type not in ALLOWED_RESOURCE_TYPES and "delete" not in actions:
            violations.append(Violation("INF-1", address, "type is not on the allowlist"))
        if (
            "delete" in actions
            and resource_type in STATEFUL_RESOURCE_TYPES
            and address not in allow_replace
        ):
            violations.append(
                Violation("INF-7", address, f"{kind} of a stateful resource needs --allow-replace")
            )
        after = change.get("change", {}).get("after") or {}
        if "create" in actions or "update" in actions:
            violations += _resolved_value_checks(address, resource_type, after)
    return violations, summary


def _resolved_value_checks(address: str, resource_type: str, after: dict[str, Any]) -> list:
    out: list[Violation] = []
    if resource_type == "aws_security_group":
        for rule in _blocks(after.get("ingress")):
            cidrs = set(rule.get("cidr_blocks") or []) | set(rule.get("ipv6_cidr_blocks") or [])
            if cidrs:
                label = "open " if cidrs & OPEN_CIDRS else ""
                out.append(
                    Violation("INF-2", address, f"resolved ingress {label}CIDRs {sorted(cidrs)}")
                )
            if _ports_include(rule, 22):
                out.append(Violation("INF-2", address, "resolved ingress includes port 22"))
    if resource_type == "aws_instance":
        if after.get("associate_public_ip_address") is True:
            out.append(Violation("INF-2", address, "resolved instance takes a public IPv4"))
        meta = _blocks(after.get("metadata_options"))
        if not meta or meta[0].get("http_tokens") != "required":
            out.append(Violation("INF-4", address, "resolved http_tokens is not required"))
        if meta and meta[0].get("http_put_response_hop_limit") != 1:
            out.append(Violation("INF-4", address, "resolved hop limit is not 1"))
        roots = _blocks(after.get("root_block_device"))
        if roots and not all(r.get("encrypted") is True for r in roots):
            out.append(Violation("INF-3", address, "resolved root volume is not encrypted"))
    if resource_type == "aws_ssm_parameter" and after.get("type") == "SecureString":
        if after.get("value") not in (None, "") or after.get("insecure_value") not in (None, ""):
            out.append(Violation("INF-5", address, "SecureString value would be stored in state"))
    if resource_type.startswith("aws_iam_") or resource_type == "aws_s3_bucket_policy":
        out += [Violation("INF-11", address, p) for p in _resolved_iam_problems(after)]
    if resource_type == "aws_ecs_task_definition":
        out += [Violation("INF-12", address, p) for p in _resolved_container_problems(after)]
    return out


def _resolved_iam_problems(after: dict[str, Any]) -> Iterator[str]:
    """A value that is unknown until apply is absent here; source mode has checked it."""
    policies = [after.get("policy")]
    policies += [inline.get("policy") for inline in _blocks(after.get("inline_policy"))]
    for policy in policies:
        if policy:
            yield from iam.problems(iam.from_json(policy))
    if after.get("assume_role_policy"):
        yield from iam.problems(iam.from_json(after["assume_role_policy"]), trust=True)
    for arn in [after.get("policy_arn"), *(after.get("managed_policy_arns") or [])]:
        if arn and arn not in iam.MANAGED_POLICIES:
            yield f"managed policy {arn.rsplit('/', 1)[-1]} is not reviewed"


def _resolved_container_problems(after: dict[str, Any]) -> Iterator[str]:
    for path in _find(after.get("volume"), "host_path"):
        if path and path not in ALLOWED_HOST_PATHS:
            yield f"host path {path} is not reviewed"
    for container in json.loads(after.get("container_definitions") or "[]"):
        name = container.get("name")
        if container.get("privileged"):
            yield f"container {name} is privileged"
        linux = container.get("linuxParameters") or {}
        if (linux.get("capabilities") or {}).get("add") or linux.get("devices"):
            yield f"container {name} adds capabilities or devices"


def review_first(plan: dict[str, Any]) -> list[str]:
    """Changes to rights, network and containers, by address only: the log can be public."""
    return [
        f"{'/'.join(change['change']['actions'])} {change['address']}"
        for change in plan.get("resource_changes", [])
        if change.get("type", "").startswith(REVIEW_FIRST)
        and change.get("mode", "managed") == "managed"
        and change["change"]["actions"] not in (["no-op"], ["read"])
    ]


# ---------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", action="append", type=Path, default=[], help="root dir")
    parser.add_argument("--plan", type=Path, help="terraform show -json output")
    parser.add_argument("--allow-replace", action="append", default=[], metavar="ADDRESS")
    parser.add_argument("--destroy-plan", action="store_true", help="expect only deletes")
    args = parser.parse_args(argv)
    if not args.source and not args.plan:
        parser.print_usage(sys.stderr)
        return 2

    violations: list[Violation] = []
    if args.source:
        violations += check_source(load_source(args.source))
        print(f"source: checked {', '.join(str(p) for p in args.source)}")
    if args.plan:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        plan_violations, summary = check_plan(plan, set(args.allow_replace), args.destroy_plan)
        violations += plan_violations
        counts = ", ".join(f"{k}={v}" for k, v in sorted(summary.items())) or "no changes"
        print(f"plan: {counts}")
        for line in review_first(plan):
            print(f"REVIEW {line}")
    for violation in violations:
        print(f"FAIL {violation}")
    print("policy: OK" if not violations else f"policy: {len(violations)} violation(s)")
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
