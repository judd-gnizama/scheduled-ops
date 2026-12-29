#!/usr/bin/env python3
"""OCI Always Free capacity hunter - one launch attempt per run.

All OCI identifiers come from the environment (repository secrets) and are
never printed. Output is limited to generic status lines.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

ACTIVE_STATES = ("RUNNING", "STARTING", "PROVISIONING")
MAX_A1_OCPUS = 4
MAX_A1_MEMORY_GB = 24
MAX_MICRO = 2
UBUNTU = ("Canonical Ubuntu", "24.04")

TARGETS = {
    "a1-12": {"shape": "VM.Standard.A1.Flex", "ocpus": 2, "memory_gb": 12, "name": "homelab", "boot_gb": 100},
    "a1-6": {"shape": "VM.Standard.A1.Flex", "ocpus": 1, "memory_gb": 6, "name": "homelab", "boot_gb": 100},
    "micro": {"shape": "VM.Standard.E2.1.Micro", "ocpus": 0, "memory_gb": 1, "name": "partybox-server", "boot_gb": 0},
}


def emit(status):
    print("status: " + status, flush=True)


def is_active(state):
    return (state or "").upper() in ACTIVE_STATES


def active_instances(instances):
    return [i for i in instances if is_active(getattr(i, "lifecycle_state", None))]


def find_running(key, instances):
    """The target's own instance, if it is already active."""
    t = TARGETS[key]
    for inst in active_instances(instances):
        if getattr(inst, "display_name", None) == t["name"] and getattr(inst, "shape", None) == t["shape"]:
            return inst
    return None


def always_free_check(key, instances):
    """Return (ok, reason). Mirrors the Always Free guards of hunter-lib.ps1."""
    t = TARGETS[key]
    live = active_instances(instances)
    if t["shape"] == "VM.Standard.A1.Flex":
        used_ocpus = 0.0
        used_mem = 0.0
        for inst in live:
            if getattr(inst, "shape", None) != "VM.Standard.A1.Flex":
                continue
            sc = getattr(inst, "shape_config", None)
            if sc:
                used_ocpus += float(getattr(sc, "ocpus", 0) or 0)
                used_mem += float(getattr(sc, "memory_in_gbs", 0) or 0)
        if used_ocpus + t["ocpus"] > MAX_A1_OCPUS or used_mem + t["memory_gb"] > MAX_A1_MEMORY_GB:
            return False, "a1-allowance"
        return True, ""
    used_micro = sum(1 for i in live if getattr(i, "shape", None) == "VM.Standard.E2.1.Micro")
    if used_micro >= MAX_MICRO:
        return False, "micro-allowance"
    return True, ""


def classify_error(status=None, code="", message=""):
    """Map an OCI error to: capacity | rate | fatal | transient."""
    code = code or ""
    text = (code + " " + (message or "")).lower()
    if "out of capacity" in text or "out of host capacity" in text:
        return "capacity"
    if status == 429 or "toomanyrequests" in code.lower() or "too many requests" in text:
        return "rate"
    if status in (401, 403, 404) or re.search(
        r"notauthenticated|notauthorized|authorizationfailed|invalidparameter", text
    ):
        return "fatal"
    return "transient"


def set_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{key}={value}\n")


