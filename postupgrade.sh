#!/bin/bash
# Restore config + data after upgrade
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
SAVE="$LBHOME/data/plugins/.${PFOLDER}_upgrade"
if [ -d "$SAVE" ]; then
    echo "<INFO> Stelle Konfiguration wieder her"
    cp -a "$SAVE/config/." "$LBHOME/config/plugins/$PFOLDER/" 2>/dev/null
    cp -a "$SAVE/data/." "$LBHOME/data/plugins/$PFOLDER/" 2>/dev/null
    rm -rf "$SAVE"
    echo "<OK> Wiederhergestellt"
fi
LBHOMEDIR="$LBHOME" bash "$LBHOME/bin/plugins/$PFOLDER/shelly.sh" restart
exit 0
