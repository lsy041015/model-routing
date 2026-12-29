#!/usr/bin/env python3
"""Hooks for the Claude Code model-routing plugin.

1. SessionStart (--session-start): injects a compact routing reminder so users do not
   need a manual ~/.claude/CLAUDE.md line to activate the skill.
2. PreToolUse(Agent), only for this plugin's agents (`model-routing:*`):
   - Asks the user to confirm effort="max" (RULES.md: only when the user names it).
   - Blocks Mode: review on write-capable agents, Mode: implement on read-only agents.
   - Nudges via additionalContext when a write-agent brief omits a runnable check.
   - Keeps these agents from starting agents the guard does not watch.
3. PreToolUse(SHELL_TOOLS), only inside this plugin's subagents:
   - Blocks remote shell/transfer (ssh/scp/sftp/rsync remote) and hardware bus/device nodes,
     and commands that drive a robot (ros2 topic pub) or write firmware (openocd).
   - Blocks web and socket calls to another machine on the local network, Python and shell files that open a real
     device themselves (imported modules, tests run by pytest, Node and built programs are not read), and ros2 run/launch unless it is an isolated simulation.
     WebFetch and the browser tools (URL_TOOLS) get the same network check.
   - In reviewer, reviewer-lite and researcher, also blocks commands that change files outside the
     temp folder, git state, installed packages or services.

The main session is never touched, and neither are built-in agents, your own agents and other plugins' agents,
unless MODEL_ROUTING_GUARD=all: then 2 and 3 cover every subagent, by the same bare names (for agents copied to
~/.claude/agents). MODEL_ROUTING_GUARD=off turns 2 and 3 off. This catches mistakes; it is not a sandbox: a script
the agent runs can still do anything the user can.
"""
import ast, getopt, ipaddress, json, os, posixpath, re, shlex, sys

SESSION_REMINDER = (
    'model-routing plugin active: before any Agent call, follow the model-routing skill. '
    'Stay in main (do not delegate) for 1-2 file easy tasks or single lookups; reuse a warm '
    'subagent via SendMessage for same-scope follow-ups; pass effort="max" only when the user names it; keep '
    'reviews on reviewer/reviewer-lite and read-only planning/research on researcher.'
)

PLUGIN = 'model-routing:'
WRITE_AGENTS = {'implementer', 'implementer-hard', 'architect', 'critical'}
READONLY_AGENTS = {'scout', 'classifier', 'reader', 'extractor', 'reviewer-lite', 'reviewer', 'researcher', 'Explore', 'Plan'}
READONLY_BASH_AGENTS = {'reviewer', 'reviewer-lite', 'researcher'}
# Every tool that takes a shell `command`; keep the PreToolUse matcher in hooks.json in step with this and URL_TOOLS.
SHELL_TOOLS = {'Bash', 'PowerShell', 'Monitor', 'mcp__terminal__run_in_terminal'}
URL_TOOLS = {'WebFetch', 'mcp__Claude_Browser__navigate', 'mcp__Claude_Browser__preview_start', 'mcp__Claude_Browser__browser_batch',
             'mcp__claude-in-chrome__navigate', 'mcp__claude-in-chrome__browser_batch'}

MODE_RE = re.compile(r'(?im)^[ \t]*mode\s*:\s*(review|implement)\b')      # the first one counts, so a brief can quote another
CHECK_HINT_RE = re.compile(r'(?i)\b(checks?|tests?|pytest|unittest|vitest|jest|ctest|verify|build|lint|eslint|tsc|mypy|ruff)\b|\brun\s*:\s*\S')

# --- what a command is ---
REMOTE = {'ssh', 'scp', 'sftp', 'mosh', 'autossh', 'sshpass', 'sshfs', 'ssh-copy-id', 'ansible', 'ansible-playbook',
          'enter-pssession', 'new-pssession', 'invoke-command'}
REMOTE_READING = {'-V', '-G', '-Q', '--help', '--version', '--syntax-check', '--list-hosts', '--list-tasks'}   # as the first word only
BUS_TOOLS = {'cansend', 'candump', 'cangen', 'canplayer', 'cansniffer', 'cansequence', 'cangw', 'isotpsend', 'isotprecv', 'slcand',
             'gpioset', 'gpioget', 'gpiomon', 'i2cset', 'i2cget', 'i2cdump', 'i2cdetect', 'i2ctransfer', 'ethercat', 'mbpoll', 'modpoll',
             'can_viewer', 'can_logger', 'can_player', 'can_bridge'}
# Commands that move a robot, by their first one or two operands. A simulation looks the same from here: main runs those.
ROBOT_COMMANDS = {
    'ros2': {'topic pub', 'service call', 'action send_goal', 'param set', 'param load', 'lifecycle set', 'control switch_controllers',
             'control set_controller_state', 'control set_hardware_component_state', 'control load_controller', 'control unload_controller'},
    'rostopic': {'pub'}, 'rosservice': {'call'}, 'rosparam': {'set', 'load'},
    'west': {'flash', 'debug', 'debugserver', 'attach', 'rtt'}, 'arduino-cli': {'upload', 'monitor', 'burn-bootloader'}, 'pio': {'device monitor', 'debug'},
    'cargo': {'flash', 'embed', 'espflash flash', 'espflash monitor'},
}
# Build tools that write to a board when their arguments, read as one line, hold one of these.
FLASH_TARGET = r'(?:-t ?|--target[= ])flash'
UPLOADS = {'pio': r'(?:-t ?|--target[= ])(?:upload\w*|program|erase|monitor|bootloader|fuses)', 'arduino-cli': r'-u|--upload', 'west': FLASH_TARGET,
           'idf.py': r'(?:[\w-]+[-_])?flash|monitor|openocd|gdb\w*|erase\S*|efuse[-_](?:burn|write)\S*', 'cmake': FLASH_TARGET,
           'make': '(?<!-[CfI] )(?:flash|upload)', 'ninja': '(?<!-[Cf] )flash'}
FLASHERS = {'esptool', 'espefuse', 'avrdude', 'openocd', 'pyocd', 'st-flash', 'stm32_programmer_cli', 'dfu-util', 'picotool',
            'jlinkexe', 'nrfjprog', 'nrfutil', 'bossac', 'teensy_loader_cli', 'espflash', 'stm32flash', 'probe-rs', 'cargo-flash', 'cargo-embed'}
FLASHER_OFFLINE = {'version', 'elf2image', 'merge_bin', 'merge-bin', 'image_info', 'image-info', 'save-image', 'partition-table',
                   'pkg', 'settings', 'chip', 'list'}   # these only work on files or list what there is
# --- what reaches another machine or a device from inside a program ---
WEB = {'curl', 'wget', 'http', 'https', 'xh', 'httpie', 'websocat', 'wscat', 'grpcurl', 'aria2c'}
SOCKETS = {'nc', 'ncat', 'netcat', 'socat', 'telnet', 'mosquitto_pub', 'mosquitto_sub', 'nmap', 'ssh-keyscan', 'adb', 'ftp', 'lftp', 'smbclient', 'redis-cli'}
CONTAINERS = {'docker', 'podman', 'nerdctl', 'docker-compose', 'kubectl'}
ROS_START = {'ros2': {'run', 'launch', 'bag play'}, 'rosbag': {'play'}, 'roslaunch': None, 'rosrun': None}     # None: any use
SIMULATED = re.compile(r'(?i)(?:^|[^a-z])(?:mock|fake|sim|simulat\w*|offline|virtual|vcan\d*|stub|gazebo|gz|ign|mujoco|turtlesim)(?:[^a-z]|$)')
SIM_NAME = re.compile(r'(?i)(?:use[-_]?)?(?:sim|simulate|simulated|simulation|mock|fake|offline|virtual|vcan\d*)(?:[-_]?(?:arm|robot|hardware|mode|can|bus|only|server))?')
SIM_CHOICE = re.compile(r'(?i)(?:\w+[-_])?(?:backend|mode|driver|interface|robot|hardware|port|can|channel|bus)')      # --backend mock
OFF = {'false', '0', 'no', 'off', 'none'}
WINDOW_ONLY = re.compile(r'(?i)gui|rviz|rqt|headless|sim_time|verbose')     # launch arguments that say nothing about the robot
ROS_HARMLESS = {'xacro', 'rviz2', 'turtlesim', 'rqt_graph', 'rqt_plot', 'tf2_tools'}   # ros2 run PACKAGE: no robot behind it
REAL_CAN = re.compile(r'(?<![A-Za-z0-9])(?:sl)?can(?:\d+|[LR]\b)')
FAKED = re.compile(r'(?i)fake|mock|stub|vcan|virtual|monkeypatch')      # in code written on the command line
# Calls that open a real device or a shell on another machine, by the module they come from.
OPENERS = {'can': {'Bus', 'ThreadSafeBus'}, 'serial': {'Serial'}, 'piper_sdk': {'ConnectPort'}, 'pyAgxArm': {'create_arm'}, 'paramiko': {'SSHClient', 'Transport'},
           'fabric': {'Connection'}, 'bosdyn': {'create_robot'}, 'fairino': {'RPC'}, 'Robot': {'RPC'}}
