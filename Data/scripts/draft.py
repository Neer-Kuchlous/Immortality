#!/usr/bin/env python3
"""Compile Draft.tex; --watch starts a supervised latexmk watcher; --stop stops it.

Generated LaTeX packages and content-data.lua stay in Workspace/.logs. Database
changes refresh these snapshots; unchanged exports retain their timestamps.
"""
import argparse
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import subprocess
import sys
import time

from content import DATA, export_content, export_package as export_content_package
from diagrams import export_package as export_diagram_package
from figures import export_package as export_figure_package, export_manifest, prepare as prepare_figures
from templates import export_macros
from project_templates import workspace_record, create_workspace, stage_class
from project_constants import export_constants
from cache_retention import safe_prune

PROJECT = 'Notes'
WORKSPACE = DATA.parent / 'Workspace'
LOGS = WORKSPACE / '.logs'
SOURCE = WORKSPACE / 'Draft.tex'
PID_FILE = LOGS / 'latexmk.pid'


def configure(project):
    global PROJECT, WORKSPACE, LOGS, SOURCE, PID_FILE
    workspace = workspace_record(project)
    PROJECT = workspace['project_id']
    WORKSPACE = workspace['path']
    LOGS = WORKSPACE / '.logs'
    SOURCE = WORKSPACE / 'Draft.tex'
    PID_FILE = LOGS / 'latexmk.pid'


def watch_pid():
    if not PID_FILE.exists(): return None
    try:
        pid = int(PID_FILE.read_text())
        result = subprocess.run(['ps','-p',str(pid),'-o','command='], capture_output=True, text=True)
        command = result.stdout
        supervised = '--watch-worker' in command and str(Path(__file__).resolve()) in command
        legacy = 'latexmk' in command and str(SOURCE) in command
        if pid > 1 and (supervised or legacy): return pid
    except (ValueError,OSError):
        pass
    PID_FILE.unlink(missing_ok=True)
    return None


def refresh_exports():
    stage_class(LOGS/'Document.cls', PROJECT)
    export_constants(LOGS/'ProjectConstants.tex', PROJECT)
    export_content_package(LOGS/'Content.sty')
    export_diagram_package(LOGS/'Diagram.sty')
    export_figure_package(LOGS/'Figures.sty')
    export_manifest(LOGS/'figure-assets.tex')
    export_macros(LOGS/'macros.sty', PROJECT)
    export_content(LOGS/'content-data.lua')


def build_command(watch=False):
    env = os.environ.copy()
    for variable in ('TEXINPUTS','LUAINPUTS'):
        env[variable] = os.pathsep.join([str(LOGS),str(WORKSPACE),str(DATA/'.org'),
            str(DATA/'template'/'cls'),str(DATA/'tex'),str(DATA.parent),env.get(variable,'')])
    engine = shlex.join([sys.executable,str(Path(__file__).resolve()),'--engine',PROJECT]) + ' %O %S'
    perl_engine = "'" + engine.replace('\\','\\\\').replace("'","\\'") + "'"
    command = ['latexmk','-lualatex','-interaction=nonstopmode','-halt-on-error',
               '-file-line-error','-emulate-aux-dir','-auxdir='+str(LOGS),
               '-outdir='+str(WORKSPACE),'-e','$lualatex = '+perl_engine+';']
    if watch: command += ['-pvc','-view=none']
    return command + [str(SOURCE)], env


