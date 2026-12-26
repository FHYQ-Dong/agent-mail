#!/bin/sh
# Build on the target Mac. No Developer ID credentials required or embedded.
set -eu
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) arch=arm64 ;;
    Darwin-x86_64) arch=x86_64 ;;
    *) echo 'Run on an Apple Silicon or Intel Mac' >&2; exit 1 ;;
esac
out=${1:-dist/macos}
mkdir -p "$out"
out=$(cd "$out" && pwd)
cargo build --manifest-path native/Cargo.toml --locked --release
bin="${CARGO_TARGET_DIR:-native/target}/release/agent-mail"
test "$(lipo -archs "$bin")" = "$arch"
dir=$(mktemp -d)
trap 'rm -rf -- "$dir"' EXIT
mkdir "$dir/pkg" "$dir/smoke"
for name in agent-mail agent-mail-codex; do
    install -m 755 "$bin" "$dir/pkg/$name"
    codesign --force --sign - "$dir/pkg/$name"
    codesign --verify --strict "$dir/pkg/$name"
done
cp -R plugins/deepseek "$dir/pkg/deepseek"
cp LICENSE "$dir/pkg/LICENSE"
version=$("$dir/pkg/agent-mail" --version | awk '{print $2}')
file="agent-mail-$version-macos-$arch.tar.gz"
export COPYFILE_DISABLE=1
tar -czf "$out/$file" -C "$dir/pkg" agent-mail agent-mail-codex deepseek LICENSE
cd "$out"
shasum -a 256 "$file" > "$file.sha256"
shasum -a 256 -c "$file.sha256"
tar -xzf "$file" -C "$dir/smoke"
cd "$dir/smoke"
export HOME="$dir/smoke" CODEX_HOME="$dir/smoke/.codex" XDG_CONFIG_HOME="$dir/smoke/.config"
./agent-mail --version
./agent-mail device init > "$dir/first"
./agent-mail device init > "$dir/again"
cmp "$dir/first" "$dir/again"
./agent-mail setup codex --wake --binary /bin/echo --settings "$dir/smoke/settings.json" --apply
test "$(./agent-mail-codex test-forward)" = test-forward
