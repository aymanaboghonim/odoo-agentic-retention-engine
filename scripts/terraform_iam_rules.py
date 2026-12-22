"""IAM rules of the Terraform policy gate (INF-11, #284), shared by source and plan mode.

Both modes turn a policy into plain statements first, so one rule judges the configuration and the
resolved plan. The lists are short on purpose: a new entry is a reviewed change of this file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

MANAGED_POLICIES = frozenset(
    {
        "arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role",
        "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
        "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
    }
)
# Reads, or actions that AWS cannot limit to one resource.
ANY_RESOURCE_ACTIONS = frozenset(
    {
        "ec2:DescribeInstances",
        "ec2:DescribeSecurityGroupRules",
        "ecr:GetAuthorizationToken",
        "ecs:DescribeTaskDefinition",
        "ecs:RegisterTaskDefinition",
        "ssm:GetCommandInvocation",
    }
)
TRUST_ACTIONS = frozenset({"sts:AssumeRole", "sts:AssumeRoleWithWebIdentity"})
GITHUB = "token.actions.githubusercontent.com"
ENVIRONMENT_SUBJECT = re.compile(r"^repo:[^*?]+:environment:[^*?]+$")


@dataclass(frozen=True)
class Statement:
    allow: bool
    actions: list[str]
    resources: list[str]
    principals: list[tuple[str, str]] = field(default_factory=list)
    # (operator, key in lower case) -> values
    conditions: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    inverted: bool = False  # not_actions, not_resources or not_principals


def _list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(item) for item in value] if isinstance(value, list) else [str(value)]


def _dicts(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    return [item for item in value or [] if isinstance(item, dict)]


def from_document(body: dict[str, Any]) -> list[Statement]:
    """Statements of an `aws_iam_policy_document` data source."""
    return [
        Statement(
            allow=str(item.get("effect", "Allow")) == "Allow",
            actions=_list(item.get("actions")),
            resources=_list(item.get("resources")),
            principals=[
                (str(principal.get("type")), name)
                for principal in _dicts(item.get("principals"))
                for name in _list(principal.get("identifiers"))
            ],
            conditions={
                (str(condition.get("test")), str(condition.get("variable")).lower()): _list(
                    condition.get("values")
                )
                for condition in _dicts(item.get("condition"))
            },
            inverted=any(key in item for key in ("not_actions", "not_resources", "not_principals")),
        )
        for item in _dicts(body.get("statement"))
    ]


def from_json(text: str) -> list[Statement]:
    """Statements of a rendered policy, as a plan holds it."""
    out = []
    for item in _dicts(json.loads(text).get("Statement")):
        principal = item.get("Principal", {})
        named = principal if isinstance(principal, dict) else {"*": principal}
        out.append(
            Statement(
                allow=item.get("Effect") == "Allow",
                actions=_list(item.get("Action")),
                resources=_list(item.get("Resource")),
                principals=[(kind, name) for kind, names in named.items() for name in _list(names)],
                conditions={
                    (operator, key.lower()): _list(values)
                    for operator, pairs in (item.get("Condition") or {}).items()
                    for key, values in pairs.items()
                },
                inverted=any(key in item for key in ("NotAction", "NotResource", "NotPrincipal")),
            )
        )
    return out


def _wild(value: str) -> bool:
    return "*" in value or "?" in value


def _principal_problems(statement: Statement) -> Iterator[str]:
    for kind, name in statement.principals:
        if kind == "Federated":
            audience = statement.conditions.get(("StringEquals", f"{GITHUB}:aud"), [])
            subjects = statement.conditions.get(("StringEquals", f"{GITHUB}:sub"), [])
            if audience != ["sts.amazonaws.com"]:
                yield "a GitHub role needs the exact audience sts.amazonaws.com"
            if not subjects or not all(ENVIRONMENT_SUBJECT.match(s) for s in subjects):
                yield "a GitHub role needs an exact subject that names one environment"
        elif kind != "Service":
            yield f"principal {kind} {name}: only an AWS service or GitHub may be trusted"


def problems(statements: list[Statement], *, trust: bool = False) -> Iterator[str]:
    """Why these statements are refused. A Deny can only take rights away, so it passes."""
    for statement in statements:
        if not statement.allow:
            continue
        if statement.inverted:
            yield "an Allow with not_actions, not_resources or not_principals is refused"
        yield from _principal_problems(statement)
        for action in statement.actions:
            if _wild(action):
                yield f"action {action}: name each action"
            elif action in TRUST_ACTIONS:
                if not trust:
                    yield f"action {action}: a role may not take over another role"
            elif action.startswith("iam:") and action != "iam:PassRole":
                yield f"action {action}: only iam:PassRole is reviewed"
        if "iam:PassRole" in statement.actions:
            if any(_wild(resource) for resource in statement.resources):
                yield "iam:PassRole needs exact role names"
            if not statement.conditions.get(("StringEquals", "iam:passedtoservice")):
                yield "iam:PassRole needs a StringEquals condition on iam:PassedToService"
        if "*" in statement.resources:
            for action in sorted(set(statement.actions) - ANY_RESOURCE_ACTIONS):
                yield f"action {action}: may not apply to every resource"
