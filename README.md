# EnvImage

Packaging `pixi` environments in a similar way `AppImage` do.

# Usage

```bash
./pixi_pack_pipeline.py all pixi.toml
```

```bash
usage: pixi_pack_pipeline.py [-h] {pack,unpack,squash,launcher,all} ...

Pixi-pack → SquashFS → self-mounting launcher

positional arguments:
  {pack,unpack,squash,launcher,all}
    pack                pixi pack → tar + channel dir
    unpack              pixi unpack → installed prefix
    squash              prefix → SquashFS image
    launcher            SquashFS → self-mounting script
    all                 pack → unpack → squash → launcher

options:
  -h, --help            show this help message and exit
```

# Requirements
To build:
* `pixi`
* `pixi pack`
* `mksquashfs`
To run:
* `squashfuse` 

# Example output
```bash
./pixi_pack_pipeline.py all pixi.toml 
📦  Running pixi pack → /tmp/pixi-env/pixi-env.tar
➤ pixi pack --environment default --output-file /tmp/pixi-env/pixi-env.tar pixi.toml
⏳ Downloading 169 packages...
📦 Created pack at /tmp/pixi-env/pixi-env.tar with size 99.24 MiB.
📂  Extracting /tmp/pixi-env/pixi-env.tar → /tmp/pixi-env/channel_root
🔧  Running pixi unpack …
➤ pixi unpack /tmp/pixi-env/pixi-env.tar --output-directory /tmp/pixi-env --env-name ro-env --shell bash
⏳ Extracting and installing 169 packages to /tmp/.tmpBvG5l5/cache...
💫 Finished unpacking to /tmp/pixi-env.
🧹  Removed 196 __pycache__ dirs
➤ mksquashfs /tmp/pixi-env/ro-env /tmp/pixi-env/pixi-env.squashfs -noappend -comp zstd -processors 22 -Xcompression-level 19
Parallel mksquashfs: Using 22 processors
Creating 4.0 filesystem on /tmp/pixi-env/pixi-env.squashfs, block size 131072.
[===================================================================================|] 18551/18551 100%

Exportable Squashfs 4.0 filesystem, zstd compressed, data block size 131072
        compressed data, compressed metadata, compressed fragments,
        compressed xattrs, compressed ids
        duplicates are removed
Filesystem size 107902.72 Kbytes (105.37 Mbytes)
        28.88% of uncompressed filesystem size (373589.32 Kbytes)
Inode table size 145668 bytes (142.25 Kbytes)
        22.92% of uncompressed inode table size (635603 bytes)
Directory table size 185709 bytes (181.36 Kbytes)
        37.80% of uncompressed directory table size (491335 bytes)
...
🚀  Launcher written to /home/sam/robot_pixi/pixi-env.sh
sam@laptop-sam:~/robot_pixi$ ./pixi-env.sh 
🔧  Mounting SquashFS image …
✅  Mount ready, took 0s
🛠️  Now you are in the environment!
sam@laptop-sam:~/robot_pixi$ ls -lah pixi-env.sh 
-rwxr-xr-x 1 sam sam 106M Aug  2 20:02 pixi-env.sh
sam@laptop-sam:~/robot_pixi$ ros2 topic list
/parameter_events
/rosout
sam@laptop-sam:~/robot_pixi$ whereis ros2
ros2: /tmp/pixi-env/ro-env/bin/ros2
```

# TODO

[] Improve the docs/code.
[] Embed `squashfuse` into the self-contained binary.
[] Figure out how to address `pixi unpack` not wanting to [proceed with a platform different](https://github.com/Quantco/pixi-pack/issues/203) than the one provided.
[] Create some examples.