#!/usr/bin/env python3
# Purpose: extract an RPM without root and without cpio/bsdtar (rpm2cpio | cpio needs cpio).
# Params:  <rpm-file> <output-dir>
# Usage:   python3 tools/extract-rpm.py /tmp/bwrapdl/bubblewrap-0.12.0.rpm /tmp/bwrapdl/root
# Reads the "newc" (ASCII) cpio stream produced by rpm2cpio on stdin and writes the files out.
import os
import subprocess
import sys

if len(sys.argv) != 3:
    sys.exit(__doc__)

rpm, outdir = sys.argv[1], sys.argv[2]
data = subprocess.run(["rpm2cpio", rpm], capture_output=True, check=True).stdout

# Fedora's rpm pads names and file data to a 4-byte boundary, not the 2 bytes of plain newc.
ALIGN = 4
pad = lambda n: (-n) % ALIGN

pos = 0
done = 0
while pos + 110 <= len(data):
    if data[pos:pos + 6] != b"070701":
        break  # TRAILER!!! or garbage
    # newc header, 8-char hex fields: ino@6 mode@14 filesize@54 namesize@94, 110 bytes total
    def hexf(off):
        return int(data[pos + off:pos + off + 8], 16)
    mode = hexf(14)
    size = hexf(54)
    namelen = hexf(94)
    name_start = pos + 110
    name = data[name_start:name_start + namelen - 1].decode()  # strip NUL
    body = name_start + namelen
    body += pad(body)  # name is padded to the boundary
    body += pad(size)  # so is the file data
    if name == "TRAILER!!!":
        break
    if mode & 0o170000 == 0o040000:  # directory
        os.makedirs(os.path.join(outdir, name.lstrip("./")), exist_ok=True)
    elif mode & 0o170000 == 0o100000:  # regular file
        dst = os.path.join(outdir, name.lstrip("./"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(data[body:body + size])
        os.chmod(dst, mode & 0o7777)
        done += 1
    # symlinks/hardlinks/devices: skipped, not needed for a single binary
    pos = body + size
    pos += pad(pos)

print(f"extracted {done} files to {outdir}")
