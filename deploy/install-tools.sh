#!/bin/sh
set -eu
# DESTDIR erlaubt eine vollständige Laborinstallation in einem leeren Verzeichnis.
base=${DESTDIR:-}
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
install -d -m 755 "$base/usr/local/libexec/pictureframe" "$base/usr/local/bin" \
    "$base/etc/systemd/system" "$base/etc/systemd/user" "$base/etc/pictureframe/profiles" \
    "$base/opt/pictureframe/releases" "$base/var/lib/pictureframe-management"
install -m 755 "$src/admin.py" "$base/usr/local/libexec/pictureframe/admin.new"
mv -f "$base/usr/local/libexec/pictureframe/admin.new" "$base/usr/local/libexec/pictureframe/admin"
install -m 644 "$src/../src/pictureframe/display_probe.py" "$base/usr/local/libexec/pictureframe/display_probe.new"
mv -f "$base/usr/local/libexec/pictureframe/display_probe.new" "$base/usr/local/libexec/pictureframe/display_probe.py"
install -m 755 "$src/start-session" "$base/usr/local/libexec/pictureframe/start-session"
for name in update rollback status restart check-update diagnostics; do
    dest="$base/usr/local/bin/pictureframe-$name"
    target=../libexec/pictureframe/admin
    if [ -L "$dest" ] && [ "$(readlink "$dest")" = "$target" ]; then continue; fi
    ln -s "$target" "$dest"
done
install -m 644 "$src/../src/pictureframe/kernel_health.py" "$base/usr/local/libexec/pictureframe/kernel_health.py"
install -m 644 "$src/../src/pictureframe/time_anchor.py" "$base/usr/local/libexec/pictureframe/time_anchor.py"
for unit in pictureframe-clock.service pictureframe-kernel.service pictureframe-display.service pictureframe-legacy-guard.service pictureframe-resume.service pictureframe-resume.timer; do
    install -m 644 "$src/$unit" "$base/etc/systemd/system/$unit"
done
install -m 644 "$src/pictureframe-kiosk.service" "$base/etc/systemd/user/pictureframe-kiosk.service"
install -d -m 755 "$base/etc/systemd/journald@pictureframe.conf.d"
install -m 644 "$src/journal/limits.conf" "$base/etc/systemd/journald@pictureframe.conf.d/limits.conf"
