#!/usr/bin/env python3
"""T663: app-bundle manifest, layout and Flutter install checks."""

import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[4]
SCRATCH = pathlib.Path("/tmp/agentboard/scratch")
APP_CLASS = ROOT / "meta-albox/classes/albox-app.bbclass"
FLUTTER_CLASS = ROOT / "meta-albox/classes/albox-flutter-app.bbclass"
RECIPE = ROOT / "meta-albox/recipes-albox/flutter-hello-sgc/flutter-hello-sgc_0.1.0.bb"
IMAGE_COMMON = ROOT / "meta-albox/recipes-core/images/albox-image-simple-graphics-common.inc"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def load_bbclass(path, name):
    source = path.read_text()
    namespace = {"bb": BB(), "__name__": name}
    functions = {}
    lines = source.splitlines()
    index = 0
    while index < len(lines):
        match = re.fullmatch(r"python (\w+)\([^)]*\)\s*[{:]", lines[index])
        if not match:
            index += 1
            continue
        signature = re.sub(r"\s*\{\s*$", ":", lines[index][len("python "):])
        if match.group(1) in ("albox_app_write_manifest", "albox_app_check_layout"):
            signature = signature.replace("()", "(d)", 1)
        body = ["def " + signature]
        index += 1
        while index < len(lines) and lines[index].strip() != "}":
            line = lines[index]
            if line.startswith("    "):
                body.append("    " + line[4:])
            elif line.strip():
                break
            index += 1
        exec(compile("\n".join(body), str(path), "exec"), namespace)
        functions[match.group(1)] = namespace[match.group(1)]
        index += 1
    for function in functions.values():
        function.__globals__.update(namespace)
    return namespace


class BB:
    class Fatal(Exception):
        pass

    def fatal(self, message):
        raise self.Fatal(message)


class Data:
    def __init__(self, values):
        self.values = dict(values)

    def getVar(self, key):
        return self.values.get(key)

    def setVar(self, key, value):
        self.values[key] = value


def check_static():
    require(APP_CLASS.is_file() and FLUTTER_CLASS.is_file(), "app bbclasses missing")
    app_text = APP_CLASS.read_text()
    flutter_text = FLUTTER_CLASS.read_text()
    require("${ALBOX_APP_DIR}" in app_text and 'FILES:${PN} = "${ALBOX_APP_DIR}"' in app_text,
            "app class does not package the app dir")
    require("inherit flutter-app albox-app" in flutter_text, "Flutter class does not inherit both classes")
    require("RDEPENDS:${PN} += \"${ALBOX_FLUTTER_RUNNER_PKG}\"" in flutter_text,
            "Flutter app does not depend on the runner")
    require("${D}${ALBOX_APP_DIR}/data/flutter_assets" in flutter_text,
            "Flutter install does not use the app layout")
    require("bin/" not in flutter_text, "Flutter class still creates a bin wrapper")

    recipe_text = RECIPE.read_text()
    require("inherit albox-flutter-app" in recipe_text and "inherit flutter-app\n" not in recipe_text,
            "hello recipe does not use the app class")
    require('PR = "r1"' in recipe_text and 'ALBOX_APP_TITLE = "Flutter Hello"' in recipe_text,
            "hello recipe lacks PR/title")
    image_text = IMAGE_COMMON.read_text()
    for package in ("flutter-engine-release", "flutter-hello-sgc"):
        require(package not in image_text, f"graphics image still installs {package}")
    for package in ("flutter-engine", "flutter-drm-sgc-backend", "albox-launcher",
                    "simple-graphics-controller"):
        require(package in image_text, f"graphics image lost {package}")
    allowlist = (ROOT / "scripts/mp-app-feed-allowlist.txt").read_text().splitlines()
    require("flutter-hello-sgc" in allowlist, "MP app feed allowlist misses flutter-hello-sgc")
    launcher = ROOT / "meta-albox/recipes-albox/albox-launcher"
    require((launcher / "files/usr/bin/albox-launcher").is_file() or
            any(launcher.rglob("albox-launcher")), "launcher tree unexpectedly changed")
    print("static: classes, recipe, image and allowlist agree")


