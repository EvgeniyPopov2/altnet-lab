"""Supply raw test frames at the FFmpeg input on runners without a V4L2 kernel.

Runs in a private mount namespace. The installed AltNet binaries and Python
modules are byte-identical. The marker appears only on explicit camera start.
"""
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile


def mount(*args):
    subprocess.run(["mount",*map(str,args)],check=True)


def run():
    assert os.geteuid()==0
    assert os.readlink("/proc/self/ns/mnt")!=os.readlink("/proc/1/ns/mnt")
    user=os.environ["SUDO_USER"]
    assert pwd.getpwnam(user).pw_uid>0
    device=Path("/dev/video43")
    os.mknod(device,stat.S_IFCHR|0o444,os.makedev(1,3))
    try:
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)
            root.chmod(0o755)
            original=root/"sysclass"
            original.mkdir()
            sysclass=Path("/sys/class")
            mount("--bind",sysclass,original)
            mount("-t","tmpfs","-o","mode=755,nosuid,nodev,noexec","tmpfs",sysclass)
            for path in original.iterdir():
                if path.name!="video4linux":
                    (sysclass/path.name).symlink_to(path)
            camera=sysclass/"video4linux/video43"
            camera.mkdir(parents=True)
            (camera/"name").write_text("AltNet external fixture\n")
            real=root/"ffmpeg"
            real.touch()
            mount("--bind","/usr/bin/ffmpeg",real)
            wrapper=root/"input"
            wrapper.write_text("""#!/usr/bin/python3 -I
import os,sys
args=sys.argv[1:]
if args[:7]==['-nostdin','-loglevel','error','-f','video4linux2','-i','/dev/video43']:
    args=['-nostdin','-loglevel','error','-re','-f','lavfi','-i','testsrc2=size=320x180:rate=12,drawbox=x=0:y=0:w=64:h=64:color=blue:t=fill']+args[7:]
real=%r
os.execv(real,[real,*args])
""" % str(real))
            wrapper.chmod(0o755)
            mount("--bind",wrapper,"/usr/bin/ffmpeg")
            try:
                return subprocess.call(["sudo","-n","-H","-u",user,"--preserve-env=QA_TRANSFER,GITHUB_STEP_SUMMARY",
                                       "/usr/bin/python3","-IBu",str(Path(__file__).with_name("external-air-av.py")),"input-ready"])
            finally:
                for dest in ("/usr/bin/ffmpeg",real,sysclass,original):
                    subprocess.run(["umount",str(dest)],check=True)
    finally:
        device.unlink()


if __name__=="__main__":
    sys.exit(run())