WEB_MODULES = {'requests', 'httpx', 'aiohttp', 'urllib', 'http', 'socket', 'websocket', 'websockets', 'xmlrpc', 'pymodbus', 'zmq', 'paho'}
NETWORK_SCHEMES = {'http', 'https', 'ws', 'wss', 'tcp', 'udp', 'rtsp', 'mqtt', 'ssh', 'ftp', 'sftp', 'grpc', 'telnet'}
SCRIPT_LIMIT = 200_000      # bytes of a script file that is read
CAN_INTERFACE = re.compile(r'(?:sl)?can(?:\d|[LR]\b)')  # vcan is virtual: simulation only
DEVICE = re.compile(r'(?<![\w.-])(?:/dev/(?:tty(?!s\d)[A-Za-z.]|spidev|i2c-|gpiochip|hidraw|can\d|serial|cu\.|EtherCAT|pcan|bus/usb/)|/sys/class/(?:gpio|pwm)/)')
MENTIONS = {'echo', 'printf', 'git', 'gh', 'glab', 'ls', 'stat', 'test', '[', '[[', 'find'}  # only name a device, never open it
PATTERN_FIRST = {'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'sed', 'awk', 'gawk', 'mawk', 'jq'}  # first operand is text
# Options whose value is not that text. --color has one in rg only: grep --color x f
PATTERN_VALUES = set('-f -A -B -C -m --after-context --before-context --context --max-count --include --exclude --exclude-dir'.split())
RG_VALUES = PATTERN_VALUES | set('-g -t -T -j -M -d --glob --iglob --type --type-not --threads --max-depth --max-columns --color --sort'.split())

SHELLS = {'sh', 'bash', 'zsh', 'dash', 'ksh', 'ash', 'fish'}
# Commands that run the command after them: (options that take a value, operands before that command).
WRAPPERS = {
    'sudo': ('-u -g -h -p -C -r -t -T -U -D -R --user --group --host --prompt --chdir --chroot --close-from --role --type --other-user '
             '--command-timeout', 0),
    'spawn': ('', 0), 'doas': ('-u -C', 0), 'env': ('-u -C --unset --chdir', 0), 'nohup': ('', 0),
    'setsid': ('', 0), 'command': ('', 0), 'builtin': ('', 0), 'exec': ('-a', 0), 'time': ('-f -o --format --output', 0),
    'nice': ('-n --adjustment', 0), 'ionice': ('-c -n -p --class --classdata --pid', 0),
    'stdbuf': ('-i -o -e --input --output --error', 0), 'timeout': ('-k -s --kill-after --signal', 1),
    'watch': ('-n --interval', 0), 'strace': ('-e -o -p -s', 0),
    'xargs': ('-I -n -P -L -d -s -a -E --max-args --max-procs --max-chars --delimiter --arg-file --process-slot-var', 0),
}
# Tools that run the command after one of these words: `uv run ssh host`.
CONDA = ('conda', 'mamba', 'micromamba')
RUNNERS = {'rtk': {'proxy'}, 'npx': set(), 'bunx': set(), 'uvx': set(), 'busybox': set(), 'direnv': {'exec'},
           **{t: {'run', 'exec', 'x'} for t in ('uv', 'pipx', 'poetry', 'pipenv', 'pixi', 'hatch', 'mise', *CONDA)},
           **{t: {'exec', 'x', 'dlx'} for t in ('npm', 'pnpm', 'yarn', 'bun', 'bundle')}}   # their `run` takes a script name
# The options of those tools that take a value. -n is one for conda only: uv and poetry have a flag of that name.
RUNNER_VALUES = set('-p -e -w -C -i -f -F -P --with --with-editable --with-requirements --from --python --extra --group --only-group --no-group '
                    '--env-file --package --project --directory --index --index-url --extra-index-url --default-index --config-file --cache-dir '
                    '--find-links --constraints --overrides --color --resolution --prerelease --exclude-newer --name --prefix --cwd '
                    '--environment --manifest-path --spec --workspace --dir --filter'.split())
# Commands that run another one somewhere in their arguments: every argument is tried as a command.
LAUNCHERS = {'tmux', 'screen', 'expect', 'parallel', 'su', 'flock', 'script', 'entr', 'chroot', 'unshare', 'nsenter'}
RESERVED = {'{', '}', '!', 'if', 'then', 'elif', 'else', 'fi', 'while', 'until', 'do', 'done', 'esac', 'coproc', 'time'}
BLOCK_START = {'if', 'while', 'until', 'for', 'select', 'case', '{'}     # what is inside may not run
BLOCK_END = {'elif', 'else', 'fi', 'done', 'esac', '}'}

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
GIT_WORKTREE_LOCAL = {'add', 'apply', 'bisect', 'checkout', 'clean', 'format-patch', 'mv', 'read-tree', 'restore', 'rm', 'sparse-checkout',
                      'switch', 'update-index'}
GH_READING = {None, 'view', 'list', 'diff', 'checks', 'status', 'watch', 'download', 'clone', 'verify', 'get', 'token',
              'issues', 'prs', 'repos', 'code', 'commits', 'check', 'lint', 'trace', 'item-list', 'field-list'}
GIT_LISTING = re.compile(r'-[larvn]\w*$|--(?:list|all|remotes|contains|no-contains|merged|no-merged|points-at|sort|format|show-current|verify)\b')
PACKAGE_VERBS = {'install', 'uninstall', 'add', 'remove', 'upgrade', 'update', 'ci', 'i', 'un', 'rm', 'link', 'sync', 'get',
                 'clean-install', 'purge', 'autoremove', 'audit fix', 'mod tidy', 'mod init', 'mod edit', 'mod vendor'}
PUBLISH_VERBS = {'publish', 'unpublish', 'push', 'upload'}
PACKAGE_MANAGERS = {'pip', 'pipx', 'pipenv', 'uv', 'npm', 'pnpm', 'yarn', 'bun', 'apt', 'apt-get', 'dnf', 'yum', 'brew',
                    'cargo', 'gem', 'poetry', *CONDA, 'go', 'snap', 'bundle', 'composer', 'twine'}
PACKAGE_FOLDER_OPTIONS = {'--prefix', '-C', '--dir', '--manifest-path', '--directory', '--project', '--cwd', '-t', '--target',
                          '--python', '-p'}
PROJECT_LOCAL = {'uv', 'pipenv', 'npm', 'pnpm', 'yarn', 'bun', 'cargo', 'go', 'poetry', 'bundle', 'composer'}
PACKAGE_VALUE_OPTIONS = PACKAGE_FOLDER_OPTIONS | {'-w', '--workspace', '--filter', '-o', '-n', '--name'}
SERVICE_VERBS = {'start', 'stop', 'restart', 'reload', 'enable', 'disable', 'mask', 'unmask', 'kill', 'daemon-reload',
                 'load', 'unload', 'bootstrap', 'bootout', 'kickstart', 'reload-or-restart', 'try-restart', 'isolate', 'reboot', 'poweroff'}

SAFE_TARGET = re.compile(r'/dev/(?:null|stdout|stderr|tty|fd/\d+)$|\$null$|NUL$')
MKTEMP = '/tmp/.mktemp'      # with a number: stands for what one $(mktemp) prints
ITEMS = '\x1f'               # joins the items of an array; str.split() and \s take it for a space
UNKNOWN = '$(...)'           # stands for text only known at run time; a leading $ is never a temp path

ASSIGNMENT = re.compile(r'([A-Za-z_]\w*)(\+?)=(.*)$', re.S)
VARIABLE = re.compile(r'\$([A-Za-z_]\w*|[?$!#@*\-\d])')
BRACED = re.compile(r'\$\{([A-Za-z_]\w*)')
REDIRECT = re.compile(r'&>>?|<<<|<<-?|<>|<&|<|>>|>\||>&|>')
PLAIN = re.compile(r'''[^\s\\'"$`#<>()&;|]+''')
LEAVE = r'exit\b[^;&|\n})]*'
OR_LEAVE = re.compile(r'\|\|\s*(?:' + LEAVE + r'|\{\s*(?:echo\b[^;&|\n]*(?:>&2\s*)?[;\n]\s*)?' + LEAVE + r'[;\n]\s*\}\s*)'
                      r'(?=$|[;\n)}]|&&|\|\|)')      # in a pipe or with & the exit ends only a shell of its own
SEPARATOR = re.compile(r'&&|\|\||\|&|[;&|\n]')
ARITHMETIC = re.compile(r'\$?\(\((?:[^()]|\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))*\)\)')     # else ((ls); ls) is a subshell in another


def _elsewhere(host, bare=False):
    """True for another machine on the local network. bare: a name without a dot counts too (robot, spot)."""
    host = host.strip('[]').lower().rstrip('.')
    if host in ('localhost', 'host.docker.internal') or host.endswith('.localhost'):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if re.match(r'(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.[^/]*[${%]', host):    # 192.168.0.$i
            return True
        return host.endswith(('.local', '.lan', '.internal', '.home', '.home.arpa')) or bare and bool(re.fullmatch(r'[a-z][\w-]*', host))
    if ip.is_loopback or ip.is_unspecified:
        return False
    return ip.is_private or ip.is_link_local or ip.version == 4 and ip in ipaddress.ip_network('100.64.0.0/10')    # Tailscale


def _lan_url(text, port_only=False, bare=True):
    """The host in text (a URL, or host[:port][/path]) when it is another machine on the local network, else ''.
    port_only: robot:8080 without a scheme counts too. bare: a name without a dot does."""
    m = re.match(r'(?:--?[\w-]+=)?(?:([A-Za-z][\w+.-]*)://)?(?:[^/@\s]*@)?(\[[^\]\s]+\]|[^/:?#\s\'"]+)(:[^/?#\s]*)?(?:[/?#]|$)', text.strip())
    return m.group(2) if m and _elsewhere(m.group(2), bare=bare and ((m.group(1) or '').lower() in NETWORK_SCHEMES or port_only and bool(re.match(r':\d', m.group(3) or '')))) else ''


def _simulated(words):
    """True when ROS launch or run arguments ask for a simulation and none turns it off or names a real CAN interface."""
    words = [w for w in words if not (':=' in w and WINDOW_ONLY.search(w.split(':=')[0]))]
    named = [w for w in words if SIMULATED.search(w.split(':=')[0])]     # log_dir:=/tmp/sim says nothing
    return bool(named) and not any(w.split('=')[-1].lower() in OFF for w in named) and not any(map(REAL_CAN.search, words))


def _asks_simulation(args, settings, text):
    """True when the arguments of a script turn on a simulation with an option that the script itself names in quotes."""
    knows = lambda name: bool(re.search('[\'"]' + re.escape(name).replace('\\-', '[-_]') + '[\'"/]', text))
    for i, word in enumerate(args + [s for s in settings if ASSIGNMENT.match(s)]):
        option, equals, value = word.partition('=')
        value = value if equals else args[i + 1] if i + 1 < len(args) else ''
        if value.lower() in OFF or not knows(option):
            continue
        if SIM_NAME.fullmatch(option.lstrip('-')) or SIM_CHOICE.fullmatch(option.lstrip('-')) and SIM_NAME.fullmatch(value):
            return True
    return False


def _name(call):
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, 'id', '')


