"""Modular CLI to list, build, or delete E2B Sandbox templates for Auto-Clipper.

Usage examples:
  .venv/bin/python -m app.tools.clipper.compute.e2b_template.manage_template list
  .venv/bin/python -m app.tools.clipper.compute.e2b_template.manage_template build --alias auto-clipper-worker
  .venv/bin/python -m app.tools.clipper.compute.e2b_template.manage_template delete auto-clipper-worker
"""

from __future__ import annotations

import argparse
from pathlib import Path

from e2b import Sandbox, Template, default_build_logger

from app.platform.config import get_settings

DEFAULT_DOCKERFILE = Path(__file__).resolve().parent / "Dockerfile"


def cmd_list(api_key: str) -> None:
    paginator = Template.list(api_key=api_key)
    items = paginator.next_items() if hasattr(paginator, "next_items") else list(paginator)
    print(f"Found {len(items)} custom E2B template(s):")
    for item in items:
        t_id = getattr(item, "template_id", getattr(item, "id", "?"))
        aliases = getattr(item, "aliases", getattr(item, "name", ""))
        cpu = getattr(item, "cpu_count", "?")
        mem = getattr(item, "memory_mb", "?")
        print(f"  - ID: {t_id} | aliases: {aliases} | CPU: {cpu} vCPU | RAM: {mem} MB")


def cmd_build(
    api_key: str,
    alias: str,
    dockerfile_path: Path,
    cpu_count: int,
    memory_mb: int,
) -> str:
    if not dockerfile_path.is_file():
        raise FileNotFoundError(f"Dockerfile not found: {dockerfile_path}")
    content = dockerfile_path.read_text(encoding="utf-8")
    builder = Template().from_dockerfile(content)
    print(
        f"Building E2B template '{alias}' ({cpu_count} vCPU / {memory_mb} MB RAM) from {dockerfile_path}..."
    )
    info = Template.build(
        builder,
        alias=alias,
        cpu_count=cpu_count,
        memory_mb=memory_mb,
        api_key=api_key,
        on_build_logs=default_build_logger(),
    )
    t_id = getattr(info, "template_id", getattr(info, "id", alias))
    print(f"Build succeeded! Template alias='{alias}', template_id='{t_id}'")
    return str(t_id)


def cmd_delete(api_key: str, name_or_id: str) -> None:
    ok = Template.delete(name_or_id, api_key=api_key)
    print(f"Deleted template '{name_or_id}': {ok}")


def cmd_verify(api_key: str, template_id: str) -> None:
    print(f"Spawning verification sandbox from template '{template_id}'...")
    sbx = Sandbox.create(template=template_id, api_key=api_key, timeout=120)
    try:
        res = sbx.commands.run(
            "ffmpeg -version | head -n 1 && "
            "node --version && "
            "yt-dlp --version && "
            "python3 -c \"import cv2, boto3, pydantic, pydantic_settings; print('OpenCV:', cv2.__version__)\" && "
            "fc-list : family | grep -i noto | head -n 3 && "
            "ls -lh /opt/autoclipper/models/face_detection_yunet_2023mar.onnx"
        )
        print("Verification output:\n" + res.stdout.strip())
        if res.exit_code != 0:
            raise RuntimeError(f"Verification command failed: {res.stderr}")
    finally:
        sbx.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage modular E2B Sandbox templates")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("list", help="List custom templates in E2B account")

    p_build = sub.add_parser("build", help="Build or update an E2B template from Dockerfile")
    p_build.add_argument("--alias", default="auto-clipper-worker", help="Template alias name")
    p_build.add_argument("--dockerfile", type=Path, default=DEFAULT_DOCKERFILE)
    p_build.add_argument("--cpu", type=int, default=4, help="vCPU count per sandbox (default: 4)")
    p_build.add_argument("--memory-mb", type=int, default=4096, help="RAM in MB (default: 4096)")
    p_build.add_argument("--verify", action="store_true", help="Verify tools inside a live sandbox after build")

    p_del = sub.add_parser("delete", help="Delete an E2B template by alias or ID")
    p_del.add_argument("target", help="Template alias or template_id to delete")

    p_ver = sub.add_parser("verify", help="Verify an existing E2B template by alias or ID")
    p_ver.add_argument("target", help="Template alias or template_id to verify")

    args = parser.parse_args()
    cfg = get_settings()
    if not cfg.e2b_api_key.strip():
        raise RuntimeError("E2B_API_KEY is empty in .env")

    if args.action == "list":
        cmd_list(cfg.e2b_api_key)
    elif args.action == "build":
        t_id = cmd_build(
            cfg.e2b_api_key,
            alias=args.alias,
            dockerfile_path=args.dockerfile,
            cpu_count=args.cpu,
            memory_mb=args.memory_mb,
        )
        if args.verify:
            cmd_verify(cfg.e2b_api_key, t_id)
    elif args.action == "delete":
        cmd_delete(cfg.e2b_api_key, args.target)
    elif args.action == "verify":
        cmd_verify(cfg.e2b_api_key, args.target)


if __name__ == "__main__":
    main()
