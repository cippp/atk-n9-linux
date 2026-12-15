#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
host_dir="$HOME/.local/lib/atk-n9-linux"
host="$host_dir/native_host.py"
manifest=pro.atk.n9_linux.json

install -Dm755 "$root/native/native_host.py" "$host"
install -Dm644 "$root/native/atk_serial.py" "$host_dir/atk_serial.py"

for directory in \
  "BraveSoftware/Brave-Browser/NativeMessagingHosts" \
  "chromium/NativeMessagingHosts" \
  "google-chrome/NativeMessagingHosts" \
  "vivaldi/NativeMessagingHosts" \
  "vivaldi-snapshot/NativeMessagingHosts"
do
  destination="$config_home/$directory"
  install -d "$destination"
  sed "s|@HOST_PATH@|$host|g" \
    "$root/native/pro.atk.n9_linux.json.in" > "$destination/$manifest"
  chmod 644 "$destination/$manifest"
done

printf '%s\n' \
  "Native host installed" \
  "Load the unpacked extension from: $root/extension"
