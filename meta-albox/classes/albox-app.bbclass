# T663: normative app-bundle contract shared by every Albox app backend and
# consumed by albox-launcher (T665).
#
# An app bundle is a directory named by its app ID. Image-shipped apps live
# under /usr/apps/<app>/; independently installed apps live in
# /opt/apps/<app>/. Both layouts use the same mandatory UTF-8 app.toml with:
#   name (required nonblank string), version (required nonblank string),
#   command (required argv array of strings, or a nonblank command-line string
#   parsed with shlex.split), icon (optional relative .png/.svg inside the
#   bundle), color (optional #RRGGBB/#RRGGBBAA), env (optional table of strings
#   expanded by albox-launcher, e.g. ${ALBOX_APP_DIR}, ${ALBOX_APP_ID},
#   ${ALBOX_DATA_DIR}). Unknown keys are ignored.
# The command runs directly, without a shell; a bare command[0] may come from
# PATH and an absolute executable outside the bundle is permitted when a
# dependency package supplies it. Icon lookup falls back to icon.png, then
# icon.svg, then the first character of the display name. T665 scans both
# roots and prefers a valid /opt/apps entry on same-ID collisions.

ALBOX_APP_PREFIX ?= "/opt/apps"
ALBOX_APP_NAME ?= "${BPN}"
ALBOX_APP_DIR = "${ALBOX_APP_PREFIX}/${ALBOX_APP_NAME}"
ALBOX_APP_TITLE ?= "${BPN}"
ALBOX_APP_VERSION ?= "${PV}"
ALBOX_APP_COMMAND ?= ""
ALBOX_APP_ENV ?= ""
ALBOX_APP_ICON ?= ""
ALBOX_APP_COLOR ?= ""

FILES:${PN} = "${ALBOX_APP_DIR}"