def _opens(code):
    """(what, commands): what Python code opens itself - a device, another machine or ROS ('ros') - and the commands it runs.
    Text in strings and imported modules do not count."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None, []
    nodes, modules, commands = list(ast.walk(tree)), set(), []
    for node in nodes:
        if isinstance(node, ast.Import):
            modules |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split('.')[0])
    calls, given = [n for n in nodes if isinstance(n, ast.Call)], {}
    text = lambda n: n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None
    for call in calls:
        name, values = _name(call), [text(v) or '' for v in call.args + [k.value for k in call.keywords]]
        if (name == 'open' or name.endswith('Client')) and any(map(DEVICE.match, values)):
            return 'Python code that opens a hardware device node', []
        if 'can' in modules and name in OPENERS['can'] and any(re.fullmatch(r'vcan\d*|virtual', v) for v in values):
            continue
        given[name] = True
        if modules & {'subprocess', 'os', 'asyncio'} and name in ('run', 'Popen', 'call', 'check_call', 'check_output', 'system', 'popen', 'create_subprocess_exec', 'create_subprocess_shell') and call.args:
            first = call.args[0]
            words = first.elts if isinstance(first, (ast.List, ast.Tuple)) else call.args if name == 'create_subprocess_exec' else None
            if words:
                commands.append(' '.join(shlex.quote(text(w)) if text(w) is not None else '$X' for w in words))
            elif text(first):
                commands.append(text(first))
    for module in sorted(modules & set(OPENERS)):
        if given.keys() & OPENERS[module]:
            return f'Python code that opens a device or remote session ({module})', []
    if 'socket' in modules and 'bind' in given and any(isinstance(n, ast.Attribute) and n.attr == 'AF_CAN' for n in nodes) \
            and not any(re.fullmatch(r'vcan\d*', text(n) or '') for n in nodes):
        return 'Python code that opens a CAN socket', []
    if modules & WEB_MODULES:
        for node in nodes:
            if len(text(node) or '') in range(1, 500) and _lan_url(text(node)):
                return 'Python code that calls another machine on the network', []
    return ('ros' if 'rclpy' in modules and 'init' in given else None), commands[:50]


class _Unbalanced(ValueError):
    pass


class _Command:
    def __init__(self, words, files, stdin, feeds, shell):
        self.judged = set()         # launcher calls already found harmless, so nested ones are read once
        self.words = words[next((i for i, w in enumerate(words) if w not in RESERVED), len(words)):]
        self.files, self.stdin = files, stdin
        self.feeds = feeds          # the commands piped into this one
        self.state, self.gone = shell._state(), shell.gone      # what a script in its arguments starts with
        self.cwd, self.sure, self.venv = shell.cwd, shell.sure, shell.venv
        self.at = shell.at


class _Shell:
    """Just enough of a shell reader to tell the commands that run from text that only looks like one."""

    def __init__(self, src, readonly=False, project='', scratch='', depth=0):
        self.src, self.readonly, self.project, self.scratch = src, readonly, project, scratch
        # The state: values are replaced, never changed in place, so that a saved one stays as it was.
        self.variables, self.exported = {}, frozenset({'TMPDIR', 'TMP', 'TEMP'})    # -a in exported: set -a holds
        self.cwd = None     # folder a `cd` in this command moved to; None: still where the session is
        self.sure = 0       # how sure that cd is. 0: it may have failed or been skipped, 1: it worked as long as this && chain
                            # goes on, 2: it surely worked
        self.at = None      # like cwd, but the best guess for reading a script; never used to allow a write
        self.home = None    # folder of the script file being read, for $(dirname "$0")
        self.reading = frozenset()  # script files being read, so one that calls itself is read once
        self.contained = False      # inside docker exec/run: a short host name is another container
        self.venv = None    # whether the active virtual environment is one in the temp folder; None: none is active
        self.errexit = False        # set -e holds here, outside branches, functions, (...) and chains
        self.loose = False          # a set +e in one of these may switch it off
        self.gone = ()              # what this command removes, in order, so a cd into it may fail
        self.made = frozenset()     # (folder, len(gone) then) of what it makes with mkdir, so a cd into it works before it is on disk
        self.links = {}     # links this command makes: path -> what it points to, None when unknown
        self.depth, self.out = depth, []
        self.reached = True # the next command surely runs; None: it follows a ||, so what comes after it runs either way
        self.blocks = []    # (its first word, the state, before) of each open branch, loop, function body and (...)
        self.before = None  # the state at the start of this chain of && and ||
        self.adds_worktree = 'worktree add' in src
        self.clones = bool(re.search(r'\bgit(?: -\S+(?: [^\s-]\S*)?)* (?:clone|init)\b', src))
        self.makes_venv = bool(re.search(r'(?:-m|uv) venv\b|\bvirtualenv\b', src))
        self.copies = bool(re.search(r'\b(?:cp|rsync) (?:-\S+ )*-(?:\w*[aRr]|-archive|-recursive)', src))

    def _state(self):
        """What a shell of its own - (...), $(...), each command of a pipeline, a chain in the background - does not change outside."""
        return self.cwd, self.sure, self.variables, self.exported, self.venv, self.errexit, self.made

    def _restore(self, state):
        self.cwd, self.sure, self.variables, self.exported, self.venv, self.errexit, self.made = state

    # --- reading ---

    def read(self):
        state = self._state()
        try:
            self._commands(0)
        except (_Unbalanced, RecursionError):  # the shell would refuse this too; check the bare words, where no cd counts
            self._restore(state)
            self.src = re.sub(r'\b(?:cd|pushd)\b', 'popd', re.sub(r'["\'`(){}$]', ' ', self.src))
            self.out, self.blocks, self.reached = [], [], True
            self._commands(0)
        return self

    def _commands(self, pos, close=None, data=False):
        """Record every simple command from pos on; return the position after `close`. data: words only."""
        src, n = self.src, len(self.src)
        words, files, stdin, start = [], [], [], len(self.out)
        pipeline = []       # commands of this pipeline, without those inside $(...)
        heredocs = []       # (delimiter, strip tabs, quoted, stdin list of its command)
        word = redirect = None
        quoted = compound = piped = False   # compound: a (...) or ((...)) just ended; piped: the last separator was |
        opened = len(self.blocks)           # open blocks at the start of this command
        if not data:
            self.before = self._state()

        def end_word():
            nonlocal words, word, redirect, quoted
            if word is None:
                return
            if redirect is None:
                words.append(word)
                if not data and all(w in RESERVED for w in words[:-1]):
                    self._branch(word)      # at once: the $(...) in else $(...) is in the new branch
                elif not data and words[-2] == 'function' and all(w in RESERVED for w in words[:-2]):
                    words = words[:-2]      # function f: its body comes next
            elif redirect in ('<<', '<<-'):
                heredocs.append((word, redirect == '<<-', quoted, stdin))
            elif redirect == '<<<':
                stdin.append(word)
            elif not (redirect in ('>&', '<&') and re.match(r'\d*-?$', word)):
                files.append((redirect, word))
            word, redirect, quoted = None, None, False
            if words[-1:] == ['in'] and words[-3:-2] == ['case'] and all(w in RESERVED for w in words[:-3]):
                end_command(';')    # case x in: its patterns come next

        def end_command(separator):
            nonlocal words, files, stdin, start, compound, piped, opened
            end_word()
            works, or_leave = False, bool(OR_LEAVE.match(src, pos))
            if (words or files) and not data:
                pipeline.append(_Command(words, files, stdin, self.out[start:], self))
                self.out.append(pipeline[-1])
                state = self._state()
                works = self._track(words, separator, or_leave)
                if piped and len(self.blocks) <= opened or separator in ('|', '|&'):
                    self._restore(state)
            if (words or files or compound) and not data and separator not in ('|', '|&'):
                self.reached = None if separator == '||' else separator != '&&' or bool(self.reached and works)
                if separator == '&':
                    self._restore(self.before)
                elif separator != '&&' and self.sure == 1:
                    self.sure = 2 if or_leave else 0
                if separator not in ('&&', '||'):
                    self.before = self._state()
            words, files, stdin, compound, piped, opened = [], [], [], False, separator in ('|', '|&'), len(self.blocks)
            if not piped:
                start = len(self.out)
                pipeline.clear()

        while pos < n:
            c = src[pos]
            testing = '[[' in words[:3] and ']]' not in words  # inside [[ ]], < > ( ) && || only compare
            pattern = c == ')' and not data and self.blocks and self.blocks[-1][0] == 'case' and 'esac' not in (word, *words[:1])
            if c == close and not pattern:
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
                if not data and (word == 'for' or word in RESERVED or words[-1:] == ['function']):
                    end_word()      # if(...), for((...)) and function f(...) need no space
                if word is None and ARITHMETIC.match(src, pos):
                    pos, compound = self._expand(pos)[1], True
                elif word is None and redirect is None and all(w in RESERVED for w in words):
                    pos, compound = self._scoped(pos + 1, ')'), True
                elif re.compile(r'\(\s*\)').match(src, pos):  # f() { ...; }
                    word, words, pos = None, [], src.index(')', pos) + 1
                else:  # array or extglob: keep its text, so "${cmd[@]}" can be read later
                    end = self._commands(pos + 1, ')', data=True)
                    items = re.sub(r'["\']', '', src[pos + 1:end - 1]).split()
                    word, pos = (word or '') + ITEMS.join(items), end
            elif c == ')':  # the end of a case pattern; the a of a|b) is no command
                self._branch('else')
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
        saved = self.blocks, self.reached, self.before
        state = self._state()
        self.blocks, self.reached = [('(', state, self.before)], True
        self.sure = self.sure and 2     # it runs only when what comes before it in the chain worked
        pos = self._commands(pos, close)
        self._restore(state)
        self.blocks, self.reached, self.before = saved
        return pos

    def _branch(self, word):
        """A branch, a loop or a function body may not run: after it only the variables count, and a cd in it makes the folder unsure."""
        first = word if word in BLOCK_START else None
        if word in BLOCK_END and self.blocks:
            ended, state, self.before = self.blocks.pop()
            cwd, variables = self.cwd, self.variables
            self._restore(state)
            self.variables = variables
            if cwd != self.cwd:
                self.cwd, self.sure = cwd, 0
            first = ended if word in ('elif', 'else') else None
        if first:
            self.blocks.append((first, self._state(), self.before))
            self.sure, self.reached = self.sure and 2, True
            self.before = self._state()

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
        part = self._child(text, self._state(), self.gone)
        part.out = self.out
        return part

    def _child(self, text, state, gone):
        child = _Shell(text, self.readonly, self.project, self.scratch, self.depth + 1)
        child._restore(state)
        child.at, child.home, child.contained, child.reading = self.at, self.home, self.contained, self.reading
        child.sure, child.errexit, child.gone, child.links = child.sure and 2, False, gone, self.links
        for flag in ('adds_worktree', 'clones', 'makes_venv', 'copies'):
            setattr(child, flag, getattr(child, flag) or getattr(self, flag))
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
        m = ARITHMETIC.match(src, pos)
        if m:
            self._part(m.group().lstrip('$')[2:-2])._text(0, None)
            return '0', m.end()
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
        return f'{MKTEMP}{len(self.out)}' if ran else UNKNOWN

    def _value(self, name, raw):
        if name in self.variables:
            return self.variables[name]
        if name in ('TMPDIR', 'TMP', 'TEMP'):
            return '/tmp'
        return name == 'PWD' and self._here() or raw

    def _here(self):
        """The folder a cd in this command moved to, when that is sure."""
        return self.cwd if self.sure else None

    def _track(self, words, separator, or_leave):
        """Follow assignments and cd, so writes to a temp folder can be told from writes to the project.
        True when the command surely works, so that one after && is reached."""
        negated = '!' in words[:3]
        words = [w for w in words if w not in RESERVED]
        if words[:1] and words[0] in ('export', 'local', 'declare', 'readonly', 'typeset'):
            if words[0] == 'export' or '-x' in words:
                self.exported |= {w.split('=')[0] for w in words[1:]}
            words = [w for w in words[1:] if not w.startswith('-')]
        found = [ASSIGNMENT.match(w) for w in words]
        if words and all(found):
            for name, more, value in (m.groups() for m in found):
                self.variables = {**self.variables, name: self.variables.get(name, UNKNOWN) + value if more else value}
                self.exported |= {name} if '-a' in self.exported else set()
            return not negated and not any(UNKNOWN in m.group(3) for m in found)    # a=$(cmd) fails when cmd does
        while words and ASSIGNMENT.match(words[0]):  # IFS= read -r line
            words = words[1:]
        name, args = words[0] if words else '', [w for w in words[1:] if not w.startswith('-')]
        works = name in ('echo', 'printf', 'set', 'true', ':')
        if name in ('for', 'select') and args:
            items = args[2:]    # safe to stand for each other only when all are temp paths
            self.variables = {**self.variables, args[0]: items[0] if items and all(self._in_temp(w, self) for w in items) else UNKNOWN}
        elif name in ('read', 'unset', 'mapfile', 'readarray'):
            self.variables = {**self.variables, **{a: UNKNOWN for a in args}}
        elif name in ('.', 'source') and args and args[0].endswith('/activate'):
            self.venv = self._own_venv(args[0], self)
        elif name == 'ln':
            self._link(words[1:])
        elif name == 'mkdir':
            works = any(re.match(r'-\w*p|--parents', w) for w in words)
            folders = {self._absolute(a, self._here()) for a in args} - {None}
            made = {(f, len(self.gone)) for f in folders if works or self._is_there(posixpath.dirname(f))}
            works = works or len(made) == len(args) and not any(self._is_there(f) or os.path.lexists(f) for f in folders)
            self.made |= made if self.reached else set()
        elif name in ('rm', 'rmdir', 'mv') or name == 'git' and args[:2] == ['worktree', 'remove']:
            works = name == 'rm' and any(re.match(r'-\w*f', w) for w in words)
            into = name == 'mv' and not any(w.startswith(('-t', '--t')) for w in words)     # the last one stays
            self.gone += tuple({self._absolute(a, self.cwd) for a in (args[:-1] if into else args)} - {None})
        elif name == 'deactivate':
            self.venv = None
        elif name in ('cd', 'pushd'):
            to = args[0] if args else '~'
            self.at = next(iter(self._places(to, self.at)), self.at)
            # it may be skipped, be meant to fail, have too many arguments (/tmp/my folder), or start from a folder that is not sure
            lost = self.reached is None or negated or len(args) > 1 or self.cwd and not self.sure and not re.match('[/~]|[A-Za-z]:', to)
            # a failed cd stays where it was, which is just as fine when that is a temp folder too
            stays_in_temp = self.sure > 1 and self.cwd and self._in_temp(self.cwd + '/x', self)
            self.cwd = self._absolute(to, self.cwd)
            works = self._is_there(self.cwd)
            ends_script = or_leave or self.reached and self.errexit and not self.loose and not self.blocks and separator not in ('&&', '||')     # when it fails
            self.sure = 0 if lost else 2 if stays_in_temp or ends_script or self.reached and works else int(separator == '&&')
        elif name == 'popd':
            self.cwd = None
        elif name == 'set':
            if any(re.match(r'[-+]\w*a', w) for w in words):
                self.exported = self.exported | {'-a'} if any(re.match(r'-\w*a', w) for w in words) else self.exported - {'-a'}
            if any(re.match(r'\+\w*e|errexit', w) for w in words):     # the rare -o errexit counts as off too
                self.errexit, self.loose = False, self.loose or bool(self.blocks)
            elif self.reached and not self.blocks and any(re.match(r'-\w*e', w) for w in words):
                self.errexit = True
        return works and not negated

    def _is_there(self, folder):
        """True when a cd into folder works: this command makes it or it is on disk, and nothing removes it after that."""
        since = [n for made, n in self.made if folder and (made + '/').startswith(folder + '/')] + [0] * self._on_disk(folder)
        return bool(since) and not any((folder + '/').startswith(gone + '/') for gone in self.gone[max(since):])

    @staticmethod
    def _on_disk(folder):
        return bool(folder and (re.match(MKTEMP + r'\d+$', folder) or os.path.isdir(folder)))

    def _link(self, args):
        flags = ''.join(a[1:] for a in args if re.match(r'-[A-Za-z]+$', a))
        into = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == '-t'), None)
        targets = [a for a in args if not a.startswith('-') and a != into]
        if not into and len(targets) > 1:
            last = targets.pop()
            where = self._absolute(last, self.cwd)
            if len(targets) == 1 and (re.search('[nT]', flags) or not (last.endswith('/') or self._on_disk(where))):
                if where:
                    self.links[where] = self._absolute(targets[0], posixpath.dirname(where) if 's' in flags else self._here())
                return
            into = last
        folder = self._absolute(into or '.', self.cwd)
        for target in targets if folder else ():
            self.links[posixpath.join(folder, posixpath.basename(target.rstrip('/')))] = self._absolute(
                target, folder if 's' in flags else self._here())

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
        destroy: what is at path goes. It may not hold the project, and a link itself may go, so only its folder is followed."""
        if ITEMS in path:
            return all(self._in_temp(item, cmd, destroy, follow) for item in path.split(ITEMS))
        relative = not re.match(r'/|[A-Za-z]:/', path)
        written, path = path, self._absolute(path, cmd.cwd)
        if not path or relative and not cmd.sure or not self._under_temp(path, destroy):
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

    def _own_venv(self, path, cmd):
        """True when the python, pip or activate at path works on a virtual environment in the temp folder.
        A copied pip or activate still names the environment it was copied from."""
        if not self._in_temp(path, cmd, destroy=True):      # follows links to its folder; python itself is one
            return False
        if posixpath.basename(path).startswith('python'):
            return True
        try:
            with open(self._real(self._absolute(path, cmd.cwd), keep_last=True), encoding='utf-8', errors='replace') as f:
                home = re.search(r'''VIRTUAL_ENV=["']?(/[^"'\n]+)|(/[^"'\n]+)/bin/py''', f.read(10000))
        except (OSError, TypeError):
            # not there yet: this command makes it, or copies it along with the project
            return self.makes_venv or not self.copies
        return not home or self._in_temp((home.group(1) or home.group(2)) + '/x', cmd)

    def _may_write(self, path, cmd):
        return bool(SAFE_TARGET.match(path)) or self._in_temp(path, cmd)

    # --- judging ---

    def judge(self):
        """The first problem as (kind, label), kind 'remote' or 'readonly', or None."""
        for cmd in self.out:
            problem = self._redirected(cmd) or self._judge(cmd.words, cmd)
            if problem and problem[0] == 'readonly' and not self.depth and cmd.cwd and not cmd.sure and self._under_temp(cmd.cwd + '/x', False):
                return 'readonly', problem[1] + ' after a cd that can fail or be skipped (join every step up to this one with &&)'
            if problem:
                return problem
        return None

    def _redirected(self, cmd):
        for operator, target in cmd.files:
            if DEVICE.search(target):
                return 'remote', 'hardware device node'
            m = re.match(r'/dev/(?:tcp|udp)/([^/]+)/', target)
            if m and _elsewhere(m.group(1), bare=True):
                return 'remote', 'network call to another machine'
            if self.readonly and '>' in operator and not self._may_write(target, cmd):
                return 'readonly', 'shell output redirection to a file outside the temp folder'
        return None

    def _script(self, text, cmd, settings=None):
        """settings: the A=b in front when text runs in a new shell, which sees only these and the exported variables."""
        if self.depth > 8:
            return None
        child = self._child(text, cmd.state, cmd.gone)
        child.at = cmd.at
        if settings is not None:
            child.variables = {name: value for name, value in child.variables.items() if name in child.exported}
            child._track(settings, ';', False)
            child.exported |= {a.split('=', 1)[0] for a in settings if ASSIGNMENT.match(a)}
        return child.read().judge()

    def _judge(self, words, cmd, prefix=()):
        words, settings = list(words), list(prefix)
        while words and (words[0] in RESERVED or ASSIGNMENT.match(words[0])):
            if ASSIGNMENT.match(words[0]):
                settings.append(words[0])
            words = words[1:]
        if words and words[0].startswith('-'):      # time -f %e cmd
            words.insert(0, 'time')
        if not words or not words[0].strip():
            return None
        if re.search(r'\s', words[0]) and not words[0].startswith('/'):  # CMD="ssh host"; $CMD ls
            words = words[0].split() + words[1:]
        # ./install and the like are the project's own scripts, not the system command
        name = words[0] if words[0].startswith('./') else posixpath.basename(words[0].replace('\\', '/')).lower()
        name, args = re.sub(r'\.exe$', '', name), words[1:]

        if name in WRAPPERS:
            return self._wrapped(name, args, cmd, settings)
        if name in RUNNERS:
            values = RUNNER_VALUES | {'-n'} if name in CONDA else RUNNER_VALUES
            rest = self._past_options(args, values)
            rest = rest[1:] if name == 'uv' and rest[:2] == ['tool', 'run'] else rest       # uvx
            verb = rest[:1] and rest[0] in RUNNERS[name]
            if verb or not RUNNERS[name] or name == 'rtk':
                rest = self._past_options(rest[1:], values) if verb else rest
                return self._judge(rest[1:] if name == 'direnv' else rest, cmd, settings)   # direnv: its folder comes first
        if name in SHELLS:
            flags, i = '', 0
            while args[i:] and re.match(r'-|\+\w', args[i]):
                word, i = args[i], i + 1
                if word.startswith('--'):
                    i += word in ('--rcfile', '--init-file')
                else:
                    flags += word if word[0] == '-' else ''
                    i += len(re.findall('[oO]', word))      # -o pipefail
            script = args[i:]
            if 'c' in flags:
                return self._script(script[0], cmd, settings) if script else None
            if script and 's' not in flags and script[0] not in ('/dev/stdin', '/dev/fd/0'):
                return self._shell_file(script[0], script[1:], cmd, settings) or self._remote(name, args, cmd, settings)
            fed = cmd.stdin + [t for c in cmd.feeds for t in [' '.join(c.words[1:])] + c.words[1:] + c.stdin]    # echo -e "..." | sh
            return next(filter(None, (self._script(text, cmd, settings) for text in fed)), None)
        if name == 'eval':
            return self._script(' '.join(args), cmd)
        if name == 'trap':      # it runs at the end, with the variables set by then
            cmd.state = (*cmd.state[:2], {**cmd.state[2], **self.variables}, *cmd.state[3:])
            return self._script(next((a for a in args if not a.startswith('-')), ''), cmd)
        if name in CONTAINERS:
            if any(_lan_url(a) for before, a in zip([''] + args, args) if before in ('-H', '--host') or a.startswith('--host=')):
                return 'remote', 'containers on another machine'
            start = next((i for i, a in enumerate(args) if a in ('exec', 'run')), len(args))
            inside = args[start + 1:][:50]      # shortcut: a command further back is missed
            given = [a for a in (re.sub(r'^(?:--env=|-e(?=\w))', '', a) for a in inside) if ASSIGNMENT.match(a)]
            key = name, tuple(args)
            if key in cmd.judged:
                return None
            cmd.judged.add(key)
            before, self.contained, self.readonly = (self.contained, self.readonly), True, False     # what it writes in there does not matter
            for i, arg in enumerate(inside):
                problem = None if arg.startswith('-') or ASSIGNMENT.match(arg) else self._judge(args[start + 1 + i:], cmd, settings + given)
                if problem and problem[0] == 'remote':
                    self.contained, self.readonly = before
                    return problem
            self.contained, self.readonly = before
        if name in ('.', 'source') and args and not args[0].endswith('/activate'):
            return self._shell_file(args[0], args[1:], cmd, settings)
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
        if re.search(r'\.(?:ba|z)?sh$', name):
            problem = self._shell_file(words[0], args, cmd, settings)
            if problem:
                return problem
        if name.endswith('.py') and re.sub(r'\.py$', '', name) not in FLASHERS and name not in UPLOADS:
            problem = self._python(words, cmd, settings)
            if problem:
                return problem
        elif '/' in words[0] and not re.match(r'/(?:usr|s?bin)/', words[0]) and name not in SHELLS and not re.match(r'python[\d.]*$', name) and '.' not in name.lstrip('./'):
            first = self._file(words[0], cmd)[:80].split('\n')[0]       # ./tool with a #! line
            problem = self._python(words, cmd, settings) if re.match('#!.*python', first) else \
                self._shell_file(words[0], args, cmd, settings) if re.match(r'#!.*\b(?:ba|z)?sh\b', first) else None
            if problem:
                return problem
        if re.match(r'python[\d.]*$|py$', name):
            problem = self._python(args, cmd, settings)
            if problem:
                return problem
            module = self._module(args)
            if module and module[0].startswith('can.'):     # python-can: can.player, can.logger, ...
                return self._judge(['canplayer'] + module[1:], cmd, settings)
            if module and (module[0] in ('pip', 'uv', 'platformio', 'west') or module[0] in FLASHERS):
                name, args = module[0], module[1:]
                words = [words[0]] + args
        if name == 'find':
            problem = self._find(args, cmd)
            if problem:
                return problem
        return self._remote(name, args, cmd, settings) or (self.readonly and self._readonly(name, words, args, cmd)) or None

    def _places(self, path, at):
        """Where path may be, best guess first: only to read a script or follow a cd, never to allow a write."""
        path = re.sub(r'^(?:~|\$HOME|\$\{HOME\})(?=/|$)', lambda m: os.path.expanduser('~'), path)
        if path.startswith('$'):        # "$DIR/x.py" in a script: mostly its own folder
            rest = re.sub(r'^\$(?:\([^)]*\)|\{[^}]*\}|\w+)', '', path).lstrip('/')
            return [posixpath.normpath(posixpath.join(folder, rest)) for folder in (self.home, at, self.project) if folder]
        return list(dict.fromkeys(filter(None, (self._absolute(path, folder) for folder in (at, self.project, self.home)))))

    def _file(self, path, cmd):
        """The text of a script: what this command wrote to it, else the file on disk, else ''."""
        for full in self._places(path, cmd.at):
            for c in reversed(self.out):
                written = [to for op, to in c.files if '>' in op] + (c.words[1:] if c.words[:1] == ['tee'] else [])
                if c.stdin and any(full in self._places(to, c.at) for to in written):
                    return '\n'.join(c.stdin)
            try:
                if os.path.isfile(full) and os.path.getsize(full) <= SCRIPT_LIMIT:
                    self.found = full
                    with open(full, encoding='utf-8', errors='replace') as f:
                        return f.read()
            except (OSError, ValueError):
                pass
        return ''

    def _shell_file(self, path, args, cmd, settings):
        """A shell script file: only what reaches a device or another machine counts, not what it writes."""
        if any(re.fullmatch(r'(?:--?[\w-]+=)?(?:sl)?can(?:\d+|[LR])', a) for a in args):
            return 'remote', 'script on a real CAN interface'
        self.found = None
        text = self._file(path, cmd)
        if self.depth > 3 or not text or self.found and self.found in self.reading:
            return None
        child = self._child(text, cmd.state, cmd.gone)
        child.readonly, child.at, child.home = False, cmd.at, self.found and posixpath.dirname(self.found)
        child.reading = self.reading | {self.found}
        given = dict(a.split('=', 1) for a in settings if ASSIGNMENT.match(a))
        place = {str(i + 1): a for i, a in enumerate(args)}
        child.variables, child.exported = {**child.variables, **given, **place, '@': ' '.join(args), '*': ' '.join(args)}, child.exported | set(given)
        return child.read().judge()

    def _python(self, args, cmd, settings):
        """Python that opens a real device or another machine itself."""
        real = lambda rest: any(re.fullmatch(r'(?:--?[\w-]+=)?(?:sl)?can(?:\d+|[LR])', a) for a in rest)
        i, path, codes, rest = 0, '', None, []
        while i < len(args) and args[i].startswith('-') and args[i] != '-':
            m = re.match(r'-[A-Za-z]*?([cmWX])(.*)$', args[i], re.S)
            if m and m.group(1) in 'cm':
                value, rest = (m.group(2), args[i + 1:]) if m.group(2) else (''.join(args[i + 1:i + 2]), args[i + 2:])
                if m.group(1) == 'c':
                    codes, rest = [value], []
                elif value.split('.')[0] in ('pytest', 'unittest', 'can', 'pip'):       # tests run offline, can.* is judged by its name
                    return None
                elif re.match(r'(?:piper_sdk|pyAgxArm)\.', value):
                    return 'remote', 'a robot SDK program'
                else:
                    path = value.replace('.', '/')
                    codes = [self._file(path + '.py', cmd) or self._file(path + '/__main__.py', cmd)]
                break
            i += 2 if m and not m.group(2) else 1
        if codes is None and args[i:] and args[i] != '-':
            path, rest = args[i], args[i + 1:]
            codes = [self._file(path, cmd)]
        elif codes is None:     # from standard input: a heredoc, < file, echo ... | or cat file |
            codes = cmd.stdin + [self._file(to, cmd) for op, to in cmd.files if op == '<']
            for c in cmd.feeds:
                codes += [' '.join(c.words[1:])] + c.stdin + ([self._file(a, cmd) for a in c.words[1:]] if c.words[:1] == ['cat'] else [])
        if real(rest):
            return 'remote', 'script on a real CAN interface'
        for code in filter(str.strip, codes):
            if path and {'-h', '--help'} & set(rest) and re.search(r'argparse|click|typer|optparse|--help', code):
                continue
            found, commands = _opens(code)
            if found == 'ros':
                if not self._ros_isolated(cmd, settings):
                    return 'remote', 'a ROS node on the shared network (set ROS_LOCALHOST_ONLY=1 and a ROS_DOMAIN_ID other than 0, both in front of this command)'
                found = None
            if path and _asks_simulation(rest, settings, code):
                continue
            may_fake = not path or re.search(r'(?:^|[/_])tests?(?:[/_.]|$)', path) or SIMULATED.search(posixpath.basename(path)) or self._in_temp(path, cmd)
            if may_fake and FAKED.search(code):
                continue
            if found:
                return 'remote', found
            for command in commands:
                before, self.readonly = self.readonly, False
                problem = self._script(command, cmd, settings) if self.depth < 3 else None
                self.readonly = before
                if problem and problem[0] == 'remote':
                    return problem
        return None

    @staticmethod
    def _ros_asks(name, args):
        """True when run or launch only prints: launch -s, or a help option that is not one of the node's own."""
        if name in ('roslaunch', 'ros2') and 'launch' in (name[3:], *args[:1]):
            return bool({'-h', '--help', '-s', '--show-args', '-p', '--print'} & set(args))
        if args[:2] == ['bag', 'play']:
            return bool({'-h', '--help'} & set(args))
        return bool({'-h', '--help'} & set(args[:2]))

    @staticmethod
    def _ros_isolated(cmd, settings):
        values = {k: v for k, v in cmd.state[2].items() if k in cmd.state[3] or '-a' in cmd.state[3]}
        values.update(s.split('=', 1) for s in settings if '=' in s)
        local = values.get('ROS_LOCALHOST_ONLY') == '1' or values.get('ROS_AUTOMATIC_DISCOVERY_RANGE', '').upper() in ('LOCALHOST', 'OFF')
        return local and re.fullmatch(r'0*[1-9]\d*', values.get('ROS_DOMAIN_ID', '')) is not None

    def _network(self, name, args, operands):
        """The other machine on the local network a command calls, or ''."""
        if name in WEB:
            data = {'-u', '--user', '-H', '--header', '-d', '--data', '--data-raw', '-A', '-o', '--output', '-F', '--form', '-b', '--cookie', '--data-binary', '--data-urlencode', '-T', '--resolve'}
            if name in ('http', 'https', 'xh', 'httpie'):     # http GET host:80 Header:value
                args = [a for a in operands if not a.isupper()][:1]
            return next(filter(None, (_lan_url(a, port_only=True, bare=not self.contained) for i, a in enumerate(args) if not i or args[i - 1] not in data)), '')
        if name in SOCKETS:
            hosts = re.findall(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])|(?<![\w.])[\w-]+\.(?:local|lan)\b', ' '.join(args)) + re.findall(r'(?i)(?:^|\s)(?:tcp|udp)\d?(?:-connect)?:([\w.-]+):', ' '.join(args))
            first = next((o for o in operands if not o.isdigit()), '') if name in ('nc', 'ncat', 'netcat', 'telnet') else ''
            hosts += [args[i + 1] for i, a in enumerate(args[:-1]) if a == '-h'] if name.startswith('mosquitto') else []
            return next((h for h in hosts + [first] if h and _elsewhere(h, bare=not self.contained)), '')
        if name == 'git' and {'clone', 'fetch', 'pull', 'push', 'ls-remote', 'remote', 'submodule'} & set(operands[:4]):       # ssh only: reading a repository over http runs nothing there
            return next((m.group(1) or m.group(2) for a in args for m in [re.match(r'(?:ssh://)(?:[^/@]*@)?([^/:]+)|[\w.-]+@([\w.-]+):', a)]
                         if m and _elsewhere(m.group(1) or m.group(2), bare=True)), '')
        return ''

    @staticmethod
    def _past_options(args, values):
        """args without the options in front; values: the options that take the next word."""
        i = 0
        while args[i:] and args[i].startswith('-'):
            i += 2 if args[i] in values else 1
        return args[i:]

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
    def _files(args, values=PATTERN_VALUES):
        """The file operands of grep, sed, awk and the like: what is left after the pattern or script."""
        files, given, skip = [], False, False
        for arg in args:
            m = re.match(r'-[A-Za-z0-9]*?e(.*)$|--(?:regexp|expression|file)(=?)', arg, re.S)
            if skip:
                skip = False
            elif arg in values:
                given, skip = given or arg == '-f', True
            elif m:
                given, skip = True, not (m.group(1) or m.group(2))
            elif arg and not arg.startswith('-'):
                files.append(arg)
        return files if given else files[1:]

    def _remote(self, name, args, cmd, settings):
        if name in REMOTE and not REMOTE_READING & set(args[:1]):
            return 'remote', 'remote shell/transfer (ssh/scp/sftp)'
        operands = [a for a in args if not a.startswith('-')]
        if name == 'rsync' and any(re.match(r'[^/]*:', a) for a in operands):
            return 'remote', 'remote rsync'
        virtual = name != 'slcand' and any(re.match(r'vcan\d+(?:[,=]|$)|virtual$', o) for o in operands) and not any(re.search(r'(?:^|,)(?:sl)?can(?:\d|[LR]\b)', o) for o in operands)
        if name in BUS_TOOLS and not virtual and args[:1] not in (['-h'], ['--help']):
            return 'remote', 'CAN/GPIO/I2C bus utility'
        if self._network(name, args, operands):
            return 'remote', 'network call to another machine'
        starts = ROS_START.get(name, ()) if name in ROS_START else ()
        if (starts is None or any(' '.join(operands[:n]) in starts for n in (1, 2))) and not self._ros_asks(name, args):
            harmless = name == 'ros2' and operands[:1] == ['run'] and set(operands[1:2]) & ROS_HARMLESS
            if not (harmless and operands[1] == 'xacro') and not (
                    (harmless or name == 'ros2' and operands[:1] == ['bag'] or _simulated(operands)) and self._ros_isolated(cmd, settings)):
                return 'remote', 'ROS nodes, unless it is a simulation by its arguments, with ROS_LOCALHOST_ONLY=1 and a ROS_DOMAIN_ID other than 0 in front of the command'
        robot = self._robot(name, args, operands)
        if robot:
            return 'remote', f'robot or firmware command ({robot})'
        unknown = name == 'ip' and operands[:2] == ['link', 'set'] and (any(o.startswith('$') for o in operands) and re.search(r'type can\b|(?<![A-Za-z0-9])can(?:\d|[LR]\b)', self.src) or ' type can' in ' '.join(operands) and not any(o.startswith('vcan') for o in operands))
        if unknown or (name == 'ip' and 'set' in operands or name == 'ifconfig' and len(operands) > 1) and any(map(CAN_INTERFACE.match, operands)):
            return 'remote', 'CAN interface setup'
        if name in MENTIONS:
            return None
        if name in PATTERN_FIRST:
            args = self._files(args, RG_VALUES if name == 'rg' else PATTERN_VALUES)
        opened = args + settings + ([] if name in ('cat', 'tee') else cmd.stdin)
        return ('remote', 'hardware device node') if any(DEVICE.search(a) for a in opened) else None

    @staticmethod
    def _robot(name, args, operands):
        """The command when it drives a robot or writes to a board, else None."""
        if any(re.match(r'(?:-h|--help|--version|--list-\S+)$', a) for a in args) or name not in ROBOT_COMMANDS and '--dry-run' in args or args in (['-v'], ['-V']) \
                or name in ('make', 'ninja') and '-n' in args:
            return None
        name = {'platformio': 'pio'}.get(name, name)
        tool = re.sub(r'\.py$', '', name)
        if tool in FLASHERS:
            if tool == 'esptool':       # the values of its options come first
                operands = _Shell._past_options(args, {'-p', '--port', '-b', '--baud', '-c', '--chip', '--before', '--after', '-a', '--connect-attempts'})
            verb = operands[:1] if tool == 'esptool' else [o for o in operands if o != 'device'][:1]
            return None if FLASHER_OFFLINE & set(verb) else tool
        for said in (' '.join(operands[:n]) for n in (1, 2)):
            if said in ROBOT_COMMANDS.get(name, ()):
                return f'{name} {said}'
        line = ' '.join(re.sub(r'\s', '_', a) for a in args)     # text in quotes stays one word
        if name == 'pio' and operands[:1] == ['test'] and not {'--without-uploading', '--without-testing'} <= set(args):
            boards = re.findall(r'(?<!\S)(?:-e ?|--environment[= ])(\S+)', line)
            if not boards or not all(re.search('(?<![A-Za-z])native', board) for board in boards):
                return 'pio test, which uploads to a board unless every -e is a native one'
        m = name in UPLOADS and re.search(rf'(?<!\S)(?:{UPLOADS[name]})(?!\S)', line)
        return f'{name} {m.group()}' if m else None

    def _readonly(self, name, words, args, cmd):
        """Label what a review must not do: change the project, git, packages or services. Temp copies are fine."""
        operands = [a for a in args if a and not a.startswith('-')]
        temp = lambda paths, destroy=False: bool(paths) and all(
            SAFE_TARGET.match(p) or self._in_temp(p, cmd, destroy) for p in paths)
        into_temp = lambda paths: temp([p + '/x' for p in paths]) or temp(paths)
        in_temp_copy = self._in_temp('x', cmd, destroy=True)
        name = re.sub(r'^pip[\d.]+$', 'pip', name)

        if name == 'sed' and any(re.match(r'-[nErsuz]*i|--in-place', a) for a in args) \
                or name in ('perl', 'ruby') and any(re.match(r'-[\dalnpstwW]*i', a) for a in args):
            return None if temp(self._files(args)) else ('readonly', f'in-place file edit ({name} -i)')
        if name in ('awk', 'gawk') and re.search(r'(?:^| )(?:-i ?|--include[= ])inplace(?: |$)', ' '.join(args)):
            rest = [a for a in args if a not in ('-i', '--include', 'inplace', '-iinplace', '--include=inplace')]
            return None if temp(self._files(rest)) else ('readonly', 'in-place file edit (gawk -i inplace)')
        if name in DELETERS or name in WRITERS:
            mode_is_option = name == 'chmod' and any(re.match(r'-[rwxXst]+$', a) for a in args)     # chmod -x f
            paths = operands[1:] if name in ('chmod', 'chown', 'chgrp') and not mode_is_option else operands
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
        for new in operands[-1:] if sub == 'init' else ():
            if re.match(r'/|[A-Za-z]:/', new):      # git init /tmp/x
                folder, in_temp_copy = self._absolute(new), self._in_temp(new + '/x', cmd, destroy=True)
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
        elif sub == 'clone':
            values = {'-b', '--branch', '--depth', '-c', '--config', '-o', '--origin', '--reference', '-j', '--jobs', '--filter', '--template', '-u'}
            named = [a for before, a in zip([''] + args, args) if not a.startswith('-') and before not in values]
            changes = not has('-h', '--help') and not (self._in_temp(named[1] + '/x', cmd) if named[1:] else in_temp_copy)
        elif sub == 'format-patch':
            changes = not has('--stdout') and not any(self._in_temp(re.sub('^(?:-o|--output-directory=)', '', a) + '/x', cmd) for a in args)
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
        elif (group, verb) == ('repo', 'clone'):
            into = [a for a in args if not a.startswith('-')][3:4]
            changes = not (self._in_temp(into[0] + '/x', cmd) if into else in_temp_copy)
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
        uses_venv = name == 'pip' or name == 'uv' and verbs[:1] == ['pip']      # uv add changes the project instead
        if name == 'uv' and verbs[:1] in (['pip'], ['tool']):
            everywhere = verbs.pop(0) == 'tool'
        elif name == 'uv':      # uv add -p only picks the interpreter
            folders = [f for f in folders if not posixpath.basename(f).startswith('python')]
        installs = {verbs[0], ' '.join(verbs[:2])} & (PACKAGE_VERBS | PUBLISH_VERBS) if verbs else \
            name == 'yarn' and not {'-v', '--version', '-h', '--help'} & set(args)
        if not installs or '--dry-run' in args:
            return None
        # in the temp folder: a virtual environment, the target folder, or a copy of the project
        in_temp = '/' in path and self._own_venv(path, cmd) or cmd.venv and uses_venv \
            or bool(folders) and all(self._in_temp(f + '/x', cmd, follow=not os.path.isfile(f)) for f in folders) \
            or name in PROJECT_LOCAL and in_temp_copy and not folders and not (uses_venv and cmd.venv is False)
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