def watch_worker():
    running = True
    def stop(_signal,_frame):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    child = None
    db = sqlite3.connect((DATA/'db/content.db').resolve().as_uri()+'?mode=ro',uri=True)
    try:
        version = db.execute('PRAGMA data_version').fetchone()[0]
        refresh_exports()
        command,env = build_command(watch=True)
        child = subprocess.Popen(command,cwd=WORKSPACE,env=env,stdin=subprocess.DEVNULL)
        while running and child.poll() is None:
            current = db.execute('PRAGMA data_version').fetchone()[0]
            if current != version:
                try:
                    refresh_exports()
                    print('Draft database exports refreshed.',flush=True)
                    version = current
                except Exception as error:
                    # Preserve the last valid exports and retry after the DB is repaired.
                    print(f'Draft export failed: {error}',file=sys.stderr,flush=True)
            else:
                # Class and style files live on disk, independently of DB changes.
                try:
                    stage_class(LOGS/'Document.cls', PROJECT)
                    export_macros(LOGS/'macros.sty', PROJECT)
                except Exception as error:
                    print(f'Draft class/style export failed: {error}',file=sys.stderr,flush=True)
            time.sleep(1)
        return child.returncode or 0
    finally:
        db.close()
        if child is not None and child.poll() is None:
            child.terminate()
            try: child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill(); child.wait()
        if PID_FILE.exists() and PID_FILE.read_text().strip()==str(os.getpid()):
            PID_FILE.unlink()


def main():
    if sys.argv[1:2]==['--engine']:
        configure(sys.argv[2])
        refresh_exports()
        arguments = sys.argv[3:]
        result = subprocess.call(['lualatex', *arguments])
        if result:
            return result
        # latexmk's emulate-aux-dir passes its actual output directory to TeX.
        output = Path.cwd()
        for index, argument in enumerate(arguments):
            if argument.startswith(('-output-directory=', '--output-directory=')):
                output = Path(argument.split('=', 1)[1])
            elif argument in ('-output-directory', '--output-directory'):
                output = Path(arguments[index + 1])
        requests = output / 'Draft.figures'
        try:
            fingerprints = prepare_figures(requests, LOGS)
            safe_prune()
            if fingerprints:
                result = subprocess.call(['lualatex', *arguments])
                if not result and set(requests.read_text().split()) != set(fingerprints):
                    raise ValueError('Figure requests changed between passes; use stable UUID references.')
            return result
        except (OSError, ValueError, sqlite3.Error) as error:
            print(f'Draft figures failed: {error}', file=sys.stderr)
            return 1
    if sys.argv[1:2]==['--watch-worker']:
        configure(sys.argv[2])
        return watch_worker()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', default='Notes', help='Project name or UUID (default: Notes)')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--create',action='store_true',help='Explicitly create this project workspace')
    modes.add_argument('--watch',action='store_true')
    modes.add_argument('--stop',action='store_true')
    args=parser.parse_args()
    if args.create:
        print(create_workspace(args.project))
        return 0
    try:
        configure(args.project)
    except ValueError as error:
        parser.error(str(error))
    if not args.stop and not SOURCE.is_file():
        parser.error(f'Draft source does not exist: {SOURCE}')
    LOGS.mkdir(parents=True,exist_ok=True)
    pid=watch_pid()
    if args.stop:
        if pid:
            if os.getpgid(pid)==pid: os.killpg(pid,signal.SIGTERM)
            else: os.kill(pid,signal.SIGTERM)
            # Wait for the supervisor to release its child before allowing a restart.
            for _ in range(60):
                try: os.kill(pid,0)
                except ProcessLookupError: break
                time.sleep(0.1)
            PID_FILE.unlink(missing_ok=True)
        print('Draft auto-compilation stopped.' if pid else 'Draft auto-compilation is not running.')
        return 0
    if pid:
        print(f'Draft auto-compilation is already running (PID {pid}).')
        return 0
    refresh_exports()
    with (LOGS/'console.log').open('a') as log:
        if args.watch:
            process=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--watch-worker',PROJECT],
                cwd=WORKSPACE,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
            PID_FILE.write_text(str(process.pid))
            print(f'Draft auto-compilation started (PID {process.pid}).\nLogs: {LOGS}')
            return 0
        command,env=build_command()
        result=subprocess.run(command,cwd=WORKSPACE,env=env,stdout=log,
                              stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
    print(WORKSPACE/'Draft.pdf' if result.returncode==0 else f'Compilation failed; see {LOGS/"console.log"}')
    return result.returncode


if __name__=='__main__':
    sys.exit(main())
