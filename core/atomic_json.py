"""Grava JSON trocando o arquivo de uma vez, para quem lê nunca pegar pela metade.

No Windows e no Wine a troca falha com PermissionError enquanto outro processo está com o arquivo aberto, então ela é
tentada de novo por um instante. A leitura dura milissegundos.
"""
import json
import os
import tempfile
import time


def write_json_atomic(path: str, obj, wait_s: float = 1.0) -> bool:
    """True se gravou. False se o arquivo continuou ocupado por `wait_s`: o anterior fica como estava, sem sobra."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"), default=str)
        for left in range(max(1, round(wait_s / 0.05)), 0, -1):
            try:
                os.replace(tmp, path)
                return True
            except PermissionError:
                if left > 1:
                    time.sleep(0.05)
        return False
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
