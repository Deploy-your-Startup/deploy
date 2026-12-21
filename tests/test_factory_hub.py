"""Evaluate the owner and namespace gates using the actual Ansible expressions."""
import json

import pytest
from ansible.template import trust_as_template

from test_role_safety import load, templar


def allowed(namespaces, **overrides):
    host = "factory-master-0"
    inventory = {"items": [{"metadata": {"name": name}} for name in namespaces]}
    values = dict(factory_hub_dedicated=True, network_mode="private", ansible_play_hosts_all=[host],
                  inventory_hostname=host, factory_hub_host=host, factory_hub_apply=True,
                  factory_hub_inventory={"stdout": json.dumps(inventory)})
    values.update(overrides)
    for task in load("roles/factory-hub/tasks/main.yml"):
        if guard := task.get("ansible.builtin.assert"):
            for key, value in task.get("vars", {}).items():
                values[key] = templar(values).template(trust_as_template(value)) if isinstance(value, str) else value
            for expression in guard["that"]:
                if not templar(values).evaluate_expression(trust_as_template(expression)):
                    return False
    return True


@pytest.mark.parametrize("names", [[], ["kube-system"], ["factory-hub", "factory-runners"]])
def test_dedicated_hub(names):
    assert allowed(names)


@pytest.mark.parametrize("override", [
    {"network_mode": "public"}, {"factory_hub_dedicated": False}, {"factory_hub_apply": False},
    {"ansible_play_hosts_all": ["factory-master-0", "other"]}, {"ansible_host": "other"},
    {"factory_hub_host": "other"},
])
def test_reject_unselected_host(override):
    assert not allowed([], **override)


def test_refuse_shared_namespaces_or_orphan_runners():
    assert not allowed(["factory-hub", "other"])
    assert not allowed(["factory-runners"])
