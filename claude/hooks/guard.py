#!/usr/bin/env python3
"""Hooks for the Claude Code model-routing plugin.

1. SessionStart (--session-start): injects a compact routing reminder so users do not
   need a manual ~/.claude/CLAUDE.md line to activate the skill.
2. PreToolUse(Agent), only for this plugin's agents (`model-routing:*`):
   - Asks the user to confirm effort="max" (RULES.md: only when the user names it).
   - Blocks Mode: review on write-capable agents, Mode: implement on read-only agents.
   - Nudges via additionalContext when a write-agent brief omits a runnable check.
3. PreToolUse(SHELL_TOOLS), only inside this plugin's subagents:
   - Blocks remote shell/transfer (ssh/scp/sftp/rsync remote) and hardware bus/device nodes,
     and commands that drive a robot (ros2 topic pub) or write firmware (openocd).
   - In reviewer, reviewer-lite and researcher, also blocks commands that change files outside the
     temp folder, git state, installed packages or services.

The main session is never touched, and neither are built-in agents, your own agents and other plugins' agents,
unless MODEL_ROUTING_GUARD=all: then 2 and 3 cover every subagent, by the same bare names (for agents copied to
~/.claude/agents). MODEL_ROUTING_GUARD=off turns 2 and 3 off. This catches mistakes; it is not a sandbox: a script
the agent runs can still do anything the user can.
"""
import getopt, json, os, posixpath, re, sys

SESSION_REMINDER = (
    'model-routing plugin active: before any Agent call, follow the model-routing skill. '
    'Stay in main (do not delegate) for 1-2 file easy tasks or single lookups; reuse a warm '
    'subagent via SendMessage for same-scope follow-ups; pass effort="max" only when the user names it; keep '
    'reviews on reviewer/reviewer-lite and read-only planning/research on researcher.'
)

PLUGIN = 'model-routing:'
WRITE_AGENTS = {'implementer', 'implementer-hard', 'architect', 'critical'}
READONLY_AGENTS = {'scout', 'classifier', 'reader', 'extractor', 'reviewer-lite', 'reviewer', 'researcher'}
READONLY_BASH_AGENTS = {'reviewer', 'reviewer-lite', 'researcher'}
# Every tool that takes a shell `command`; keep the PreToolUse matcher in hooks.json in step.
SHELL_TOOLS = {'Bash', 'PowerShell', 'Monitor', 'mcp__terminal__run_in_terminal'}

MODE_REVIEW_RE = re.compile(r'(?im)^\s*mode\s*:\s*review\b')
MODE_IMPLEMENT_RE = re.compile(r'(?im)^\s*mode\s*:\s*implement\b')
CHECK_HINT_RE = re.compile(r'(?i)\b(checks?|tests?|pytest|unittest|vitest|jest|ctest|verify|build|lint|eslint|tsc|mypy|ruff)\b|\brun\s*:\s*\S')

# --- what a command is ---
REMOTE = {'ssh', 'scp', 'sftp', 'mosh', 'autossh', 'sshpass', 'ssh-copy-id',
          'enter-pssession', 'new-pssession', 'invoke-command'}
BUS_TOOLS = {'cansend', 'candump', 'cangen', 'canplayer', 'slcand', 'gpioset', 'gpioget', 'gpiomon',
             'i2cset', 'i2cget', 'i2cdump', 'i2cdetect', 'i2ctransfer'}
# Commands that move a robot, by their first one or two operands. A simulation looks the same from here: main runs those.
ROBOT_COMMANDS = {
    'ros2': {'topic pub', 'service call', 'action send_goal', 'param set', 'param load', 'lifecycle set', 'control switch_controllers',
             'control set_controller_state', 'control set_hardware_component_state', 'control load_controller', 'control unload_controller'},
    'rostopic': {'pub'}, 'rosservice': {'call'}, 'rosparam': {'set', 'load'},
    'west': {'flash', 'debug', 'attach'}, 'arduino-cli': {'upload', 'monitor', 'burn-bootloader'}, 'pio': {'device monitor'},
}
# Build tools that write to a board when one of these is among their arguments.
UPLOAD_WORDS = {'pio': re.compile(r'(?:-t|--target=)?(?:upload\w*|program)$'), 'idf.py': re.compile(r'(?:[\w-]+-)?flash$|monitor$'),
                'arduino-cli': re.compile(r'-u$|--upload$')}
FLASHERS = {'esptool', 'espefuse', 'avrdude', 'openocd', 'pyocd', 'st-flash', 'stm32_programmer_cli', 'dfu-util', 'picotool',
            'jlinkexe', 'nrfjprog', 'bossac', 'teensy_loader_cli'}
