"""Make a separate, deterministic FreeBSD lab tree from committed sources."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT/'rust/freebsd/target/x86_64-unknown-freebsd/release'
EXPERIMENTAL = Path('contrib/experimental')
PREFIX = 'AdaptiveSQM-Beta'


def replace(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f'unexpected template: {path.name}')
    path.write_text(text.replace(before, after))


def stage_overview(path, snippet):
    replace(path, 'AdaptiveSQM · Beta 2', 'AdaptiveSQM · Beta 4 lab')
    replace(path, 'Native commands/s', 'External commands/s')
    marker='<p><b>Session</b>'
    replace(path, marker, '<p id="asqm-session-cost" class="text-muted" hidden></p>\n            '+marker)
    marker='        var review=[];'
    replace(path, marker, snippet+marker)


def stage_five(path, snippet):
    stage_overview(path,snippet)
    replace(path,'Beta 4 lab','Beta 5 lab')
    replace(path,'Broker CPU (one core)','Session CPU (one core)')
    replace(path,'<p id="asqm-session-cost"', '<p id="asqm-minute" hidden></p>\n            <p id="asqm-session-cost"')
    replace(path,'</style>',"""    @media (min-width: 1500px) {
        #asqm-overview #asqm-advanced .asqm-grid {grid-template-columns:repeat(3,minmax(0,1fr))}
    }
</style>""")


def stage_six(path, snippet):
    stage_five(path, snippet)
    replace(path,'Beta 5 lab','Beta 6 lab')


def stage_seven(path, snippet):
    stage_six(path, snippet)
    replace(path,'Beta 6 lab','Beta 7 lab')
    start='<p id="asqm-session-cost" class="text-muted" hidden></p>'
    replace(path,start,'<details id="asqm-cost-details" hidden><summary>Broker costs and verification</summary>'+start+'</details>')


def stage_eight(path,snippet):
    stage_seven(path,snippet)
    replace(path,'Beta 7 lab','Beta 8 lab')


def stage_nine(path,snippet):
    stage_eight(path,snippet)
    replace(path,'Beta 8 lab','Beta 9 lab')

    cards=''.join(f'<div><span>{name}</span><strong id="asqm-cpu-{name}"></strong></div>'
                  for name in ('ipfw','route','ifconfig','ping','netstat','mixed'))
    marker='<summary>Broker costs and verification</summary>'
    replace(path,marker,marker+'<div id="asqm-external" hidden>'
            '<h5>External CPU · session average (% of one core)</h5>'
            '<div class="asqm-cpu-grid">'+cards+'</div>'
            '<small>Estimates included in broker totals. Mixed groups contain overlapping commands.</small></div>')
    replace(path,'</style>',"""    #asqm-overview .asqm-cpu-grid {display:grid; grid-template-columns:repeat(auto-fit,minmax(104px,1fr)); gap:8px}
    #asqm-overview .asqm-cpu-grid div {border-left:3px solid #3889c9; padding:2px 9px}
    #asqm-overview .asqm-cpu-grid strong {display:block; font-size:1.15em; font-variant-numeric:tabular-nums}
    #asqm-overview #asqm-session-cost {white-space:pre-line; margin-top:10px}
</style>""")


def stage_ten(path,snippet):
    stage_nine(path,snippet)
    replace(path,'Beta 9 lab','Beta 10 lab')
    rows=''.join(f'<div><label for="asqm-share-{key}">{label}</label>'
                 f'<progress id="asqm-share-{key}" max="100" value="0"></progress>'
                 f'<span id="asqm-phase-{key}"></span></div>'
                 for key,label in (('poll','Measurement'),('commit','Rate change'),('prime','Counter baseline')))
    marker='<div id="asqm-external" hidden>'
    replace(path,marker,'<section id="asqm-phases" hidden><h5>External commands · session</h5>'+rows+
            '<small>Share of commands counted in these three phases. CPU time is shown separately.</small></section>'+marker)
    replace(path,'</style>',"""    #asqm-overview #asqm-phases div {display:grid;grid-template-columns:8em 1fr auto;gap:8px;align-items:center}
    #asqm-overview #asqm-phases progress {width:100%;height:10px;accent-color:#3889c9}
    #asqm-overview #asqm-share-commit {accent-color:#d99432}
    #asqm-overview #asqm-share-prime {accent-color:#259f96}
    #asqm-overview #asqm-phases span {font-variant-numeric:tabular-nums}
    #asqm-overview #asqm-phases label {margin:0;font-weight:normal}
