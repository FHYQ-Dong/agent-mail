#!/bin/sh
# Build natively on Linux with OpenSSL 3.
set -eu
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) arch=x86_64 ;;
    Linux-aarch64) arch=arm64 ;;
    *) echo "Unsupported package platform" >&2; exit 1 ;;
esac
out=${1:-dist/linux}
mkdir -p "$out"
out=$(cd "$out" && pwd)
cd native
cargo build --locked --release
bin="${CARGO_TARGET_DIR:-target}/release/agent-mail"
version=$("$bin" --version | awk '{print $2}')
name=agent-mail-$version-linux-$arch.tar.gz
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
install -m 755 "$bin" "$dir/agent-mail"
ln "$dir/agent-mail" "$dir/agent-mail-codex"
cp -R ../plugins/deepseek "$dir/deepseek"
cp ../LICENSE "$dir/LICENSE"
tar -czf "$out/$name" -C "$dir" agent-mail agent-mail-codex deepseek LICENSE
cd "$out"
sha256sum "$name" > "$name.sha256"
sha256sum -c "$name.sha256"
