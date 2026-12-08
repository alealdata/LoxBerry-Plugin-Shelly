#!/bin/bash
# Runs as user loxberry after the files have been copied
PNAME=$2
PFOLDER=$3
PVERSION=$4
LBHOME=${5:-$LBHOMEDIR}
BIN="$LBHOME/bin/plugins/$PFOLDER"

echo "<INFO> Installiere $PNAME $PVERSION"
chmod +x "$BIN/shelly.sh" "$BIN/shelly.py"
mkdir -p "$LBHOME/data/plugins/$PFOLDER" "$LBHOME/log/plugins/$PFOLDER/queue"
rm -f "$LBHOME/log/plugins/$PFOLDER/stopped_by_user"

echo "<INFO> System: $(uname -m), $(python3 --version 2>&1)"
if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)'; then
    echo "<OK> Python-Version passt"
else
    echo "<FAIL> Python 3.7 oder neuer erforderlich"
    exit 2
fi
if python3 -c "import paho.mqtt.client" 2>/dev/null; then
    echo "<OK> Python-Modul paho-mqtt vorhanden"
else
    echo "<WARNING> Python-Modul paho-mqtt fehlt (python3-paho-mqtt)"
fi

# API key for api.php (Loxone virtual outputs), created once
CFG="$LBHOME/config/plugins/$PFOLDER/shelly.json"
if [ -f "$CFG" ] && grep -q '"api_key": ""' "$CFG"; then
    KEY=$(python3 -c 'import secrets; print(secrets.token_hex(12))')
    sed -i "s/\"api_key\": \"\"/\"api_key\": \"$KEY\"/" "$CFG"
    echo "<OK> API-Schlüssel für Loxone erzeugt"
fi

LBHOMEDIR="$LBHOME" bash "$BIN/shelly.sh" restart
echo "<OK> Installation abgeschlossen"
exit 0
