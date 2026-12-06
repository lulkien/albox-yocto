#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

git -C "$ROOT" submodule absorbgitdirs
git -C "$ROOT" submodule sync --recursive
git -C "$ROOT" submodule update --init --depth 1
