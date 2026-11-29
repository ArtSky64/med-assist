"""Consistent offline Docker volume backups. Run on the Docker host with Python."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

SERVICES = {"postgres": ("postgres-data", "/var/lib/postgresql/data"),
            "minio": ("minio-data", "/data")}
HELPER = "pgvector/pgvector:pg16"


def docker(*args):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True,
    ).stdout.strip()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def backup(project, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    compose = ("compose", "-p", project)
    running = docker(*compose, "ps", "--services", "--status", "running").splitlines()
    resume = [service for service in ("postgres", "minio", "backend") if service in running]
    manifest = {"format": 1, "project": project, "services": {}, "complete": False}
    try:
        # Shut down the writer first, then both stores for a consistent physical snapshot.
        docker(*compose, "stop", "backend")
        docker(*compose, "stop", "postgres", "minio")
        for service, (volume_name, destination) in SERVICES.items():
            container = docker(*compose, "ps", "-a", "-q", service)
            info = json.loads(docker("inspect", container))[0]
            mount = next(item for item in info["Mounts"] if item["Destination"] == destination)
            if mount["Type"] != "volume":
                raise ValueError("Backup supports the named volumes from compose.yaml")
            filename = f"{service}.tar"
            docker(
                "run", "--rm", "--network", "none", "--user", "0:0",
                "--mount", f"type=volume,src={mount['Name']},dst=/source,readonly",
                "--mount", f"type=bind,src={directory.resolve()},dst=/backup",
                HELPER, "tar", "--numeric-owner", "-cpf", f"/backup/{filename}",
                "-C", "/source", ".",
            )
            path = directory / filename
            os.chmod(path, 0o600)
            manifest["services"][service] = {
                "file": filename, "sha256": digest(path), "volume": volume_name,
                "image": info["Config"]["Image"],
            }
        manifest["complete"] = True
        path = directory / "manifest.json"
        path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
    finally:
        if resume:
            docker(*compose, "start", *resume)
    print("Backup completed. Both volumes and SHA-256 manifest are saved.")


def verify(directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != 1 or manifest.get("complete") is not True:
        raise ValueError("Incomplete or unsupported backup")
    if set(manifest["services"]) != set(SERVICES):
        raise ValueError("Both storage archives are required")
    for service in SERVICES:
        entry = manifest["services"][service]
        if entry["file"] != f"{service}.tar" or digest(directory / entry["file"]) != entry["sha256"]:
            raise ValueError("Backup checksum mismatch")
    return manifest


def restore(project, directory):
    verify(directory)
    if docker("ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}"):
        raise ValueError("Restore requires a new Docker Compose project")
    existing = docker("volume", "ls", "--format", "{{.Name}}").splitlines()
    volumes = {service: f"{project}_{name}" for service, (name, _) in SERVICES.items()}
    if any(name in existing for name in volumes.values()):
        raise ValueError("Target volumes already exist. Choose a new project name.")
    for service, name in volumes.items():
        docker("volume", "create", "--label", f"com.docker.compose.project={project}",
               "--label", f"com.docker.compose.volume={SERVICES[service][0]}", name)
        docker(
            "run", "--rm", "--network", "none", "--user", "0:0",
            "--mount", f"type=volume,src={name},dst=/restore",
            "--mount", f"type=bind,src={directory.resolve()},dst=/backup,readonly",
            HELPER, "tar", "--numeric-owner", "-xpf", f"/backup/{service}.tar",
            "-C", "/restore",
        )
    print("Restored into new volumes. Start the target project using the original credentials.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "verify", "restore"])
    parser.add_argument("--project", default="axelerator")
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project):
        parser.error("Use a lowercase Docker Compose project name")
    try:
        if args.operation == "backup":
            backup(args.project, args.directory)
        elif args.operation == "restore":
            restore(args.project, args.directory)
        else:
            verify(args.directory)
            print("Both backup checksums match.")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        parser.exit(1, "Operation failed. Check Docker, project name and backup integrity.\n")


if __name__ == "__main__":
    main()
