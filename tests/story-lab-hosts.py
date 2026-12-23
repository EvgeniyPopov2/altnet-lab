"""Проверка состава стенда без сохранения адресов и идентификаторов загрузки."""
import re


def check_story_hosts(run, nodes, connections, sha):
    assert tuple(nodes) == (1, 2, 3) and len(connections) == 3
    boots = set()
    for n, client in zip(nodes, connections):
        label, installed, boot = run(
            client, "hostname;cat /opt/altnet-browser/BUILD-SHA256;cat /proc/sys/kernel/random/boot_id"
        ).splitlines()
        assert label == "node" + str(n) and installed == sha, f"Неверный узел или сборка на node{n}"
        assert re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", boot)
        assert boot not in boots, "Два участника запущены в одной ОС"
        boots.add(boot)
