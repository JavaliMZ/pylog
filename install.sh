#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
INSTALL_DIR=${HOME}/.local/bin
APP_DIR=${HOME}/.local/share/pylog

mkdir -p "$INSTALL_DIR" "$APP_DIR"
install -m 755 "$SCRIPT_DIR/pylog.py" "$INSTALL_DIR/log"

printf '%s\n' "Installed log to $INSTALL_DIR/log"
case ":${PATH}:" in
  *":$INSTALL_DIR:"*) ;;
  *) printf '%s\n' "Add $INSTALL_DIR to PATH to use the log command." ;;
esac