def _urls(value):
    """Every `url` in a tool input, also inside the actions of a batch."""
    if isinstance(value, dict):
        return [u for k, v in value.items() for u in ([v] if k == 'url' and isinstance(v, str) else _urls(v))]
    return [u for v in value for u in _urls(v)] if isinstance(value, list) else []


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
            if payload.get('agent_id') and _own_agent(payload.get('agent_type')):   # architect may delegate, within sight of the guard
                return 'deny', (
                    'model-routing: an agent of this plugin starts only agents of this plugin (model-routing:implementer, model-routing:scout, ...), '
                    'because the guard does not watch others.'
                )
            return None, None
        prompt = inp.get('prompt') or ''
        if isinstance(prompt, str):
            m = MODE_RE.search(prompt)
            mode = m.group(1).lower() if m else ''
            if agent in WRITE_AGENTS | {'writer'} and mode == 'review':
                return 'deny', (
                    f'model-routing: reviews never go to write-capable agent "{agent}". '
                    'Use read-only reviewer (or reviewer-lite for Standard; reviewer with effort="high" for Architecture).'
                )
            if agent in READONLY_AGENTS and mode == 'implement':
                return 'deny', (
                    f'model-routing: code implementation never goes to read-only agent "{agent}". '
                    'Route to implementer, implementer-hard, or architect.'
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
    if tool in URL_TOOLS and agent and payload.get('agent_id'):
        if any(_lan_url(u, port_only=True) for u in _urls(inp)):
            return 'deny', (
                'model-routing safety guard: subagents may not open a page on another machine of the local network. '
                'Use localhost for a page served here, or stop and report the address for the user or main session.'
            )
        return None, None
    cmd = inp.get('command')
    if tool in SHELL_TOOLS and agent and payload.get('agent_id') and cmd is not None and not isinstance(cmd, str):
        return 'deny', 'model-routing guard: the command is not text, so it cannot be checked.'
    if tool not in SHELL_TOOLS or not agent or not payload.get('agent_id') or not isinstance(cmd, str):
        return None, None
    if tool == 'PowerShell':  # \ is a path separator there and ` the escape character
        cmd = re.sub(r'(?i)\$env:(temp|tmp)\b', '/tmp', cmd.replace('`', '').replace('\\', '/'))
    path = lambda key: _Shell._absolute(payload.get(key) if isinstance(payload.get(key), str) else '') or ''
    try:
        problem = _Shell(cmd, agent in READONLY_BASH_AGENTS, path('cwd'), path('scratchpad_dir')).read().judge()
    except RecursionError:
        problem = 'remote', 'a command nested this deeply'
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
        + (' A copied virtual environment still installs into the original: make a new one in the copy.'
           if 'package' in label and re.search(r'/activate\b|/bin/pip', cmd) else '')
    )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if '--session-start' in argv:
        fields = {'hookEventName': 'SessionStart', 'additionalContext': SESSION_REMINDER}
    else:
        raw = sys.stdin.buffer.read().decode('utf-8', 'replace')    # Claude Code sends UTF-8 whatever the locale is
        payload = None
        try:
            payload = json.loads(raw or 'null')
            decision, text = evaluate(payload)
        except Exception as error:      # what could not be checked must not run in a covered agent; everyone else goes on
            if isinstance(payload, dict):
                inside = payload.get('agent_id') and _own_agent(payload.get('agent_type'))
            else:
                inside = '"agent_id"' in raw and (_switch() == 'all' or '"' + PLUGIN in raw)
            decision = 'deny' if inside and _switch() not in ('off', '0', 'false', 'no') else None
            text = f'model-routing guard: it could not check this call ({type(error).__name__}). Stop and report it.'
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
