"""Deploy an immutable image to Docker Compose; restore the prior image on failure.

Uses only the standard library and Docker CLI (Windows, Linux and macOS).
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess


def deploy(image, target, project="inspection-agent", timeout=180, run=subprocess.run):
    if not re.fullmatch(r"ghcr\.io/[a-z0-9._/-]+:(?:[0-9a-f]{40})", image):
        raise ValueError("image must be ghcr.io/owner/name:<40 lowercase hex commit SHA>")
    target = Path(target).resolve()
    if not (target / ".env").is_file():
        raise ValueError("target must contain its private .env")
    compose = Path(__file__).resolve().parents[1] / "compose.deploy.yaml"
    env = dict(os.environ, INSPECTION_IMAGE=image, INSPECTION_TARGET=str(target))
    base = ["docker", "compose", "--project-name", project, "--project-directory", str(target),
            "--env-file", str(target / ".env"), "-f", str(compose)]

    def call(args, check=True):
        result = run(args, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
        if check and result.returncode:
            # Do not echo CLI output: Compose diagnostics can contain configuration secrets.
            raise RuntimeError("Docker command failed: " + " ".join(args[:3]))
        return result.stdout.strip()

    # Require an existing single instance: it provides a concrete rollback target.
    container = call(base + ["ps", "-aq", "app"])
    if not container or "\n" in container:
        raise RuntimeError("Expected one existing app container; bootstrap target before deployment")
    previous = call(["docker", "inspect", "--format", "{{.Image}}", container])
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", previous):
        raise RuntimeError("Could not determine rollback image ID")
    probe = "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/workbench/runtime',timeout=5).read().decode())"

    def require_idle():
        try:
            status = json.loads(call(["docker", "exec", container, "python", "-c", probe]))
            gates = [status["admission"][name] for name in ("chat", "sync_report")]
            gates.extend(gate for gate in (status["model"], status.get("rag")) if gate is not None)
            counts = [status["report_jobs_active_or_queued"]]
            counts.extend(gate[key] for gate in gates for key in ("active", "waiting"))
            if not all(type(value) is int and value >= 0 for value in counts):
                raise ValueError("Invalid counters")
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("Could not verify target idle; deployment refused") from exc
        if any(counts):
            raise RuntimeError("Target has active or queued work; retry deployment after it finishes")

    require_idle()
    call(base + ["pull", "app"])
    # Image downloads may be long: recheck immediately before changing the service.
    require_idle()
    try:
        call(base + ["up", "-d", "--no-deps", "--pull", "never", "--wait", "--wait-timeout", str(timeout), "app"])
    except RuntimeError as failure:
        env["INSPECTION_IMAGE"] = previous
        try:
            call(base + ["up", "-d", "--no-deps", "--pull", "never", "--wait", "--wait-timeout", str(timeout), "app"])
        except RuntimeError:
            raise RuntimeError("Deployment failed; rollback health check also failed. Inspect target locally.") from failure
        raise RuntimeError("Deployment failed; previous image restored and healthy") from failure
    return image


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--project", default="inspection-agent")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    try:
        deploy(args.image, args.target, args.project, args.timeout)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.exit(1, str(exc) + "\n")
    print("Deployment healthy: " + args.image)
