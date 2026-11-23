#!/usr/bin/env bash
set -euo pipefail

export DISPLAY=:13 XAUTHORITY=/run/claude-remote-desktop/Xauthority
export XDG_RUNTIME_DIR=/run/claude-remote-desktop
session_bus=
for ((attempt=0; attempt<25; attempt++)); do
  xfce_pid=$(pgrep -n -u "$(id -u)" -x xfce4-session || true)
  if [[ -n "$xfce_pid" && -r "/proc/$xfce_pid/environ" ]]; then
    session_bus=$(tr '\0' '\n' < "/proc/$xfce_pid/environ" | sed -n 's/^DBUS_SESSION_BUS_ADDRESS=//p')
    if [[ -n "$session_bus" ]] && wmctrl -m >/dev/null 2>&1; then break; fi
  fi
  sleep 0.5
done
test -n "$session_bus"

claude_window() {
  wmctrl -lx | awk 'tolower($3)=="com.anthropic.claude.com.anthropic.claude" { print $1; exit }'
}

window=$(claude_window)
if [[ -z "$window" ]] && ! systemctl is-active --quiet claude-desktop-gui.service; then
  sudo -n systemd-run --collect --quiet --uid="$(id -un)" --working-directory="$HOME" \
    --setenv=DISPLAY="$DISPLAY" --setenv=XAUTHORITY="$XAUTHORITY" \
    --setenv=XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" --setenv=DBUS_SESSION_BUS_ADDRESS="$session_bus" \
    --setenv=XDG_CURRENT_DESKTOP=XFCE --setenv=BROWSER=/usr/bin/google-chrome \
    --unit=claude-desktop-gui /usr/bin/env GTK_IM_MODULE=fcitx QT_IM_MODULE=fcitx XMODIFIERS=@im=fcitx \
    /usr/bin/claude-desktop --disable-gpu
fi

for ((attempt=0; attempt<35; attempt++)); do
  window=$(claude_window)
  if [[ -n "$window" ]]; then
    wmctrl -i -a "$window"
    sleep 0.3
    if xwininfo -id "$window" | grep -q 'Map State: IsViewable'; then
      echo CLAUDE_DESKTOP_VISIBLE
      exit 0
    fi
  fi
  sleep 1
done
printf '%s\n' 'Claude Desktop is not yet visible on the VM.' >&2
exit 1
