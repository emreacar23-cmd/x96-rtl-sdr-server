#!/data/data/com.termux/files/usr/bin/sh
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PROJECT_DIR="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"
SRC_DIR="$PROJECT_DIR/src"
RTL_HOME="/data/data/com.termux/files/home/rtl-sdr"
RTL_TCP="$RTL_HOME/build/src/rtl_tcp"
PREFIX="/data/data/com.termux/files/usr"
OUT_DIR="$PROJECT_DIR/build"
OUT="$OUT_DIR/sdr_proxy.test"
CC="$PREFIX/bin/clang"

if [ ! -x "$CC" ]; then
  echo "clang not found: $CC"
  echo "Install it in Termux with: pkg install clang"
  exit 1
fi
if [ ! -x "$RTL_TCP" ]; then
  echo "rtl_tcp not found: $RTL_TCP"
  exit 1
fi

mkdir -p "$OUT_DIR"
"$CC" -O2 -Wall -Wextra "$SRC_DIR/sdr_proxy.c" -o "$OUT"
chmod 755 "$OUT"
echo "Test build completed: $OUT"
echo "The existing deployed sdr_proxy binary was not changed."
