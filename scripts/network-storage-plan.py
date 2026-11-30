"""Рассчитать вклад нового тома AltNet без записи данных."""
import argparse
import json
from pathlib import Path
import shutil

GIB = 1024 ** 3


def plan(free, quota, reserve, used=0):
    if any(type(n) is not int or n < 0 for n in (free, quota, reserve, used)):
        raise ValueError("Ожидаются неотрицательные размеры в байтах.")
    return {"free_bytes": free, "quota_bytes": quota, "reserve_bytes": reserve,
            "used_contribution_bytes": used,
            "additional_bytes": max(0, min(quota-used, free-reserve))}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("volume", type=Path, help="Существующий каталог диска или подключённого NAS")
    cli.add_argument("--quota-gib", type=int, default=0, help="Лимит вклада устройства в GiB")
    cli.add_argument("--reserve-gib", type=int, required=True, help="Сколько оставить свободным")
    cli.add_argument("--used-gib", type=int, default=0, help="Уже занято общим хранилищем в GiB")
    args = cli.parse_args()
    try:
        if not args.volume.is_dir():
            cli.error("Каталог недоступен.")
        budget = plan(shutil.disk_usage(args.volume).free, args.quota_gib*GIB,
                      args.reserve_gib*GIB, args.used_gib*GIB)
        print(json.dumps(budget, indent=2))
    except (OSError, ValueError) as error:
        cli.error(str(error))