FLASHER_OFFLINE = {'version', 'elf2image', 'merge_bin', 'merge-bin', 'image_info', 'image-info'}   # esptool on files only
CAN_INTERFACE = re.compile(r'(?:sl)?can\d+$')  # vcan is virtual: simulation only
DEVICE = re.compile(r'(?<![\w.-])/dev/(?:ttyUSB|ttyACM|ttyAMA|ttyS\d|ttyTHS|spidev|i2c-|gpiochip|hidraw|can\d|serial|tty\.|cu\.)')
MENTIONS = {'echo', 'printf', 'git', 'gh', 'glab', 'ls', 'stat', 'test', '[', '[['}  # only name a device, never open it
PATTERN_FIRST = {'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'sed', 'awk', 'gawk', 'mawk', 'jq'}  # first operand is text

SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh', 'ash', 'fish'}
# Commands that run the command after them: (options that take a value, operands before that command).
WRAPPERS = {
    'sudo': ('-u -g -h -p -C -r -t -T -U -D --user --group', 0), 'spawn': ('', 0), 'doas': ('-u -C', 0), 'env': ('-u -C', 0), 'nohup': ('', 0),
    'setsid': ('', 0), 'command': ('', 0), 'builtin': ('', 0), 'exec': ('-a', 0), 'time': ('-f -o', 0),
    'nice': ('-n', 0), 'ionice': ('-c -n -p', 0), 'stdbuf': ('-i -o -e', 0), 'timeout': ('-k -s', 1),
    'watch': ('-n', 0), 'strace': ('-e -o -p -s', 0), 'xargs': ('-I -n -P -L -d -s -a -E', 0),
}
# Tools that run the command after one of these words: `uv run ssh host`.
RUNNERS = {'rtk': {'proxy'}, 'npx': set(), 'bunx': set(), 'uvx': set(), 'busybox': set(), 'direnv': {'exec'},
           **{t: {'run', 'exec'} for t in ('uv', 'poetry', 'pipenv', 'pixi', 'hatch', 'conda', 'mamba', 'mise')},
           **{t: {'exec', 'x'} for t in ('npm', 'pnpm', 'yarn', 'bun', 'bundle')}}   # their `run` takes a script name
# Commands that run another one somewhere in their arguments: every argument is tried as a command.
LAUNCHERS = {'tmux', 'screen', 'expect', 'parallel', 'su', 'flock', 'script', 'entr', 'chroot', 'unshare', 'nsenter'}
RESERVED = {'{', '}', '!', 'if', 'then', 'elif', 'else', 'fi', 'while', 'until', 'do', 'done', 'esac', 'coproc'}

DELETERS = {'rm', 'rmdir', 'unlink', 'shred', 'mv', 'chmod', 'chown', 'chgrp'}
WRITERS = {'truncate', 'touch', 'tee'}
COPIERS = {'cp', 'install', 'ln', 'rsync'}
GIT_VALUE_OPTIONS = {'-c', '--git-dir', '--work-tree', '--namespace', '--exec-path', '--config-env'}
GIT_MUTATING = {
    'add', 'am', 'checkout', 'cherry-pick', 'clean', 'commit', 'filter-branch', 'filter-repo', 'gc', 'init', 'merge',
    'mv', 'prune', 'pull', 'push', 'read-tree', 'rebase', 'replace', 'reset', 'restore', 'revert', 'rm', 'switch',
    'update-index', 'update-ref',
}
GIT_READING = {  # subcommands that both read and write: first operands that only read
    'stash': {'list', 'show'}, 'bisect': {'log', 'view', 'visualize'}, 'notes': {None, 'list', 'show'},
    'submodule': {None, 'status', 'summary'}, 'sparse-checkout': {'list'}, 'remote': {None, 'show', 'get-url'},
}
# A worktree shares branches, tags and stashes with the user's repository; only these stay inside its folder.
GIT_WORKTREE_LOCAL = {'add', 'apply', 'bisect', 'checkout', 'clean', 'mv', 'read-tree', 'restore', 'rm', 'sparse-checkout',
                      'switch', 'update-index'}
GH_READING = {None, 'view', 'list', 'diff', 'checks', 'status', 'watch', 'download', 'clone', 'verify', 'get', 'token',
              'issues', 'prs', 'repos', 'code', 'commits', 'check', 'lint', 'trace', 'item-list', 'field-list'}
GIT_LISTING = re.compile(r'-[larvn]\w*$|--(?:list|all|remotes|contains|no-contains|merged|no-merged|points-at|sort|format|show-current|verify)\b')
PACKAGE_VERBS = {'install', 'uninstall', 'add', 'remove', 'upgrade', 'update', 'ci', 'i', 'un', 'rm', 'link', 'sync', 'get'}
PUBLISH_VERBS = {'publish', 'unpublish', 'push', 'upload'}
PACKAGE_MANAGERS = {'pip', 'pip3', 'pipx', 'uv', 'npm', 'pnpm', 'yarn', 'bun', 'apt', 'apt-get', 'dnf', 'yum', 'brew',
                    'cargo', 'gem', 'poetry', 'conda', 'mamba', 'go', 'snap', 'bundle', 'composer', 'twine'}
PACKAGE_FOLDER_OPTIONS = {'--prefix', '-C', '--dir', '--manifest-path', '--directory', '--project', '--cwd', '-t', '--target',
                          '--python'}
PROJECT_LOCAL = {'uv', 'npm', 'pnpm', 'yarn', 'bun', 'cargo', 'go', 'poetry', 'bundle', 'composer'}
PACKAGE_VALUE_OPTIONS = PACKAGE_FOLDER_OPTIONS | {'-w', '--workspace', '--filter', '-o', '-n', '-p', '--name'}
SERVICE_VERBS = {'start', 'stop', 'restart', 'reload', 'enable', 'disable', 'mask', 'unmask', 'kill', 'daemon-reload',
                 'load', 'unload', 'bootstrap', 'bootout', 'kickstart'}

SAFE_TARGET = re.compile(r'/dev/(?:null|stdout|stderr|tty|fd/\d+)$|\$null$|NUL$')
MKTEMP = '/tmp/.mktemp'      # stands for whatever $(mktemp) prints
ITEMS = '\x1f'               # joins the items of an array; str.split() and \s take it for a space
UNKNOWN = '$(...)'           # stands for text only known at run time; a leading $ is never a temp path

ASSIGNMENT = re.compile(r'([A-Za-z_]\w*)(\+?)=(.*)$', re.S)
VARIABLE = re.compile(r'\$([A-Za-z_]\w*|[?$!#@*\-\d])')
BRACED = re.compile(r'\$\{([A-Za-z_]\w*)')
REDIRECT = re.compile(r'&>>?|<<<|<<-?|<>|<&|<|>>|>\||>&|>')
PLAIN = re.compile(r'''[^\s\\'"$`#<>()&;|]+''')
OR_LEAVE = re.compile(r'\|\|\s*(?:\{\s*)?(?:echo\b[^;&|\n]*(?:>&2\s*)?[;\n]\s*)?(?:exit|return)\b')
SEPARATOR = re.compile(r'&&|\|\||\|&|[;&|\n]')


class _Unbalanced(ValueError):
    pass


class _Command:
    def __init__(self, words, files, stdin, feeds, cwd, sure, venv):
        self.judged = set()         # launcher calls already found harmless, so nested ones are read once
        self.words, self.files, self.stdin = words, files, stdin
        self.feeds = feeds          # the commands piped into this one
        self.cwd, self.sure, self.venv = cwd, sure, venv


class _Shell:
    """Just enough of a shell reader to tell the commands that run from text that only looks like one."""

    def __init__(self, src, readonly=False, project='', scratch='', variables=None, cwd=None, sure=0, depth=0):
        self.src, self.readonly, self.project, self.scratch = src, readonly, project, scratch
        self.variables = dict(variables or {})
        self.cwd = cwd      # folder a `cd` in this command moved to; None: still where the session is
        self.sure = sure    # 0: the cd may have failed, 1: it worked for this && chain, 2: it worked
        self.depth, self.out = depth, []
        self.links = {}     # links this command makes: path -> what it points to, None when unknown
        self.venv = False   # a virtual environment in the temp folder is active
        self.errexit = False
        self.adds_worktree = 'worktree add' in src
        self.clones = bool(re.search(r'\bgit (?:clone|init)\b', src))

    # --- reading ---

    def read(self):
        try:
            self._commands(0)
        except (_Unbalanced, RecursionError):  # the shell would refuse this too; check the bare words
            self.src, self.out = re.sub(r'["\'`(){}$]', ' ', self.src), []
            self._commands(0)
        return self

    def _commands(self, pos, close=None, data=False):
        """Record every simple command from pos on; return the position after `close`. data: words only."""
        src, n = self.src, len(self.src)
        words, files, stdin, start = [], [], [], len(self.out)
        pipeline = []       # commands of this pipeline, without those inside $(...)
        heredocs = []       # (delimiter, strip tabs, quoted, stdin list of its command)
        word = redirect = None
        quoted = False

        def end_word():
            nonlocal word, redirect, quoted
            if word is None:
                return
            if redirect is None:
                words.append(word)
            elif redirect in ('<<', '<<-'):
                heredocs.append((word, redirect == '<<-', quoted, stdin))
            elif redirect == '<<<':
                stdin.append(word)
            elif not (redirect in ('>&', '<&') and re.match(r'\d*-?$', word)):
                files.append((redirect, word))
            word, redirect, quoted = None, None, False

        def end_command(separator):
            nonlocal words, files, stdin, start
            end_word()
            if (words or files) and not data:
                pipeline.append(_Command(words, files, stdin, self.out[start:], self.cwd, self.sure, self.venv))
                self.out.append(pipeline[-1])
                self._track(words, separator, bool(OR_LEAVE.match(src, pos)))
            words, files, stdin = [], [], []
            if separator not in ('|', '|&'):
                start = len(self.out)
                pipeline.clear()

        while pos < n:
            c = src[pos]
            testing = '[[' in words[:3] and ']]' not in words  # inside [[ ]], < > ( ) && || only compare
            if c == close:
                end_command(close)
                return pos + 1
            if c == '\\':
                if src[pos + 1:pos + 2] != '\n':
                    word, quoted = (word or '') + src[pos + 1:pos + 2], True
                pos += 2
            elif c == "'" or src.startswith("$'", pos):
                m = re.compile(r"'[^']*'" if c == "'" else r"\$'(?:\\.|[^'\\])*'", re.S).match(src, pos)
                if not m:
                    raise _Unbalanced
                word, quoted, pos = (word or '') + m.group().split("'", 1)[1][:-1], True, m.end()
            elif c == '"' or src.startswith('$"', pos):
                text, pos = self._text(pos + (1 if c == '"' else 2), '"')
                word, quoted = (word or '') + text, True
            elif c in '$`':
                text, pos = self._expand(pos)
                word = (word or '') + text
            elif c == '#' and word is None:
                end = src.find('\n', pos)
                pos = n if end < 0 else end
            elif c in ' \t\r':
                end_word()
                pos += 1
            elif testing and c in '<>()&|':
                word, pos = (word or '') + c, pos + 1
            elif c in '<>' and src.startswith('(', pos + 1):  # process substitution
                pos = self._scoped(pos + 2, ')')
                word = (word or '') + '/dev/fd/9'
            elif c in '<>' or src.startswith('&>', pos):
                if word is not None and not quoted and re.match(r'\d+$|\{\w+\}$', word):
                    word = None     # the file descriptor in 2>
                end_word()
                m = REDIRECT.match(src, pos)
                redirect, pos = m.group(), m.end()
            elif c == '(':
                if word is None and src.startswith('((', pos):  # arithmetic
                    pos = self._text(pos + 2, '))')[1]
                elif word is None and redirect is None and all(w in RESERVED or w == 'time' for w in words):
                    pos = self._scoped(pos + 1, ')')
                elif re.compile(r'\(\s*\)').match(src, pos):  # f() { ...; }
                    word, words, pos = None, [], src.index(')', pos) + 1
                else:  # array or extglob: keep its text, so "${cmd[@]}" can be read later
                    end = self._commands(pos + 1, ')', data=True)
                    items = re.sub(r'["\']', '', src[pos + 1:end - 1]).split()
                    word, pos = (word or '') + ITEMS.join(items), end
            elif c == ')':  # a case pattern, a|b) included
                self.out[start:] = [command for command in self.out[start:] if command not in pipeline]
                word, words, files, redirect, pos = None, [], [], None, pos + 1
            elif c in ';&|\n':
                m = SEPARATOR.match(src, pos)
                end_command(m.group())
                pos = m.end()
                if c == '\n':
                    for heredoc in heredocs:
                        pos = self._heredoc(pos, *heredoc)
                    heredocs = []
            else:
                m = PLAIN.match(src, pos)
                text = m.group() if m else c
                word, pos = (word or '') + text, pos + len(text)
        if close:
            raise _Unbalanced
        end_command('\n')
        return pos

    def _scoped(self, pos, close):
        """Commands in a subshell: a cd or an assignment inside does not reach the commands after it."""
        saved = self.cwd, self.sure, dict(self.variables)
        pos = self._commands(pos, close)
        self.cwd, self.sure, self.variables = saved
        return pos

    def _heredoc(self, pos, delimiter, strip_tabs, quoted, stdin):
        lines = []
        while pos < len(self.src):
            end = self.src.find('\n', pos)
            end = len(self.src) if end < 0 else end
            line, pos = self.src[pos:end], end + 1
            if (line.lstrip('\t') if strip_tabs else line) == delimiter:
                break
            lines.append(line)
        body = '\n'.join(lines)
        stdin.append(body if quoted else self._part(body)._text(0, None)[0])
        return pos

    def _part(self, text):
        part = self._child(text)
        part.out = self.out
        return part

    def _child(self, text):
        child = _Shell(text, self.readonly, self.project, self.scratch, self.variables, self.cwd, self.sure, self.depth + 1)
        child.venv, child.errexit, child.adds_worktree = self.venv, self.errexit, child.adds_worktree or self.adds_worktree
        child.clones = child.clones or self.clones
        child.links = self.links
        return child

    def _text(self, pos, end):
        """Text up to `end` with double-quote rules: only $ and backticks run something."""
        src, buf = self.src, []
        while pos < len(src):
            c = src[pos]
            if end and src.startswith(end, pos):
                return ''.join(buf), pos + len(end)
            if c == '\\':
                following = src[pos + 1:pos + 2]
                buf.append('' if following == '\n' else following if following in '"\\$`' else c + following)
                pos += 2
            elif c in '$`':
                text, pos = self._expand(pos)
                buf.append(text)
            elif c == '"' and end:  # quotes inside ${...} or $((...))
                text, pos = self._text(pos + 1, '"')
                buf.append(text)
            else:
                buf.append(c)
                pos += 1
        if end:
            raise _Unbalanced
        return ''.join(buf), pos

    def _expand(self, pos):
        """The text of the $... or `...` at pos and the position after it; commands inside are recorded."""
        src, first = self.src, len(self.out)
        if src[pos] == '`':
            m = re.compile(r'`((?:\\.|[^`\\])*)`', re.S).match(src, pos)
            if not m:
                raise _Unbalanced
            self._part(re.sub(r'\\([`\\$])', r'\1', m.group(1)))._commands(0)
            return self._output(first), m.end()
        if src.startswith('$((', pos):
            return '0', self._text(pos + 3, '))')[1]
        if src.startswith('$(', pos):
            pos = self._scoped(pos + 2, ')')
            return self._output(first), pos
        if src.startswith('${', pos):
            m = BRACED.match(src, pos)
            text, pos = self._text(pos + 2, '}')
            return self._value(m and m.group(1), '${' + text + '}'), pos
        m = VARIABLE.match(src, pos)
        if m:
            return self._value(m.group(1), m.group()), m.end()
        return '$', pos + 1

    def _output(self, first):
        """What a command substitution prints, as far as it matters: the path of a new temp file."""
        ran = self.out[first:]
        for cmd in ran:
            args = cmd.words[1:]
            where = [a for a in args if not a.startswith('-')]
            in_default = not where or any(re.match(r'-[a-z]*t$|--tmpdir$', a) for a in args)
            if cmd.words[:1] != ['mktemp'] or not in_default and ('=' in ''.join(args) or not self._in_temp(where[0] + '/x', cmd)):
                return UNKNOWN
        return MKTEMP if ran else UNKNOWN

    def _value(self, name, raw):
        if name in self.variables:
            return self.variables[name]
        if name in ('TMPDIR', 'TMP', 'TEMP'):
            return '/tmp'
        return self.cwd if name == 'PWD' and self.cwd else raw

    def _track(self, words, separator, or_leave):
        """Follow assignments and cd, so writes to a temp folder can be told from writes to the project."""
        if words[:1] and words[0] in ('export', 'local', 'declare', 'readonly', 'typeset'):
            words = [w for w in words[1:] if not w.startswith('-')]
        if self.sure == 1 and separator not in ('&&', '|', '|&'):
            self.sure = 0   # the commands after this one run even when the cd before it failed
        words = [w for w in words if w not in RESERVED]
        found = [ASSIGNMENT.match(w) for w in words]
        if words and all(found):
            for name, more, value in (m.groups() for m in found):
                self.variables[name] = self.variables.get(name, UNKNOWN) + value if more else value
            return
        while words and ASSIGNMENT.match(words[0]):  # IFS= read -r line
            words = words[1:]
        name, args = words[0] if words else '', [w for w in words[1:] if not w.startswith('-')]
        if name in ('for', 'select') and args:
            items = args[2:]    # safe to stand for each other only when all are temp paths
            self.variables[args[0]] = items[0] if items and all(self._in_temp(w, self) for w in items) else UNKNOWN
        elif name in ('read', 'unset', 'mapfile', 'readarray'):
            self.variables.update((a, UNKNOWN) for a in args)
        elif name in ('.', 'source') and args and args[0].endswith('/activate'):
            self.venv = self._in_temp(args[0], self, follow=False)
        elif name == 'ln':
            self._link(words[1:])
        elif name == 'deactivate':
            self.venv = False
        elif name in ('cd', 'pushd'):
            to = args[0] if args else '~'
            # a failed cd stays where it was, which is just as fine when that is a temp folder too
            stays_in_temp = self.sure == 2 and self.cwd and self._in_temp(self.cwd + '/x', self)
            self.cwd = self._absolute(to, self.cwd)
            works = stays_in_temp or or_leave or self.errexit and separator != '&&' or self.cwd and (self.cwd.startswith(MKTEMP) or os.path.isdir(self.cwd))
            self.sure = 2 if works else int(separator == '&&')
        elif name == 'popd':
            self.cwd = None
        elif name == 'set' and any(re.match(r'-\w*e', w) for w in words):
            self.errexit = True

    def _link(self, args):
        flags = ''.join(a[1:] for a in args if re.match(r'-[A-Za-z]+$', a))
        into = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == '-t'), None)
        targets = [a for a in args if not a.startswith('-') and a != into]
        if not into and len(targets) > 1:
            last = targets.pop()
            where = self._absolute(last, self.cwd)
            if len(targets) == 1 and (re.search('[nT]', flags) or not (last.endswith('/') or where == MKTEMP or where and os.path.isdir(where))):
                if where:
                    self.links[where] = self._absolute(targets[0], posixpath.dirname(where) if 's' in flags else self.cwd)
                return
            into = last
        folder = self._absolute(into or '.', self.cwd)
        for target in targets if folder else ():
            self.links[posixpath.join(folder, posixpath.basename(target.rstrip('/')))] = self._absolute(
                target, folder if 's' in flags else self.cwd)

    # --- paths ---

    @staticmethod
    def _absolute(path, cwd=None):
        """Normalized absolute path, or None when it depends on something unknown."""
        if os.name == 'nt':
            path = re.sub(r'^/([A-Za-z])/', r'\1:/', path.replace('\\', '/')).lower()
        if path.startswith(('$', '~')) or not path:
            return None
        if not re.match(r'/|[A-Za-z]:/', path):
            if not cwd:
                return None
            path = cwd + '/' + path
        return re.sub(r'^/private(?=/(?:tmp|var)(?:/|$))', '', posixpath.normpath(path))    # the same folder on macOS

    def _in_temp(self, path, cmd, destroy=False, follow=True):
        """True for a path inside a temp folder that is not the project itself, also after following links.
        destroy: be sure about it; a link itself may go, so only its folder is followed."""
        if ITEMS in path:
            return all(self._in_temp(item, cmd, destroy, follow) for item in path.split(ITEMS))
        relative = not re.match(r'/|[A-Za-z]:/', path)
        written, path = path, self._absolute(path, cmd.cwd)
        if not path or relative and destroy and not cmd.sure or not self._under_temp(path, destroy):
            return False
        if not follow:
            return True
        real = self._real(cmd.cwd + '/' + written if relative else written, destroy)
        return real == path or bool(real) and self._under_temp(real, destroy, self._real)

    def _under_temp(self, path, destroy, view=lambda path: path):
        """view: how to see the temp folders and the project, as written or with links followed."""
        inside = lambda root: root and path.startswith(root.rstrip('/') + '/')
        scratch, project = (view(p) if p else '' for p in (self.scratch, self.project))
        if inside(scratch):
            return True
        for root in {'/tmp', '/var/tmp', '/dev/shm', '/var/folders',
                     self._absolute(os.environ.get('TMPDIR') or os.environ.get('TEMP') or '')}:
            root = root and view(root)
            if inside(root):
                if destroy and (path[len(root) + 1:].startswith('*') or (project or '').startswith(path + '/')):
                    return False    # takes other programs' files or the project along
                project_here = project and project.startswith(root + '/')
                return not (project_here and (path + '/').startswith(project.rstrip('/') + '/'))
        return False

    def _real(self, path, keep_last=False):
        """The path with links followed, those this command makes included; None when it depends on something unknown."""
        last = ''
        if keep_last and posixpath.basename(path.rstrip('/')) not in ('', '.', '..'):
            path, last = posixpath.split(path.rstrip('/'))
        for _ in range(10):
            plain = self._absolute(path)
            link = next((link for link in self.links if plain and (plain + '/').startswith(link + '/')), None)
            if link is None:
                try:
                    return self._absolute(posixpath.join(os.path.realpath(path), last))
                except (OSError, ValueError):
                    return None
            if self.links[link] is None:
                return None
            path = self.links[link] + plain[len(link):]
        return None     # links in a circle

    def _may_write(self, path, cmd):
        return bool(SAFE_TARGET.match(path)) or self._in_temp(path, cmd)

    # --- judging ---

    def judge(self):
        """The first problem as (kind, label), kind 'remote' or 'readonly', or None."""
        for cmd in self.out:
            for operator, target in cmd.files:
                if DEVICE.search(target):
                    return 'remote', 'hardware device node'
                if self.readonly and '>' in operator and not self._may_write(target, cmd):
                    return 'readonly', 'shell output redirection to a file outside the temp folder'
            problem = self._judge(cmd.words, cmd)
            if problem:
                return problem
        return None

    def _script(self, text, cmd):
        if self.depth > 8:
            return None
        child = self._child(text)
        child.cwd, child.sure, child.venv = cmd.cwd, cmd.sure, cmd.venv
        return child.read().judge()

    def _judge(self, words, cmd, prefix=()):
        words, settings = list(words), list(prefix)
        while words and (words[0] in RESERVED or words[0] == 'function' or ASSIGNMENT.match(words[0])):
            if ASSIGNMENT.match(words[0]):
                settings.append(words[0])
            words = words[2 if words[0] == 'function' else 1:]
        if not words or not words[0].strip():
            return None
        if re.search(r'\s', words[0]) and not words[0].startswith('/'):  # CMD="ssh host"; $CMD ls
            words = words[0].split() + words[1:]
        # ./install and the like are the project's own scripts, not the system command
        name = words[0] if words[0].startswith('./') else posixpath.basename(words[0].replace('\\', '/')).lower()
        name, args = re.sub(r'\.exe$', '', name), words[1:]

        if name in WRAPPERS:
            return self._wrapped(name, args, cmd, settings)
        if name in RUNNERS and (args[:1] and args[0] in RUNNERS[name] or not RUNNERS[name] or name == 'rtk'):
            rest = args[1:] if args[:1] and args[0] in RUNNERS[name] else args
            rest = rest[1:] if name == 'direnv' else rest       # its folder
            while rest and rest[0].startswith('-'):
                rest = rest[1:]
            return self._judge(rest, cmd, settings)
        if name in SHELLS:
            for i, arg in enumerate(args):
                if re.match(r'-[a-z]*c[a-z]*$', arg):
                    rest = [a for a in args[i + 1:] if not a.startswith('-')]
                    return self._script(rest[0], cmd) if rest else None
                if not arg.startswith('-'):
                    return self._remote(name, args, cmd, settings)  # a script file: not read
            fed = cmd.stdin + [t for c in cmd.feeds for t in [' '.join(c.words[1:])] + c.stdin]
            return next(filter(None, (self._script(text, cmd) for text in fed)), None)
        if name == 'eval':
            return self._script(' '.join(args), cmd)
        if name in LAUNCHERS or name == 'find':
            key = tuple(words), any(map(DEVICE.search, settings))
            if key in cmd.judged:
                return None
            cmd.judged.add(key)
        if name in LAUNCHERS:
            for i, arg in enumerate(args[:20]):     # shortcut: a command further back is missed; raise it if one shows up
                problem = self._script(arg, cmd) if re.search(r'\s', arg) else self._judge(args[i:i + 50], cmd)
                if problem:
                    return problem
            return self._remote(name, args, cmd, settings)
        if re.match(r'python[\d.]*$|py$', name):
            module = self._module(args)
            if module and (module[0] in ('pip', 'uv') or module[0] in FLASHERS):
                name, args = module[0], module[1:]
                words = [words[0]] + args
        if name == 'find':
            problem = self._find(args, cmd)
            if problem:
                return problem
        return self._remote(name, args, cmd, settings) or (self.readonly and self._readonly(name, words, args, cmd)) or None

    @staticmethod
    def _module(args):
        """[module, its arguments...] of `python -I -m module ...`, or [] when python runs something else."""
        i = 0
        while i < len(args) and args[i].startswith('-'):
            m = re.match(r'-[A-Za-z]*?([cmWX])(.*)$', args[i], re.S)    # these take a value, attached or as the next word
            value = [m.group(2)] if m and m.group(2) else args[i + 1:i + 2] if m else []
            i += 2 if m and not m.group(2) else 1
            if m and m.group(1) in 'cm':
                return value + args[i:] if m.group(1) == 'm' else []
        return []

    def _wrapped(self, name, args, cmd, settings):
        value_options, operands = WRAPPERS[name]
        i, replace = 0, None
        while i < len(args) and (args[i].startswith('-') or operands or ASSIGNMENT.match(args[i])):
            if name == 'command' and args[i] in ('-v', '-V'):
                return None
            if args[i] in value_options.split():
                replace = args[i + 1:i + 2] if args[i] == '-I' else replace
                i += 1
            elif name == 'xargs' and args[i].startswith('-I'):
                replace = [args[i][2:]]
            elif ASSIGNMENT.match(args[i]):
                settings = settings + [args[i]]
            elif not args[i].startswith('-'):
                operands -= 1
            i += 1
        words = args[i:]
        if name == 'xargs' and words:
            added = UNKNOWN
            filters = {'grep', 'rg', 'head', 'tail', 'sort', 'uniq'}
            if cmd.feeds and cmd.feeds[0].words[:1] == ['find'] and all(c.words[:1] and c.words[0] in filters for c in cmd.feeds[1:]):
                folders = self._find_folders(cmd.feeds[0].words[1:])
                if all(self._in_temp(f + '/x', cmd, destroy=True) for f in folders):
                    added = folders[0] + '/x'
            words = [w.replace(replace[0], added) for w in words] if replace and replace[0] else words + [added]
        return self._judge(words, cmd, settings)

    @staticmethod
    def _find_folders(args):
        end = next((i for i, a in enumerate(args) if a.startswith(('-', '(', '!'))), len(args))
        return args[:end] or ['.']

    def _find(self, args, cmd):
        folders = self._find_folders(args)
        for i, arg in enumerate(args):
            if arg in ('-exec', '-execdir', '-ok', '-okdir'):
                end = next((j for j in range(i + 1, len(args)) if args[j] in (';', '+')), len(args))
                for folder in folders[:20]:
                    problem = self._judge([a.replace('{}', folder + '/x') for a in args[i + 1:end]], cmd)
                    if problem:
                        return problem
            elif arg == '-delete' and self.readonly and not all(self._in_temp(f + '/x', cmd, destroy=True) for f in folders):
                return 'readonly', 'find -delete outside the temp folder'
        return None

    @staticmethod
    def _files(args):
        """The file operands of grep, sed, awk and the like: what is left after the pattern or script."""
        files, given, skip = [], False, False
        for arg in args:
            m = re.match(r'-[A-Za-z0-9]*?e(.*)$|--(?:regexp|expression|file)(=?)', arg, re.S)
            if skip:
                skip = False
            elif arg in ('-f', '-A', '-B', '-C', '-m', '-g', '-t', '-T'):
                given, skip = given or arg == '-f', True
            elif m:
                given, skip = True, not (m.group(1) or m.group(2))
            elif arg and not arg.startswith('-'):
                files.append(arg)
        return files if given else files[1:]

    def _remote(self, name, args, cmd, settings):
        if name in REMOTE and args[:1] not in (['-V'], ['-G'], ['-Q']):
            return 'remote', 'remote shell/transfer (ssh/scp/sftp)'
        operands = [a for a in args if not a.startswith('-')]
        if name == 'rsync' and any(re.match(r'[^/]*:', a) for a in operands):
            return 'remote', 'remote rsync'
        if name in BUS_TOOLS:
            return 'remote', 'CAN/GPIO/I2C bus utility'
        robot = self._robot(name, args, operands)
        if robot:
            return 'remote', f'robot or firmware command ({robot})'
        if (name == 'ip' and 'set' in operands or name == 'ifconfig' and len(operands) > 1) and any(map(CAN_INTERFACE.match, operands)):
            return 'remote', 'CAN interface setup'
        if name in MENTIONS:
            return None
        if name in PATTERN_FIRST:
            args = self._files(args)
        opened = args + settings + ([] if name in ('cat', 'tee') else cmd.stdin)
        return ('remote', 'hardware device node') if any(DEVICE.search(a) for a in opened) else None

    @staticmethod
    def _robot(name, args, operands):
        """The command when it drives a robot or writes to a board, else None."""
        if {'-h', '--help', '--version'} & set(args):
            return None
        name = {'platformio': 'pio'}.get(name, name)
        tool = re.sub(r'\.py$', '', name)
        if tool in FLASHERS:
            return None if tool == 'esptool' and FLASHER_OFFLINE & set(operands) else tool
        for said in (' '.join(operands[:n]) for n in (1, 2)):
            if said in ROBOT_COMMANDS.get(name, ()):
                return f'{name} {said}'
        word = name in UPLOAD_WORDS and next(filter(UPLOAD_WORDS[name].match, args), None)
        return f'{name} {word}' if word else None

    def _readonly(self, name, words, args, cmd):
        """Label what a review must not do: change the project, git, packages or services. Temp copies are fine."""
        operands = [a for a in args if a and not a.startswith('-')]
        temp = lambda paths, destroy=False: bool(paths) and all(
            SAFE_TARGET.match(p) or self._in_temp(p, cmd, destroy) for p in paths)
        into_temp = lambda paths: temp([p + '/x' for p in paths]) or temp(paths)
        in_temp_copy = self._in_temp('x', cmd, destroy=True)

        if name == 'sed' and any(re.match(r'-[nErsuz]*i|--in-place', a) for a in args) \
                or name in ('perl', 'ruby') and any(re.match(r'-[\dalnpstwW]*i', a) for a in args):
            return None if temp(self._files(args)) else ('readonly', f'in-place file edit ({name} -i)')
        if name in DELETERS or name in WRITERS:
            paths = operands[1:] if name in ('chmod', 'chown', 'chgrp') else operands
            if name == 'truncate':
                paths = [p for p in paths if not re.match(r'[-+<>/%]?\d+\w*$', p)]
            if name == 'mv' and len(paths) > 1 and into_temp(paths[-1:]):
                paths = paths[:-1]
            ok = temp(paths, destroy=name in DELETERS) and (name not in ('chmod', 'chown', 'chgrp') or temp(paths)) or not paths
            return None if ok else ('readonly', f'file-mutating command ({name})')
        if name in COPIERS:
            into = [args[i + 1] for i, a in enumerate(args[:-1]) if a == '-t'] \
                or [a.split('=', 1)[1] for a in args if a.startswith('--target-directory=')] or operands[-1:]
            makes_link = name == 'ln' and all(self._absolute(p, cmd.cwd) in self.links for p in into)  # not written through
            ok = not operands or into_temp(into) or makes_link and temp(into, destroy=True) or name == 'rsync' and any(re.match(r'-\w*n|--dry-run', a) for a in args)
            return None if ok else ('readonly', f'file-mutating command ({name})')
        if name == 'dd':
            into = [a[3:] for a in args if a.startswith('of=')]
            return ('readonly', 'file-mutating command (dd)') if into and not temp(into) else None
        if name == 'patch':
            try:
                options, files = getopt.gnu_getopt(args, 'bcd:eflNnRstTuvZEi:o:p:r:B:D:F:V:Y:z:g:x:', [
                    'dry-run', 'directory=', 'input=', 'output=', 'strip=', 'reject-file=', 'fuzz=', 'backup', 'batch', 'force',
                    'forward', 'reverse', 'silent', 'quiet', 'verbose', 'unified', 'remove-empty-files', 'ignore-whitespace', 'binary'])
            except getopt.GetoptError:
                return None if in_temp_copy else ('readonly', 'file-mutating command (patch)')
            given = {{'-d': '--directory', '-o': '--output'}.get(k, k): v for k, v in options}
            # what it changes: the output file, else the file operand, else files the patch names
            target = given.get('--output') or (files or ['x'])[0]
            ok = '--dry-run' in given or temp([posixpath.join(given.get('--directory', '.'), target)], destroy=True)
            return None if ok else ('readonly', 'file-mutating command (patch)')
        if name == 'git':
            return self._git(args, cmd, in_temp_copy)
        if name in ('gh', 'glab'):
            return self._forge(name, args, cmd, in_temp_copy)
        if name in PACKAGE_MANAGERS:
            return self._packages(name, words[0], args, cmd, in_temp_copy)
        if name in ('systemctl', 'launchctl') and operands[:1] and operands[0] in SERVICE_VERBS \
                or name == 'service' and operands[1:2] and operands[1] in SERVICE_VERBS:
            return 'readonly', f'service control ({name})'
        return None

    def _repository(self, folder):
        """Whose git state a folder in temp holds: 'own', 'worktree' (branches, tags and stashes are the user's) or
        'copied' (a copied worktree still writes the original's HEAD and index)."""
        while folder and folder != posixpath.dirname(folder):
            if os.path.isdir(folder + '/.git'):
                return 'own'
            if os.path.isfile(folder + '/.git'):
                try:
                    with open(folder + '/.git', encoding='utf-8', errors='replace') as f:
                        home = self._absolute(f.read().replace('gitdir:', '', 1).strip(), folder)
                    if self._in_temp(home, self):
                        return 'own'    # a submodule in a copy
                    with open(home + '/gitdir', encoding='utf-8', errors='replace') as f:
                        return 'worktree' if self._absolute(f.read().strip()) == folder + '/.git' else 'copied'
                except (OSError, TypeError):
                    return 'copied'
            folder = posixpath.dirname(folder)
        # not there yet: this command is about to make it
        if self.adds_worktree:
            return 'worktree'
        folder = self.project
        while folder and folder != posixpath.dirname(folder) and not os.path.exists(folder + '/.git'):
            folder = posixpath.dirname(folder)
        return 'copied' if os.path.isfile(folder + '/.git') and not self.clones else 'own'

    def _git(self, args, cmd, in_temp_copy):
        args, folder = list(args), cmd.cwd
        while args and args[0].startswith('-'):
            option = args.pop(0)
            if option == '-C' and args:
                where = args.pop(0)
                folder, in_temp_copy = self._absolute(where, cmd.cwd), self._in_temp(where + '/x', cmd, destroy=True)
            elif option.split('=')[0] in GIT_VALUE_OPTIONS and (args or '=' in option):
                value = option.split('=', 1)[1] if '=' in option else args.pop(0)
                if option.startswith(('--git-dir', '--work-tree')) and not self._in_temp(value, cmd):
                    in_temp_copy = False
        if not args:
            return None
        sub, args = args[0], args[1:]
        operands = [a for a in args if not a.startswith('-')]
        first = operands[0] if operands else None
        has = lambda *options: any(a in options for a in args)
        if in_temp_copy and sub != 'push' and not has('--global', '--system'):
            stays_local = sub in GIT_WORKTREE_LOCAL and not has('-b', '-B', '-c', '-C', '--orphan') or sub == 'reset' and first in (None, 'HEAD')
            state = self._repository(folder)
            if state == 'own' or state == 'worktree' and stays_local:
                return None
        if sub == 'submodule' and first == 'foreach':
            return self._script(' '.join(a for a in args[args.index('foreach') + 1:] if a != '--recursive'), cmd)
        if sub in GIT_MUTATING:
            dry = has('--dry-run') or any(re.match(r'-[A-Za-z]*n', a) for a in args)
            changes = not has('-h', '--help') and not (dry and sub in ('add', 'clean', 'mv', 'push', 'rm', 'prune'))
        elif sub in GIT_READING:
            changes = first not in GIT_READING[sub]
        elif sub == 'reflog':
            changes = first in ('expire', 'delete', 'drop')
        elif sub == 'fetch':    # origin pull/3/head:pr-3 makes a branch
            changes = any(':' in ref and not ref.split(':', 1)[1].startswith('refs/remotes/') for ref in operands[1:])
        elif sub == 'apply':
            changes = has('--apply') or not has('--check', '--stat', '--numstat', '--summary')
        elif sub in ('branch', 'tag'):
            changes = sub == 'tag' and has('-a') or bool(operands) and not any(GIT_LISTING.match(a) for a in args) or any(
                re.match(r'-[A-Za-z]*[dDmMcCfusF][A-Za-z]*$|--(?:delete|move|copy|force|edit-description|set-upstream-to|unset-upstream|annotate|sign)\b', a)
                for a in args)
        elif sub == 'config':
            changes = has('--unset', '--unset-all', '--add', '--replace-all', '-e', '--edit', '--remove-section', '--rename-section') \
                or first in ('set', 'unset', 'edit', 'remove-section', 'rename-section') \
                or len(operands) > 1 and first not in ('get', 'list') and not any(a.startswith(('--get', '--file', '-f')) for a in args)
        elif sub == 'worktree':
            makes_branch = first == 'add' and (has('-b', '-B') or len(operands) < 3 and not has('-d', '--detach'))
            changes = first != 'list' and not (first in ('add', 'remove') and not makes_branch
                                               and any(self._in_temp(p, cmd) for p in operands[1:]))
        else:
            changes = False
        return ('readonly', f'git-mutating command (git {sub})') if changes else None

    def _forge(self, name, args, cmd, in_temp_copy):
        """gh and glab: reading a pull request is fine, checking it out, merging or commenting is not."""
        if '--help' in args or '-h' in args:
            return None
        args = [a for i, a in enumerate(args) if a not in ('-R', '--repo') and (i == 0 or args[i - 1] not in ('-R', '--repo'))]
        group, verb = ([a for a in args if not a.startswith('-')] + [None, None])[:2]
        if group == 'api':
            method = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ('-X', '--method')), None) \
                or next((re.sub(r'^(?:-X|--method=)', '', a) for a in args if re.match(r'-X.|--method=', a)), None)
            sends = any(re.match(r'-[fF]|--(?:raw-)?field|--input', a) for a in args)
            changes = any('mutation' in a for a in args) if verb == 'graphql' else method.upper() != 'GET' if method else sends
        else:
            in_copy = in_temp_copy and verb == 'checkout' and self._repository(cmd.cwd) == 'own'
            changes = verb not in GH_READING and group not in (None, 'help', 'browse', 'version', 'completion') and not in_copy
        return ('readonly', f'command that changes the repository or its host ({" ".join(filter(None, (name, group, verb)))})') if changes else None

    def _packages(self, name, path, args, cmd, in_temp_copy):
        verbs, folders = [], []
        for before, arg in zip([''] + args, args):
            if before in PACKAGE_FOLDER_OPTIONS:
                folders.append(arg)
            elif arg.startswith('--') and arg.split('=', 1)[0] in PACKAGE_FOLDER_OPTIONS and '=' in arg:
                folders.append(arg.split('=', 1)[1])
            elif before not in PACKAGE_VALUE_OPTIONS and not arg.startswith(('-', '+')):
                verbs.append(arg)
        everywhere = '-g' in args or '--global' in args or name in ('cargo', 'go') and verbs[:1] == ['install']
        if name == 'uv' and verbs[:1] in (['pip'], ['tool']):
            everywhere = verbs.pop(0) == 'tool'
        if not (verbs[:1] and verbs[0] in PACKAGE_VERBS | PUBLISH_VERBS or name == 'yarn' and not args) or '--dry-run' in args:
            return None
        # in the temp folder: a virtual environment, the target folder, or a copy of the project
        in_temp = '/' in path and self._in_temp(path, cmd, follow=False) or cmd.venv and name in ('pip', 'pip3', 'uv') \
            or bool(folders) and all(self._in_temp(f + '/x', cmd, follow=not os.path.isfile(f)) for f in folders) \
            or name in PROJECT_LOCAL and in_temp_copy and not folders
        if in_temp and not everywhere and not PUBLISH_VERBS & set(verbs[:1]):
            return None
        return 'readonly', f'package install/remove/publish ({" ".join([name] + verbs[:1])})'