python albox_app_write_manifest() {
    import os
    import re
    import shlex

    def quote(value):
        return ('"' + value.replace('\\', '\\\\').replace('"', '\\"')
                .replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t') + '"')

    manifest = os.path.join(d.getVar('D'), d.getVar('ALBOX_APP_DIR').lstrip('/'), 'app.toml')
    if os.path.exists(manifest):
        return

    command = (d.getVar('ALBOX_APP_COMMAND') or '').strip()
    if not command:
        bb.fatal(f'{d.getVar("PN")}: ALBOX_APP_COMMAND must not be empty')
    try:
        argv = shlex.split(command.replace(r'$\{', '${'))
    except ValueError as error:
        bb.fatal(f'{d.getVar("PN")}: invalid ALBOX_APP_COMMAND: {error}')
    argv = [arg.replace(r'$\{', '${') for arg in argv]

    env_text = (d.getVar('ALBOX_APP_ENV') or '').strip()
    entries = []
    if env_text:
        try:
            tokens = shlex.split(env_text.replace(r'$\{', '${'))
        except ValueError as error:
            bb.fatal(f'{d.getVar("PN")}: invalid ALBOX_APP_ENV: {error}')
        tokens = [token.replace(r'$\{', '${') for token in tokens]
        seen = set()
        for token in tokens:
            key, separator, value = token.partition('=')
            if not separator:
                bb.fatal(f'{d.getVar("PN")}: invalid ALBOX_APP_ENV entry: {token!r}')
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
                bb.fatal(f'{d.getVar("PN")}: invalid ALBOX_APP_ENV key: {key!r}')
            if key in seen:
                bb.fatal(f'{d.getVar("PN")}: duplicate ALBOX_APP_ENV key: {key!r}')
            seen.add(key)
            entries.append((key, value))

    lines = [
        'name = ' + quote(d.getVar('ALBOX_APP_TITLE') or ''),
        'version = ' + quote(d.getVar('ALBOX_APP_VERSION') or ''),
        'command = [' + ', '.join(quote(arg) for arg in argv) + ']',
    ]
    if entries:
        lines.append('')
        lines.append('[env]')
        lines.extend(f'{key} = {quote(value)}' for key, value in entries)
    icon = (d.getVar('ALBOX_APP_ICON') or '').strip()
    color = (d.getVar('ALBOX_APP_COLOR') or '').strip()
    if icon:
        lines.append('icon = ' + quote(icon))
    if color:
        lines.append('color = ' + quote(color))

    os.makedirs(os.path.dirname(manifest), exist_ok=True)
    with open(manifest, 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(lines) + '\n')
    os.chmod(manifest, 0o644)
}

python albox_app_check_layout() {
    import os
    import re
    import stat
    import tomllib

    prefix = d.getVar('ALBOX_APP_PREFIX') or ''
    if prefix not in ('/opt/apps', '/usr/apps'):
        bb.fatal(f'{d.getVar("PN")}: unsupported ALBOX_APP_PREFIX {prefix!r}')

    app_id = d.getVar('ALBOX_APP_NAME') or ''
    if not app_id or app_id in ('.', '..') or '/' in app_id or app_id.startswith('.'):
        bb.fatal(f'{d.getVar("PN")}: invalid app directory name {app_id!r}')

    app_dir = os.path.join(d.getVar('D'), prefix.lstrip('/'), app_id)
    if not os.path.isdir(app_dir):
        bb.fatal(f'{app_dir}: app directory missing')
    manifest = os.path.join(app_dir, 'app.toml')
    if not os.path.isfile(manifest):
        bb.fatal(f'{manifest}: app.toml missing')

    try:
        with open(manifest, 'rb') as stream:
            data = tomllib.load(stream)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        bb.fatal(f'{manifest}: invalid app.toml: {error}')

    name = data.get('name')
    if not isinstance(name, str) or not name.strip():
        bb.fatal(f'{manifest}: name must be a nonblank string')
    version = data.get('version')
    if not isinstance(version, str) or not version.strip():
        bb.fatal(f'{manifest}: version must be a nonblank string')

    command = data.get('command')
    if isinstance(command, str):
        import shlex
        try:
            argv = shlex.split(command)
        except ValueError as error:
            bb.fatal(f'{manifest}: malformed command string: {error}')
    elif isinstance(command, list):
        argv = command
    else:
        bb.fatal(f'{manifest}: command must be a string or argv array')
    if not argv or any(not isinstance(arg, str) for arg in argv) or not argv[0].strip():
        bb.fatal(f'{manifest}: command must be a nonempty argv array of strings')

    def check_expand(value, field):
        index = 0
        while index < len(value):
            if value[index] == '`':
                bb.fatal(f'{manifest}: {field} contains a backtick')
            if value[index] != '$':
                index += 1
                continue
            index += 1
            if index < len(value) and value[index] == '(':
                bb.fatal(f'{manifest}: {field} contains a $( substitution')
            if index >= len(value) or value[index] != '{':
                bb.fatal(f'{manifest}: {field} has an unsupported $ expansion')
            end = value.find('}', index + 1)
            if end < 0:
                bb.fatal(f'{manifest}: {field} has an unclosed ${{')
            name = value[index + 1:end]
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
                bb.fatal(f'{manifest}: {field} has an invalid ${{{name}}} expansion')
            index = end + 1

    for index, arg in enumerate(argv):
        check_expand(arg, f'command[{index}]')

    env = data.get('env')
    if env is not None:
        if not isinstance(env, dict):
            bb.fatal(f'{manifest}: env must be a table')
        for key, value in env.items():
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
                bb.fatal(f'{manifest}: invalid env key {key!r}')
            if not isinstance(value, str):
                bb.fatal(f'{manifest}: env value for {key} must be a string')
            check_expand(value, f'env[{key}]')

    def relative_path(value, field):
        if not isinstance(value, str) or not value or value.startswith('/'):
            bb.fatal(f'{manifest}: {field} must be a relative path inside {prefix}/{app_id}')
        target = os.path.realpath(os.path.join(app_dir, value))
        root = os.path.realpath(app_dir)
        if os.path.commonpath([root, target]) != root or target == root:
            bb.fatal(f'{manifest}: {field} escapes the app directory: {value}')
        return target

    icon = data.get('icon')
    if icon is not None:
        target = relative_path(icon, 'icon')
        if not icon.lower().endswith(('.png', '.svg')):
            bb.fatal(f'{manifest}: icon must be a .png or .svg file')
        if not os.path.isfile(target):
            bb.fatal(f'{manifest}: icon file missing: {icon}')

    for fallback in ('icon.png', 'icon.svg'):
        path = os.path.join(app_dir, fallback)
        if os.path.lexists(path):
            if not os.path.isfile(path):
                bb.fatal(f'{manifest}: {fallback} must be a regular file')

    color = data.get('color')
    if color is not None and (not isinstance(color, str) or
                              not re.fullmatch(r'#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?', color)):
        bb.fatal(f'{manifest}: color must be #RRGGBB or #RRGGBBAA')

    executable = relative_path(argv[0], 'command[0]') if os.path.dirname(argv[0]) else None
    if executable is not None and not os.path.isfile(executable):
        bb.fatal(f'{manifest}: command[0] executable missing: {argv[0]}')
    if executable is not None and not os.access(executable, os.X_OK):
        bb.fatal(f'{manifest}: command[0] is not executable: {argv[0]}')
}

do_install[postfuncs] += "albox_app_write_manifest albox_app_check_layout"
