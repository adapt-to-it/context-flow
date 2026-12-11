# Sceglie l'interprete Python 3 e lo mette in $PY. Si include con ". <percorso>/python.sh".
# Su Windows python3 può essere l'alias del Microsoft Store, che esiste ma non esegue niente:
# per questo ogni candidato deve eseguire davvero una riga, non solo comparire nel PATH.
PY=
for p in python3 python py; do
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then PY=$p; break; fi
done
[ -n "$PY" ] || { echo "serve Python 3.8 o successivo (python3, python o py)" >&2; exit 1; }