def fixture(base, prefix="/opt/apps", app_id="hello", values=None):
    app_dir = base / "image" / prefix.lstrip("/") / app_id
    app_dir.mkdir(parents=True, exist_ok=True)
    defaults = {
        "D": str(base / "image"),
        "ALBOX_APP_PREFIX": prefix,
        "ALBOX_APP_NAME": app_id,
        "ALBOX_APP_DIR": f"{prefix}/{app_id}",
        "ALBOX_APP_TITLE": "Hello App",
        "ALBOX_APP_VERSION": "1.0.0",
        "ALBOX_APP_COMMAND": "runner -b /opt/apps/hello",
        "ALBOX_APP_ENV": "",
        "ALBOX_APP_ICON": "",
        "ALBOX_APP_COLOR": "",
        "PN": "hello",
    }
    defaults.update(values or {})
    return Data(defaults), app_dir


def expect_fatal(namespace, data, message, function="albox_app_check_layout"):
    try:
        namespace[function](data)
    except BB.Fatal as error:
        return str(error)
    raise AssertionError(message)


def check_manifests():
    namespace = load_bbclass(APP_CLASS, "albox_app")
    with tempfile.TemporaryDirectory(prefix="albox-app-", dir=SCRATCH) as tmp:
        base = pathlib.Path(tmp)
        data, app_dir = fixture(base)
        namespace["albox_app_write_manifest"](data)
        manifest = app_dir / "app.toml"
        parsed = tomllib.loads(manifest.read_text())
        require(parsed == {"name": "Hello App", "version": "1.0.0",
                           "command": ["runner", "-b", "/opt/apps/hello"]},
                f"generated manifest is {parsed!r}")
        require(manifest.stat().st_mode & 0o777 == 0o644, "manifest mode is not 0644")
        namespace["albox_app_check_layout"](data)

        data, app_dir = fixture(base, prefix="/usr/apps", values={
            "ALBOX_APP_DIR": "/usr/apps/hello",
            "ALBOX_APP_COMMAND": "runner --one 'space arg'",
        })
        namespace["albox_app_write_manifest"](data)
        parsed = tomllib.loads((app_dir / "app.toml").read_text())
        require(parsed["command"] == ["runner", "--one", "space arg"], "quoted command not parsed")

        data, app_dir = fixture(base, app_id="custom", values={
            "ALBOX_APP_DIR": "/opt/apps/custom",
            "ALBOX_APP_ICON": "icon.png",
            "ALBOX_APP_COLOR": "#AABBCCDD",
        })
        (app_dir / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        namespace["albox_app_write_manifest"](data)
        namespace["albox_app_check_layout"](data)

        data, app_dir = fixture(base, app_id="inbundle", values={
            "ALBOX_APP_DIR": "/opt/apps/inbundle",
            "ALBOX_APP_COMMAND": "bin/run -b /opt/apps/inbundle",
        })
        (app_dir / "bin").mkdir()
        (app_dir / "bin/run").write_text("#!/bin/sh\n")
        (app_dir / "bin/run").chmod(0o755)
        namespace["albox_app_write_manifest"](data)
        namespace["albox_app_check_layout"](data)

        data, app_dir = fixture(base, app_id="expanded", values={
            "ALBOX_APP_DIR": "/opt/apps/expanded",
            "ALBOX_APP_COMMAND": r"runner -b $\{ALBOX_APP_DIR}",
            "ALBOX_APP_ENV": (r"HOME=$\{ALBOX_DATA_DIR} "
                              r'XDG_DATA_HOME="$\{ALBOX_DATA_DIR}" '
                              r"XDG_CONFIG_HOME='$\{ALBOX_DATA_DIR}' "
                              r'LABEL="a label with spaces"'),
        })
        namespace["albox_app_write_manifest"](data)
        parsed = tomllib.loads((app_dir / "app.toml").read_text())
        require(parsed["command"] == ["runner", "-b", "${ALBOX_APP_DIR}"],
                f"escaped command is {parsed['command']!r}")
        require(parsed["env"] == {
            "HOME": "${ALBOX_DATA_DIR}",
            "XDG_DATA_HOME": "${ALBOX_DATA_DIR}",
            "XDG_CONFIG_HOME": "${ALBOX_DATA_DIR}",
            "LABEL": "a label with spaces",
        }, f"env table is {parsed['env']!r}")
        namespace["albox_app_check_layout"](data)

        data, app_dir = fixture(base, app_id="emptyenv", values={
            "ALBOX_APP_COMMAND": "runner",
            "ALBOX_APP_ENV": "   ",
        })
        namespace["albox_app_write_manifest"](data)
        parsed = tomllib.loads((app_dir / "app.toml").read_text())
        require("env" not in parsed, "blank ALBOX_APP_ENV produced an env table")

        for label, value, expected in (
            ("missing equals", "HOME", "invalid ALBOX_APP_ENV entry"),
            ("invalid key", "9HOME=value", "invalid ALBOX_APP_ENV key"),
            ("duplicate key", "HOME=a HOME=b", "duplicate ALBOX_APP_ENV key"),
            ("unclosed quote", 'HOME="value', "invalid ALBOX_APP_ENV"),
        ):
            data, app_dir = fixture(base, app_id="badenv-" + str(len(label)), values={
                "ALBOX_APP_COMMAND": "runner",
                "ALBOX_APP_ENV": value,
            })
            error = expect_fatal(namespace, data, f"{label} was accepted",
                                 "albox_app_write_manifest")
            require(expected in error, f"{label}: {error!r} lacks {expected!r}")

        cases = [
            ("missing", None, "app.toml missing"),
            ("invalid toml", "name = [", "invalid app.toml"),
            ("blank name", 'name = ""\nversion = "1"\ncommand = ["runner"]\n', "name must be"),
            ("wrong name type", 'name = 3\nversion = "1"\ncommand = ["runner"]\n', "name must be"),
            ("missing version", 'name = "x"\ncommand = ["runner"]\n', "version must be"),
            ("blank command", 'name = "x"\nversion = "1"\ncommand = ""\n', "command must be"),
            ("wrong command type", 'name = "x"\nversion = "1"\ncommand = 3\n', "command must be"),
            ("malformed quoting", 'name = "x"\nversion = "1"\ncommand = "runner \\"unclosed"\n', "malformed command"),
            ("non-string argv", 'name = "x"\nversion = "1"\ncommand = ["runner", 4]\n', "argv array of strings"),
            ("bad icon type", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nicon = 4\n', "relative path"),
            ("absolute icon", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nicon = "/etc/x.png"\n', "relative path"),
            ("escaping icon", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nicon = "../x.png"\n', "escapes"),
            ("missing icon", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nicon = "x.png"\n', "icon file missing"),
            ("bad icon extension", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nicon = "x.txt"\n', "icon must be"),
            ("bad color", 'name = "x"\nversion = "1"\ncommand = ["runner"]\ncolor = "red"\n', "color must be"),
            ("absolute exec", 'name = "x"\nversion = "1"\ncommand = ["/usr/bin/nope"]\n', "command[0] must be a relative path"),
            ("escaping exec", 'name = "x"\nversion = "1"\ncommand = ["../nope"]\n', "escapes"),
            ("missing exec", 'name = "x"\nversion = "1"\ncommand = ["./nope"]\n', "command[0] executable missing"),
            ("env not table", 'name = "x"\nversion = "1"\ncommand = ["runner"]\nenv = 3\n', "env must be a table"),
            ("env bad key", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\n"9HOME" = "v"\n', "invalid env key"),
            ("env nonstring", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = 3\n', "env value for HOME must be a string"),
            ("env command substitution", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = "$(id)"\n', "contains a $("),
            ("env backtick", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = "`id`"\n', "contains a backtick"),
            ("env bare variable", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = "$HOME"\n', "unsupported $ expansion"),
            ("env unclosed", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = "${ALBOX_DATA_DIR"\n', "unclosed"),
            ("env invalid name", 'name = "x"\nversion = "1"\ncommand = ["runner"]\n[env]\nHOME = "${123}"\n', "invalid ${123} expansion"),
            ("command substitution", 'name = "x"\nversion = "1"\ncommand = ["runner", "$(id)"]\n', "contains a $("),
            ("command bare variable", 'name = "x"\nversion = "1"\ncommand = ["runner", "$HOME"]\n', "unsupported $ expansion"),
            ("command unclosed", 'name = "x"\nversion = "1"\ncommand = ["runner", "${DIR"]\n', "unclosed"),
            ("command invalid name", 'name = "x"\nversion = "1"\ncommand = ["runner", "${123}"]\n', "invalid ${123} expansion"),
        ]
        for label, text, expected in cases:
            data, app_dir = fixture(base, app_id="broken", values={
                "ALBOX_APP_DIR": "/opt/apps/broken",
            })
            if text is not None:
                (app_dir / "app.toml").write_text(text)
            error = expect_fatal(namespace, data, f"{label} was accepted")
            require(expected in error, f"{label}: {error!r} lacks {expected!r}")

        (app_dir / "app.toml").write_text(
            'name = "x"\nversion = "1"\ncommand = ["./nope"]\n')
        (app_dir / "nope").write_text("#!/bin/sh\n")
        error = expect_fatal(namespace, data, "non-executable command was accepted")
        require("not executable" in error, f"bad non-exec error: {error}")

        data, app_dir = fixture(base, prefix="/usr/local/apps", values={
            "ALBOX_APP_DIR": "/usr/local/apps/hello",
        })
        namespace["albox_app_write_manifest"](data)
        error = expect_fatal(namespace, data, "unsupported prefix was accepted")
        require("unsupported" in error, f"bad prefix error: {error}")
    print("manifest: generated, custom, both roots and broken cases checked")


def check_install_script():
    lines = FLUTTER_CLASS.read_text().splitlines()
    start = next(index for index, line in enumerate(lines) if line == "do_install() {")
    end = next(index for index in range(start + 1, len(lines)) if lines[index] == "}")
    body = "\n".join(lines[start:end + 1]) + "\n"
    with tempfile.TemporaryDirectory(prefix="albox-install-", dir=SCRATCH) as tmp:
        path = pathlib.Path(tmp) / "do_install.sh"
        path.write_text(body)
        result = subprocess.run(["sh", "-n", str(path)], capture_output=True, text=True)
        require(result.returncode == 0, f"do_install syntax: {result.stderr}")
    print("install: do_install passes sh -n")


def check_command_argv():
    with tempfile.TemporaryDirectory(prefix="albox-argv-", dir=SCRATCH) as tmp:
        base = pathlib.Path(tmp)
        data, app_dir = fixture(base, values={
            "ALBOX_APP_COMMAND": r"runner -b $\{ALBOX_APP_DIR}",
        })
        namespace = load_bbclass(APP_CLASS, "albox_app")
        namespace["albox_app_write_manifest"](data)
        parsed = tomllib.loads((app_dir / "app.toml").read_text())
        require(parsed["command"][1:] == ["-b", "${ALBOX_APP_DIR}"],
                f"escaped argv is {parsed['command']!r}")
        bin_dir = base / "bin"
        bin_dir.mkdir()
        runner = bin_dir / parsed["command"][0]
        marker = base / "marker"
        runner.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(marker) + '"\n')
        runner.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(bin_dir) + os.pathsep + env["PATH"]
        result = subprocess.run(parsed["command"], env=env, capture_output=True, text=True)
        require(result.returncode == 0, f"runner failed: {result.stderr}")
        require(marker.read_text() == "-b ${ALBOX_APP_DIR}\n", "wrong argv passed to runner")
        require(not (app_dir / "bin").exists(), "Flutter bundle unexpectedly has a bin wrapper")
    print("argv: parsed command runs directly with -b ${ALBOX_APP_DIR}")


def main():
    SCRATCH.mkdir(parents=True, exist_ok=True)
    check_static()
    check_manifests()
    check_install_script()
    check_command_argv()
    print("PASS albox-app layout: manifest, install and direct-command checks", flush=True)


if __name__ == "__main__":
    main()
