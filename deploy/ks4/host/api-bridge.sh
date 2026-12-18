#!/bin/sh
# Ponte só-leitura: expõe a API do motor (8080, dentro do container mt5-a, rede pasta) num socket Unix do usuário app.
# Usada pelo ambiente local do Breno via "ssh -L 127.0.0.1:8081:/home/app/run/mw-api8080.sock app@ks4".
set -eu
P=$(podman inspect -f "{{.State.Pid}}" mt5-a)
[ "$P" -gt 0 ]
exec nsenter -t "$P" -U -n --preserve-credentials socat UNIX-LISTEN:/home/app/run/mw-api8080.sock,fork,unlink-early,mode=600 TCP:127.0.0.1:8080
