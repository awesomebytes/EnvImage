#!/usr/bin/env python3
"""
pixi_pack_pipeline.py
=====================
Create a self-mounting, self-activating executable for a pixi workspace.

Steps
-----
• pack    : pixi pack       → environment.tar
• unpack  : pixi unpack     → ready prefix  (env/)
• squash  : env/            → SquashFS image
• launcher: SquashFS        → environment.sh
• all     : pack → unpack → squash → launcher

External tools
--------------
* pixi              (provides `pixi pack` and `pixi unpack`)
* mksquashfs        (squashfs-tools or squashfs-tools-ng)
* squashfuse  --OR-- root privileges for losetup+mount
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# ═════════════════════════════════════════════════════════════ helpers


def run(cmd: list[str], **kw) -> None:
    """Run a subprocess, echoing the command and raising on failure."""
    print("➤", " ".join(cmd))
    subprocess.run(cmd, check=True, **kw)


def ensure_tool(name: str) -> None:
    """Die early if a required external tool is missing."""
    if shutil.which(name) is None:
        sys.exit(f"❌  Required tool '{name}' not found in PATH.")


def prune_pycache(path: Path) -> None:
    """Delete all __pycache__ directories under *path*."""
    removed = 0
    for p in path.rglob("__pycache__"):
        shutil.rmtree(p)
        removed += 1
    if removed:
        print(f"🧹  Removed {removed} __pycache__ dirs")


# ═════════════════════════════════════════════════════ stage - pack


def stage_pack(args: argparse.Namespace) -> tuple[Path, Path]:
    """
    1. `pixi pack` → tarball
    2. Untar into a “channel_root” (editable prefix)
    Returns (tar_path, channel_root_dir)
    """
    ensure_tool("pixi")

    base_path = Path(args.deploy_base_path).expanduser() / args.env_name
    base_path.mkdir(parents=True, exist_ok=True)

    # Honour user-supplied paths (otherwise decide ourselves)
    out_tar = (
        Path(args.tar).expanduser().resolve()
        if args.tar
        else base_path / f"{args.env_name}.tar"
    )
    channel_root = (
        Path(args.extract_dir).expanduser().resolve()
        if args.extract_dir
        else base_path / "channel_root"
    )
    channel_root.mkdir(parents=True, exist_ok=True)

    print(f"📦  Running pixi pack → {out_tar}")
    cmd = [
        "pixi",
        "pack",
        "--environment",
        args.environment,
        "--output-file",
        str(out_tar),
        args.manifest,
    ]
    if args.platform:
        cmd += ["--platform", args.platform]
    if args.use_cache:
        cmd += ["--use-cache", args.use_cache]
    run(cmd)

    print(f"📂  Extracting {out_tar} → {channel_root}")
    with tarfile.open(out_tar, "r") as tf:
        tf.extractall(channel_root)

    if args.prune_pycache:
        prune_pycache(channel_root)

    return out_tar, channel_root


# ═══════════════════════════════════════════════════ stage - unpack


def stage_unpack(args: argparse.Namespace) -> Path:
    """
    `pixi unpack` the tarball into an installed prefix (ro-env).
    Returns prefix_dir.
    """
    ensure_tool("pixi")

    prefix_base = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else Path(args.deploy_base_path).expanduser() / args.env_name
    )
    prefix_base.mkdir(parents=True, exist_ok=True)

    print("🔧  Running pixi unpack …")
    run(
        [
            "pixi",
            "unpack",
            str(args.tar),
            "--output-directory",
            str(prefix_base),
            "--env-name",
            "ro-env",
            "--shell",
            "bash",
        ]
    )

    prefix_dir = prefix_base / "ro-env"

    # Move activate.sh into ro-env so launcher finds it
    act_src = prefix_base / "activate.sh"
    if act_src.exists():
        act_src.replace(prefix_dir / "activate.sh")

    if args.prune_pycache:
        prune_pycache(prefix_dir)

    return prefix_dir


# ═══════════════════════════════════════════════════ stage - squash


def stage_squash(args: argparse.Namespace) -> Path:
    """
    Squash the installed prefix into a SquashFS image.
    Returns image path.
    """
    ensure_tool("mksquashfs")

    prefix_dir = (
        Path(args.prefix_dir).expanduser().resolve()
        if args.prefix_dir
        else Path(args.deploy_base_path).expanduser() / args.env_name / "ro-env"
    )
    if not prefix_dir.is_dir():
        sys.exit(f"❌  Prefix dir not found: {prefix_dir}")

    out_img = (
        Path(args.squash).expanduser().resolve()
        if args.squash
        else prefix_dir.parent / f"{args.env_name}.squashfs"
    )
    if out_img.exists():
        sys.exit(f"❌  Output {out_img} already exists.")

    cmd = [
        "mksquashfs",
        str(prefix_dir),
        str(out_img),
        "-noappend",
        "-comp",
        args.compression,
        "-processors",
        str(args.threads),
    ]
    if args.compression in {"zstd", "xz", "lzma"}:
        cmd += ["-Xcompression-level", str(args.level)]
    run(cmd)

    return out_img


# ══════════════════════════════════════════════════ stage - launcher
HEADER_TEMPLATE = r"""\
#!/usr/bin/env bash
# Auto-generated by pixi_pack_pipeline.py
set -euo pipefail
PAYLOAD_OFFSET={offset}
PAYLOAD_SIZE={size}
BASE_PATH="{deploy_base_path}/{env_name}"
SELF="$0"
MNTDIR="$BASE_PATH/ro-env"
WRITEDIR="$BASE_PATH/rw-env"
mkdir -p "$MNTDIR" "$WRITEDIR"

