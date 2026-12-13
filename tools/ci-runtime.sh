#!/usr/bin/env bash
# Keep the runner's own Node and Bun installations untouched.
set -euo pipefail
[[ "$(uname -sm)" == "Linux x86_64" ]]
mkdir "$1"
cd "$1"
mkdir bin
install_runtime() {
  local name=$1 package=$2 version=$3 expected=$4
  local archive
  archive=$(npm pack --registry=https://registry.npmjs.org --silent --ignore-scripts "$package@$version")
  [[ "$(openssl dgst -sha512 -binary "$archive" | openssl base64 -A)" == "$expected" ]]
  tar -xzf "$archive" --strip-components=1 "package/bin/$name"
  "bin/$name" --version
}
install_runtime node node-linux-x64 24.22.3 'KHsob+Fv9YerATvYujMbiyJqnRCvLtrcr/eTNqRqiOSGp97EOiRP1yP47+knGgQ/xnc3XY8xzkW587dlZzNqRA=='
install_runtime bun @oven/bun-linux-x64 1.4.5 'IWX9BELoGHAUtMonkeSaNaZwXzRk+oDw6Mk+HBFXd3KHYIBNBsIGRupMZPcgNoDbJpLu6gAJjIoIVPZtt1aJ1g=='
