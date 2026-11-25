#!/bin/sh
# Copia passante.py e ombra.py nella cartella di servizio e rilancia il LaunchAgent.
# Se dopo il rilancio il proxy non risponde (salute e una richiesta attraverso il TLS), rimette la versione di prima.
# Il rilancio interrompe per circa un secondo le richieste in corso di tutte le sessioni.
# Uso: sh installa.sh
set -u
R="$(cd "$(dirname "$0")" && pwd)"
D="$HOME/.claude/context-flow"
P="$HOME/Library/LaunchAgents/it.contextflow.passante.plist"
U="gui/$(id -u)"
PB=/usr/libexec/PlistBuddy

argomenti() {  # riscrive gli argomenti del servizio: $@ dopo l'interprete
    $PB -c "Delete :ProgramArguments" "$P"
    $PB -c "Add :ProgramArguments array" "$P"
    for a in /usr/bin/python3 "$@"; do $PB -c "Add :ProgramArguments: string $a" "$P"; done
}
rilancia() {
    launchctl bootout "$U/it.contextflow.passante" 2>/dev/null
    i=0
    until launchctl bootstrap "$U" "$P" 2>/dev/null || [ $i -ge 20 ]; do /bin/sleep 0.5; i=$((i + 1)); done
}
sano() {
    i=0
    while [ $i -lt 20 ]; do
        if [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:47821/context-flow/salute)" = 200 ] &&
           [ "$(curl -s -o /dev/null -w '%{http_code}' --proxy http://127.0.0.1:47821 --proxy-header 'User-Agent:' -H 'User-Agent:' \
                --cacert "$D/ca/ca.pem" https://api.anthropic.com/api/hello)" = 200 ]; then return 0; fi
        /bin/sleep 0.5; i=$((i + 1))
    done
    return 1
}

cp "$D/passante.py" "$D/passante.py.prec"
cp "$P" "$D/plist.prec"
cp "$R/passante.py" "$R/ombra.py" "$D/"
argomenti "$D/passante.py" 47821 "$D/log" "$D/ca" "$D/ombra.py"
rilancia
if sano; then
    echo "installato: $(pgrep -f "$D/passante.py 47821")"
else
    cp "$D/passante.py.prec" "$D/passante.py"
    cp "$D/plist.prec" "$P"
    rilancia
    sano && echo "NON installato: rimessa la versione di prima" || echo "GUASTO: il proxy non risponde nemmeno con la versione di prima"
    exit 1
fi