cleanup() {{
  fusermount -u "$MNTDIR" 2>/dev/null || umount "$MNTDIR" 2>/dev/null || true
}}
trap cleanup EXIT INT TERM

mount_image() {{
  echo "🔧  Mounting SquashFS image …"
  local start_time=$(date +%s)
  if command -v squashfuse >/dev/null; then
      squashfuse -o offset=$PAYLOAD_OFFSET "$SELF" "$MNTDIR" &
      SQUASHFUSE_PID=$!
      for i in {{1..100}}; do
          if [ -e "$MNTDIR/activate.sh" ]; then
              break
          fi
          sleep 0.1
      done
      local end_time=$(date +%s)
      local elapsed=$((end_time - start_time))
      if [ ! -e "$MNTDIR/activate.sh" ]; then
          echo "❌  Mount did not become ready in time." >&2
          exit 1
      fi
      echo "✅  Mount ready, took ${{elapsed}}s"
  elif command -v losetup >/dev/null; then
      LOOP=$(sudo losetup --find --offset $PAYLOAD_OFFSET --sizelimit $PAYLOAD_SIZE --show "$SELF")
      sudo mount -r -t squashfs "$LOOP" "$MNTDIR"
      echo "✅  Mount ready (losetup+mount)"
  else
      echo "❌  Need squashfuse (rootless) or losetup+mount (root)." >&2
      exit 1
  fi
}}
mount_image

cat > "$WRITEDIR/run-env.sh" <<'EOF'
#!/usr/bin/env bash
source "$MNTDIR/activate.sh"
exec "${{SHELL:-/bin/bash}}" "$@"
EOF
chmod +x "$WRITEDIR/run-env.sh"
echo "🔗  Extra shells: $WRITEDIR/run-env.sh"