def _own_agent(name):
    """The bare name of an agent the guard covers, or '' for everything else."""
    name = name.strip() if isinstance(name, str) else ''
    if name.startswith(PLUGIN):
        return name[len(PLUGIN):]
    return (name or 'general-purpose') if _switch() == 'all' else ''


def _switch():
    return os.environ.get('MODEL_ROUTING_GUARD', '').strip().lower()


def evaluate(payload):
    """Return (decision, text) where decision is 'deny', 'ask', 'context', or None."""
    if not isinstance(payload, dict) or _switch() in ('off', '0', 'false', 'no'):
        return None, None
    tool = payload.get('tool_name')
    inp = payload.get('tool_input') or {}
    if not isinstance(inp, dict):
        return None, None

    if tool == 'Agent':
        agent = _own_agent(inp.get('subagent_type'))
        if not agent:
            return None, None
        prompt = inp.get('prompt') or ''
        if isinstance(prompt, str):
            if agent in WRITE_AGENTS | {'writer'} and MODE_REVIEW_RE.search(prompt):
                return 'deny', (
                    f'model-routing: reviews never go to write-capable agent "{agent}". '
                    'Use read-only reviewer (or reviewer-lite for Standard; reviewer with effort="high" for Architecture).'
                )
            if agent in READONLY_AGENTS and MODE_IMPLEMENT_RE.search(prompt):
                return 'deny', (
                    f'model-routing: code implementation never goes to read-only agent "{agent}". '
                    'Route to implementer, implementer-hard, architect, or critical.'
                )
        effort = inp.get('effort')
        if isinstance(effort, str) and effort.strip().lower() == 'max':
            return 'ask', (
                'model-routing: effort "max" costs far more for little gain and is used only when you ask for it by name. '
                'Run this agent at max?'
            )
        if isinstance(prompt, str) and agent in WRITE_AGENTS and prompt.strip() and not CHECK_HINT_RE.search(prompt):
            return 'context', (
                'model-routing reminder: brief appears to lack a runnable check command. '
                'Ensure the worker has a check to run, and verify git diff + checks yourself after it returns.'
            )
        return None, None

    # agent_id marks a real subagent; `claude --agent NAME` sets agent_type on the main session too.
    agent = _own_agent(payload.get('agent_type'))
    cmd = inp.get('command')
    if tool not in SHELL_TOOLS or not agent or not payload.get('agent_id') or not isinstance(cmd, str):
        return None, None
    if tool == 'PowerShell':  # \ is a path separator there and ` the escape character
        cmd = re.sub(r'(?i)\$env:(temp|tmp)\b', '/tmp', cmd.replace('`', '').replace('\\', '/'))
    path = lambda key: _Shell._absolute(payload.get(key) if isinstance(payload.get(key), str) else '') or ''
    problem = _Shell(cmd, agent in READONLY_BASH_AGENTS, path('cwd'), path('scratchpad_dir')).read().judge()
    if not problem:
        return None, None
    kind, label = problem
    if kind == 'remote':
        return 'deny', (
            f'model-routing safety guard: subagents may not run {label}. '
            'Stop and report the command for the user or main session.'
        )
    return 'deny', (
        f'model-routing read-only guard: "{agent}" may not run {label}. '
        'Inspect with read-only commands, or work on a copy: D=$(mktemp -d) && cp -r . "$D" && cd "$D" && ... '
        'Writes under the temp folder are allowed.'
        + (' If the project is a git worktree, use git clone -q . "$D" instead of cp.' if 'git-mutating' in label else '')
    )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--session-start' in argv:
        fields = {'hookEventName': 'SessionStart', 'additionalContext': SESSION_REMINDER}
    else:
        try:  # Claude Code sends UTF-8 whatever the locale is
            payload = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or 'null')
        except ValueError:
            return
        decision, text = evaluate(payload)
        if decision is None:
            return
        fields = {'hookEventName': 'PreToolUse'}
        if decision == 'context':
            fields['additionalContext'] = text
        else:
            fields.update(permissionDecision=decision, permissionDecisionReason=text)
    sys.stdout.write(json.dumps({'hookSpecificOutput': fields}) + '\n')


if __name__ == '__main__':
    main()
