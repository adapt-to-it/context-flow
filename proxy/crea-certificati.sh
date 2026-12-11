#!/bin/sh
# Crea la CA locale di context-flow e il certificato con cui il proxy si presenta come api.anthropic.com.
# La CA può firmare solo per api.anthropic.com e la sua chiave viene distrutta subito: nessuno, nemmeno
# questo script, può emettere altri certificati. Resta la chiave del solo certificato del proxy.
# Uso: sh crea-certificati.sh [cartella]   (predefinita: ~/.claude/context-flow/ca)
set -eu
D="${1:-$HOME/.claude/context-flow/ca}"
# openssl di sistema su macOS; altrove il primo nel PATH (su Windows quello di Git Bash)
if [ -x /usr/bin/openssl ]; then SSL=/usr/bin/openssl; else SSL=$(command -v openssl) || { echo "serve openssl"; exit 1; }; fi
# Git Bash e MSYS2 trasformano "/CN=..." in un percorso Windows quando l'openssl scelto è un eseguibile nativo
# (per esempio /ucrt64/bin/openssl). Altrove queste variabili non hanno effetto.
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
umask 077
mkdir -p "$D"
cd "$D"
cat > ca.cnf <<'EOF'
[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
CN = context-flow CA locale
[v3]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign
nameConstraints = critical,permitted;DNS:api.anthropic.com
EOF
printf 'subjectAltName=DNS:api.anthropic.com\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' > leaf.cnf
"$SSL" req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 365 -config ca.cnf 2>/dev/null
"$SSL" req -newkey rsa:2048 -nodes -keyout leaf.key -out leaf.csr -subj "/CN=api.anthropic.com" 2>/dev/null
"$SSL" x509 -req -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out leaf.pem -days 365 -extfile leaf.cnf 2>/dev/null
rm -f ca.key ca.srl leaf.csr ca.cnf leaf.cnf
chmod 644 ca.pem leaf.pem
echo "Certificati in $D, validi fino a: $("$SSL" x509 -in leaf.pem -noout -enddate | cut -d= -f2)"
