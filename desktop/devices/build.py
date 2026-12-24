"""Build the fixed local device helper using system .NET Framework and WinRT."""
import os
from pathlib import Path
import subprocess
import sys


def build(dest):
    system = Path(os.environ["SystemRoot"])
    net = system / "Microsoft.NET/Framework64/v4.0.30319"
    meta = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10/UnionMetadata"
    sdk = sorted(meta.glob("10.0.*/Windows.winmd"))
    if not sdk:
        raise ValueError("Установите Windows SDK 10.0.26100")
    libs = [net / "System.Threading.Tasks.dll", net / "System.Runtime.Extensions.dll", net / "System.Collections.dll",net / "System.Runtime.WindowsRuntime.dll", net / "System.Runtime.dll",
            net / "System.Runtime.InteropServices.WindowsRuntime.dll"]
    refs = ["/reference:" + str(p) for p in [*libs, sdk[-1]] if p.exists()]
    if dest.exists() or not refs:
        raise ValueError("Нужны новый файл и компоненты WinRT")
    subprocess.run([net / "csc.exe", "/nologo", "/utf8output", "/platform:x64", "/optimize+", "/target:exe",
                    "/out:" + str(dest), *refs, Path(__file__).with_name("AltNetDevices.cs")], check=True)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