def notify(text):
    url = (os.environ.get("NOTIFY_WEBHOOK") or "").strip()
    if not url:
        return
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({"content": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass  # a notification failure must never fail the run


def _public_ip(compute, instance_id):
    try:
        for vnic in compute.list_vnics(instance_id=instance_id).data:
            ip = getattr(vnic, "public_ip", None)
            if ip:
                return ip
    except Exception:
        pass
    return "?"


def _fail(kind, message=""):
    emit(kind)
    if message:
        print(message, flush=True)
    return 1 if kind == "fatal" else 0


def launch_details(oci, target_key, subnet_id, image_id, ssh_public_key, availability_domain, compartment_id):
    """Build the LaunchInstanceDetails for a target."""
    t = TARGETS[target_key]
    source_kwargs = {"image_id": image_id}
    if t["boot_gb"]:
        source_kwargs["boot_volume_size_in_gbs"] = t["boot_gb"]
    kwargs = dict(
        availability_domain=availability_domain,
        compartment_id=compartment_id,
        shape=t["shape"],
        display_name=t["name"],
        source_details=oci.core.models.InstanceSourceViaImageDetails(**source_kwargs),
        create_vnic_details=oci.core.models.CreateVnicDetails(subnet_id=subnet_id, assign_public_ip=True),
        metadata={"ssh_authorized_keys": ssh_public_key.strip()},
    )
    if t["shape"] == "VM.Standard.A1.Flex":
        kwargs["shape_config"] = oci.core.models.LaunchInstanceShapeConfigDetails(
            ocpus=float(t["ocpus"]), memory_in_gbs=float(t["memory_gb"])
        )
    return oci.core.models.LaunchInstanceDetails(**kwargs)


def main():
    import oci  # imported lazily so the pure helpers are testable without the SDK

    target_key = (os.environ.get("TARGET") or "micro").strip()
    if target_key not in TARGETS:
        return _fail("fatal", "unknown target")
    t = TARGETS[target_key]

    cfg = {
        "user": os.environ["OCI_USER"],
        "fingerprint": os.environ["OCI_FINGERPRINT"],
        "tenancy": os.environ["OCI_TENANCY"],
        "region": os.environ["OCI_REGION"],
        "key_content": os.environ["OCI_KEY"],
    }
    tenancy = cfg["tenancy"]
    retry = oci.retry.NoneRetryStrategy()
    compute = oci.core.ComputeClient(cfg, retry_strategy=retry)
    network = oci.core.VirtualNetworkClient(cfg, retry_strategy=retry)

    try:
        instances = oci.pagination.list_call_get_all_results(
            compute.list_instances, compartment_id=tenancy
        ).data
    except oci.exceptions.ServiceError as exc:
        return _fail(classify_error(getattr(exc, "status", None), exc.code or "", exc.message or ""))
    except Exception:
        return _fail("transient")

    running = find_running(target_key, instances)
    if running:
        ip = _public_ip(compute, running.id)
        emit("already-running")
        set_output("done", "true")
        notify(f"OCI hunter: {target_key} already running ({ip})")
        return 0

    ok, reason = always_free_check(target_key, instances)
    if not ok:
        emit("blocked: " + reason)
        return 0

    try:
        subnets = oci.pagination.list_call_get_all_results(
            network.list_subnets, compartment_id=tenancy, vcn_id=os.environ["OCI_VCN"]
        ).data
        wanted_subnet = os.environ.get("OCI_SUBNET_NAME", "public-subnet-homelab")
        subnet = next(s for s in subnets if s.display_name == wanted_subnet)
    except StopIteration:
        return _fail("fatal", "subnet not found")
    except oci.exceptions.ServiceError as exc:
        return _fail(classify_error(getattr(exc, "status", None), exc.code or "", exc.message or ""))
    except Exception:
        return _fail("transient")

    try:
        images = compute.list_images(
            compartment_id=tenancy,
            operating_system=UBUNTU[0],
            operating_system_version=UBUNTU[1],
            shape=t["shape"],
            sort_by="TIMECREATED",
            sort_order="DESC",
            limit=1,
        ).data
        if not images:
            return _fail("fatal", "image not found")
    except oci.exceptions.ServiceError as exc:
        return _fail(classify_error(getattr(exc, "status", None), exc.code or "", exc.message or ""))
    except Exception:
        return _fail("transient")

    details = launch_details(
        oci,
        target_key,
        subnet.id,
        images[0].id,
        os.environ["OCI_SSH_PUBLIC_KEY"],
        os.environ["OCI_AD"],
        tenancy,
    )

    try:
        response = compute.launch_instance(details)
    except oci.exceptions.ServiceError as exc:
        kind = classify_error(getattr(exc, "status", None), exc.code or "", exc.message or "")
        if kind == "fatal":
            return _fail("fatal")
        return _fail(kind)
    except Exception:
        return _fail("transient")

    instance_id = response.data.id
    state = ""
    for _ in range(30):
        time.sleep(10)
        try:
            state = compute.get_instance(instance_id).data.lifecycle_state
        except Exception:
            continue
        if state == "RUNNING":
            break
    ip = _public_ip(compute, instance_id)
    emit("launched")
    set_output("done", "true")
    notify(f"OCI hunter: {target_key} launched ({state}) IP {ip} OCID {instance_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
