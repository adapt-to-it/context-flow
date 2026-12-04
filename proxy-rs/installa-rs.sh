#!/bin/sh
# Passa il LaunchAgent it.contextflow.passante al binario Rust, con il fold (o la sola ombra) come il Python.
# Stessi file di servizio del Python (log/, ca/, fold/, fold.json): lo stato delle conversazioni resta.
# Se dopo il rilancio il proxy non risponde (salute e una richiesta attraverso il TLS), rimette la versione di prima.
# Il rilancio interrompe per circa un secondo le richieste in corso di tutte le sessioni.
# Tornare al Python:  sh proxy/installa.sh fold
# Il binario: quello accanto allo script se c'è (pacchetto di una release), altrimenti lo compila con cargo.
# La prima volta crea il plist; servono già la CA (crea-certificati.sh) e le due voci in ~/.claude/settings.json.
# Uso: sh proxy-rs/installa-rs.sh [fold|ombra]
set -u
R="$(cd "$(dirname "$0")" && pwd)"
D="$HOME/.claude/context-flow"
P="$HOME/Library/LaunchAgents/it.contextflow.passante.plist"
U="gui/$(id -u)"
PB=/usr/libexec/PlistBuddy
M="${1:-fold}"
[ "$M" = fold ] || [ "$M" = ombra ] || { echo "modulo sconosciuto: $M"; exit 2; }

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

[ -f "$D/ca/ca.pem" ] && [ -f "$D/ca/leaf.pem" ] || { echo "manca la CA: prima sh crea-certificati.sh"; exit 1; }
if [ -x "$R/passante" ]; then
    B="$R/passante"
else
    cargo build --release --quiet --manifest-path "$R/Cargo.toml" --bin passante || exit 1
    B="$R/target/release/passante"
fi
mkdir -p "$D/log" "$HOME/Library/LaunchAgents"
if [ ! -f "$P" ]; then
    cat > "$P" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>it.contextflow.passante</string>
	<key>ProgramArguments</key><array></array>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><true/>
	<key>ThrottleInterval</key><integer>2</integer>
	<key>StandardErrorPath</key><string>$D/passante.err</string>
</dict>
</plist>
EOF
fi
[ -f "$D/passante-rs" ] && cp "$D/passante-rs" "$D/passante-rs.prec"
cp "$P" "$D/plist.prec"
cp "$B" "$D/passante-rs.nuovo" && mv "$D/passante-rs.nuovo" "$D/passante-rs"
$PB -c "Delete :ProgramArguments" "$P"
$PB -c "Add :ProgramArguments array" "$P"
for a in "$D/passante-rs" 47821 "$D/log" "$D/ca" "$M"; do $PB -c "Add :ProgramArguments: string $a" "$P"; done
rilancia
if sano; then
    echo "installato il Rust con $M: $(pgrep -f "$D/passante-rs 47821")"
else
    cp "$D/plist.prec" "$P"
    [ -f "$D/passante-rs.prec" ] && cp "$D/passante-rs.prec" "$D/passante-rs.nuovo" && mv "$D/passante-rs.nuovo" "$D/passante-rs"
    rilancia
    sano && echo "NON installato: rimessa la versione di prima" || echo "GUASTO: il proxy non risponde nemmeno con la versione di prima"
    exit 1
fi
