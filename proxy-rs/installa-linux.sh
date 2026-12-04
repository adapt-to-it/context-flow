#!/bin/sh
# Linux (non provato): installa il proxy come servizio utente di systemd, it.contextflow.passante, sulla porta 47821.
# Stessi file del Mac sotto ~/.claude/context-flow (log/, ca/, fold/, fold.json).
# Il binario: quello accanto allo script se c'è (pacchetto di una release), altrimenti lo compila con cargo.
# Se dopo il rilancio il proxy non risponde, rimette la versione di prima.
# Togliere:  systemctl --user disable --now it.contextflow.passante
# Uso: sh installa-linux.sh [fold|ombra]
set -u
R="$(cd "$(dirname "$0")" && pwd)"
D="$HOME/.claude/context-flow"
S="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
P="$S/it.contextflow.passante.service"
M="${1:-fold}"
[ "$M" = fold ] || [ "$M" = ombra ] || { echo "modulo sconosciuto: $M"; exit 2; }
command -v systemctl >/dev/null || { echo "serve systemd (systemctl --user)"; exit 1; }

sano() {
    i=0
    while [ $i -lt 20 ]; do
        if [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:47821/context-flow/salute)" = 200 ] &&
           [ "$(curl -s -o /dev/null -w '%{http_code}' --proxy http://127.0.0.1:47821 --proxy-header 'User-Agent:' -H 'User-Agent:' \
                --cacert "$D/ca/ca.pem" https://api.anthropic.com/api/hello)" = 200 ]; then return 0; fi
        sleep 0.5; i=$((i + 1))
    done
    return 1
}
rilancia() { systemctl --user daemon-reload && systemctl --user enable -q it.contextflow.passante && systemctl --user restart it.contextflow.passante; }

[ -f "$D/ca/ca.pem" ] && [ -f "$D/ca/leaf.pem" ] || { echo "manca la CA: prima sh crea-certificati.sh"; exit 1; }
if [ -x "$R/passante" ]; then
    B="$R/passante"
else
    cargo build --release --quiet --manifest-path "$R/Cargo.toml" --bin passante || exit 1
    B="$R/target/release/passante"
fi
mkdir -p "$D/log" "$S"
[ -f "$D/passante-rs" ] && cp "$D/passante-rs" "$D/passante-rs.prec"
[ -f "$P" ] && cp "$P" "$D/servizio.prec"
cp "$B" "$D/passante-rs.nuovo" && chmod 755 "$D/passante-rs.nuovo" && mv "$D/passante-rs.nuovo" "$D/passante-rs"
cat > "$P" <<EOF
[Unit]
Description=context-flow: proxy passante per Claude Code

[Service]
ExecStart="$D/passante-rs" 47821 "$D/log" "$D/ca" $M
Restart=always
RestartSec=2
StandardError=append:$D/passante.err

[Install]
WantedBy=default.target
EOF
rilancia
if sano; then
    echo "installato con $M: $(systemctl --user show -p MainPID --value it.contextflow.passante)"
    exit 0
fi
if [ -f "$D/servizio.prec" ] && [ -f "$D/passante-rs.prec" ]; then
    cp "$D/servizio.prec" "$P"
    cp "$D/passante-rs.prec" "$D/passante-rs.nuovo" && mv "$D/passante-rs.nuovo" "$D/passante-rs"
    rilancia
    sano && echo "NON installato: rimessa la versione di prima" || echo "GUASTO: il proxy non risponde nemmeno con la versione di prima"
else
    systemctl --user disable --now it.contextflow.passante 2>/dev/null
    echo "NON installato: il proxy non risponde (vedi $D/passante.err)"
fi
exit 1