set +u
source "$MNTDIR/activate.sh"
set -u
echo "🛠️  Now you are in the environment!"
exec "${{SHELL:-/bin/bash}}" -i
# -------- binary payload starts at PAYLOAD_OFFSET ----------
"""


def build_header(img_size: int, env_name: str, deploy_base_path: str) -> bytes:
    """Generate a launcher header whose length is self-consistent."""
    hdr = HEADER_TEMPLATE.format(
        offset=0, size=img_size, env_name=env_name, deploy_base_path=deploy_base_path
    )
    prev = -1
    while len(hdr.encode()) != prev:
        prev = len(hdr.encode())
        hdr = HEADER_TEMPLATE.format(
            offset=prev,
            size=img_size,
            env_name=env_name,
            deploy_base_path=deploy_base_path,
        )
    return hdr.encode()


def stage_launcher(args: argparse.Namespace) -> Path:
    """
    Embed the SquashFS image behind a bash header, producing a self-mounting script.
    Returns the script path.
    """
    img_path = Path(args.squash).expanduser().resolve()
    out_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else img_path.with_suffix(".sh")
    )

    header = build_header(img_path.stat().st_size, args.env_name, args.deploy_base_path)

    with open(out_path, "wb") as f_out, open(img_path, "rb") as f_img:
        f_out.write(header)
        shutil.copyfileobj(f_img, f_out)
    os.chmod(out_path, 0o755)

    print(f"🚀  Launcher written to {out_path}")
    return out_path


# ═════════════════════════════════════════════════════ argparse


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Pixi-pack → SquashFS → self-mounting launcher"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--env-name", default="pixi-env")
        sp.add_argument("--deploy-base-path", default="/tmp")

    # pack
    sp = sub.add_parser("pack", help="pixi pack → tar + channel dir")
    sp.add_argument("manifest")
    sp.add_argument("--environment", "-e", default="default")
    sp.add_argument("--platform", "-p")
    sp.add_argument("--tar")
    sp.add_argument("--extract-dir")
    sp.add_argument("--prune-pycache", action="store_true")
    sp.add_argument("--use-cache")
    add_common(sp)

    # unpack
    su = sub.add_parser("unpack", help="pixi unpack → installed prefix")
    su.add_argument("--tar", required=True)
    su.add_argument("--output-dir")
    su.add_argument("--prune-pycache", action="store_true")
    add_common(su)

    # squash
    ss = sub.add_parser("squash", help="prefix → SquashFS image")
    ss.add_argument("--prefix-dir", required=True)
    ss.add_argument("--squash")
    ss.add_argument(
        "--compression",
        "-c",
        default="zstd",
        choices=["zstd", "xz", "gzip", "lz4", "lzma", "lzo"],
    )
    ss.add_argument("--level", "-l", type=int, default=19)
    ss.add_argument("--threads", "-j", type=int, default=os.cpu_count() or 4)
    add_common(ss)

    # launcher
    sl = sub.add_parser("launcher", help="SquashFS → self-mounting script")
    sl.add_argument("--squash", required=True)
    sl.add_argument("--output")
    add_common(sl)

    # all
    sa = sub.add_parser("all", help="pack → unpack → squash → launcher")
    sa.add_argument("manifest")
    sa.add_argument("--environment", "-e", default="default")
    sa.add_argument("--platform", "-p")
    sa.add_argument("--work-dir")
    sa.add_argument("--output-dir", default=os.getcwd())
    sa.add_argument("--no-prune", action="store_true")
    sa.add_argument("--use-cache")
    sa.add_argument("--cleanup", action="store_true")
    add_common(sa)

    return p


# ═════════════════════════════════════════════════════════════ main


def main() -> None:
    args = build_parser().parse_args()

    if args.cmd == "pack":
        stage_pack(args)

    elif args.cmd == "unpack":
        stage_unpack(args)

    elif args.cmd == "squash":
        stage_squash(args)

    elif args.cmd == "launcher":
        stage_launcher(args)

    elif args.cmd == "all":
        env_name = args.env_name

        # 1. pack
        tar_path, _ = stage_pack(
            argparse.Namespace(
                manifest=args.manifest,
                environment=args.environment,
                platform=args.platform,
                tar=None,
                extract_dir=None,
                prune_pycache=not args.no_prune,
                use_cache=args.use_cache,
                env_name=env_name,
                deploy_base_path=args.deploy_base_path,
            )
        )

        # 2. unpack
        prefix_dir = stage_unpack(
            argparse.Namespace(
                tar=str(tar_path),
                output_dir=None,
                env_name=env_name,
                prune_pycache=not args.no_prune,
                deploy_base_path=args.deploy_base_path,
            )
        )

        # 3. squash
        img_path = stage_squash(
            argparse.Namespace(
                prefix_dir=str(prefix_dir),
                squash=None,
                compression="zstd",
                level=19,
                threads=os.cpu_count() or 4,
                env_name=env_name,
                deploy_base_path=args.deploy_base_path,
            )
        )

        # 4. launcher
        stage_launcher(
            argparse.Namespace(
                squash=str(img_path),
                output=str(
                    Path(args.output_dir).expanduser() / f"{env_name}.sh"
                ),
                env_name=env_name,
                deploy_base_path=args.deploy_base_path,
            )
        )

        # optional cleanup of work-dir if we created a temp one
        if args.cleanup and args.work_dir is None:
            work_root = prefix_dir.parent  # /tmp/<env>
            if work_root.exists():
                print(f"🧹  Cleaning up work directory: {work_root}")
                shutil.rmtree(work_root, ignore_errors=True)

    else:
        raise RuntimeError("Unknown command")


if __name__ == "__main__":
    main()