</style>""")


def stage_eleven(path,snippet):
    stage_ten(path,snippet)
    replace(path,'Beta 10 lab','Beta 11 lab')
    marker='<section id="asqm-phases" hidden>'
    replace(path,marker,'<p id="asqm-route-proof" hidden></p>'+marker)


def stage_twelve(path,snippet):
    stage_eleven(path,snippet)
    replace(path,'Beta 11 lab','Beta 12 lab')


def stage_thirteen(path,snippet):
    stage_twelve(path,snippet)
    replace(path,'Beta 12 lab','Beta 13 lab')


def stage_fourteen(path,snippet):
    stage_thirteen(path,snippet)
    replace(path,'Beta 13 lab','Beta 14 lab')


def stage_fifteen(path,snippet):
    stage_fourteen(path,snippet)
    replace(path,"Beta 14 lab","Beta 15 lab")


def stage_sixteen(path,snippet):
    stage_fifteen(path,snippet)
    replace(path,'Beta 15 lab','Beta 16 lab')


def stage(tree, revision):
    worker = TARGET/'asqm-worker'
    elf = worker.read_bytes()
    if (elf[:8] != b'\x7fELF\x02\x01\x01\x09' or elf[16:20] != b'\x03\x00\x3e\x00'
            or len(elf) > 2*1024*1024 or b'/libexec/ld-elf.so.1' not in elf):
        raise ValueError('FreeBSD amd64 PIE required')
    details = subprocess.check_output(['file', worker], text=True)
    if 'for FreeBSD 15.1,' not in details:
        raise ValueError('build against the 15.1 sysroot')
    digest = hashlib.sha256(elf).hexdigest()
    binary = tree/EXPERIMENTAL/'asqm-worker'
    binary.write_bytes(elf)
    binary.chmod(0o755)
    for path in (tree/'install_guard.py', tree/EXPERIMENTAL/'supervised_entry.py'):
        replace(path, 'BETA_SHA256 = None', f'BETA_SHA256 = "{digest}"')
    replace(tree/'install.sh', 'commit=$(git rev-parse HEAD 2>/dev/null || echo unknown)',
            'commit='+revision)
    replace(tree/'install.sh', '-E -s -B -m py_compile ', '''-I -S -B -c 'import sys; [compile(open(p,"rb").read(),p,"exec") for p in sys.argv[1:]]' ''')
    replace(tree/'install.sh', 'mode=auto', '''# Disposable test packages never perform a normal upgrade or start.
case "${1-}" in
    --check|--install-only|--check-identity|--migration-review|--migration-commit=*|--uninstall-check|--uninstall) ;;
    *) echo "Option not enabled in the Beta lab. No auto-start or in-place upgrades." >&2; exit 2 ;;
esac
mode=auto''')
    replace(tree/'install.sh', 'cd "$(dirname "$0")"', '''cd "$(dirname "$0")"
case "$mode" in
    install-only) gate=fresh ;;
    check) gate=fresh; if [ -d /usr/local/opnsense/scripts/adaptive_sqm ]; then gate=installed; fi ;;
    *) gate=installed ;;
esac
/usr/local/bin/python3 -I -S -B rust/beta/lab.py "$gate" >&2''')
    replace(tree/'contrib/freebsd/adaptive_sqm', 'adaptive_sqm_start() {', '''adaptive_sqm_start() {
    if [ -e /var/db/adaptive_sqm/rc40-switch.json ] || [ -L /var/db/adaptive_sqm/rc40-switch.json ]; then
        /usr/local/bin/python3 -I -S -B -c 'import sys; sys.path.insert(0,"/usr/local/opnsense/scripts/adaptive_sqm"); import management as m; m.require_complete_editor(m.STATE,m.RC,m.BETA_METADATA)' || return 1
    fi
    if [ "$adaptive_sqm_configured_enable" != NO ] || [ "$adaptive_sqm_python" != /usr/local/bin/python3 ]; then
        echo 'Beta lab requires disabled autostart and fixed Python.' >&2; return 1
    fi
    if checkyesno adaptive_sqm_active && [ "$adaptive_sqm_runtime" != isolated ]; then
        echo 'Beta lab refuses active legacy control.' >&2; return 1
    fi''')
    replace(tree/'contrib/freebsd/adaptive_sqm', 'adaptive_sqm_status() {',
            'adaptive_sqm_status() {\n    echo "AdaptiveSQM 2.0 Beta 16 lab '+revision[:12]+' (Rust in isolated mode)"')
    replace(tree/'management.py', 'BETA_SERVICE = False', 'BETA_SERVICE = True')
    replace(tree/'management.py', 'BETA_REVISION = None', f'BETA_REVISION = "{revision}"')
    replace(tree/'overview.py', 'BETA_BUILD = None', f'BETA_BUILD = "{revision[:12]}"')
    views = Path('contrib/opnsense/mvc/app/views/OPNsense/AdaptiveSQM')
    (tree/views/'settings.volt').write_bytes((tree/'rust/beta/settings.volt').read_bytes())
    # Keep the Beta 2 manager's pinned templates untouched.
    replace(tree/views/'settings.volt', 'Beta 2 · Isolated', 'Beta 16 lab · Isolated')
    replace(tree/views/'settings.volt', 'clean && r.beta_editor!==false',
            'clean && r.beta_editor===true && r.pending_edit===false')
    replace(tree/views/'logs.volt','"Last recorded broker fault ("+relation+")"',
            '(last.matches_reported_session===false?"Historical broker fault":"Last recorded broker fault")+" ("+relation+")"')
    replace(tree/views/'logs.volt','<p id="asqm-last-fault" class="help-block"></p>',
            '<details id="asqm-fault-history" hidden><summary>Earlier session · archived fault</summary>'
            '<p id="asqm-old-fault" class="help-block"></p></details>'
            '<p id="asqm-last-fault" class="help-block"></p>')
    replace(tree/views/'logs.volt','$("#asqm-last-fault").text("");',
            '$("#asqm-last-fault, #asqm-old-fault").text(""); $("#asqm-fault-history").prop("hidden",true);')
    replace(tree/views/'logs.volt','$("#asqm-last-fault").text([',
            'var historical=last.matches_reported_session===false; '
            '$("#asqm-fault-history").prop("hidden",!historical); '
            '$(historical?"#asqm-old-fault":"#asqm-last-fault").text([')
    stage_sixteen(tree/views/'index.volt', (tree/'rust/beta/session-cost.js').read_text())
    # The initial switch archive includes every original UI file except this view.
    original = subprocess.check_output(['git','show',
        'c98136405703e1143b73c82d2af09733ad257f20:'+str(views/'index.volt')],cwd=ROOT)
    (tree/'rust/beta/rc40-index.volt').write_bytes(original)
    (tree/'BETA.json').write_text(json.dumps(dict(schema=1, revision=revision,
        channel='Beta 16 lab', target='FreeBSD-15.1-amd64', worker_sha256=digest), sort_keys=True)+'\n')
    lines = [hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.relative_to(tree).as_posix()
             for p in sorted(tree.rglob('*')) if p.is_file()]
    (tree/'BETA.SHA256').write_text('\n'.join(lines)+'\n')


def main():
    out = Path(sys.argv[1]).resolve()
    subprocess.run(['git','diff','--quiet','HEAD','--'], cwd=ROOT, check=True)
    revision = subprocess.check_output(['git','rev-parse','HEAD'], cwd=ROOT, text=True).strip()
    src = subprocess.check_output(['git','archive','--format=tar',revision], cwd=ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)/PREFIX
        with tarfile.open(fileobj=io.BytesIO(src)) as archive:
            archive.extractall(tree, filter='data')
        stage(tree, revision)
        with out.open('xb') as f, gzip.GzipFile(filename='',fileobj=f,mode='wb',mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode='w') as archive:
                for path in [tree, *sorted(tree.rglob('*'))]:
                    if path.is_symlink() or not (path.is_dir() or path.is_file()):
                        raise ValueError('unexpected archive entry')
                    info = archive.gettarinfo(str(path), arcname=str(path.relative_to(tmp)))
                    info.uid = info.gid = info.mtime = 0
                    info.uname, info.gname = 'root', 'wheel'
                    info.mode = 0o755 if path.is_dir() or info.mode & 0o111 else 0o644
                    if path.is_file():
                        with path.open('rb') as stream:
                            archive.addfile(info, stream)
                    else:
                        archive.addfile(info)
    print(hashlib.sha256(out.read_bytes()).hexdigest(), out.name)


if __name__ == '__main__':
    main()
