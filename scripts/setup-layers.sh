#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

checkout() {
	url=$1
	dir=$2
	commit=$3
	if [ -d "$dir/.git" ]; then
		actual=$(git -C "$dir" rev-parse HEAD)
		if [ "$actual" = "$commit" ]; then
			echo "$dir already at $commit"
			return
		fi
		git -C "$dir" fetch --depth 1 origin "$commit"
		git -C "$dir" checkout --detach FETCH_HEAD
	else
		git clone --filter=blob:none "$url" "$dir"
		git -C "$dir" fetch --depth 1 origin "$commit"
		git -C "$dir" checkout --detach FETCH_HEAD
	fi
	actual=$(git -C "$dir" rev-parse HEAD)
	[ "$actual" = "$commit" ] || { echo "wrong revision in $dir: $actual" >&2; exit 1; }
	printf '%s at %s\n' "$dir" "$actual"
}

checkout https://git.yoctoproject.org/poky "$ROOT/poky" 1397cd85032d1582fa4f2512a3f378d71ca39291
checkout https://git.openembedded.org/meta-openembedded "$ROOT/meta-openembedded" 96c2c78e13ff1b954715ff3c6d26bddd50a02509
checkout https://git.yoctoproject.org/meta-raspberrypi "$ROOT/meta-raspberrypi" 018d44467c4f09eb63f8ea5e86e85d755250cf89
checkout https://git.yoctoproject.org/meta-lts-mixins "$ROOT/meta-lts-mixins" eedcdc7486ff15c3510c2ceff68c87d9db141312
checkout https://github.com/kraj/meta-clang.git "$ROOT/meta-clang" cc29beb210ab94eacc53bbd67e287e4e33ede342
checkout https://github.com/meta-flutter/meta-flutter.git "$ROOT/meta-flutter" e40c1c7cb5a23fb4b3f7236afab2f37794836246
