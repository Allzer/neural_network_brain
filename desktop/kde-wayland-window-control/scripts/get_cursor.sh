#!/bin/bash
# Reads KWin cursor position (logical coords) via a one-shot KWin script.
# Prints "X Y". Set KWIN_SCRATCH if you copy this outside the default scratch dir.
D="${KWIN_SCRATCH:-/home/denis/.hermes/cache/scratch}/kwin-tg"
mkdir -p "$D"
cat > "$D/cur.js" <<'EOF'
throw new Error('CURPOS ' + Math.round(workspace.cursorPos.x) + ',' + Math.round(workspace.cursorPos.y));
EOF
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript "$D/cur.js" cur_read >/dev/null 2>&1
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.start >/dev/null 2>&1
sleep 0.25   # KWin runs the script almost instantly; 0.25 s is enough (read ~0.3 s vs 1.26 s with sleep 1.2)
line=$(journalctl --user -b --no-pager -n 8 2>/dev/null | grep -F 'CURPOS ' | tail -1)
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript cur_read >/dev/null 2>&1
echo "$line" | sed -E 's/.*CURPOS ([0-9]+),([0-9]+).*/\1 \2/'
